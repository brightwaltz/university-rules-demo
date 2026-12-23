"""入力の宣言（``:- input(...)``）と保留の意味の検査。

分科会（2026-11-12）の指摘：「まだ束縛されていない変数に、節の順番などの事情で値をうっかり
束縛して結論を出してはいけない。この変数は入力で、他の誰かが束縛する、と区別できる必要がある」。

ここで確かめる振る舞い
- 入力の値が無いとき、偽ではなく「保留」（誰の入力を待つか）を返す
- 保留は、否定・forall・集約・連言・選言を通しても、偽に化けない
- 入力が何であっても結論が同じなら、待たずに結論を出す
- 先に出した結論は、残りの入力がどう埋まっても覆らない（性質の検査）
- 節が入力を自分で作る・鍵を束縛せずに読む、といった書き方は読み込み時に断る
"""

import itertools

import pytest
from hypothesis import given, settings, strategies as st

from src.horn import FactBase, HornError, HornPending, Program, Solver, Var, atom

DECL = ":- input(earned(+S, -X), registrar).\n"
PASS = DECL + "pass(S) :- student(S), earned(S, X), X >= 31.\n"
STUDENTS = [("student", ("yamada",)), ("student", ("suzuki",))]


def make(text: str, facts=()) -> Solver:
    program = Program.parse(text, origin="test")
    program.check()
    return Solver(program, FactBase(facts))


def status(solver: Solver, goal) -> str:
    return solver.ask(goal).status


# --- 保留 --------------------------------------------------------------------


def test_missing_input_is_pending_not_false():
    solver = make(PASS, STUDENTS)
    answer = solver.ask(atom("pass", "yamada"))
    assert answer.status == "pending"
    assert [(wait.goal, wait.owner) for wait in answer.waits] == [("earned(yamada, X)", "registrar")]


@pytest.mark.parametrize("credits, expected", [(14, "false"), (30, "false"), (31, "true"), (40, "true")])
def test_the_same_goal_is_decided_once_the_owner_has_bound_the_value(credits, expected):
    solver = make(PASS, [*STUDENTS, ("earned", ("yamada", credits))])
    answer = solver.ask(atom("pass", "yamada"))
    assert (answer.status, answer.waits) == (expected, ())
    # 他の学生の入力は、まだ待っている
    assert status(solver, atom("pass", "suzuki")) == "pending"


def test_holds_and_value_never_turn_pending_into_a_plain_answer():
    solver = make(PASS, STUDENTS)
    with pytest.raises(HornPending) as err:
        solver.holds(atom("pass", "yamada"))
    assert [wait.owner for wait in err.value.waits] == ["registrar"]
    assert "earned(yamada, X)" in str(err.value)
    with pytest.raises(HornPending):
        solver.value(atom("earned", "yamada", Var("X")), "X")


def test_false_without_waiting_when_an_ordinary_condition_fails_first():
    assert status(make(PASS, STUDENTS), atom("pass", "nobody")) == "false"


def test_order_of_the_body_does_not_matter_for_ground_conditions():
    """入力を先に書いても後に書いても、もう1つの条件が偽なら待たずに「偽」。"""
    first = DECL + "ok(S) :- earned(S, X), X >= 31, enrolled(S).\n"
    second = DECL + "ok(S) :- enrolled(S), earned(S, X), X >= 31.\n"
    assert status(make(first), atom("ok", "a")) == "false"
    assert status(make(second), atom("ok", "a")) == "false"
    assert status(make(first, [("enrolled", ("a",))]), atom("ok", "a")) == "pending"
    assert status(make(second, [("enrolled", ("a",))]), atom("ok", "a")) == "pending"


def test_a_condition_on_the_awaited_value_itself_is_not_read_ahead():
    """X は待っている値そのもの。束縛前の X で「3 と等しくない」を偽と読んではいけない。"""
    text = DECL + "ok(S) :- earned(S, X), X \\= 3.\n"
    assert status(make(text), atom("ok", "a")) == "pending"
    assert status(make(text, [("earned", ("a", 4))]), atom("ok", "a")) == "true"


def test_an_error_behind_a_pending_guard_does_not_surface():
    """保留の後ろの条件は先読みするだけなので、そこでの計算の誤りは結論にしない。"""
    text = ":- input(go(+S), registrar).\nok(S, N) :- n(S, N), go(S), 10 / N >= 1.\n"
    assert status(make(text, [("n", ("a", 0))]), atom("ok", "a", 0)) == "pending"


def test_another_clause_can_decide_while_one_waits():
    text = DECL + "ok(S) :- earned(S, X), X >= 31.\nok(S) :- exempt(S).\n"
    assert status(make(text), atom("ok", "a")) == "pending"
    assert status(make(text, [("exempt", ("a",))]), atom("ok", "a")) == "true"


def test_negation_of_a_pending_goal_is_pending():
    text = PASS + "guidance(S) :- student(S), \\+ pass(S).\n"
    assert status(make(text, STUDENTS), atom("guidance", "yamada")) == "pending"
    assert status(make(text, [*STUDENTS, ("earned", ("yamada", 14))]), atom("guidance", "yamada")) == "true"
    assert status(make(text, [*STUDENTS, ("earned", ("yamada", 31))]), atom("guidance", "yamada")) == "false"


def test_aggregate_waits_until_every_input_it_reads_is_bound():
    text = (
        ":- input(graded(+C, -G), teacher).\n"
        "total(S, T) :- student(S), aggregate_all(sum(K), (took(S, C), graded(C, pass), credits(C, K)), T).\n"
        "ok(S) :- total(S, T), T >= 4.\n"
    )
    facts = [("student", ("s",)), ("took", ("s", "a")), ("took", ("s", "b")),
             ("credits", ("a", 2)), ("credits", ("b", 2))]
    answer = make(text, [*facts, ("graded", ("a", "pass"))]).ask(atom("ok", "s"))
    assert answer.status == "pending"
    assert [wait.goal for wait in answer.waits] == ["graded(b, pass)"]
    assert status(make(text, [*facts, ("graded", ("a", "pass")), ("graded", ("b", "pass"))]), atom("ok", "s")) == "true"
    # b は「不合格」と決まった。値が決まっているので待たない
    assert status(make(text, [*facts, ("graded", ("a", "pass")), ("graded", ("b", "fail"))]), atom("ok", "s")) == "false"


def test_forall_is_false_on_a_counterexample_even_if_others_wait():
    text = ":- input(graded(+C, -G), teacher).\nall(S) :- student(S), forall(took(S, C), graded(C, pass)).\n"
    facts = [("student", ("s",)), ("took", ("s", "a")), ("took", ("s", "b"))]
    assert status(make(text, facts), atom("all", "s")) == "pending"
    assert status(make(text, [*facts, ("graded", ("b", "fail"))]), atom("all", "s")) == "false"
    assert status(make(text, [*facts, ("graded", ("b", "pass"))]), atom("all", "s")) == "pending"


# --- 説明の木 ----------------------------------------------------------------


def test_explain_shows_where_it_waits_and_for_whom():
    tree = make(PASS, STUDENTS).explain(atom("pass", "yamada")).to_dict()
    assert (tree["proved"], tree["pending"]) == (False, True)
    leaf = tree["children"][-1]
    assert leaf["goal"] == "earned(yamada, X)"
    assert (leaf["kind"], leaf["proved"], leaf["pending"], leaf["owner"]) == ("input", False, True, "registrar")


def test_explain_of_a_decided_goal_has_no_pending_mark():
    tree = make(PASS, [*STUDENTS, ("earned", ("yamada", 14))]).explain(atom("pass", "yamada")).to_dict()
    assert "pending" not in str(tree)
    assert tree["children"][1]["kind"] == "input"
    assert tree["children"][-1]["goal"] == "14 >= 31"


def test_explain_a_refuted_goal_shows_the_condition_that_decided_it():
    text = DECL + "ok(S) :- earned(S, X), X >= 31, enrolled(S).\n"
    tree = make(text).explain(atom("ok", "a")).to_dict()
    assert "pending" not in tree
    assert [(c["goal"], c.get("pending", False)) for c in tree["children"]] == [
        ("earned(a, X)", True), ("enrolled(a)", False)]


def test_explain_prefers_the_branch_that_is_waiting():
    text = DECL + "ok(S) :- member(S, T), earned(T, X), X >= 31.\n"
    facts = [("member", ("s", "a")), ("member", ("s", "b")), ("earned", ("a", 3))]
    solver = make(text, facts)
    assert status(solver, atom("ok", "s")) == "pending"
    tree = solver.explain(atom("ok", "s")).to_dict()
    assert tree["children"][-1]["goal"] == "earned(b, X)"


def test_explain_picks_the_clause_that_waits_not_the_one_that_got_furthest():
    text = DECL + "ok(S) :- a(S), b(S), c(S).\nok(S) :- earned(S, X), X >= 31.\n"
    tree = make(text, [("a", ("s",)), ("b", ("s",))]).explain(atom("ok", "s")).to_dict()
    assert tree["pending"] is True
    assert [c["goal"] for c in tree["children"]] == ["earned(s, X)"]


# --- 読み込み時の検査 ----------------------------------------------------------


@pytest.mark.parametrize("text, message", [
    # 節が入力の値を自分で作ろうとしている
    (DECL + "earned(S, 0) :- student(S).", "入力 earned/2 を節で定義しています"),
    # 鍵が束縛される前に読もうとしている
    (DECL + "ok(S) :- student(S), earned(T, X), X >= 31.", "入力 earned/2 の鍵 T が、読む前に束縛されません"),
    (DECL + "ok(S) :- student(S), earned(T, X), pair(S, T).", "入力 earned/2 の鍵 T が、読む前に束縛されません"),
    (DECL + "ok(S) :- student(S), \\+ earned(_, 3).", "入力 earned/2 の鍵 _ が、読む前に束縛されません"),
    # 宣言の誤り
    (":- input(earned(-X), registrar).\np(a).", "入力 earned/1 に鍵（+）がありません"),
    (DECL + DECL + "p(a).", "入力 earned/2 が2回宣言されています"),
])
def test_programs_that_misuse_inputs_are_rejected_at_load(text, message):
    with pytest.raises(HornError) as err:
        Program.parse(text, origin="test").check()
    assert message in str(err.value)


def test_keys_may_be_bound_inside_the_same_aggregate_or_by_the_caller():
    Program.parse(
        ":- input(graded(+C, -G), teacher).\n"
        "n(S, N) :- student(S), aggregate_all(count, (took(S, C), graded(C, pass)), N).\n"
        "one(C) :- graded(C, pass).\n"
        "all(S) :- student(S), forall(took(S, C), graded(C, pass)).\n"
    ).check()


def test_an_unbound_key_at_run_time_is_an_error():
    solver = make(":- input(graded(+C, -G), teacher).\none(C) :- graded(C, pass).\n")
    with pytest.raises(HornError, match="入力の鍵が束縛されていません"):
        solver.ask(atom("one", Var("C")))


def test_input_declared_in_one_rule_can_be_read_from_another():
    one = Program.parse(DECL + "p(S) :- earned(S, X), X >= 1.", origin="one")
    two = Program.parse("q(S) :- earned(S, X), X >= 2.", origin="two")
    program = Program.combine([one, two])
    program.check()
    assert Solver(program, FactBase()).ask(atom("q", "a")).status == "pending"
    with pytest.raises(HornError, match="入力 earned/2 が2回宣言されています"):
        Program.combine([one, Program.parse(DECL, origin="two")])


def test_listing_shows_the_declaration_of_the_inputs_it_reads():
    program = Program.parse(PASS + "other(a).", origin="test")
    assert program.listing(["pass/1"]).splitlines()[0] == ":- input(earned(+S, -X), registrar)."
    assert "input" not in program.listing(["other/1"])


def waiting_leaves(tree) -> set:
    """説明の木の葉のうち、待っている入力（ゴール, 持ち主）。"""
    found = {(tree.goal, tree.owner)} if tree.pending and tree.kind == "input" else set()
    return found.union(*(waiting_leaves(child) for child in tree.children))


@pytest.mark.parametrize("first", ["", "base(S, _), "])
def test_explain_finds_the_awaited_input_behind_a_condition_that_already_has_a_solution(first):
    """val(a, X) には解（1）があるが先へ進めない。まだ決まっていない入力 i(a, X) のほうを待っている。"""
    program = f""":- input(i(+S, -X), office).
val(S, X) :- base(S, X).
val(S, X) :- i(S, X).
ok(S) :- {first}val(S, X), q(X).
never_ok(S) :- {first}val(S, X), q(X), missing(S)."""
    solver = make(program, [("base", ("a", 1))])
    assert solver.ask(atom("ok", "a")).status == "pending"
    assert {owner for _goal, owner in waiting_leaves(solver.explain(atom("ok", "a")))} == {"office"}
    assert solver.explain(atom("never_ok", "a")).pending is False


# --- 性質：先に出した結論は覆らない ----------------------------------------------
#
# 小さなプログラムと、一部だけ埋まった入力を無作為に作る。残りの入力をすべての埋め方で埋め、
# 宣言を外した（入力を普通の事実として読む）処理系の答えと比べる。宣言を外した処理系は
# 閉世界の普通の Datalog で、この検査より前からある tests/test_horn.py が確かめている。

CONSTANTS = ("a", "b")
VALUES = (0, 1, 2)
DECLS = ":- input(i(+X, -N), owner).\n:- input(j(+X), owner).\n"

_simple = st.sampled_from([
    "p(X)", "\\+ p(X)", "q(X)", "\\+ q(X)", "j(X)", "\\+ j(X)",
    "i(X, 1)", "\\+ i(X, 1)", "\\+ i(X, _)",
    "(i(X, N), N >= 1)", "(i(X, N), N >= 1, p(X))",
    "forall(r(X, Y), j(Y))", "forall(r(X, Y), i(Y, 1))", "forall(r(X, Y), \\+ i(Y, 1))",
    "(aggregate_all(count, (r(X, Y), j(Y)), C), C >= 2)",
    "(aggregate_all(sum(N), (r(X, Y), i(Y, N)), T), T >= 2)",
    "(aggregate_all(max(N), (r(X, Y), i(Y, N)), M), M =< 1)",
])
# 値を受け取って、続きの条件で使う
_valued = st.sampled_from(["(val(X, N), N >= 2)", "(val(X, N), N =< 0)", "(val(X, N), p(X), N >= 1)"])


@st.composite
def programs(draw):
    """low(X) を否定や集約から呼ぶ high(X)。各述語は1〜2節、各節は1〜3条件。"""
    fresh = itertools.count()

    def body(extra=()):
        parts = draw(st.lists(st.one_of(_simple, _valued, *[st.just(e) for e in extra]), min_size=1, max_size=3))
        flat = []
        for part in parts:
            tag = str(next(fresh))
            # 節の中で変数が重ならないように番号を付ける（X だけは共有する）
            for name in ("Y", "N", "C", "T", "M"):
                part = _rename(part, name, name + tag)
            flat.append(part[1:-1] if part.startswith("(") else part)
        return ", ".join(["dom(X)", *flat])

    low = [f"low(X) :- {body()}." for _ in range(draw(st.integers(1, 2)))]
    extra = ("low(X)", "\\+ low(X)", "forall(r(X, Y), low(Y))",
             "(aggregate_all(count, (r(X, Y), low(Y)), C), C >= 1)")
    high = [f"high(X) :- {body(extra)}." for _ in range(draw(st.integers(1, 2)))]
    # 値を外へ返す述語。記録にある値と、入力の値の両方から作る
    val = ["val(X, N) :- v(X, N).", "val(X, N) :- i(X, N)."]
    return "\n".join([*val, *low, *high]) + "\n"


def _rename(text: str, old: str, new: str) -> str:
    import re

    return re.sub(rf"\b{old}\b", new, text)


_closed = st.sets(st.sampled_from([
    ("p", ("a",)), ("p", ("b",)), ("q", ("a",)), ("q", ("b",)),
    ("r", ("a", "a")), ("r", ("a", "b")), ("r", ("b", "b")), ("v", ("a", 0)), ("v", ("a", 2)), ("v", ("b", 1)),
]))
_open = st.fixed_dictionaries({
    **{("i", c): st.sampled_from([None, *VALUES]) for c in CONSTANTS},
    **{("j", c): st.sampled_from([None, True]) for c in CONSTANTS},
})


def _input_facts(binding: dict) -> list:
    facts = []
    for (name, constant), value in binding.items():
        if value is None:
            continue
        facts.append((name, (constant, value)) if name == "i" else (name, (constant,)))
    return facts


def _completions(binding: dict):
    keys = list(binding)
    choices = [
        [binding[key]] if binding[key] is not None else (list(VALUES) if key[0] == "i" else [True])
        for key in keys
    ]
    for values in itertools.product(*choices):
        yield dict(zip(keys, values))


@settings(derandomize=True, max_examples=600, deadline=None, database=None)
@given(programs(), _closed, _open)
def test_a_decided_answer_survives_every_completion_of_the_inputs(text, closed, binding):
    base = [("dom", (c,)) for c in CONSTANTS] + sorted(closed)
    partial = make(DECLS + text, base + _input_facts(binding))
    for name in ("low", "high"):
        for constant in CONSTANTS:
            goal = atom(name, constant)
            early = partial.ask(goal)
            finals = {
                make(text, base + _input_facts(done)).ask(goal).status for done in _completions(binding)
            }
            assert "pending" not in finals
            if early.status != "pending":
                assert finals == {early.status}, (text, sorted(closed), binding)
            if None not in binding.values():
                assert early.status != "pending"
            # 説明の木の印も、答えと食い違わない
            tree = partial.explain(goal)
            assert (tree.proved, tree.pending) == (early.status == "true", early.status == "pending")
            assert bool(waiting_leaves(tree)) or not tree.pending
