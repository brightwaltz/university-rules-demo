"""場合分けの JS 版（docs/assets/judge.js）が、src/judgment.py と同じ結果を出すことの検査。"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from src.horn import FactBase, HornError, Program, parse_goal
from src.judgment import MAX_CASES, judge
from tests.test_horn_inputs import CONSTANTS, _closed, programs
from tests.test_judgment import DECLS, FEE, GOALS, READING, SLOTS, _partial, with_choices

ROOT = Path(__file__).resolve().parents[1]
NIGHT = [["night", [1, "family"]], ["night", [2, "hotel"]], ["n", ["a", 0]], ["k", [1]], ["k", [2]], ["k", [3]]]

CASES = [
    {"text": text, "goal": goal, "facts": NIGHT + extra, "max_cases": limit}
    for text, goal in [
        (FEE, "fee(1, Y)"), (FEE, "fee(N, Y)"), (FEE, "fee(1, _)"), (FEE, "\\+ fee(1, 0)"), (FEE, "none(1)"),
        (READING + "p(X) :- n(X, D), reading(family, yes), D >= 0.\n"
         "p(X) :- n(X, D), reading(family, no), 10 / D > 1.\n", "p(a)"),
        (READING + "p(X) :- n(X, D), reading(family, _), 10 / D > 1.\n", "p(a)"),
        (READING + "f(N, Y) :- k(N), reading(family, no), paid(N, Y).\nf(N, 0) :- k(N), reading(family, yes).\n",
         "aggregate_all(sum(Y), f(_, Y), T)"),
        (READING + "c(N) :- aggregate_all(count, (k(K), reading(K, yes)), N).\n", "c(N)"),
    ]
    for extra in ([], [["reading", ["family", "yes"]]], [["reading", ["family", "maybe"]]], [["paid", [2, 9800]]])
    for limit in (MAX_CASES, 3)
]


def run_python(case):
    try:
        program = Program.parse(case["text"], origin="test")
        program.check()
        facts = FactBase(case["facts"])
        return {"ok": judge(program, facts, parse_goal(case["goal"]), case["max_cases"]).to_dict()}
    except HornError as error:
        return {"error": str(error)}


def compare(cases, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js が無いため judge.js の照合をスキップします。")
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    done = subprocess.run(
        [node, str(ROOT / "tests" / "js" / "check_judge.mjs"), str(ROOT / "docs" / "assets"), str(path)],
        capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    expected = json.loads(json.dumps([run_python(case) for case in cases]))
    actual = json.loads(done.stdout)
    assert len(actual) == len(expected)
    for case, js, py in zip(cases, actual, expected):
        assert js == py, case
    return expected


def test_judge_js_matches_python_on_the_examples(tmp_path):
    results = compare(CASES, tmp_path)
    assert {"pending", "true", "false"} == {row["ok"]["status"] for row in results if "ok" in row}
    assert any("error" in row for row in results)
    assert any("通りを超える" in row["ok"]["note"] for row in results if "ok" in row)
    assert any("計算の誤り" in row["ok"]["note"] for row in results if "ok" in row)


def test_judge_js_matches_python_on_random_rules(tmp_path):
    cases = []

    @settings(derandomize=True, max_examples=500, deadline=None, database=None)
    @given(programs(), _closed, _partial, st.sampled_from(GOALS))
    def collect(text, closed, partial, goal):
        facts = [("dom", (c,)) for c in CONSTANTS] + sorted(closed)
        facts += [(name, (key, value)) for value, (name, key, _v) in zip(partial, SLOTS) if value is not None]
        cases.append({"text": DECLS + with_choices(text), "goal": goal, "facts": facts, "max_cases": MAX_CASES})

    collect()
    results = compare(cases, tmp_path)
    assert sum(row["ok"]["status"] == "pending" for row in results) >= 100
