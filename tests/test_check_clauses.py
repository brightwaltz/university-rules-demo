"""節の検査の道具（scripts/check_clauses.py）の検査。

AI が規程から書いた節を、AI 自身が直せるように、どこが悪いかを機械で読める形で返すこと。
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "check_clauses.py"

GOOD = """
:- input(earned(+Student, -Credits), registrar).
ok(S) :- student(S), earned(S, X), X >= 31.
"""
CASES = """
- {id: c1, facts: "student(a). earned(a, 31).", ask: ok(a), expected: "true"}
- {id: c2, facts: "student(a). earned(a, 30).", ask: ok(a), expected: "false"}
- {id: c3, facts: "student(a).", ask: ok(a), expected: pending}
"""


def run(tmp_path, clauses: str, cases: str = CASES):
    (tmp_path / "rules.pl").write_text(clauses, encoding="utf-8")
    (tmp_path / "cases.yaml").write_text(cases, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(TOOL), str(tmp_path / "rules.pl"), str(tmp_path / "cases.yaml")],
        capture_output=True, text=True, timeout=60)
    return done.returncode, json.loads(done.stdout)


def test_all_cases_match(tmp_path):
    code, report = run(tmp_path, GOOD)
    assert code == 0
    assert report == {"ok": True, "total": 3, "matched": 3, "errors": [], "unknown_predicates": [], "mismatches": []}


def test_mismatch_shows_what_the_clauses_did(tmp_path):
    """境界を1つ間違えた節。どの条件で行き詰まったかが、直す手がかりとして出ること。"""
    code, report = run(tmp_path, GOOD.replace(">= 31", "> 31"))
    assert (code, report["matched"], report["total"]) == (1, 2, 3)
    [found] = report["mismatches"]
    assert {key: found[key] for key in ("id", "ask", "expected", "actual")} == {
        "id": "c1", "ask": "ok(a)", "expected": "true", "actual": "false"}
    assert "✗ 31 > 31" in found["proof"]


def test_forgetting_the_input_declaration_is_visible(tmp_path):
    """宣言を忘れると、入力待ちが「偽」になってしまう。それが不一致として出ること。"""
    _, report = run(tmp_path, GOOD.replace(":- input", "% :- input"))
    assert [(m["id"], m["expected"], m["actual"]) for m in report["mismatches"]] == [("c3", "pending", "false")]


@pytest.mark.parametrize("clauses, message", [
    ("ok(S) :- student(S), earned(S, X) X >= 31.", "'.' が必要です"),
    ("ok(S, T) :- student(S).", "安全でない節です"),
    (GOOD + "earned(S, 0) :- student(S).", "入力 earned/2 を節で定義しています"),
    ("ok(S) :- student(S), \\+ bad(S).\nbad(S) :- student(S), \\+ ok(S).", "層化できません"),
])
def test_clauses_that_cannot_be_loaded_report_the_reason(tmp_path, clauses, message):
    code, report = run(tmp_path, clauses)
    assert (code, report["ok"], report["matched"]) == (1, False, 0)
    assert message in report["errors"][0]


def test_an_error_in_one_case_does_not_hide_the_others(tmp_path):
    code, report = run(tmp_path, GOOD, CASES + '- {id: c4, facts: "student(a). earned(a, many).", ask: ok(a), expected: "true"}\n')
    assert (code, report["matched"], report["total"]) == (1, 3, 4)
    assert report["mismatches"][0]["actual"].startswith("error: ")


def test_predicates_nobody_provides_are_listed(tmp_path):
    """AI が勝手に作った述語（どの節も定義せず、どの例の事実にも無い）を挙げること。"""
    _, report = run(tmp_path, GOOD.replace("student(S), ", "student(S), good_standing(S), "))
    assert report["unknown_predicates"] == ["good_standing/1"]


def test_nothing_in_the_question_is_silently_dropped(tmp_path):
    clauses = "ok(S) :- student(S).\nenrolled(S) :- student(S), paid(S)."
    known = '- {id: c0, facts: "student(b). paid(b).", ask: enrolled(b), expected: "true"}\n'
    code, report = run(tmp_path, clauses, known + '- {id: c1, facts: "student(a).", ask: "ok(a), enrolled(a)", expected: "true"}\n')
    assert code == 1 and "c1" in report["errors"][0] and "余り" in report["errors"][0]
    code, report = run(tmp_path, clauses, known + '- {id: c1, facts: "student(a).", ask: "(ok(a), enrolled(a))", expected: "false"}\n')
    assert (code, report["matched"]) == (0, 2)


def test_a_misspelt_predicate_inside_a_negated_question_is_listed(tmp_path):
    _, report = run(tmp_path, GOOD, CASES + '- {id: c4, facts: "student(a).", ask: "\\\\+ okk(a)", expected: "true"}\n')
    assert report["unknown_predicates"] == ["okk/1"]


def test_no_cases_is_not_a_success(tmp_path):
    code, report = run(tmp_path, GOOD, "[]")
    assert (code, report["ok"]) == (1, False) and "例がありません" in report["errors"][0]


def test_bad_case_file_is_rejected(tmp_path):
    code, report = run(tmp_path, GOOD, '- {id: c1, facts: "student(X).", ask: ok(a), expected: "true"}\n')
    assert code == 1 and "事実に変数があります" in report["errors"][0]
    code, report = run(tmp_path, GOOD, '- {id: c1, facts: "student(a).", ask: ok(a), expected: maybe}\n')
    assert code == 1 and "expected" in report["errors"][0]
