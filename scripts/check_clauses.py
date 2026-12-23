"""規程から書いた Horn 節を、例（事実と期待する答え）で確かめる。

AI に「規程の文 → 節」の変換を頼み、この道具の出力を見て直させる、という輪で使う
（手順は prompts/convert_rules.md）。出力は JSON で、直す手がかり（構文や安全性の誤り、
食い違った例とその証明木、だれも値を与えない述語）を含む。

    python scripts/check_clauses.py rules.pl cases.yaml

例のファイルは、次の項目の一覧。expected は true / false / pending（入力待ち）。

    - id: c1
      facts: "student(a). earned(a, 31)."
      ask: "ok(a)"
      expected: "true"

終了コードは、すべての例が一致したときだけ 0。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.horn import (  # noqa: E402
    Aggregate,
    Atom,
    Conj,
    FactBase,
    Forall,
    HornError,
    Not,
    Program,
    ProofNode,
    Solver,
    Var,
    parse_goal,
)

EXPECTED = ("true", "false", "pending")


def parse_facts(text: str) -> list[tuple[str, tuple]]:
    """``student(a). earned(a, 31).`` を事実の組にする。"""
    facts = []
    for clause in Program.parse(text, origin="facts").clauses:
        if clause.body:
            raise HornError(f"事実に条件（:-）は書けません: {clause.source}")
        if any(isinstance(arg, Var) for arg in clause.head.args):
            raise HornError(f"事実に変数があります: {clause.source}")
        facts.append((clause.head.predicate, clause.head.args))
    return facts


def load_cases(path: Path) -> list[dict[str, Any]]:
    cases = []
    for raw in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
        expected = str(raw.get("expected")).lower()
        if expected not in EXPECTED:
            raise HornError(f"{raw.get('id')}: expected は {' / '.join(EXPECTED)} のいずれかです")
        try:
            facts, goal = parse_facts(str(raw.get("facts") or "")), parse_goal(str(raw["ask"]))
        except HornError as error:
            raise HornError(f"{raw.get('id')}: {error}") from error
        cases.append({"id": str(raw["id"]), "facts": facts, "text": raw.get("facts"),
                      "ask": str(raw["ask"]), "goal": goal, "expected": expected})
    return cases


def proof_text(node: ProofNode, depth: int = 0) -> str:
    mark = "✓" if node.proved else "…" if node.pending else "✗"
    note = f"（{node.owner} の入力待ち）" if node.owner else f"（{node.detail}）" if node.detail else ""
    lines = [f"{'  ' * depth}{mark} {node.goal}{note}"]
    return "\n".join(lines + [proof_text(child, depth + 1) for child in node.children])


def atoms_in(goal: Any) -> list[Atom]:
    """問いの中のアトム（否定・全称・集約・連言の中も）。"""
    if isinstance(goal, Atom):
        return [goal]
    if isinstance(goal, Conj):
        return [atom for part in goal.goals for atom in atoms_in(part)]
    if isinstance(goal, (Not, Aggregate)):
        return atoms_in(goal.goal)
    if isinstance(goal, Forall):
        return atoms_in(goal.condition) + atoms_in(goal.action)
    return []


def unknown_predicates(program: Program, cases: list[dict[str, Any]]) -> list[str]:
    """節の本体にあるのに、節でも入力でも、どの例の事実でも与えられない述語。"""
    given = program.defined() | set(program.inputs)
    given |= {f"{predicate}/{len(args)}" for case in cases for predicate, args in case["facts"]}
    used = {key for head in program.defined() for key, _negative in program.dependencies(head)}
    used |= {atom.key for case in cases for atom in atoms_in(case["goal"])}
    return sorted(used - given)


def check(clauses: Path, cases_path: Path) -> dict[str, Any]:
    report: dict[str, Any] = {
        "ok": False, "total": 0, "matched": 0, "errors": [], "unknown_predicates": [], "mismatches": []}
    try:
        cases = load_cases(cases_path)
        if not cases:
            raise HornError("例がありません")
        report["total"] = len(cases)
        program = Program.parse(clauses.read_text(encoding="utf-8"), origin=clauses.name)
        program.check()
    except HornError as error:
        report["errors"].append(str(error))
        return report
    report["unknown_predicates"] = unknown_predicates(program, cases)
    for case in cases:
        solver = Solver(program, FactBase(case["facts"]))
        proof = None
        try:
            actual = solver.ask(case["goal"]).status
            if actual != case["expected"]:
                proof = proof_text(solver.explain(case["goal"]))
        except HornError as error:
            actual = f"error: {error}"
        if actual == case["expected"]:
            report["matched"] += 1
        else:
            report["mismatches"].append({
                "id": case["id"], "facts": case["text"], "ask": case["ask"],
                "expected": case["expected"], "actual": actual, "proof": proof})
    report["ok"] = report["matched"] == report["total"] and not report["unknown_predicates"]
    return report


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    report = check(Path(argv[0]), Path(argv[1]))
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
