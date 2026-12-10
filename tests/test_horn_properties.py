"""Horn 節インタープリタ（src/horn.py）の性質の検査。

参照モデル（下の ``ref``）は本番のコードを使わず、horn.py の説明とコメントに書かれた意味から書いた。
本番の出力に合わせて参照モデルを直さないこと（食い違ったら、まず本番と説明のどちらが正しいかを調べる）。
2026-12-10、検証を先に置く方針の段 3。段 0 の mutation で生き残りが多かった所を埋める：
算術（_evaluate、とくに max・min と誤りの文）、否定の中の未束縛の点検と答えの変数（_collect_vars）、
解けないときの説明の木（_explain_failure）。
"""
import math

import pytest
from hypothesis import given, settings, strategies as st

from src.horn import (
    Aggregate,
    BinOp,
    Compare,
    Conj,
    FactBase,
    Forall,
    Func,
    HornError,
    Is,
    Not,
    Program,
    Solver,
    Var,
    atom,
)

X_VALUE = 7
FACTS = [("val", ("k", X_VALUE)), ("val", ("s", "abc"))]
DET = settings(derandomize=True, max_examples=300, deadline=None, database=None)


def make_solver(text: str = "dummy.", facts=FACTS) -> Solver:
    program = Program.parse(text, origin="test")
    program.check()
    return Solver(program, FactBase(facts))


# --- 算術：本番を使わない参照モデルと比べる ------------------------------------------

PREC = {"+": 1, "-": 1, "*": 2, "/": 2}

_leaf = st.one_of(
    st.integers(0, 12).map(lambda n: ("num", n, str(n))),
    st.sampled_from([0.5, 1.5, 2.5, 3.25]).map(lambda f: ("num", f, repr(f))),
    st.just(("var",)),
)


def _extend(children):
    return st.one_of(
        st.tuples(st.just("bin"), st.sampled_from("+-*/"), children, children),
        st.tuples(st.just("fn2"), st.sampled_from(["max", "min"]), children, children),
        st.tuples(st.just("fn1"), st.sampled_from(["ceiling", "floor", "round", "abs"]), children),
    )


EXPRS = st.recursive(_leaf, _extend, max_leaves=8)


def text(e, parent=0, right=False) -> str:
    """式の木を、括弧を最小にして書く（+ - * / は左結合、* / が強い）。"""
    kind = e[0]
    if kind == "num":
        return e[2]
    if kind == "var":
        return "X"
    if kind == "fn2":
        return f"{e[1]}({text(e[2])}, {text(e[3])})"
    if kind == "fn1":
        return f"{e[1]}({text(e[2])})"
    p = PREC[e[1]]
    s = f"{text(e[2], p)} {e[1]} {text(e[3], p, True)}"
    return f"({s})" if p < parent or (p == parent and right) else s


class DivZero(Exception):
    pass


def ref(e):
    """horn.py の説明どおりの意味：/ は実数の割り算で 0 で割ると誤り、round は 0.5 を正の方向へ（JS の Math.round）。"""
    kind = e[0]
    if kind == "num":
        return e[1]
    if kind == "var":
        return X_VALUE
    if kind == "bin":
        a, b = ref(e[2]), ref(e[3])
        if e[1] == "+":
            return a + b
        if e[1] == "-":
            return a - b
        if e[1] == "*":
            return a * b
        if b == 0:
            raise DivZero
        return a / b
    if kind == "fn2":
        a, b = ref(e[2]), ref(e[3])
        return (a if a >= b else b) if e[1] == "max" else (a if a <= b else b)
    a = ref(e[2])
    return {"ceiling": math.ceil, "floor": math.floor, "abs": abs, "round": lambda v: math.floor(v + 0.5)}[e[1]](a)


def norm(v):
    """整数値の実数は整数にする（JS と表記を揃える、という説明どおり）。"""
    return int(v) if isinstance(v, float) and math.isfinite(v) and v.is_integer() else v


@DET
@given(EXPRS)
def test_is_agrees_with_reference_arithmetic(e):
    src = text(e)
    solver = make_solver(f"calc(R) :- val(k, X), R is {src}.")
    try:
        want = norm(ref(e))
    except DivZero:
        with pytest.raises(HornError) as err:
            list(solver.solve(atom("calc", Var("R"))))
        shown = str(err.value)
        assert shown.startswith("0 で割りました: ")
        assert " is " in shown and "None" not in shown
        if "X" in src:
            # 誤りの文は、その時点の束縛を代入した式を示す
            assert "X" not in shown.split(": ", 1)[1]
            assert str(X_VALUE) in shown
        return
    got = list(solver.solve(atom("calc", Var("R"))))
    assert got == [{"R": want}], src
    assert type(got[0]["R"]) is type(want), src


@pytest.mark.parametrize("a, b", [(9, 2), (2, 9), (2.5, 1), (1, 2.5)])
def test_max_and_min_pick_by_value_not_position(a, b):
    solver = make_solver()
    goal = Conj((Is(Var("M"), Func("max", (a, b))), Is(Var("N"), Func("min", (a, b)))))
    assert list(solver.solve(goal)) == [{"M": norm(max(a, b)), "N": norm(min(a, b))}]


@pytest.mark.parametrize(
    "expr, shows",
    [
        (BinOp("+", Var("X"), Var("Y")), ["7 + Y"]),
        (BinOp("+", Var("Y"), Var("X")), ["Y + 7"]),
        (Func("abs", (BinOp("-", Var("X"), Var("Y")),)), ["abs(7 - Y)"]),
        (Func("max", (Var("X"), Var("Y"))), ["max(7, Y)"]),
    ],
)
def test_unbound_variable_in_expression_is_reported_with_the_goal(expr, shows):
    goal = Conj((atom("val", "k", Var("X")), Is(Var("R"), expr)))
    with pytest.raises(HornError) as err:
        list(make_solver().solve(goal))
    shown = str(err.value)
    assert shown.startswith("式に未束縛の変数があります: R is ")
    for part in shows:
        assert part in shown


@pytest.mark.parametrize(
    "expr",
    [BinOp("*", Var("S"), 2), BinOp("*", 2, Var("S")), Func("abs", (Var("S"),)), Func("max", (1, Var("S")))],
)
def test_non_number_in_arithmetic_is_reported_with_the_goal(expr):
    goal = Conj((atom("val", "s", Var("S")), Is(Var("R"), expr)))
    with pytest.raises(HornError) as err:
        list(make_solver().solve(goal))
    shown = str(err.value)
    assert shown.startswith("数値でない値を算術に使っています（")
    assert "R is " in shown and "abc" in shown and "None" not in shown


# --- 否定の中の未束縛の点検（どの位置の変数も見落とさない） ----------------------------
# Y はその位置にだけ現れる。未束縛なら否定は誤り、先に束縛すれば誤りにならない。

K7 = atom("val", "k", 7)
BIND_Z = atom("val", "k", Var("Z"))
INSIDE = {
    "atom": Not(atom("val", "k", Var("Y"))),
    "compare_left": Not(Compare(">", Var("Y"), 1)),
    "compare_right": Not(Compare(">", 1, Var("Y"))),
    "binop_left": Not(Compare(">", BinOp("+", Var("Y"), 1), 1)),
    "binop_right": Not(Compare(">", BinOp("+", 1, Var("Y")), 1)),
    "is_target": Not(Is(Var("Y"), 1)),
    "is_expr": Conj((BIND_Z, Not(Is(Var("Z"), BinOp("+", Var("Y"), 0))))),
    "func_arg": Not(Compare(">", Func("abs", (Var("Y"),)), 1)),
    "nested_not": Not(Not(atom("val", "k", Var("Y")))),
    "forall_condition": Not(Forall(atom("val", "k", Var("Y")), Compare(">", 8, 1))),
    "forall_action": Not(Forall(K7, Compare(">", Var("Y"), 1))),
    "aggregate_template": Conj((BIND_Z, Not(Aggregate("sum", Var("Y"), K7, Var("Z"))))),
    "aggregate_goal": Conj((BIND_Z, Not(Aggregate("count", None, atom("val", "k", Var("Y")), Var("Z"))))),
    "aggregate_result": Not(Aggregate("count", None, K7, Var("Y"))),
    "conj": Not(Conj((K7, atom("val", "k", Var("Y"))))),
}


@pytest.mark.parametrize("where", sorted(INSIDE))
def test_negation_refuses_an_unbound_variable_anywhere_inside(where):
    with pytest.raises(HornError, match="否定の対象に未束縛の変数があります"):
        list(make_solver().solve(INSIDE[where]))


@pytest.mark.parametrize("where", sorted(INSIDE))
def test_negation_accepts_the_same_goal_once_bound(where):
    goal = Conj((atom("val", "k", Var("Y")), INSIDE[where]))
    try:
        list(make_solver().solve(goal))
    except HornError as err:
        assert "否定の対象に未束縛の変数があります" not in str(err)


# --- 答えに出る変数（問い合わせの形を問わず、外へ束縛が出る変数だけ） -------------------

def test_answer_lists_every_variable_bound_by_the_query():
    goal = Conj((
        atom("val", "k", Var("X")),
        Is(Var("Y"), BinOp("+", Var("X"), 1)),
        Is(Var("W"), Func("max", (Var("Y"), 0))),
        Compare(">", BinOp("*", Var("X"), 2), 1),
        Not(atom("val", "z", Var("X"))),
        Forall(atom("val", "k", Var("A")), Compare(">", Var("A"), 1)),
        Aggregate("count", None, atom("val", Var("K"), Var("V")), Var("N")),
        Aggregate("sum", Var("T"), atom("val", "k", Var("T")), Var("S")),
    ))
    # 否定・forall・集約のゴールの中の変数（A・K・V・T）は外へ束縛が出ない
    assert list(make_solver().solve(goal)) == [{"X": 7, "Y": 8, "W": 8, "N": 2, "S": 7}]


# --- 解けないときの説明の木（どこで行き詰まったか） -------------------------------------

def test_failed_conjunction_shows_the_proved_prefix_then_the_stuck_goal():
    goal = Conj((K7, atom("val", "s", "abc"), atom("val", "k", 8), K7))
    node = make_solver().explain(goal)
    assert node.kind == "conj" and node.proved is False and "val(k, 8)" in node.goal
    assert [c.proved for c in node.children] == [True, True, False]
    assert "val(k, 8)" in node.children[-1].goal


def test_failed_rule_without_matching_clause_names_the_goal():
    node = make_solver("p(a).").explain(atom("p", "z"))
    assert node.kind == "rule" and node.proved is False
    assert isinstance(node.goal, str) and "p(z)" in node.goal


def test_failed_forall_and_aggregate_are_marked_unproved():
    solver = make_solver()
    f = solver.explain(Forall(atom("val", "k", Var("V")), Compare(">", Var("V"), 10)))
    assert f.kind == "forall" and f.proved is False
    a = solver.explain(Aggregate("count", None, atom("val", Var("K"), Var("V")), 5))
    assert a.kind == "aggregate" and a.proved is False
    assert len(a.children) == 2  # 数えた 2 件の証明を示す


# --- 段 3 の 2 回目：1 回目の測定で残った変異から足した検査 ---------------------------------

def test_error_messages_show_the_goal_with_current_bindings():
    solver = make_solver()
    cases = [
        (Conj((atom("val", "k", Var("X")), Is(Var("R"), BinOp("/", Var("X"), BinOp("-", Var("X"), 7))))),
         "0 で割りました: ", "X"),
        (Conj((atom("val", "s", Var("S")), Is(Var("R"), BinOp("*", Var("S"), 2)))),
         "数値でない値を算術に使っています（abc）: ", "S"),
        (Conj((atom("val", "s", Var("S")), Is(Var("R"), BinOp("+", 1, Var("S"))))),
         "数値でない値を算術に使っています（abc）: ", "S"),
        (Conj((atom("val", "s", Var("S")), Is(Var("R"), Func("max", (1, Var("S")))))),
         "数値でない値を算術に使っています（abc）: ", "S"),
    ]
    for goal, head, bound in cases:
        with pytest.raises(HornError) as err:
            list(solver.solve(goal))
        shown = str(err.value)
        assert shown.startswith(head), shown
        shown_goal = shown[len(head):]
        assert shown_goal.startswith("R is "), shown
        assert bound not in shown_goal, shown  # 束縛済みの変数は値で示す
    with pytest.raises(HornError) as err:
        list(solver.solve(Conj((atom("val", "k", Var("X")), Is(Var("R"), BinOp("/", Var("X"), BinOp("-", Var("X"), 7)))))))
    assert "7 - 7" in str(err.value)


def test_nested_negation_is_refused_at_the_outer_negation():
    # 外側の否定を先に評価するので、外側の否定の対象に未束縛の変数があることを、外側の否定の誤りとして示す
    with pytest.raises(HornError) as err:
        list(make_solver().solve(Not(Not(atom("val", "k", Var("Y"))))))
    assert str(err.value).endswith("\\+ \\+ val(k, Y)")


RULES = """
ok(X) :- val(k, X).
big(X) :- val(k, X), X > 10.
p(N) :- val(k, N), q(N).
p(N) :- ok(N), big(N).
"""


def test_explanations_reach_through_rules_in_every_construct():
    solver = make_solver(RULES)
    conj = solver.explain(Conj((atom("ok", Var("X")), atom("big", Var("X")))))
    assert [c.proved for c in conj.children] == [True, False]
    assert "big(7)" in conj.children[-1].goal  # 前の部分の束縛を代入して示す
    neg = solver.explain(Not(atom("ok", 7)))
    assert neg.kind == "not" and neg.proved is False
    assert len(neg.children) == 1 and neg.children[0].proved is True  # 否定できなかった理由＝成り立った証明
    fa = solver.explain(Forall(atom("ok", Var("V")), atom("big", Var("V"))))
    assert fa.kind == "forall" and [c.proved for c in fa.children] == [False]
    assert fa.children[0].kind == "rule" and "big(7)" in fa.children[0].goal
    fa2 = solver.explain(Forall(atom("ok", Var("V")), atom("ok", 8)))
    assert fa2.kind == "forall" and len(fa2.children) == 1
    agg = solver.explain(Aggregate("count", None, atom("ok", Var("V")), 5))
    assert agg.kind == "aggregate" and agg.detail == "1件" and len(agg.children) == 1


def test_failed_rule_is_explained_by_a_clause_whose_head_matches():
    # 頭部が合わない節（1 つ目）は飛ばし、合う節（2 つ目）で説明する
    node = make_solver("p(a) :- val(k, 1).\np(b) :- val(k, 2).").explain(atom("p", "b"))
    assert node.kind == "rule" and node.clause is not None and "p(b)" in node.clause


CHAIN = """
chain(0).
chain(N) :- succ(N, M), chain(M).
missing(N) :- chain(N), N > 1000.
p(N) :- chain(N), missing(N).
"""


@pytest.mark.parametrize("k", range(0, 9))
def test_explain_counts_depth_like_solve(k):
    """solve が深さの上限に触れずに失敗したゴールは、explain も上限に触れずに説明できる。"""
    solver = make_solver(CHAIN, facts=[("succ", (n, n - 1)) for n in range(1, 20)])
    solver.max_depth = 8
    try:
        assert list(solver.solve(atom("p", k))) == []
    except HornError as err:
        assert "深さの上限" in str(err)
        return
    node = solver.explain(atom("p", k))
    assert node.proved is False and node.kind == "rule"
