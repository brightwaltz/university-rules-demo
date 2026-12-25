"""決めの記録：割れた読みを、受け持つ人が1つに決めたもの。

規則は、読みの分かれる所を入力として読む（``:- input(r_home(+Rule, -Wide), mof, [yes, no]).``）。
決めは、その入力に値を与える。次のときは値を与えず、だれに何を聞くかを返す。

- 決めがまだ無い、答えを待っている、効き始める前
- 根拠の文か、出どころの文（公式FAQの答えなど）が、決めたときから変わった（見直し待ち）
- 「案件ごとに見る」「自分では決められない」と決めてある（聞く相手が変わる）

条文の番号だけが動いたときは、使い続けて、動いた先を知らせる。別表の額だけの変更では戻らない
（src/law_text.py）。指紋は変わったことに気づくためのもので、書き換えを防ぐものではない。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import yaml

from src.horn import ANONYMOUS_PREFIX, Atom, FactBase, Program, Var, format_term
from src.judgment import MAX_CASES, judge, outlook
from src.law_text import LawTextError, Version, digest

UNSEEN = "答えをもらった後に、ほかにも聞くことが出るかもしれません"

PER_CASE = "案件ごとに決める"
SPECIAL = ("per_case", "cannot_decide", "waiting")
NEEDS = {
    "per_case": ("ask_instead", "だれに聞くか"),
    "cannot_decide": ("ask_next", "だれに聞くか"),
    "waiting": ("asked_on", "いつ聞いたか"),
}
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class DecisionError(ValueError):
    """決めの記録が受け付けられないことを示す。"""


@dataclass(frozen=True)
class Basis:
    law: str
    at: str
    role: str
    digest: str


@dataclass(frozen=True)
class Source:
    """決めの出どころ。公式FAQなら、どの答え（at）かと、その文の指紋を持つ。"""

    kind: str
    title: str
    at: str | None = None
    digest: str | None = None


@dataclass(frozen=True)
class Decision:
    id: str
    question: str
    input: str
    key: tuple
    choices: tuple  # (値, 説明) の組
    decided: str
    by: str
    basis: tuple
    source: Source
    recorded_by: str  # だれが決めの形に写したか
    effective_from: str
    confirmed_by: str | None = None  # 決める権限のある人が、この形で確かめたか
    firmness: str | None = None
    decided_on: str | None = None
    reason: str | None = None
    ask_instead: str | None = None
    ask_next: str | None = None
    asked_on: str | None = None

    @property
    def goal(self) -> str:
        return format_term(Atom(self.input, (*self.key, Var(ANONYMOUS_PREFIX))))


@dataclass(frozen=True)
class Asked:
    """聞くこと。``why`` は、いま答えが無い理由。"""

    goal: str
    owner: str
    choices: tuple
    text: str
    why: str


@dataclass(frozen=True)
class Verdict:
    """判定。``grounds`` は、この答えに要る決めの id。"""

    status: str
    solutions: tuple
    questions: tuple  # いま聞くこと
    followups: tuple  # 答えしだいで、その次に聞くこと
    possible: tuple
    grounds: tuple
    note: str


# --- 読み込み ------------------------------------------------------------------

OPTIONAL = {item.name for item in fields(Decision) if item.default is None}
REQUIRED = [item.name for item in fields(Decision) if item.name not in OPTIONAL]


def _all_strings(value: Any) -> bool:
    if isinstance(value, dict):
        return all(isinstance(key, str) and _all_strings(item) for key, item in value.items())
    if isinstance(value, list):
        return all(_all_strings(item) for item in value)
    return isinstance(value, str)


def _read(raw: dict[str, Any]) -> Decision:
    name = raw.get("id", "（id なし）")
    raw = {key: value for key, value in raw.items() if value is not None}
    unknown = sorted(set(raw) - OPTIONAL - set(REQUIRED))
    if unknown:
        raise DecisionError(f"{name}: 知らない項目があります: {', '.join(unknown)}")
    for item in REQUIRED:
        if not raw.get(item) and raw.get(item) is not False:
            raise DecisionError(f"{name}: {item} がありません")
    for item, value in raw.items():
        if not _all_strings(value):
            raise DecisionError(f"{name}: {item} が文字列ではありません（yes や no は引用符で囲む）")
    if raw["decided"] in NEEDS:
        item, meaning = NEEDS[raw["decided"]]
        if item not in raw:
            raise DecisionError(f"{name}: {item}（{meaning}）がありません")
    if not DATE.fullmatch(raw["effective_from"]):
        raise DecisionError(f"{name}: effective_from は 2025-04-01 の形で書きます")
    try:
        source, basis = Source(**raw["source"]), tuple(Basis(**item) for item in raw["basis"])
    except TypeError as error:
        raise DecisionError(f"{name}: basis か source の項目が足りないか、余っています") from error
    if source.kind == "faq" and not (source.at and source.digest):
        raise DecisionError(f"{name}: source に at と digest が要ります")
    return Decision(**{
        **raw, "key": tuple(raw["key"]), "choices": tuple(raw["choices"].items()), "basis": basis, "source": source})


def load_decisions(path: Path) -> list[Decision]:
    return [_read(raw) for raw in yaml.safe_load(path.read_text(encoding="utf-8")) or []]


# --- 使う ----------------------------------------------------------------------


class DecisionBook:
    """ある版の法令と、ある時点の出どころ（公式FAQの答えなど）の上で、決めを使う。

    ``sources`` は、出どころの種類 → {どの答えか: 文}。
    """

    def __init__(
        self, decisions: Iterable[Decision], program: Program, version: Version, sources: dict[str, dict[str, str]]
    ):
        self.decisions, self.program = tuple(decisions), program
        self.by_goal: dict[str, Decision] = {}
        self.reviews: dict[str, tuple] = {}  # 決めの id → 見直す理由
        self.moved: dict[str, tuple] = {}  # 決めの id → 番号だけが動いた根拠
        for decision in self.decisions:
            self._check(decision)
            reasons, moved = _compare(decision, version, sources)
            if reasons:
                self.reviews[decision.id] = tuple(reasons)
            if moved:
                self.moved[decision.id] = tuple(moved)

    def _check(self, decision: Decision) -> None:
        name, key = decision.id, f"{decision.input}/{len(decision.key) + 1}"
        if any(name == other.id for other in self.by_goal.values()):
            raise DecisionError(f"id が重なっています: {name}")
        declaration = self.program.inputs.get(key)
        if declaration is None:
            raise DecisionError(f"{name}: 規則に入力 {key} の宣言がありません")
        if declaration.owner != decision.by:
            raise DecisionError(f"{name}: {key} を決めるのは {declaration.owner} です（記録では {decision.by}）")
        values = [value for value, _meaning in decision.choices]
        if set(values) != set(declaration.choices):
            raise DecisionError(f"{name}: 候補が規則と違います（規則は {declaration.listed}）")
        if decision.decided not in (*values, *SPECIAL):
            raise DecisionError(f"{name}: decided は {' / '.join((*values, *SPECIAL))} のいずれかです")
        if decision.goal in self.by_goal:
            raise DecisionError(
                f"同じ問い {decision.goal} に決めが2つあります: {self.by_goal[decision.goal].id}、{name}")
        self.by_goal[decision.goal] = decision

    def blocked(self, decision: Decision, on: str) -> str:
        """この決めが値を与えない理由。与えるなら空。"""
        if decision.id in self.reviews:
            return f"見直し待ち：{'、'.join(self.reviews[decision.id])}"
        if decision.decided == "waiting":
            return f"{decision.asked_on} に聞いて、答えを待っている"
        if on < decision.effective_from:
            return f"この決めは {decision.effective_from} から効く"
        return {"per_case": PER_CASE, "cannot_decide": f"{decision.by} では決められない"}.get(decision.decided, "")

    def facts(self, on: str) -> list[tuple[str, tuple]]:
        """``on``（旅行命令の日など）に効いている決めを、規則の入力の値にする。"""
        return [(d.input, (*d.key, d.decided)) for d in self.decisions if not self.blocked(d, on)]

    def _usable(self, facts: Iterable[tuple[str, tuple]], on: str) -> list[tuple[str, tuple]]:
        """任せた相手の答えのうち、任せる決めが見直し待ちなどで効いていないものを除く。"""
        void = {(d.input, *d.key) for d in self.decisions
                if d.decided == "per_case" and self.blocked(d, on) != PER_CASE}
        return [(name, args) for name, args in facts if (name, *args[:-1]) not in void]

    def judge(
        self, facts: Iterable[tuple[str, tuple]], goal: Any, on: str, samples: dict[str, tuple] | None = None,
        lookahead: int = MAX_CASES,
    ) -> Verdict:
        """決めを加えて判定する。その1件だけの答え（案件ごとの判断）は、facts に入れて渡す。

        案件ごとに任せる決めが効いていない間は、任せた相手の答えも使わず、決めた人に聞く。

        ``samples`` は、金額や日付の入力が分からないときに、その先の問いを見通すための試しの値。
        ``lookahead`` は、見通すための場合分けの上限。
        """
        facts, decided = self._usable(facts, on), self.facts(on)
        for predicate, args in facts:
            for name, value in decided:
                if predicate == name and args[:-1] == value[:-1] and args != value:
                    decision = next(d for d in self.decisions if (d.input, *d.key) == (name, *value[:-1]))
                    raise DecisionError(f"決め {decision.id} があるのに、別の値 {args[-1]} が渡されました")
        base = FactBase([*facts, *decided])
        result = judge(self.program, base, goal)
        if result.status != "pending":
            return Verdict(result.status, result.solutions, (), (), (), self._grounds(facts, decided, goal), result.note)
        ahead = outlook(self.program, base, goal, samples, lookahead)
        now, later = (tuple(self._asked(question, on) for question in part) for part in (ahead.now, ahead.later))
        notes = [result.note, "" if ahead.complete else UNSEEN]
        return Verdict(result.status, (), now, later, result.possible, (), "。".join(filter(None, notes)))

    def _asked(self, question: Any, on: str) -> Asked:
        decision = self.by_goal.get(question.goal)
        if decision is None:
            why = "まだ決めがない" if question.choices else "値がまだない"
            return Asked(question.goal, question.owner, question.choices, "", why)
        why = self.blocked(decision, on)
        owner = decision.by
        if not why.startswith("見直し待ち"):
            owner = decision.ask_instead or decision.ask_next or decision.by
        return Asked(question.goal, owner, question.choices, decision.question, why)

    def _grounds(self, facts: list, decided: list, goal: Any) -> tuple:
        """この答えに要る決め。外すと保留になる（＝答えが決まらなくなる）もの。"""

        def settled(kept: list) -> bool:
            return judge(self.program, FactBase([*facts, *kept]), goal).status != "pending"

        def without(items: list, item: tuple) -> list:
            return [other for other in items if other != item]

        needed = [item for item in decided if not settled(without(decided, item))]
        if not settled(needed):  # どちらか1つあれば足りる決めがあると、1つずつ外しても見つからない
            needed = list(decided)
            for item in decided:
                if settled(without(needed, item)):
                    needed = without(needed, item)
        return tuple(d.id for d in self.decisions if (d.input, (*d.key, d.decided)) in needed)


def _compare(decision: Decision, version: Version, sources: dict[str, dict[str, str]]) -> tuple[list, list]:
    """決めたときの文と、いまの文を比べる。(見直す理由, 番号だけが動いた根拠)。"""
    reasons, moved = [], []
    for basis in decision.basis:
        law = version.law(basis.law)
        try:
            now = law.digest(basis.at)
        except LawTextError:
            now = None
        if now == basis.digest:
            continue
        elsewhere = law.find(basis.digest)
        if elsewhere is not None:
            moved.append(f"{basis.law} {basis.at} → {elsewhere}")
        else:
            gone = "が無くなった" if now is None else "が変わった"
            reasons.append(f"{basis.law} {basis.at}（{basis.role}）{gone}")
    source = decision.source
    if source.digest is not None:
        now = {at: digest(answer) for at, answer in sources.get(source.kind, {}).items()}
        elsewhere = next((at for at, value in now.items() if value == source.digest), None)
        if now.get(source.at) == source.digest:
            pass
        elif elsewhere is not None:
            moved.append(f"{source.title} {source.at} → {elsewhere}")
        else:
            reasons.append(f"{source.title} {source.at} の答えが{'変わった' if source.at in now else '無くなった'}")
    return reasons, moved
