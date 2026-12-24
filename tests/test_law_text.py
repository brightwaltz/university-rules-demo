"""法令の写し（src/law_text.py）と、API の答えからの変換（scripts/fetch_law.py）の検査。"""

import json
from pathlib import Path

import pytest

from scripts.fetch_law import convert
from src.law_text import LawText, LawTextError, digest, load_version, load_versions, yen

VERSIONS = Path(__file__).resolve().parent.parent / "regulations" / "ryohi" / "versions"
TABLE = [["区分", "宿泊手当"], ["全ての地", "二、四〇〇円"]]


def node(tag, *children, **attr):
    return {"tag": tag, "attr": attr, "children": list(children)}


def paragraph(number, text):
    return node("Paragraph", node("ParagraphNum", number), node("ParagraphSentence", node("Sentence", text)))


SMALL = {
    "law_info": {"law_num": "昭和二十五年大蔵省令第四十五号"},
    "revision_info": {
        "law_title": "旅費支給規程", "law_revision_id": "R1", "amendment_law_num": "令和八年財務省令第三号"},
    "law_full_text": node(
        "Law",
        node("MainProvision", node("Article", node("ArticleCaption", "（宿泊手当）"), node("ArticleTitle", "第十四条の二"),
             paragraph("", node("Ruby", "宿", node("Rt", "しゆく")) ), paragraph("２", "手当は、　一夜の額とする。"), Num="14_2")),
        node("SupplProvision", node("Article", paragraph("", "古い附則"), Num="1"), AmendLawNum="令和六年一二月二〇日財務省令第七〇号"),
        node("SupplProvision", node("Article", paragraph("", "新しい附則"), Num="1"), AmendLawNum="令和八年二月二六日財務省令第三号"),
        node("AppdxTable", node("AppdxTableTitle", "別表第三"),
             node("TableStruct", node("TableStructTitle", "一　本邦"),
                  node("Table", node("TableRow", node("TableColumn", "全ての地"), node("TableColumn", "二、四〇〇円"))),
                  node("Remarks", "備考　略"))),
        node("AppdxTable", node("AppdxTableTitle", "別表第四"), node("TableStruct")),
    ),
}


def test_the_api_answer_becomes_paragraphs_latest_supplement_and_split_tables():
    law = convert(SMALL, ["別表第三"])
    assert law["provisions"] == {
        "第14条の2第1項": "宿", "第14条の2第2項": "手当は、一夜の額とする。", "附則第1条第1項": "新しい附則"}
    assert law["tables"] == {"別表第三（本邦）": [["全ての地", "二、四〇〇円"], ["備考略"]]}


def test_the_fingerprint_ignores_spacing_and_width_but_not_characters():
    assert digest("第１４条 の\n額") == digest("第14条の額")
    assert digest("第14条の額") != digest("第15条の額")


def test_the_fingerprint_of_a_table_ignores_amounts_only():
    def table(rows):
        return LawText("規程", {}, {"別表": rows}).digest("別表")

    assert table(TABLE) == table([TABLE[0], ["全ての地", "三、〇〇〇円"]])
    assert table(TABLE) != table([TABLE[0], ["甲地方", "二、四〇〇円"]])
    assert table(TABLE) != table([*TABLE, ["乙地方", "二、〇〇〇円"]])


def test_amounts_are_read_and_other_cells_are_refused():
    assert (yen("一五、〇〇〇円"), yen("九、〇〇〇円")) == (15000, 9000)
    with pytest.raises(LawTextError, match="額として読めません"):
        yen("［略］")


def test_a_missing_provision_is_an_error_and_a_moved_one_is_found():
    law = LawText("規程", {"第2条第1項": "甲"}, {})
    with pytest.raises(LawTextError, match="規程に 第1条第1項 がありません"):
        law.text("第1条第1項")
    assert (law.find(digest("甲")), law.find(digest("乙"))) == ("第2条第1項", None)


def test_a_draft_is_laid_over_its_base(tmp_path):
    def write(name, meta, provisions):
        (tmp_path / name).mkdir()
        (tmp_path / name / "version.json").write_text(json.dumps({"laws": {"規程": "k.json"}, **meta}), encoding="utf-8")
        (tmp_path / name / "k.json").write_text(
            json.dumps({"title": "規程", "provisions": provisions, "tables": {}}), encoding="utf-8")

    write("now", {"from": "2026-04-01"}, {"第1条第1項": "甲", "第2条第1項": "乙"})
    write("draft", {"from": "2027-04-01", "draft": True, "base": "now"}, {"第2条第1項": "丙"})
    draft = load_version(tmp_path / "draft")
    assert draft.law("規程").provisions == {"第1条第1項": "甲", "第2条第1項": "丙"}
    assert load_version(tmp_path / "now").law("規程").provisions["第2条第1項"] == "乙"
    assert [version.name for version in load_versions(tmp_path)] == ["now", "draft"]


# --- リポジトリに置いた写し -----------------------------------------------------


def test_the_three_versions_hold_what_the_lodging_rules_cite():
    versions = load_versions(VERSIONS)
    assert [(v.name, v.draft) for v in versions] == [
        ("2025-04-01", False), ("2026-04-01", False), ("2027-04-01-draft", True)]
    for version in versions:
        for at in ("第9条第1項", "第10条第1項", "第11条第1項", "第21条第2項"):
            assert version.law("施行令").text(at)
        for at in ("第13条第1項", "第13条第2項", "第14条第1項", "第14条第2項", "第14条第3項", "第14条第4項"):
            assert version.law("支給規程").text(at)


def test_between_versions_only_amounts_and_supplements_changed_for_domestic_lodging():
    """本物の改正では、国内の宿泊に関わる文は1つも変わっていない（変わったのは額だけ）。"""
    versions = [version.law("支給規程") for version in load_versions(VERSIONS)]
    for before, after in zip(versions, versions[1:]):
        for at in ("第13条第1項", "第13条第2項", *(f"第14条第{n}項" for n in (1, 2, 3, 4)), "別表第二（本邦）", "別表第三（本邦）"):
            assert before.digest(at) == after.digest(at), at
        assert before.tables["別表第二（本邦）"] != after.tables["別表第二（本邦）"]
