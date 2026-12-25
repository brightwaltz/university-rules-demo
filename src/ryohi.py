"""国内出張の宿泊（regulations/ryohi/）：場面を規則の事実にし、決めを当てて、金額か「だれに何を聞くか」を返す。

場面は、語彙（vocabulary.yaml）の項目だけで書く。書かなかった項目は、既定の値か「不明」とみなす。
別表の額は、条文の写し（versions/）から作る。規則には額を書かない。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

import yaml

from src.decisions import Asked, Decision, DecisionBook, load_decisions
from src.horn import Program, parse_goal
from src.law_text import Version, load_versions, yen

FOLDER = Path(__file__).resolve().parent.parent / "regulations" / "ryohi"
UNKNOWN = "不明"
TRIP = "t"
GRADES = ("minister", "designated", "general")  # 別表第二の列の順
GOALS = ("total", "lodging_total", "allowance_total")
FAR_FUTURE = 99999999
# 分からない入力の先を見通すための試しの値（結論には使わない）
SAMPLES = {"yen": (0, 9999999), "date": (20261001,), "pref": ("東京都",)}
LOOKAHEAD = 600  # 見通しの場合分けの上限（泊数で割る）。何泊もの出張で額が分からないと、組み合わせが増えすぎる


# 規則が見ていない扱い（lodging.pl の unseen）。当てはまるときは、額に注記を付ける
NOT_LOOKED_AT = {
    "reduction": "自己都合で基準額を超えたときは、通常必要としない部分を減額して支給することもある（公式FAQ 第5の5(10)）。その減額は見ていない",
    "package_agreed": "パック商品で上限を超えた分を、財務大臣との協議（旅費法8条2項）で支給する場合は見ていない",
}


class ScenarioError(ValueError):
    """場面の書き方が語彙に合わないことを示す。"""


@dataclass(frozen=True)
class Field:
    name: str
    scope: str  # trip か night
    owner: str
    ask: str
    input: tuple  # 規則の入力の名前と、鍵に足す項
    type: str = ""  # date / yen / pref。候補があるときは空
    choices: tuple = ()  # (値, 説明) の組の値だけ
    labels: tuple = ()
    default: Any = UNKNOWN


@dataclass(frozen=True)
class Vocabulary:
    owners: dict[str, str]
    fields: tuple
    readings: dict[str, str]


@dataclass(frozen=True)
class Ask:
    """聞くこと1つ。``night`` は何泊目か（出張全体のことなら None）。"""

    input: str
    owner: str
    owner_label: str
    text: str
    why: str
    choices: tuple
    night: int | None


@dataclass(frozen=True)
class Verdict:
    """``status`` が true なら ``amount``、pending なら ``questions`` と、ありうる額 ``possible``。"""

    status: str
    amount: int | None
    questions: tuple  # いま聞くこと
    followups: tuple  # 答えしだいで、その次に聞くこと
    possible: tuple
    grounds: tuple  # この額に要る決め（Decision）
    notes: tuple


# --- 語彙と場面 ------------------------------------------------------------------


def load_vocabulary(path: Path = FOLDER / "vocabulary.yaml") -> Vocabulary:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    fields = []
    for scope in ("trip", "night"):
        for name, item in raw[scope].items():
            choices = item.get("choices", {})
            fields.append(Field(
                name, scope, item["owner"], item["ask"], tuple(item.get("input", [name])), item.get("type", ""),
                tuple(choices), tuple(choices.values()), item.get("default", UNKNOWN)))
    return Vocabulary(raw["owners"], tuple(fields), raw["readings"])


def _value(field: Field, raw: Any, prefs: tuple) -> Any:
    """場面に書かれた値を、規則の値にする。日付は8桁の数。"""
    if isinstance(raw, bool):  # YAML では引用符の無い yes / no が真偽値になる
        raw = "yes" if raw else "no"
    if field.choices:
        if raw not in field.choices:
            raise ScenarioError(f"{field.name} の値は {' / '.join((*field.choices, UNKNOWN))} です（{raw}）")
        return raw
    if field.type == "date":
        if raw == field.default:
            return raw
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(raw)):
            raise ScenarioError(f"{field.name} は 2026-10-01 の形で書きます（{raw}）")
        return int(str(raw).replace("-", ""))
    if field.type == "yen":
        if not isinstance(raw, int) or raw < 0:
            raise ScenarioError(f"{field.name} は 0 以上の円で書きます（{raw}）")
        return raw
    if raw not in prefs:
        raise ScenarioError(f"{field.name} は都道府県の名前で書きます（{raw}）")
    return raw


def to_facts(vocabulary: Vocabulary, scenario: dict[str, Any], prefs: tuple = ()) -> list[tuple[str, tuple]]:
    """場面を規則の事実にする。「不明」の項目は事実にしない（規則はそれを待つ）。"""
    prefs = prefs or tuple(_prefs(load_versions(FOLDER / "versions")[-1]))
    nights = scenario.get("nights") or []
    if not nights:
        raise ScenarioError("nights が空です")
    facts: list[tuple[str, tuple]] = [("trip", (TRIP,))]

    def add(scope: str, item: dict[str, Any], key: tuple) -> None:
        fields = [field for field in vocabulary.fields if field.scope == scope]
        unknown = set(item) - {field.name for field in fields} - {"nights"}
        if unknown:
            raise ScenarioError(f"知らない項目です: {', '.join(sorted(unknown))}")
        for field in fields:
            raw = item.get(field.name, field.default)
            if raw == UNKNOWN:
                continue
            name, *rest = field.input
            place = rest if name.startswith("reading_") else [*key, *rest]
            facts.append((name, (*place, _value(field, raw, prefs))))

    add("trip", scenario, (TRIP,))
    share = scenario.get("total_room")
    if isinstance(share, int):
        share //= sum(item.get("place") in ("hotel", "monthly") for item in nights) or 1
    for number, item in enumerate(nights, start=1):
        facts.append(("night", (TRIP, number)))
        add("night", item, (TRIP, number))
        for limit, label in ((item.get("room"), "room"), (share, "1泊あたりの total_room")):
            if isinstance(item.get("meal_price"), int) and isinstance(limit, int) and item["meal_price"] > limit:
                raise ScenarioError(f"{number}泊目：meal_price が {label} より大きい")
    dates = [args[-1] for name, args in facts if name == "night_date"]
    if dates != sorted(set(dates)):
        raise ScenarioError("nights は日付の順に、1日1つずつ書きます")
    return facts


# --- 別表の額 -------------------------------------------------------------------


def _prefs(version: Version) -> dict[str, tuple]:
    """都道府県 → 区分ごとの宿泊費基準額（別表第二の本邦の行）。"""
    rows = version.law("支給規程").tables["別表第二（本邦）"]
    return {row[0]: tuple(yen(cell) for cell in row[1:]) for row in rows if len(row) == 4 and row[0]}


def _daily(version: Version) -> int:
    [amount] = [yen(row[1]) for row in version.law("支給規程").tables["別表第三（本邦）"] if row[0] == "全ての地"]
    return amount


class Lodging:
    """宿泊の規則・決め・条文の写し・公式FAQ の一式。

    決めは、その旅行に当てはまる版の条文と、渡した時点の公式FAQ に照らして、使えるかを決める。
    """

    def __init__(self, decisions: list[Decision] | None = None, faq: str = "2026-11", folder: Path = FOLDER):
        self.vocabulary = load_vocabulary(folder / "vocabulary.yaml")
        self.program = Program.parse((folder / "lodging.pl").read_text(encoding="utf-8"))
        self.program.check()
        self.versions = load_versions(folder / "versions")
        self.decisions = load_decisions(folder / "decisions.yaml") if decisions is None else decisions
        answers = json.loads((folder / "faq" / f"{faq}.json").read_text(encoding="utf-8"))["answers"]
        self.sources = {"faq": {at: item["answer"] for at, item in answers.items()}}
        self._tables = {version.name: (_prefs(version), _daily(version)) for version in self.versions}

    @cached_property
    def books(self) -> dict[str, DecisionBook]:
        """版の名前 → その版の条文の上で決めを使うもの。"""
        return {v.name: DecisionBook(self.decisions, self.program, v, self.sources) for v in self.versions}

    @property
    def prefs(self) -> tuple:
        return tuple(self._tables[self.versions[-1].name][0])

    def base_amount(self, version: str, pref: str, grade: str) -> int:
        return self._tables[version][0][pref][GRADES.index(grade)]

    def daily_amount(self, version: str) -> int:
        return self._tables[version][1]

    def table_facts(self, prefs: set[str]) -> list[tuple[str, tuple]]:
        """額の表を事実にする（使う都道府県の分だけ）。"""
        starts = [int(version.from_date.replace("-", "")) for version in self.versions]
        facts: list[tuple[str, tuple]] = []
        for version, start, until in zip(self.versions, starts, [*starts[1:], FAR_FUTURE]):
            facts.append(("rate_period", (version.name, start, until)))
            facts.append(("daily_amount", (version.name, self.daily_amount(version.name))))
            facts += [
                ("base_amount", (version.name, pref, grade, self.base_amount(version.name, pref, grade)))
                for pref in sorted(prefs) for grade in GRADES]
        return facts

    def facts(self, scenario: dict[str, Any]) -> list[tuple[str, tuple]]:
        facts = to_facts(self.vocabulary, scenario, self.prefs)
        prefs = {args[-1] for name, args in facts if name in ("pref", "duty_pref")}
        return [*facts, *self.table_facts(prefs | set(SAMPLES["pref"]))]

    def version_for(self, facts: list[tuple[str, tuple]]) -> Version:
        """旅行命令（変更したなら変更）の日に当てはまる版。日が分からなければ、施行済みの最新の版。"""
        days = [args[-1] for name, args in facts if name in ("ordered_on", "changed_on") and args[-1] != "none"]
        if not days:
            return [version for version in self.versions if not version.draft][-1]
        for version in reversed(self.versions):
            if int(version.from_date.replace("-", "")) <= max(days):
                return version
        raise ScenarioError(f"{self.versions[0].from_date} より前の旅行命令は扱いません（旧い旅費制度）")

    def judge(self, scenario: dict[str, Any], goal: str = "total") -> Verdict:
        facts = self.facts(scenario)
        version = self.version_for(facts)
        ordered = next((str(args[-1]) for name, args in facts if name == "ordered_on"), version.from_date.replace("-", ""))
        on = f"{ordered[:4]}-{ordered[4:6]}-{ordered[6:]}"
        samples = {
            field.input[0]: tuple(dict.fromkeys((*SAMPLES[field.type], *(() if field.default == UNKNOWN else (field.default,)))))
            for field in self.vocabulary.fields if field.type}
        result = self.books[version.name].judge(
            facts, parse_goal(f"{goal}({TRIP}, X)"), on, samples, LOOKAHEAD // len(scenario["nights"]))
        if result.status == "false":
            raise ScenarioError("この場面には、額を1つに決める規則がありません")
        amounts = sorted({solution["X"] for case in result.possible for solution in case})
        notes = [result.note] if result.note else []
        if result.status == "true" and goal != "allowance_total":
            unseen = self.books[version.name].judge(facts, parse_goal(f"unseen({TRIP}, X)"), on)
            notes += [NOT_LOOKED_AT[solution["X"]] for solution in unseen.solutions]
        if version.draft:
            notes.append(f"{version.from_date} に施行する予定の改正案の額を使った")
        return Verdict(
            result.status,
            result.solutions[0]["X"] if result.status == "true" else None,
            tuple(self._ask(question) for question in result.questions),
            tuple(self._ask(question) for question in result.followups),
            tuple(amounts),
            tuple(decision for decision in self.decisions if decision.id in result.grounds),
            tuple(notes),
        )

    def _ask(self, question: Asked) -> Ask:
        """規則の問いを、語彙の言葉に直す。"""
        atom = parse_goal(question.goal)
        name, key = atom.predicate, atom.args[:-1]
        reading = name.startswith("reading_")
        night = key[1] if not reading and len(key) > 1 else None
        rest = key if reading else key[2:]
        field = next((f for f in self.vocabulary.fields if f.input == (name, *rest)), None)
        label = self.vocabulary.owners[question.owner]
        if field is not None and field.owner == question.owner:
            why = question.why if reading else "まだ分からない"
            return Ask(field.name, question.owner, label, field.ask, why, tuple(zip(field.choices, field.labels)), night)
        choices = tuple((choice, "") for choice in question.choices)
        text = question.text or self.vocabulary.readings[name]
        return Ask(name, question.owner, label, text, question.why, choices, night)
