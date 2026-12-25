"""規程から書いた Horn 節を、例（事実と期待する答え）で確かめる。

AI に「規程の文 → 節」の変換を頼み、この道具の出力を見て直させる、という輪で使う
（手順は prompts/convert_rules.md）。出力は JSON で、直す手がかり（構文や安全性の誤り、
食い違った例とその証明木、だれも値を与えない述語）を含む。

    python scripts/check_clauses.py rules.pl cases.yaml

例のファイルは、次の項目の一覧。expected は true / false / pending（入力待ち）。answer（解。複数なら一覧）と
asks（結論を左右する入力）は、書いたときだけ照合する。値の候補が宣言してある入力は、どの値でも結論が
同じなら待たない（src/judgment.py）。

    - id: c1
      facts: "student(a). earned(a, 31)."
      ask: "ok(a)"
      expected: "true"
    - id: c2
      facts: "night(1, family)."
      ask: "fee(1, Yen)"
      expected: pending          # 決まるなら expected: "true" と answer: {Yen: 2400}
      asks: ["reading(r1, _)"]   # 鍵までを書き、決めてほしい値の所を _ にする

終了コードは、すべての例が一致したときだけ 0。

    python scripts/check_clauses.py rules.pl cases.yaml --strength

例の強さも測る。節を1か所ずつ壊し（節や条件を消す、境界をずらす、数を1増やす、入力の候補を取り違える）、
どの例も外れなかった壊し方を strength.missed に挙げる。そこを見分ける例を足せば、一致したことの意味が増す。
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
    Atom,
    Compare,
    FactBase,
    HornError,
    InputDecl,
    Program,
    ProofNode,
    Solver,
    Var,
    _atoms_in,
    format_term,
    parse_goal,
)
from src.judgment import Judgment, judge  # noqa: E402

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
        rows = raw.get("answer")
        cases.append({"id": str(raw["id"]), "facts": facts, "text": raw.get("facts"),
                      "ask": str(raw["ask"]), "goal": goal, "expected": expected,
                      "answer": [rows] if isinstance(rows, dict) else rows, "asks": raw.get("asks")})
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


def one_change(node: Any, inputs: dict[str, InputDecl]) -> Iterator[tuple[str, Any]]:
    """節や条件の1か所だけを壊したもの。(壊し方, 壊した後) を返す。"""
    if isinstance(node, (int, float)) and not isinstance(node, bool):
        yield f"{node} を {node + 1} にする", node + 1
    elif isinstance(node, tuple):
        for index, item in enumerate(node):
            for change, new in one_change(item, inputs):
                yield change, node[:index] + (new,) + node[index + 1:]
    elif dataclasses.is_dataclass(node):
        if isinstance(node, Compare) and node.op in BOUNDARY:
            new = dataclasses.replace(node, op=BOUNDARY[node.op])
            yield f"{format_term(node)} を {format_term(new)} にする", new
        if isinstance(node, Atom) and node.key in inputs and inputs[node.key].choices:
            at = inputs[node.key].modes.index("-")
            for choice in inputs[node.key].choices:
                if not isinstance(node.args[at], Var) and choice != node.args[at]:
                    new = Atom(node.predicate, node.args[:at] + (choice,) + node.args[at + 1:])
                    yield f"{format_term(node)} を {format_term(new)} にする", new
        for name in ("body", "goals"):
            goals = getattr(node, name, ())
            if len(goals) > 1:
                for index, goal in enumerate(goals):
                    rest = goals[:index] + goals[index + 1:]
                    yield f"条件 {format_term(goal)} を消す", dataclasses.replace(node, **{name: rest})
        for item in dataclasses.fields(node):
            if item.name != "source":
                for change, new in one_change(getattr(node, item.name), inputs):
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
        for change, new in [("節を消す", None), *one_change(clause, program.inputs)]:
            clauses = program.clauses[:index] + ([new] if new else []) + program.clauses[index + 1:]
            changed = Program(clauses, inputs=program.inputs.values())
            try:
                changed.check()
            except HornError:
                continue  # 読み込むときに断られる壊れ方は、例が無くても見つかる
            broken += 1
            if all(matches(answer(changed, case), case) for case, keys in reach if clause.head.key in keys):
                missed.append({"clause": " ".join(clause.source.split()), "change": change})
    return {"broken": broken, "noticed": broken - len(missed), "missed": missed}


def answer(program: Program, case: dict[str, Any]) -> Judgment:
    try:
        return judge(program, FactBase(case["facts"]), case["goal"])
    except HornError as error:
        return Judgment(f"error: {error}")


def asked(result: Judgment) -> list[str]:
    return sorted(question.goal for question in result.questions)


def _rows(solutions: Any) -> set[tuple]:
    return {tuple(sorted(row.items())) for row in solutions}


def matches(result: Judgment, case: dict[str, Any]) -> bool:
    return (
        result.status == case["expected"]
        and (case["answer"] is None or _rows(result.solutions) == _rows(case["answer"]))
        and (case["asks"] is None or asked(result) == sorted(case["asks"]))
    )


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
        result = answer(program, case)
        if matches(result, case):
            report["matched"] += 1
            continue
        found = {"id": case["id"], "facts": case["text"], "ask": case["ask"],
                 "expected": case["expected"], "actual": result.status, "proof": None}
        if result.status in EXPECTED:
            found["proof"] = proof_text(Solver(program, FactBase(case["facts"])).explain(case["goal"]))
        if case["answer"] is not None:
            found |= {"expected_answer": case["answer"], "actual_answer": list(result.solutions)}
        if case["asks"] is not None:
            found |= {"expected_asks": sorted(case["asks"]), "actual_asks": asked(result)}
        report["mismatches"].append(found)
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
