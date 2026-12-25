"""条文か公式FAQ が変わったとき、見直す決めだけが戻ることの検査。本物の改正と、文をわざと変えた写しの両方で試す。"""

import dataclasses
import json

import pytest

from src.decisions import DecisionBook
from src.law_text import digest
from src.ryohi import FOLDER, Lodging

LODGING = Lodging()
NOW = next(version for version in LODGING.versions if version.name == "2026-04-01")
PROVISIONS = sorted({(basis.law, basis.at) for d in LODGING.decisions for basis in d.basis})
ANSWERS = sorted({d.source.at for d in LODGING.decisions})


def faq(name):
    return json.loads((FOLDER / "faq" / f"{name}.json").read_text(encoding="utf-8"))["answers"]


def altered(text):
    """真ん中の1字だけを別の字にした文。"""
    middle = len(text) // 2
    return text[:middle] + ("乙" if text[middle] != "乙" else "丙") + text[middle + 1:]


def book(version=NOW, sources=LODGING.sources, decisions=LODGING.decisions):
    return DecisionBook(decisions, LODGING.program, version, sources)


def with_law(name, **changes):
    law = dataclasses.replace(NOW.laws[name], **changes)
    return dataclasses.replace(NOW, laws={**NOW.laws, name: law})


# --- 本物の改正 -----------------------------------------------------------------


@pytest.mark.parametrize("version", LODGING.versions, ids=lambda v: v.name)
def test_no_decision_goes_back_for_the_real_amendments(version):
    """2026年4月の改正と2027年4月の案で変わったのは額だけで、読みを決めた文は変わっていない。"""
    found = book(version)
    assert (found.reviews, found.moved) == ({}, {})


def recorded_against(old):
    """古い版の公式FAQ を見て写したことにした決め（そのとき答えがあったものだけ）。"""
    numbers = {item["question"]: at for at, item in old.items()}
    now = faq("2026-11")
    decisions = []
    for decision in LODGING.decisions:
        at = numbers.get(now[decision.source.at]["question"])
        if at is not None and decision.decided_on <= "2026-03":
            source = dataclasses.replace(decision.source, at=at, digest=digest(old[at]["answer"]))
            decisions.append(dataclasses.replace(decision, source=source))
    return decisions


@pytest.mark.parametrize("old", ["2025-06", "2026-03"])
def test_the_real_change_of_the_faq_sends_back_the_answers_that_were_rewritten(old):
    """2026年11月版で答えの文が変わったのは3問。中身が変わったのは食事代の1問で、残る2問は、ただし書が別の問いへ移った。"""
    decisions = recorded_against(faq(old))
    found = book(decisions=decisions)
    assert len(decisions) == 12
    assert set(found.reviews) == {
        "ryohi-meal-unavoidable-priced", "ryohi-meal-unavoidable-unpriced",  # 中身も変わった
        "ryohi-tax", "ryohi-amenity",  # 文だけが変わった
    }
    assert {"ryohi-span", "ryohi-monthly"} <= set(found.moved)  # 番号だけが動いた
    assert not set(found.moved) & set(found.reviews)


def test_nothing_goes_back_between_versions_that_only_renumbered():
    """2025年6月版から2026年3月版では、宿泊に関わる答えは番号しか変わっていない。"""
    found = book(decisions=recorded_against(faq("2025-06")), sources={
        "faq": {at: item["answer"] for at, item in faq("2026-03").items()}})
    assert found.reviews == {}
    assert set(found.moved) == {"ryohi-free-meal", "ryohi-uneaten-meal", "ryohi-family-home"}


# --- 文を1か所ずつ変えた写し ---------------------------------------------------------


@pytest.mark.parametrize("name, at", PROVISIONS)
def test_one_altered_character_sends_back_exactly_the_decisions_that_cite_it(name, at):
    law = NOW.laws[name]
    if at in law.provisions:
        version = with_law(name, provisions={**law.provisions, at: altered(law.provisions[at])})
    else:
        [first, *rest] = law.tables[at]
        version = with_law(name, tables={**law.tables, at: [[altered(first[0]), *first[1:]], *rest]})
    citing = {d.id for d in LODGING.decisions if (name, at) in {(b.law, b.at) for b in d.basis}}
    assert set(book(version).reviews) == citing != set()


@pytest.mark.parametrize("at", ANSWERS)
def test_one_altered_answer_sends_back_exactly_the_decisions_taken_from_it(at):
    answers = LODGING.sources["faq"]
    found = book(sources={"faq": {**answers, at: altered(answers[at])}})
    assert set(found.reviews) == {d.id for d in LODGING.decisions if d.source.at == at} != set()


def test_texts_no_decision_cites_send_nothing_back():
    """根拠にしていない条・答え・別表の額を全部変えても、1件も戻らない。"""
    laws = {}
    for name, law in NOW.laws.items():
        provisions = {at: text if (name, at) in PROVISIONS else altered(text) for at, text in law.provisions.items()}
        tables = {at: [[cell.replace("〇〇〇円", "五〇〇円") for cell in row] for row in rows] for at, rows in law.tables.items()}
        laws[name] = dataclasses.replace(law, provisions=provisions, tables=tables)
    answers = {at: text if at in ANSWERS else altered(text) for at, text in LODGING.sources["faq"].items()}
    found = book(dataclasses.replace(NOW, laws=laws), {"faq": answers})
    assert (found.reviews, found.moved) == ({}, {})


def test_a_decision_under_review_stops_answering_and_names_the_reason():
    """実家の決めの根拠が変わると、実家の夜だけが所管への問いに戻る。"""
    law = NOW.laws["支給規程"]
    changed = Lodging()
    changed.books["2026-04-01"] = book(
        with_law("支給規程", provisions={**law.provisions, "第14条第4項": altered(law.provisions["第14条第4項"])}))
    trip = {"ordered_on": "2026-10-01", "grade": "general", "nights": [{"date": "2026-10-05", "place": "family_home"}]}
    verdict = changed.judge(trip)
    [question] = verdict.questions
    assert (verdict.status, verdict.possible) == ("pending", (0, 2400))
    assert (question.owner, question.input) == ("mof", "reading_home")
    assert question.why == "見直し待ち：支給規程 第14条第4項（決めた文）が変わった"
    hotel = {"date": "2026-10-05", "place": "hotel", "pref": "福岡県", "duty_pref": "福岡県", "room": 9000}
    assert changed.judge({**trip, "nights": [hotel]}).amount == LODGING.judge({**trip, "nights": [hotel]}).amount


@pytest.mark.parametrize("at, given, night", [
    ("第5の5(9)", {"monthly_ok": "yes"}, {"place": "monthly"}),
    ("第5の5(4)", {"early_other_ok": "yes"}, {"place": "hotel", "early_purpose": "other", "early_fee": 1000}),
])
def test_an_answer_from_the_delegate_is_not_used_while_the_delegation_is_under_review(at, given, night):
    lodging = Lodging()
    scene = {"ordered_on": "2026-10-01", "grade": "general", **given, "nights": [
        {"date": "2026-10-05", "pref": "福岡県", "duty_pref": "福岡県", "room": 9000, **night}]}
    assert lodging.judge(scene, "lodging_total").status == "true"
    faq = lodging.sources["faq"]
    lodging.books["2026-04-01"] = book(sources={"faq": {**faq, at: altered(faq[at])}})
    verdict = lodging.judge(scene, "lodging_total")
    assert verdict.status == "pending"
    [question] = verdict.questions
    assert question.owner == "mof" and question.why.startswith("見直し待ち")
