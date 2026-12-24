"""入力の値の候補の宣言 ``:- input(p(+K, -V), 持ち主, [yes, no]).`` の検査。"""

import pytest

from src.horn import FactBase, HornError, Program, Solver, parse_goal

RULES = """
:- input(reading(+Rule, -Value), office, [yes, no]).
:- input(paid(+Night, -Yen), traveller).
fee(N, 0) :- night(N), reading(home, yes).
fee(N, Y) :- night(N), reading(home, no), paid(N, Y).
"""


def solve(facts, goal="fee(1, Y)"):
    program = Program.parse(RULES, origin="test")
    program.check()
    solver = Solver(program, FactBase([("night", (1,)), *facts]))
    return list(solver.solve(parse_goal(goal))), [wait.goal for wait in solver.unresolved]


def test_the_declaration_carries_its_choices():
    program = Program.parse(RULES)
    assert program.inputs["reading/2"].choices == ("yes", "no")
    assert program.inputs["paid/2"].choices == ()


def test_inputs_with_and_without_choices_can_be_mixed():
    assert solve([]) == ([], ["reading(home, yes)", "reading(home, no)"])
    assert solve([("reading", ("home", "yes"))]) == ([{"Y": 0}], [])
    assert solve([("reading", ("home", "no"))]) == ([], ["paid(1, Y)"])
    assert solve([("reading", ("home", "no")), ("paid", (1, 9800))]) == ([{"Y": 9800}], [])


@pytest.mark.parametrize("value", ["maybe", "はい", True, 1])
def test_a_value_outside_the_choices_is_refused(value):
    """YAML の yes が真偽値に化けたときも、黙って「どちらでもない」にはしない。"""
    with pytest.raises(HornError, match="入力の値が候補にありません: reading\\(home, .*（候補は yes, no）"):
        solve([("reading", ("home", value))])


def test_two_values_for_one_key_are_refused():
    with pytest.raises(HornError, match="同じ鍵の入力に、値が2つ以上あります: reading\\(home, yes\\)、reading\\(home, no\\)"):
        solve([("reading", ("home", "yes")), ("reading", ("home", "no"))])


@pytest.mark.parametrize("declaration, message", [
    ("e(+S, -X), office, [yes]", "値の候補は2つ以上必要です: e/2"),
    ("e(+S, -X), office, [yes, yes]", "値の候補が重なっています: yes"),
    ("e(+S, -X), office, []", "値の候補が必要です（']' があります）"),
    ("e(+S), office, [yes, no]", "候補を書けるのは、値（-）が1つの入力だけです: e/1"),
    ("e(+S, -X, -Y), office, [yes, no]", "候補を書けるのは、値（-）が1つの入力だけです: e/3"),
])
def test_wrong_declarations_are_refused(declaration, message):
    with pytest.raises(HornError) as err:
        Program.parse(f":- input({declaration}).\np(a).", origin="r")
    assert message in str(err.value)


def test_a_rule_that_compares_with_an_unlisted_value_is_refused_at_load():
    """候補の打ち間違いは、その節が一度も使われないだけで気づけない。"""
    with pytest.raises(HornError, match="入力 reading/2 の候補に無い値と比べています（候補は yes, no）: fee\\(N, 1\\)"):
        Program.parse(RULES + "fee(N, 1) :- night(N), \\+ reading(home, yse).").check()


def test_an_input_without_choices_also_has_one_value_per_key():
    """払った額が2つあると、合計が黙って倍になる。"""
    with pytest.raises(HornError, match="値が2つ以上あります: paid\\(1, 9800\\)、paid\\(1, 9900\\)"):
        solve([("reading", ("home", "no")), ("paid", (1, 9800)), ("paid", (1, 9900))])
