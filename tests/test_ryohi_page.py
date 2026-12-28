"""宿泊の決めのページ（docs/ryohi.html）が、採点の結果のとおりに描かれることを確かめる。"""

import dataclasses
import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from scripts.sync_docs_data import cited, decision_labels, ryohi_block
from src.law_text import digest
from src.ryohi import FOLDER, Lodging

ROOT = Path(__file__).resolve().parents[1]
EXAM = FOLDER / "exam" / "2026-12-24-1"
RESULT = json.loads((EXAM / "result.json").read_text(encoding="utf-8"))["rows"]
RIGHT = ("合った", "正しく待った")


@pytest.fixture(scope="module")
def page():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js がありません")
    command = [node, ROOT / "tests" / "js" / "check_ryohi_render.mjs", ROOT / "docs" / "ryohi.html"]
    return json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)


def test_the_table_counts_what_the_scoring_counted(page):
    rows = re.findall(r'<tr><th scope="row">(.*?)</th>(.*?)</tr>', page["score"])
    assert [name for name, _cells in rows] == list(RESULT[0]["outcomes"])
    for name, cells in rows:
        right = Counter(row["category"] for row in RESULT if row["outcomes"][name] in RIGHT)
        wrong = sum(row["outcomes"][name] == "言い切って間違えた" for row in RESULT)
        assert [int(n) for n in re.findall(r"<td>(\d+)</td>", cells)] == [
            *(right[category] for category in ("common", "decision", "over", "wait")), wrong]


def test_every_scene_shows_the_amounts_of_the_rules(page):
    cards = dict(re.findall(r'<details class="scene" id="(\w+)"><summary>.*?<b>(.*?)</b>', page["scenes"]))
    assert len(cards) == len(RESULT) == 100
    for row in RESULT:
        amounts = [row["answers"]["規則と決め"][goal] for goal in ("lodging_total", "allowance_total")]
        lodging, allowance = ["まだ決めない" if amount is None else f"{amount:,}円" for amount in amounts]
        assert cards[row["id"]] == f"宿泊費 {lodging}、宿泊手当 {allowance}"


def test_the_filters_pick_the_scenes(page):
    def shown(html):
        return re.findall(r'<details class="scene" id="(\w+)">', html)

    assert shown(page["waiting"]) == [row["id"] for row in RESULT if row["category"] == "wait"]
    assert page["waiting"].count("<dt>いま聞くこと</dt>") == len(shown(page["waiting"]))
    assert shown(page["home"]) == [row["id"] for row in RESULT if "ryohi-family-home" in row["shown"]["grounds"]] != []


def test_every_decision_is_listed_with_its_grounds(page):
    for decision in Lodging().decisions:
        [row] = [row for row in re.findall(r"<tr><td>.*?</tr>", page["decisions"]) if f"<td>{decision.question}</td>" in row]
        assert f"{decision.source.title} {decision.source.at}" in row
        assert all(f"{basis.law} {basis.at}" in row for basis in decision.basis)


def test_the_page_carries_the_words_behind_each_decision():
    lodging = Lodging()
    now = [version for version in lodging.versions if not version.draft][-1]
    block = json.loads(ryohi_block())
    embedded = {item["id"]: item for item in block["decisions"]}
    for decision in lodging.decisions:
        item = embedded[decision.id]
        assert digest(item["faq"]["answer"]) == digest(lodging.sources["faq"][decision.source.at])
        assert item["basis"] == [f"{basis.law} {basis.at}" for basis in decision.basis]
    for name, text in block["laws"].items():
        law, at = name.split()
        if law == "公式FAQ":
            assert digest(text) == digest(lodging.sources["faq"][at])
        else:
            assert text == "" if at.startswith("別表") else now.law(law).digest(at) == digest(text)
    assert set(block["laws"]) == {name for item in embedded.values() for name in item["basis"]} | {
        name for scene in block["scenes"] for name in scene["cites"]
    }


def test_the_articles_in_a_reason_are_read_with_their_law():
    assert cited("令10条・21条2項: Bmin(支払32000)＝宿泊費32,000") == ["施行令 第10条第1項", "施行令 第21条第2項"]
    assert cited("規程14条3項・附則2条・別表第二・令21条2項: A石川県") == ["支給規程 第14条第3項", "施行令 第21条第2項"]
    assert cited("FAQ5(9) マンスリーは命令権者の判断が要る") == ["公式FAQ 第5の5(9)"]
    assert cited("FAQ3(2) 必要と認めた休日泊も支給") == ["旅費法 第6条第1項"]


def test_every_scene_without_a_decision_shows_what_it_rests_on():
    """公式FAQの第3は手元の写しに無いので、それだけを引く場面では、同じ論点の場面の理由が並べて引く条文を出す。"""
    bare = {scene["id"] for scene in json.loads(ryohi_block())["scenes"] if not scene["grounds"] and not scene["cites"]}
    assert not bare


def test_the_nightly_limits_match_those_the_other_checker_read_from_the_table():
    """上限の額は規則の表から出す。正解を作った係が条文だけを見て書いた理由の「上限N」と、同じ額になる。"""
    compared = 0
    for scene in json.loads(ryohi_block())["scenes"]:
        read = re.findall(r"[AB](\w+?[都道府県])上限(\d{4,}):", scene["why"])
        assert set(read) <= {(limit["pref"], str(limit["amount"])) for limit in scene["limits"]}, scene["id"]
        compared += len(read)
    assert compared > 50


def test_a_note_is_readable_without_opening_the_scene(page):
    for row in RESULT:
        [summary] = re.findall(rf'<details class="scene" id="{row["id"]}"><summary>(.*?)</summary>', page["scenes"])
        assert re.findall(r"<small>注：(.*?)</small>", summary) == row["shown"]["notes"]
    drafts = [row for row in RESULT if any("改正案" in note for note in row["shown"]["notes"])]
    assert len(drafts) == 15


def test_a_result_made_with_other_rules_is_not_published(tmp_path):
    for name in ("scenes.yaml", "gold.yaml"):
        shutil.copy(EXAM / name, tmp_path)
    old = json.loads((EXAM / "result.json").read_text(encoding="utf-8"))
    (tmp_path / "result.json").write_text(json.dumps({**old, "made_with": "0" * 64}), encoding="utf-8")
    with pytest.raises(SystemExit, match="採点し直してください"):
        ryohi_block(tmp_path)


def test_a_decision_not_in_force_is_shown_as_such():
    lodging = Lodging()
    first, second, *_rest = lodging.decisions
    waiting = dataclasses.replace(first, decided="waiting", asked_on="2026-12-01")
    stale = dataclasses.replace(second, source=dataclasses.replace(second.source, digest=digest("別の答え")))
    labels = decision_labels(Lodging(decisions=[waiting, stale]))
    assert labels[first.id] == "2026-12-01 に聞いて、答えを待っている"
    assert labels[second.id].startswith("見直し待ち")
    assert decision_labels(lodging)[first.id] == dict(first.choices)[first.decided]
