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

    python scripts/check_clauses.py rules.pl cases.yaml --strength

例の強さも測る。節を1か所ずつ壊し（節や条件を消す、境界をずらす、数を1増やす）、どの例も外れなかった
壊し方を strength.missed に挙げる。そこを見分ける例を足せば、一致したことの意味が増す。
"""

from __future__ import annotations

import dataclasses
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.horn import (  # noqa: E402
    Compare,
    FactBase,
    HornError,
    Program,
    ProofNode,
    Solver,
    Var,
    _atoms_in,
    format_term,
    parse_goal,
)

EXPECTED = ("true", "false", "pending")
BOUNDARY = {">=": ">", ">": ">=", "=<": "<", "<": "=<"}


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


def predicates_in(goal: Any) -> set[str]:
    """問いの中の述語（否定・全称・集約・連言の中も）。"""
    found: list = []
    _atoms_in(goal, False, found)
    return {atom.key for atom, _negative in found}


def unknown_predicates(program: Program, cases: list[dict[str, Any]]) -> list[str]:
    """節の本体にあるのに、節でも入力でも、どの例の事実でも与えられない述語。"""
    given = program.defined() | set(program.inputs)
    given |= {f"{predicate}/{len(args)}" for case in cases for predicate, args in case["facts"]}
    used = {key for head in program.defined() for key, _negative in program.dependencies(head)}
    used |= {key for case in cases for key in predicates_in(case["goal"])}
    return sorted(used - given)


def one_change(node: Any) -> Iterator[tuple[str, Any]]:
    """節や条件の1か所だけを壊したもの。(壊し方, 壊した後) を返す。"""
    if isinstance(node, (int, float)) and not isinstance(node, bool):
        yield f"{node} を {node + 1} にする", node + 1
    elif isinstance(node, tuple):
        for index, item in enumerate(node):
            for change, new in one_change(item):
                yield change, node[:index] + (new,) + node[index + 1:]
    elif dataclasses.is_dataclass(node):
        if isinstance(node, Compare) and node.op in BOUNDARY:
            new = dataclasses.replace(node, op=BOUNDARY[node.op])
            yield f"{format_term(node)} を {format_term(new)} にする", new
        for name in ("body", "goals"):
            goals = getattr(node, name, ())
            if len(goals) > 1:
                for index, goal in enumerate(goals):
                    rest = goals[:index] + goals[index + 1:]
                    yield f"条件 {format_term(goal)} を消す", dataclasses.replace(node, **{name: rest})
        for item in dataclasses.fields(node):
            if item.name != "source":
                for change, new in one_change(getattr(node, item.name)):
                    yield change, dataclasses.replace(node, **{item.name: new})


def strength(program: Program, cases: list[dict[str, Any]]) -> dict[str, Any]:
    """節を1か所ずつ壊し、例のどれかが外れるかを見る。外れなければ、その誤りに例が気づけない。"""

    def reached(keys: set[str]) -> set[str]:
        todo, seen = list(keys), set(keys)
        while todo:
            for key, _negative in program.dependencies(todo.pop()):
                if key not in seen:
                    seen.add(key)
                    todo.append(key)
        return seen

    reach = [(case, reached(predicates_in(case["goal"]))) for case in cases]
    broken, missed = 0, []
    for index, clause in enumerate(program.clauses):
        for change, new in [("節を消す", None), *one_change(clause)]:
            clauses = program.clauses[:index] + ([new] if new else []) + program.clauses[index + 1:]
            changed = Program(clauses, inputs=program.inputs.values())
            try:
                changed.check()
            except HornError:
                continue  # 読み込むときに断られる壊れ方は、例が無くても見つかる
            broken += 1
            if not any(
                answer(changed, case) != case["expected"] for case, keys in reach if clause.head.key in keys
            ):
                missed.append({"clause": " ".join(clause.source.split()), "change": change})
    return {"broken": broken, "noticed": broken - len(missed), "missed": missed}


def answer(program: Program, case: dict[str, Any]) -> str:
    try:
        return Solver(program, FactBase(case["facts"])).ask(case["goal"]).status
    except HornError as error:
        return f"error: {error}"


def check(clauses: Path, cases_path: Path, with_strength: bool = False) -> dict[str, Any]:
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
        actual = answer(program, case)
        if actual == case["expected"]:
            report["matched"] += 1
        else:
            proof = None
            if actual in EXPECTED:
                proof = proof_text(Solver(program, FactBase(case["facts"])).explain(case["goal"]))
            report["mismatches"].append({
                "id": case["id"], "facts": case["text"], "ask": case["ask"],
                "expected": case["expected"], "actual": actual, "proof": proof})
    report["ok"] = report["matched"] == report["total"] and not report["unknown_predicates"]
    if with_strength:
        wrong = {found["id"] for found in report["mismatches"]}
        report["strength"] = strength(program, [case for case in cases if case["id"] not in wrong])
    return report


def main(argv: list[str]) -> int:
    paths = [item for item in argv if item != "--strength"]
    if len(paths) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    report = check(Path(paths[0]), Path(paths[1]), "--strength" in argv)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
