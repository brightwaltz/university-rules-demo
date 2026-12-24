"""場合分け：まだ決まっていない入力の値で結論が変わるときだけ、だれに何を聞くかを返す。

入力の宣言に候補があれば（``:- input(p(+K, -V), 持ち主, [yes, no]).``）、候補を1つずつ当てはめて解く。

- どの値でも解の集まりが同じなら、待たずに答える
- 違うなら、結論を左右する入力だけを ``questions`` に挙げる。ありうる答えは ``possible`` に並べる
- 候補を並べられない入力（日数や金額）は当てはめずに待つ
- 場合が多すぎるとき、当てはめた値で計算の誤りが出るときは、答えずに保留にする

比べるのは「成り立つか」だけでなく、解の集まりと、残った入力待ちの両方。
「手当の額があるか」はどの読みでも真でも、額は違うことがある。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from src.horn import (
    ANONYMOUS_PREFIX,
    Atom,
    FactBase,
    HornError,
    InputDecl,
    Program,
    Solver,
    Var,
    _collect_vars,
    _index_key,
    format_term,
)

MAX_CASES = 1000


@dataclass(frozen=True)
class Question:
    """結論を左右する入力。``goal`` は鍵までを書き、決めてほしい値の所を ``_`` にする。"""

    goal: str
    owner: str
    choices: tuple


@dataclass(frozen=True)
class Judgment:
    """``status`` は true / false / pending。真のとき ``solutions`` に解を並べる。"""

    status: str
    solutions: tuple = ()
    questions: tuple = ()
    skipped: tuple = ()  # まだ決まっていないが、どの値でも結論が同じなので聞かない入力
    possible: tuple = ()  # 保留のとき、入力しだいでありうる解の組（計算できた分だけ）
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Outlook:
    """聞くことの見通し。``now`` はほかの答えがどうでも要るもの、``later`` は答えしだいで次に要るもの。"""

    now: tuple
    later: tuple
    complete: bool  # 先まで見通せたか。偽なら、答えをもらった後に、ほかの問いが出るかもしれない


@dataclass(frozen=True)
class _Leaf:
    """候補のある入力を必要なだけ当てはめた後の答え。"""

    solutions: tuple
    waits: tuple  # 残っている入力（Question）
    error: str | None
    identity: tuple  # 同じ結論かどうかを比べる鍵


@dataclass(frozen=True)
class _Branch:
    goal: str
    children: tuple  # choices と同じ順


class _TooManyCases(Exception):
    pass


def judge(program: Program, facts: FactBase, goal: Any, max_cases: int = MAX_CASES) -> Judgment:
    """ゴールの結論が、まだ決まっていない入力によらないかを調べる。"""
    return _Judge(program, facts, goal, max_cases).run()


def outlook(
    program: Program, facts: FactBase, goal: Any, samples: dict[str, tuple] | None = None, max_cases: int = MAX_CASES
) -> Outlook:
    """結論が決まるまでに聞くことを、答えを仮に当てはめながら先まで調べる。

    金額や日付のように候補を並べられない入力は、``samples``（入力の名前 → 試しに当てはめる値）で先へ進む。
    試しの値は見通しにだけ使い、結論には使わない。
    """
    run = _Judge(program, facts, goal, max_cases)
    try:
        tree = run.foresee({}, samples or {})
    except _TooManyCases:
        return Outlook(judge(program, facts, goal, max_cases).questions, (), False)
    now, every, complete = _needs(tree)
    order = list(run.questions.values())
    return Outlook(
        tuple(q for q in order if q.goal in now), tuple(q for q in order if q.goal in every - now), complete)


class _Judge:
    def __init__(self, program: Program, facts: FactBase, goal: Any, max_cases: int):
        self.program, self.facts, self.goal, self.max_cases = program, facts, goal, max_cases
        names: list[str] = []
        _collect_vars(goal, names)
        self.wants_values = any(not name.startswith(ANONYMOUS_PREFIX) for name in names)
        self.cases = 0
        self.questions: dict[str, Question] = {}  # 現れた順
        self.atoms: dict[str, tuple[InputDecl, tuple]] = {}

    def run(self) -> Judgment:
        try:
            tree = self._explore({})
        except _TooManyCases:
            return Judgment("pending", questions=self._solve({}).waits,
                            note=f"場合分けが{self.max_cases}通りを超えるため、まとめて待ちます")
        leaves = list(_leaves(tree))
        relevant = [q for q in self.questions.values() if q.choices and _matters(tree, q)]
        waits = [wait for leaf in leaves for wait in leaf.waits]
        questions = tuple(dict.fromkeys([*relevant, *waits]))
        skipped = tuple(q for q in self.questions.values() if q not in questions)
        if isinstance(tree, _Leaf) and not tree.waits:
            if tree.error is not None:
                raise HornError(tree.error)
            return Judgment("true" if tree.solutions else "false", tree.solutions, skipped=skipped)
        settled = {leaf.identity: leaf.solutions for leaf in leaves if not leaf.waits and leaf.error is None}
        errors = [leaf.error for leaf in leaves if leaf.error is not None]
        note = f"当てはめる値によっては計算の誤りになります: {errors[0]}" if errors else ""
        return Judgment("pending", (), questions, skipped, tuple(settled.values()), note)

    def _explore(self, assumed: dict[str, Any]) -> _Leaf | _Branch:
        self.cases += 1
        if self.cases > self.max_cases:
            raise _TooManyCases
        leaf = self._solve(assumed)
        question = next((wait for wait in leaf.waits if wait.choices), None)
        if question is None:
            return leaf
        if question.goal in assumed:
            raise HornError(f"当てはめた値を読めません: {question.goal}")
        children = tuple(self._explore({**assumed, question.goal: value}) for value in question.choices)
        first = children[0]
        if all(isinstance(c, _Leaf) and isinstance(first, _Leaf) and c.identity == first.identity for c in children):
            return first
        return _Branch(question.goal, children)

    def foresee(self, assumed: dict[str, Any], samples: dict[str, tuple]) -> _Leaf | _Branch:
        """_explore と同じ場合分けを、候補の無い入力にも試しの値で行う。"""
        self.cases += 1
        if self.cases > self.max_cases:
            raise _TooManyCases
        leaf = self._solve(assumed)
        for question in leaf.waits:
            values = question.choices or samples.get(self.atoms[question.goal][0].predicate, ())
            if values:
                children = tuple(self.foresee({**assumed, question.goal: value}, samples) for value in values)
                # 試しの値で結論が同じでも、ほかの値で同じとは限らない
                if question.choices and all(_same(children[0], child, {}) for child in children[1:]):
                    return children[0]
                return _Branch(question.goal, children)
        return leaf

    def _solve(self, assumed: dict[str, Any]) -> _Leaf:
        solver = Solver(self.program, self.facts.extended(self._fact(*item) for item in assumed.items()))
        rows: dict[tuple, dict[str, Any]] = {}
        error = None
        try:
            for row in solver.solve(self.goal):
                rows.setdefault(tuple((name, _index_key(row[name])) for name in sorted(row)), row)
                if not self.wants_values:
                    break  # 成り立つかだけの問いは、1つ見つかれば残りの入力によらない
            pending = {wait.goal for wait in solver.unresolved}
        except HornError as problem:
            # 待っている入力しだいで、誤りの出る所まで進まないことがある
            error, rows, pending = str(problem), {}, set(solver.awaited)
        waits = tuple(dict.fromkeys(
            self._question(*solver.awaited[text]) for text in solver.awaited if text in pending
        ))
        identity = (error, frozenset(rows), frozenset(wait.goal for wait in waits))
        return _Leaf(tuple(rows.values()), waits, error, identity)

    def _question(self, declaration: InputDecl, args: tuple) -> Question:
        shown = tuple(Var(ANONYMOUS_PREFIX) if mode == "-" else arg for mode, arg in zip(declaration.modes, args))
        question = Question(format_term(Atom(declaration.predicate, shown)), declaration.owner, declaration.choices)
        self.questions.setdefault(question.goal, question)
        self.atoms.setdefault(question.goal, (declaration, args))
        return question

    def _fact(self, goal: str, value: Any) -> tuple[str, tuple]:
        declaration, args = self.atoms[goal]
        filled = tuple(value if mode == "-" else arg for mode, arg in zip(declaration.modes, args))
        return declaration.predicate, filled


def _needs(tree: _Leaf | _Branch) -> tuple[set, set, bool]:
    """(どの道でも要る入力, どれかの道で要る入力, 先まで見通せたか)。"""
    if isinstance(tree, _Leaf):
        waits = {wait.goal for wait in tree.waits}
        return waits, waits, not waits
    parts = [_needs(child) for child in tree.children]
    now = {tree.goal} | set.intersection(*[part[0] for part in parts])
    return now, {tree.goal}.union(*[part[1] for part in parts]), all(part[2] for part in parts)


def _leaves(tree: _Leaf | _Branch):
    if isinstance(tree, _Leaf):
        yield tree
    else:
        for child in tree.children:
            yield from _leaves(child)


def _matters(tree: _Leaf | _Branch, question: Question) -> bool:
    """ほかの入力が同じで、この入力の値だけが違うとき、結論が変わることがあるか。"""
    first, *others = [_pinned(tree, question.goal, index) for index in range(len(question.choices))]
    return any(not _same(first, other, {}) for other in others)


def _pinned(tree: _Leaf | _Branch, goal: str, index: int) -> _Leaf | _Branch:
    if isinstance(tree, _Leaf):
        return tree
    if tree.goal == goal:
        return tree.children[index]  # 1本の道に同じ入力は2度現れない
    return _Branch(tree.goal, tuple(_pinned(child, goal, index) for child in tree.children))


def _same(one: _Leaf | _Branch, other: _Leaf | _Branch, fixed: dict[str, int]) -> bool:
    """2つの場合分けが、残りの入力のどの値でも同じ結論になるか。"""
    if isinstance(one, _Branch):
        if one.goal in fixed:
            return _same(one.children[fixed[one.goal]], other, fixed)
        return all(_same(child, other, {**fixed, one.goal: index}) for index, child in enumerate(one.children))
    if isinstance(other, _Branch):
        return _same(other, one, fixed)
    return one.identity == other.identity
