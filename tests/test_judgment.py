"""場合分け（src/judgment.py）の検査。

いちばん大事な性質は、総当たりの参照モデルと一致すること。参照モデルは、まだ決まっていない入力を
すべての値で埋め、入力の宣言を外した普通の処理系で1つずつ解く。遅いが、読み違えようがない。
"""

import itertools
import re

import pytest
from hypothesis import given, settings, strategies as st

from src.horn import FactBase, HornError, Program, Solver, parse_goal
from src.judgment import judge, outlook
from tests.test_horn_inputs import CONSTANTS, VALUES, _closed, programs

READING = ":- input(reading(+R, -V), office, [yes, no]).\n:- input(paid(+N, -Y), traveller).\n"


def run(text, goal, facts=(), **options):
    program = Program.parse(text, origin="test")
    program.check()
    return judge(program, FactBase(facts), parse_goal(goal), **options)


def goals_of(questions):
    return [question.goal for question in questions]


# --- 例 ----------------------------------------------------------------------


FEE = READING + """fee(N, 0) :- night(N, home).
fee(N, 0) :- night(N, family), reading(family, yes).
fee(N, 2400) :- night(N, family), reading(family, no).
fee(N, 2400) :- night(N, hotel).
"""


def test_a_split_reading_is_asked_with_its_owner_and_choices():
    result = run(FEE, "fee(1, Y)", [("night", (1, "family"))])
    assert result.status == "pending"
    assert [(q.goal, q.owner, q.choices) for q in result.questions] == [("reading(family, _)", "office", ("yes", "no"))]
    assert result.possible == (({"Y": 0},), ({"Y": 2400},))


def test_once_decided_nobody_is_asked():
    result = run(FEE, "fee(1, Y)", [("night", (1, "family")), ("reading", ("family", "yes"))])
    assert (result.status, result.solutions, result.questions) == ("true", ({"Y": 0},), ())


def test_no_question_when_both_readings_lead_to_the_same_answer():
    """どちらの読みでも同じ額なら、待たずに答える。聞かずに済んだ入力も残す。"""
    text = READING + "fee(N, 800) :- night(N), reading(r, yes).\nfee(N, 800) :- night(N), reading(r, no).\n"
    result = run(text, "fee(1, Y)", [("night", (1,))])
    assert (result.status, result.solutions) == ("true", ({"Y": 800},))
    assert result.questions == ()
    assert goals_of(result.skipped) == ["reading(r, _)"]


def test_a_split_amount_is_noticed_even_though_the_amount_always_exists():
    """「額があるか」はどちらでも真。額そのものが違うので、決まったとは言わない。"""
    text = READING + "a(N, 1) :- n(N), reading(r, yes).\na(N, 2) :- n(N), reading(r, no).\n"
    assert run(text, "a(1, _)", [("n", (1,))]).status == "true"
    assert run(text, "a(1, Y)", [("n", (1,))]).status == "pending"


def test_only_the_inputs_that_change_the_answer_are_asked():
    text = (":- input(x(+K, -V), one, [yes, no]).\n:- input(y(+K, -V), two, [yes, no]).\n"
            "p(K, 1) :- k(K), x(K, yes), y(K, _).\np(K, 0) :- k(K), x(K, no), y(K, yes).\n"
            "p(K, 0) :- k(K), x(K, no), y(K, no).\n")
    result = run(text, "p(a, V)", [("k", ("a",))])
    assert goals_of(result.questions) == ["x(a, _)"]
    assert goals_of(result.skipped) == ["y(a, _)"]


def test_an_input_without_choices_is_asked_only_where_it_is_needed():
    text = READING + "fee(N, 0) :- night(N), reading(r, yes).\nfee(N, Y) :- night(N), reading(r, no), paid(N, Y).\n"
    facts = [("night", (1,))]
    result = run(text, "fee(1, Y)", facts)
    assert goals_of(result.questions) == ["reading(r, _)", "paid(1, _)"]
    assert result.possible == (({"Y": 0},),)
    assert run(text, "fee(1, Y)", [*facts, ("reading", ("r", "yes"))]).solutions == ({"Y": 0},)
    assert goals_of(run(text, "fee(1, Y)", [*facts, ("reading", ("r", "no"))]).questions) == ["paid(1, _)"]


def test_a_value_beyond_every_candidate_is_an_error_not_an_answer():
    with pytest.raises(HornError, match="候補にありません"):
        run(FEE, "fee(1, Y)", [("night", (1, "family")), ("reading", ("family", "maybe"))])


# --- 計算の誤りと、多すぎる場合 --------------------------------------------------


def test_an_error_in_one_case_leaves_the_question_open():
    text = READING + "p(X) :- n(X, D), reading(r, yes), D >= 0.\np(X) :- n(X, D), reading(r, no), 10 / D > 1.\n"
    result = run(text, "p(a)", [("n", ("a", 0))])
    assert result.status == "pending"
    assert goals_of(result.questions) == ["reading(r, _)"]
    assert "0 で割りました" in result.note


def test_an_error_in_every_case_is_raised():
    text = READING + "p(X) :- n(X, D), reading(r, _), 10 / D > 1.\n"
    with pytest.raises(HornError, match="0 で割りました"):
        run(text, "p(a)", [("n", ("a", 0))])


def test_an_error_met_while_another_clause_waits_is_not_final():
    """先の節が待っているあいだに、後の節で誤りが出る。先の節が真と決まれば、誤りには届かない。"""
    text = READING + "p(X) :- n(X, _), reading(r, yes).\np(X) :- n(X, D), 10 / D > 1.\n"
    facts = [("n", ("a", 0))]
    assert goals_of(run(text, "p(a)", facts).questions) == ["reading(r, _)"]
    assert run(text, "p(a)", [*facts, ("reading", ("r", "yes"))]).status == "true"


def test_too_many_cases_are_left_open_not_guessed():
    text = (":- input(x(+K, -V), one, [yes, no]).\n"
            "n(N) :- all(_), aggregate_all(count, (k(K), x(K, yes)), N).\n")
    facts = [("all", (1,)), *[("k", (index,)) for index in range(12)]]
    result = run(text, "n(N)", facts, max_cases=50)
    assert (result.status, result.solutions, len(result.questions)) == ("pending", (), 12)
    assert "50通りを超える" in result.note


# --- 総当たりの参照モデルと一致する ----------------------------------------------


DECLS = ":- input(i(+X, -N), owner, [0, 1, 2]).\n:- input(k(+X, -V), boss, [yes, no]).\n"
GOALS = ["low(a)", "high(a)", "high(b)", "high(X)", "val(a, N)", "(low(X), val(X, N))",
         "(dom(X), \\+ high(X), val(X, N))",
         "aggregate_all(sum(N), (r(a, Y), i(Y, N)), T)", "aggregate_all(max(N), (dom(Y), val(Y, N)), M)",
         "aggregate_all(sum(N), (high(Y), val(Y, N)), T)"]
SLOTS = [("i", c, VALUES) for c in CONSTANTS] + [("k", c, ("yes", "no")) for c in CONSTANTS]

_partial = st.tuples(*[st.sampled_from([None, None, *values]) for _name, _key, values in SLOTS])


def with_choices(text):
    """tests/test_horn_inputs.py の作り方のうち、値の無い入力 j(X) を k(X, yes) に替える。"""
    return re.sub(r"\bj\((\w+)\)", r"k(\1, yes)", text)


def by_brute_force(text, goal, closed, partial):
    """(すべての埋め方での解の集まり, 結論を左右する入力)。"""
    program = Program.parse(text)
    table = {}
    for combo in itertools.product(*[
        [value] if value is not None else values for value, (_n, _k, values) in zip(partial, SLOTS)
    ]):
        facts = closed + [(name, (key, value)) for value, (name, key, _v) in zip(combo, SLOTS)]
        rows = Solver(program, FactBase(facts)).solve(parse_goal(goal))
        table[combo] = frozenset(tuple(sorted(row.items())) for row in rows)
    matters = [
        f"{name}({key}, _)" for index, (name, key, _values) in enumerate(SLOTS)
        if any(table[one] != table[other] for one in table for other in table
               if one[:index] + one[index + 1:] == other[:index] + other[index + 1:])
    ]
    return set(table.values()), matters


@settings(derandomize=True, max_examples=2000, deadline=None, database=None)
@given(programs(), _closed, _partial, st.sampled_from(GOALS))
def test_judgment_agrees_with_brute_force(text, closed, partial, goal):
    text = with_choices(text)
    closed = [("dom", (c,)) for c in CONSTANTS] + sorted(closed)
    given_inputs = [(name, (key, value)) for value, (name, key, _v) in zip(partial, SLOTS) if value is not None]
    result = run(DECLS + text, goal, closed + given_inputs)
    outcomes, matters = by_brute_force(text, goal, closed, partial)
    shown = frozenset(tuple(sorted(row.items())) for row in result.solutions)
    if len(outcomes) == 1:
        assert result.status == ("true" if next(iter(outcomes)) else "false")
        assert (shown, result.questions) == (next(iter(outcomes)), ())
    else:
        assert (result.status, result.solutions) == ("pending", ())
        assert sorted(goals_of(result.questions)) == sorted(matters)
        assert {frozenset(tuple(sorted(row.items())) for row in rows) for rows in result.possible} == outcomes


@settings(derandomize=True, max_examples=400, deadline=None, database=None)
@given(programs(), _closed, _partial, st.sampled_from(GOALS))
def test_a_decided_answer_holds_for_every_value_of_inputs_without_choices(text, closed, partial, goal):
    """i の候補を宣言しない（日数や金額にあたる）。決まったと言うなら、どの値でもその答え。"""
    text = with_choices(text)
    closed = [("dom", (c,)) for c in CONSTANTS] + sorted(closed)
    given_inputs = [(name, (key, value)) for value, (name, key, _v) in zip(partial, SLOTS) if value is not None]
    result = run(DECLS.replace(", [0, 1, 2]", "") + text, goal, closed + given_inputs)
    outcomes, _matters = by_brute_force(text, goal, closed, partial)
    if result.status != "pending":
        assert outcomes == {frozenset(tuple(sorted(row.items())) for row in result.solutions)}
    else:
        assert result.questions


# --- 見通し：いま聞くことと、答えしだいで次に聞くこと --------------------------------


ASKING = """
:- input(paid(+N, -Yen), traveller).
:- input(reason(+N, -Why), traveller, [search, none]).
:- input(ok(+N, -Is), boss, [yes, no]).
:- input(meal(+N, -Yen), traveller).
over(N, no) :- reason(N, none).
over(N, Is) :- reason(N, search), ok(N, Is).
cost(N, C) :- paid(N, P), meal(N, M), C is P - M.
pay(N, C) :- cost(N, C), C =< 100.
pay(N, C) :- cost(N, C), C > 100, over(N, yes).
pay(N, 100) :- cost(N, C), C > 100, over(N, no).
"""


def look(text, goal, facts=(), **options):
    found = outlook(Program.parse(text), FactBase(facts), parse_goal(goal), **options)
    return goals_of(found.now), goals_of(found.later), found.complete


def test_what_depends_on_an_unanswered_question_is_kept_for_later():
    facts = [("paid", (1, 200)), ("meal", (1, 0))]
    assert look(ASKING, "pay(1, X)", facts) == (["reason(1, _)"], ["ok(1, _)"], True)
    assert look(ASKING, "pay(1, X)", [*facts, ("reason", (1, "search"))]) == (["ok(1, _)"], [], True)


def test_amounts_are_tried_with_samples_to_see_past_them():
    """候補を並べられない金額で止まらず、その先に要るもの（食事代）も、同じ回に聞く。"""
    samples = {"paid": (0, 999), "meal": (0, 1)}
    assert look(ASKING, "pay(1, X)", samples=samples) == (
        ["paid(1, _)", "meal(1, _)"], ["reason(1, _)", "ok(1, _)"], True)
    assert look(ASKING, "pay(1, X)") == (["paid(1, _)"], [], False)


def test_too_many_cases_cut_the_outlook_short_but_keep_what_was_found():
    """多すぎる場合分けは途中で切り上げる。それまでに分かった「いま聞くこと」と「次に聞くこと」は返す。"""
    nights = [("n", (index,)) for index in range(6)]
    text = ASKING + ":- input(allowed(+T, -Is), boss, [yes, no]).\n" \
        "all(T, S) :- allowed(T, yes), aggregate_all(sum(C), (n(N), pay(N, C)), S).\nall(T, 0) :- allowed(T, no).\n"
    samples = {"paid": (0, 999), "meal": (0, 1)}
    now, later, complete = look(text, "all(t, X)", nights, samples=samples, max_cases=40)
    assert (now, complete) == (["allowed(t, _)"], False)
    assert {"paid(0, _)", "meal(0, _)"} <= set(later)


@settings(derandomize=True, max_examples=600, deadline=None, database=None)
@given(programs(), _closed, _partial, st.tuples(*[st.sampled_from(values) for _n, _k, values in SLOTS]),
       st.sampled_from(GOALS), st.booleans())
def test_asking_in_turn_always_ends_and_the_outlook_foresaw_every_question(text, closed, partial, truth, goal, listed):
    """見通しのとおりに聞き、答えをもらうたびに進むと、必ず答えが出る。途中で聞くことは、初めの見通しに全部ある。"""
    decls = DECLS if listed else DECLS.replace(", [0, 1, 2]", "")
    program = Program.parse(decls + with_choices(text))
    known = [("dom", (c,)) for c in CONSTANTS] + sorted(closed)
    known += [(name, (key, value)) for value, (name, key, _v) in zip(partial, SLOTS) if value is not None]
    answers = {f"{name}({key}, _)": (name, (key, value)) for value, (name, key, _v) in zip(truth, SLOTS)}
    foreseen = None
    for _round in range(len(SLOTS) + 1):
        result = judge(program, FactBase(known), parse_goal(goal))
        found = outlook(program, FactBase(known), parse_goal(goal), samples={"i": VALUES})
        now, later = set(goals_of(found.now)), set(goals_of(found.later))
        assert found.complete and not now & later
        if result.status != "pending":
            break
        foreseen = now | later if foreseen is None else foreseen
        assert now and now | later <= foreseen
        known += [answers[text] for text in sorted(now)]
    assert result.status != "pending"
    full = [*known, *[fact for fact in answers.values() if fact not in known and not any(
        fact[0] == name and fact[1][0] == args[0] for name, args in known)]]
    assert result.solutions == judge(program, FactBase(full), parse_goal(goal)).solutions
