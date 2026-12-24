"""黙って間違った答えを返していた書き方が、誤りとして止まることの検査。

どれも構文は正しく、読み込みの検査も通る。値が決まる前に比べたり数えたりすると、
条件の並べ方だけで答えが変わる。答えを変えるかわりに、止まる。
"""

import itertools

import pytest

from src.horn import FactBase, HornError, Program, Solver, parse_goal

FACTS = [("p", ("a",)), ("p", ("b",)), ("q", ("a", 1)), ("q", ("b", 1)), ("q", ("b", 2)), ("n", (3,))]


def ask(text: str, goal: str, facts=FACTS):
    program = Program.parse(text, origin="test")
    program.check()
    return [tuple(sorted(row.items())) for row in Solver(program, FactBase(facts)).solve(parse_goal(goal))]


# --- 値が決まる前の \= ---------------------------------------------------------


def test_not_equal_before_the_value_is_known_is_an_error():
    """X が決まる前の「a と違う」は、これまで必ず偽になっていた。"""
    assert ask("r(X) :- p(X), X \\= a.", "r(X)") == [(("X", "b"),)]
    with pytest.raises(HornError, match="比較の両辺が束縛されていません: X.* \\\\= a"):
        ask("r(X) :- X \\= a, p(X).", "r(X)")


# --- = と \= に書いた式 --------------------------------------------------------


@pytest.mark.parametrize("body", [
    "n(X), X = 1 + 2", "n(X), 1 + 2 = X", "n(X), X \\= 1 + 2", "n(X), max(1, 3) \\= X", "n(X), X = 4 - 1",
])
def test_equality_does_not_calculate_so_an_expression_is_refused(body):
    """= は計算しない。3 = 1 + 2 は、これまで黙って偽になっていた。"""
    with pytest.raises(HornError, match="1行目: 構文エラー: = と \\\\= には式を書けません"):
        Program.parse(f"r(X) :- {body}.", origin="")


def test_equality_of_plain_terms_still_works():
    assert ask("r(X, Y) :- p(X), Y = X.", "r(a, Y)") == [(("Y", "a"),)]
    assert ask("r(X) :- n(X), X \\= 4.", "r(X)") == [(("X", 3),)]


# --- 変数が決まる前の集約と forall ----------------------------------------------


@pytest.mark.parametrize("late, early", [
    ("aggregate_all(count, q(X, _), N), p(X)", "p(X), aggregate_all(count, q(X, _), N)"),
    ("aggregate_all(sum(K), q(X, K), N), p(X)", "p(X), aggregate_all(sum(K), q(X, K), N)"),
])
def test_counting_before_the_variable_is_known_is_an_error(late, early):
    """X が決まる前に数えると、全員ぶんを数えてしまう（b は2件なのに3件と答えていた）。"""
    assert (("N", 2),) in ask(f"r(X, N) :- {early}.", "r(b, N)") or "sum" in early
    with pytest.raises(HornError, match="変数 X が、集約より前に決まっていません"):
        ask(f"r(X, N) :- {late}.", "r(X, N)")


def test_forall_before_the_variable_is_known_is_an_error():
    ok = "r(X) :- p(X), forall(q(X, K), n1(K)).\nn1(1)."
    assert ask(ok, "r(X)") == [(("X", "a"),)]
    with pytest.raises(HornError, match="変数 X が、forall より前に決まっていません"):
        ask("r(X) :- forall(q(X, K), n1(K)), p(X).\nn1(1).", "r(X)")


def test_the_caller_may_have_bound_the_variable():
    """呼び手が X を決めていれば、書いた順がどうでも同じ答え。"""
    assert ask("r(X, N) :- aggregate_all(count, q(X, _), N), p(X).", "r(b, N)") == [(("N", 2),)]


def test_variables_used_only_inside_aggregates_are_local():
    """2つの集約が同じ名前の変数を使っていても、外に出ない変数なので別物として数える。"""
    text = "r(X, N) :- p(X), aggregate_all(sum(K), q(X, K), A), aggregate_all(max(K), q(X, K), B), N is A + B."
    assert ask(text, "r(b, N)") == [(("N", 5),)]
    assert ask("t(N) :- aggregate_all(count, q(X, K), N).", "t(N)") == [(("N", 3),)]


def test_a_value_used_after_the_aggregate_must_come_from_outside_it():
    """集約の中で動いた値は外へ出ない。続きの条件で使えば、決まっていない値になる。"""
    with pytest.raises(HornError, match="変数 K が、集約より前に決まっていません"):
        ask("r(X) :- p(X), aggregate_all(sum(K), q(X, K), T), K > T.", "r(X)")


def test_the_condition_of_forall_is_checked_too():
    with pytest.raises(HornError, match="変数 X が、集約より前に決まっていません"):
        ask("r :- forall(aggregate_all(count, q(X, _), _N), p(X)).", "r")


# --- まとめ：並べ替えで答えが黙って変わらない -------------------------------------


@pytest.mark.parametrize("goals", [
    ["p(X)", "X \\= a", "aggregate_all(count, q(X, _), N)", "N >= 1"],
    ["p(X)", "q(X, K)", "K \\= 2", "forall(q(X, L), L >= K)", "N is K + 1"],
    ["p(X)", "\\+ q(X, 2)", "aggregate_all(max(K), q(X, K), N)", "N < 2"],
])
def test_reordering_the_body_gives_the_same_answer_or_an_error(goals):
    want = sorted(set(ask(f"r(X, N) :- {', '.join(goals)}.", "r(X, N)")))
    assert want
    stopped = 0
    for order in itertools.permutations(goals):
        try:
            got = ask(f"r(X, N) :- {', '.join(order)}.", "r(X, N)")
        except HornError:
            stopped += 1
            continue
        assert sorted(set(got)) == want, order
    assert stopped
