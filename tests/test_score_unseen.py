"""採点（scripts/score_unseen.py）の数え方の検査。"""

import json

import pytest
import yaml

from scripts.score_unseen import _normal, by_rules, main, made_with, outcome
from src.ryohi import FOLDER, Lodging

NIGHT = {"date": "2026-10-05", "place": "hotel", "pref": "福岡県", "duty_pref": "福岡県", "room": 9000}
SCENES = [
    {"id": "a", "category": "common", "scene": {"ordered_on": "2026-10-01", "grade": "general", "nights": [NIGHT]}},
    {"id": "b", "category": "wait", "scene": {
        "ordered_on": "2026-10-01", "grade": "general", "nights": [{"date": "2026-10-05", "place": "friend_home"}]}},
]
GOLD = [
    {"id": "a", "lodging_total": 9000, "allowance_total": 2400, "asks": []},
    {"id": "b", "lodging_total": 0, "allowance_total": None, "asks": [{"owner": "mof", "item": "reading"}]},
]


def answer(lodging, allowance, *asks):
    return {"lodging_total": lodging, "allowance_total": allowance, "asks": list(asks)}


@pytest.mark.parametrize("given, gold, expected", [
    (answer(9000, 2400), answer(9000, 2400), "合った"),
    (answer(9000, 1600), answer(9000, 2400), "言い切って間違えた"),
    (answer(9800, 1600), answer(9000, 2400), "言い切って間違えた"),  # 合計だけ合っても正解にしない
    (answer(9000, 2400), answer(None, None, ("mof", "reading")), "言い切って間違えた"),
    (answer(9000, None, ("mof", "reading")), answer(9000, 2400), "よけいに待った"),
    (answer(None, None, ("mof", "reading"), ("traveller", "room")), answer(None, None, ("mof", "reading")), "正しく待った"),
    (answer(None, 1600, ("mof", "reading")), answer(None, 2400, ("mof", "reading")), "言い切って間違えた"),  # 決まるほうの額が違う
    (answer(None, 2400, ("mof", "reading")), answer(None, None, ("mof", "reading")), "言い切って間違えた"),
    (answer(None, None, ("mof", "reading")), answer(None, 2400, ("mof", "reading")), "よけいに待った"),
    (answer(None, None, ("traveller", "reading")), answer(None, None, ("mof", "reading")), "聞くことが抜けた"),
])
def test_how_an_answer_is_counted(given, gold, expected):
    assert outcome(given, gold) == expected


def test_scoring_needs_frozen_files_and_reports_every_comparison(tmp_path, capsys):
    (tmp_path / "scenes.yaml").write_text(yaml.safe_dump(SCENES, allow_unicode=True), encoding="utf-8")
    (tmp_path / "gold.yaml").write_text(yaml.safe_dump(GOLD, allow_unicode=True), encoding="utf-8")
    with pytest.raises(SystemExit, match="まだ固めていません"):
        main([str(tmp_path)])
    main([str(tmp_path), "--freeze"])
    assert main([str(tmp_path)]) == 0
    shown = capsys.readouterr().out
    assert "## 規則と決め" in shown and "## 決めを外した規則" in shown and "## 払った額に手当を足すだけ" in shown
    assert "合わなかった場面（規則と決め）：0件" in shown
    (tmp_path / "gold.yaml").write_text(yaml.safe_dump(GOLD[::-1], allow_unicode=True), encoding="utf-8")
    with pytest.raises(SystemExit, match="固めた後に変わっています"):
        main([str(tmp_path)])


def test_a_decision_used_and_a_question_open_are_kept_for_the_reader():
    lodging, home = Lodging(), {**SCENES[1]["scene"], "nights": [{"date": "2026-10-05", "place": "family_home"}]}
    answer, shown = by_rules(lodging, home)
    assert (answer, shown["grounds"]) == ({"lodging_total": 0, "allowance_total": 0, "asks": []}, ["ryohi-family-home"])
    answer, shown = by_rules(lodging, SCENES[1]["scene"])
    [(owner, _text, night)] = shown["ask"]["now"]
    assert (answer["asks"], owner, night, shown["ask"]["later"]) == ([("mof", "reading")], "旅費制度の所管（財務省）", None, [])


@pytest.mark.parametrize("part", range(4))
def test_the_first_exam_still_scores_the_same(part):
    """固めた100場面のうち20件を、いまの規則で判定し直す。全件は scripts/score_unseen.py で採点し直す。"""
    exam, lodging = FOLDER / "exam" / "2026-12-24-1", Lodging()
    scenes, gold = [yaml.safe_load((exam / name).read_text(encoding="utf-8")) for name in ("scenes.yaml", "gold.yaml")]
    for scene, right in list(zip(scenes, gold))[::5][part::4]:
        assert scene["id"] == right["id"]
        assert outcome(by_rules(lodging, scene["scene"])[0], _normal(right)) in ("合った", "正しく待った"), scene["id"]


def test_the_note_on_an_amount_is_kept_for_the_reader():
    scene = {"ordered_on": "2027-05-06", "grade": "general", "nights": [{"date": "2027-05-10", "place": "own_home"}]}
    _answer, shown = by_rules(Lodging(), scene)
    assert shown["notes"] == ["2027-04-01 に施行する予定の改正案の額を使った"]


def test_the_result_was_made_with_the_present_rules():
    """規則・決め・条文・公式FAQ・処理系のどれかを変えたら、scripts/score_unseen.py で採点し直す。"""
    result = json.loads((FOLDER / "exam" / "2026-12-24-1" / "result.json").read_text(encoding="utf-8"))
    assert result["made_with"] == made_with()
