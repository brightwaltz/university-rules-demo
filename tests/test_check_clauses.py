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


def run(tmp_path, clauses: str, cases: str = CASES, *options: str):
    (tmp_path / "rules.pl").write_text(clauses, encoding="utf-8")
    (tmp_path / "cases.yaml").write_text(cases, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(TOOL), str(tmp_path / "rules.pl"), str(tmp_path / "cases.yaml"), *options],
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


def test_strength_lists_the_breakages_the_cases_do_not_notice(tmp_path):
    """節を1か所ずつ壊し、どの例も外れなかったものを挙げる。例を足すと減ること。"""
    _, report = run(tmp_path, GOOD, CASES, "--strength")
    assert report["ok"] is True
    # 壊し方は、節を消す・3つの条件を1つずつ消す・31 を 32 に・>= を > に
    assert report["strength"] == {"broken": 6, "noticed": 5, "missed": [
        {"clause": "ok(S) :- student(S), earned(S, X), X >= 31.", "change": "条件 student(S) を消す"}]}
    more = CASES + '- {id: c4, facts: "earned(a, 40).", ask: ok(a), expected: "false"}\n'
    clauses = GOOD.replace("ok(S) :- student(S), earned", "ok(S) :- person(S), student(S), earned")
    more = more.replace('facts: "', 'facts: "person(a). ')
    assert run(tmp_path, clauses, more, "--strength")[1]["strength"]["missed"] == [
        {"clause": "ok(S) :- person(S), student(S), earned(S, X), X >= 31.", "change": "条件 person(S) を消す"}]


def test_strength_looks_inside_nested_conditions_and_helper_clauses(tmp_path):
    clauses = "top(S) :- total(S, T), T >= 4.\ntotal(S, T) :- student(S), aggregate_all(sum(C), (took(S, K), credit(K, C)), T)."
    cases = '- {id: c1, facts: "student(a). took(a, k). credit(k, 9).", ask: top(a), expected: "true"}\n'
    changes = {item["change"] for item in run(tmp_path, clauses, cases, "--strength")[1]["strength"]["missed"]}
    assert {"T >= 4 を T > 4 にする", "4 を 5 にする"} <= changes
    assert "条件 took(S, K) を消す" in changes


def test_bad_case_file_is_rejected(tmp_path):
    code, report = run(tmp_path, GOOD, '- {id: c1, facts: "student(X).", ask: ok(a), expected: "true"}\n')
    assert code == 1 and "事実に変数があります" in report["errors"][0]
    code, report = run(tmp_path, GOOD, '- {id: c1, facts: "student(a).", ask: ok(a), expected: maybe}\n')
    assert code == 1 and "expected" in report["errors"][0]


# --- 額と、だれに聞くかまで確かめる ------------------------------------------------

FEE = """
:- input(reading(+Rule, -Value), office, [yes, no]).
:- input(paid(+Night, -Yen), traveller).
fee(N, 0) :- night(N, family), reading(r1, yes).
fee(N, Y) :- night(N, family), reading(r1, no), paid(N, Y).
fee(N, 800) :- night(N, hotel), reading(r2, yes).
fee(N, 800) :- night(N, hotel), reading(r2, no).
"""
FEE_CASES = """
- {id: a, facts: "night(1, family). reading(r1, no). paid(1, 500).", ask: "fee(1, Y)", expected: "true", answer: {Y: 500}}
- {id: b, facts: "night(1, family). paid(1, 500).", ask: "fee(1, Y)", expected: pending, asks: ["reading(r1, _)"]}
- {id: c, facts: "night(1, family). reading(r1, no).", ask: "fee(1, Y)", expected: pending, asks: ["paid(1, _)"]}
- {id: d, facts: "night(1, hotel).", ask: "fee(1, Y)", expected: "true", answer: {Y: 800}}
"""


def test_amounts_and_questions_are_compared(tmp_path):
    """d は、読みがまだ決まっていなくても、どちらでも同じ額なので待たない。"""
    code, report = run(tmp_path, FEE, FEE_CASES)
    assert (code, report["matched"], report["mismatches"]) == (0, 4, [])


def test_a_wrong_amount_or_a_missing_question_is_a_mismatch(tmp_path):
    wrong = FEE_CASES.replace("{Y: 500}", "{Y: 501}").replace('["paid(1, _)"]', '["paid(1, _)", "reading(r1, _)"]')
    code, report = run(tmp_path, FEE, wrong)
    assert (code, report["matched"]) == (1, 2)
    first, second = report["mismatches"]
    assert (first["id"], first["expected_answer"], first["actual_answer"]) == ("a", [{"Y": 501}], [{"Y": 500}])
    assert (second["id"], second["expected_asks"], second["actual_asks"]) == (
        "c", ["paid(1, _)", "reading(r1, _)"], ["paid(1, _)"])


def test_strength_swaps_the_choices_of_an_input(tmp_path):
    """yes と no を取り違えた節は、「どちらかで割れる」だけを見る例では気づけない。額の例を足すと気づく。"""
    swap = "reading(r1, yes) を reading(r1, no) にする"
    asks_only = FEE_CASES.splitlines()[2] + "\n"

    def missed(cases):
        strength = run(tmp_path, FEE, cases, "--strength")[1]["strength"]
        return {item["change"] for item in strength["missed"]}

    assert swap in missed(asks_only)
    amount = '- {id: e, facts: "night(1, family). reading(r1, yes).", ask: "fee(1, Y)", expected: "true", answer: {Y: 0}}\n'
    assert swap not in missed(asks_only + amount)
