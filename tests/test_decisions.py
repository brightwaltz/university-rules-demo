"""決めの記録（src/decisions.py）の検査。

割れた読みを受け持つ人が1つに決めた記録は、次のときだけ判定に使う。持ち主が決めたもので、出どころがあり、
根拠の文と出どころの文が、決めたときのまま。どれかが変わったら、その決めだけを見直し待ちに戻す。
"""

import copy
import dataclasses

import pytest
import yaml

from src.decisions import DecisionBook, DecisionError, load_decisions
from src.horn import Program, parse_goal
from src.law_text import LawText, Version, digest

RULES = """
:- input(r_home(+Rule, -Wide), office, [yes, no]).
:- input(r_tax(+Rule, -Paid), office, [yes, no]).
:- input(place(+Night, -Kind), traveller, [own_home, family_home, hotel]).
at_home(N) :- place(N, own_home).
at_home(N) :- place(N, family_home), r_home(s14_4, yes).
allowance(N, 0) :- night(N), at_home(N).
allowance(N, 2400) :- night(N), \\+ at_home(N).
tax(N, 200) :- night(N), r_tax(s9, yes).
tax(N, 0) :- night(N), r_tax(s9, no).
either(N) :- night(N), r_home(s14_4, yes).
either(N) :- night(N), r_tax(s9, yes).
"""
HOME, TAX, DEFINED = "自宅に泊まる場合は支給しない。", "宿泊に要する費用とする。", "自宅とは住所又は居所をいう。"
TABLE = [["区分", "宿泊手当（一夜につき）"], ["全ての地", "二、四〇〇円"], ["額は一夜の額とする。"]]
ANSWER = "実家も該当すると考えられます。"

GOOD = yaml.safe_load(f"""
- id: home
  question: 実家に泊まった夜も自宅に当たるか
  input: r_home
  key: [s14_4]
  choices: {{'yes': 当たる, 'no': 当たらない}}
  decided: 'yes'
  by: office
  basis:
    - {{law: 規程, at: 第14条第4項, role: 決めた文, digest: '{digest(HOME)}'}}
    - {{law: 規程, at: 第2条第1項, role: 引いている文, digest: '{digest(DEFINED)}'}}
    - {{law: 規程, at: 別表第三, role: 額の表, digest: '{digest("区分 宿泊手当（一夜につき） 全ての地 （額） 額は一夜の額とする。")}'}}
  source: {{kind: faq, title: 公式FAQ, at: 7(6), digest: '{digest(ANSWER)}'}}
  recorded_by: 転記した人
  effective_from: '2025-04-01'
- id: tax
  question: 宿泊税も宿泊費か
  input: r_tax
  key: [s9]
  choices: {{'yes': 含む, 'no': 含まない}}
  decided: 'yes'
  by: office
  basis: [{{law: 規程, at: 第9条第1項, role: 決めた文, digest: '{digest(TAX)}'}}]
  source: {{kind: person, title: 担当者の回答}}
  recorded_by: 転記した人
  effective_from: '2025-04-01'
""")
FACTS = [("night", (1,)), ("place", (1, "family_home"))]


def law(home=HOME, tax=TAX, defined=DEFINED, table=TABLE, home_at="第14条第4項"):
    provisions = {home_at: home, "第9条第1項": tax, "第2条第1項": defined}
    return Version("v", "2025-04-01", False, {"規程": LawText("規程", provisions, {"別表第三": table})})


def write(tmp_path, records):
    path = tmp_path / "decisions.yaml"
    path.write_text(yaml.safe_dump(records, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def book(tmp_path, records=GOOD, version=None, answer=ANSWER):
    program = Program.parse(RULES)
    program.check()
    return DecisionBook(load_decisions(write(tmp_path, records)), program, version or law(), {"faq": {"7(6)": answer}})


def changed(index=0, **fields):
    records = copy.deepcopy(GOOD)
    for name, value in fields.items():
        if value is None:
            del records[index][name]
        else:
            records[index][name] = value
    return records


def ask(found, goal="allowance(1, Y)", facts=FACTS, on="2026-10-01"):
    return found.judge(facts, parse_goal(goal), on)


# --- 効き目 ------------------------------------------------------------------


def test_a_decision_answers_without_asking_and_is_named_as_the_ground(tmp_path):
    verdict = ask(book(tmp_path))
    assert (verdict.status, verdict.solutions, verdict.questions) == ("true", ({"Y": 0},), ())
    assert verdict.grounds == ("home",)


def test_a_decision_that_works_through_a_negation_is_also_named(tmp_path):
    """「当たらない」と決めたので手当が出る。規則では \\+ at_home の側で効いている。"""
    verdict = ask(book(tmp_path, changed(decided="no")))
    assert (verdict.solutions, verdict.grounds) == (({"Y": 2400},), ("home",))


def test_a_decision_the_answer_does_not_need_is_not_named(tmp_path):
    verdict = ask(book(tmp_path), facts=[("night", (1,)), ("place", (1, "hotel"))])
    assert (verdict.solutions, verdict.grounds) == (({"Y": 2400},), ())


def test_when_either_of_two_decisions_is_enough_one_of_them_is_named(tmp_path):
    verdict = ask(book(tmp_path), "either(1)")
    assert (verdict.status, verdict.grounds) == ("true", ("tax",))


def test_without_the_decision_the_owner_is_asked_again(tmp_path):
    verdict = ask(book(tmp_path, GOOD[1:]))
    assert verdict.status == "pending"
    [question] = verdict.questions
    assert (question.goal, question.owner, question.why) == ("r_home(s14_4, _)", "office", "まだ決めがない")
    assert verdict.possible == (({"Y": 0},), ({"Y": 2400},))


def test_a_waiting_question_keeps_its_wording_and_the_day_it_was_asked(tmp_path):
    verdict = ask(book(tmp_path, changed(decided="waiting", asked_on="2026-12-24")))
    [question] = verdict.questions
    assert (question.text, question.owner) == ("実家に泊まった夜も自宅に当たるか", "office")
    assert question.why == "2026-12-24 に聞いて、答えを待っている"


def test_a_decision_is_not_used_before_it_takes_effect(tmp_path):
    found = book(tmp_path, changed(effective_from="2026-04-01"))
    assert ask(found, on="2026-04-01").status == "true"
    assert ask(found, on="2026-03-31").questions[0].why == "この決めは 2026-04-01 から効く"


def test_case_by_case_goes_to_whoever_decides_the_case(tmp_path):
    """「案件ごとに見る」も正式な答え。聞く相手が変わり、その1件の答えはその判定にだけ使う。"""
    found = book(tmp_path, changed(decided="per_case", ask_instead="order_authority"))
    [question] = ask(found).questions
    assert (question.owner, question.why) == ("order_authority", "案件ごとに決める")
    assert ask(found, facts=[*FACTS, ("r_home", ("s14_4", "no"))]).solutions == ({"Y": 2400},)
    assert ask(found).status == "pending"


def test_when_the_owner_cannot_decide_the_next_person_is_named(tmp_path):
    [question] = ask(book(tmp_path, changed(decided="cannot_decide", ask_next="mof"))).questions
    assert (question.owner, question.why) == ("mof", "office では決められない")


def test_a_case_answer_must_not_contradict_a_decision(tmp_path):
    with pytest.raises(DecisionError, match="決め home があるのに、別の値 no が渡されました"):
        ask(book(tmp_path), facts=[*FACTS, ("r_home", ("s14_4", "no"))])


# --- 見直し待ち ----------------------------------------------------------------


@pytest.mark.parametrize("version, answer, reason", [
    (law(home=HOME.replace("自宅", "自邸")), ANSWER, "規程 第14条第4項（決めた文）が変わった"),
    (law(defined=DEFINED + "等"), ANSWER, "規程 第2条第1項（引いている文）が変わった"),
    (law(table=[*TABLE[:2], ["額は一泊の額とする。"]]), ANSWER, "規程 別表第三（額の表）が変わった"),
    (law(), ANSWER.replace("実家", "実家等"), "公式FAQ 7(6) の答えが変わった"),
])
def test_one_changed_character_sends_only_that_decision_back(tmp_path, version, answer, reason):
    found = book(tmp_path, version=version, answer=answer)
    assert found.reviews == {"home": (reason,)}
    [question] = ask(found).questions
    assert (question.owner, question.why) == ("office", f"見直し待ち：{reason}")
    assert ask(found, "tax(1, Y)").solutions == ({"Y": 200},)  # ほかの決めは効いたまま


def test_under_review_the_owner_is_asked_even_if_cases_go_to_someone_else(tmp_path):
    records = changed(decided="per_case", ask_instead="order_authority")
    [question] = ask(book(tmp_path, records, version=law(home=HOME + "ただし略。"))).questions
    assert question.owner == "office"


def test_a_change_of_amounts_alone_sends_nothing_back(tmp_path):
    raised = [TABLE[0], ["全ての地", "三、〇〇〇円"], TABLE[2]]
    assert book(tmp_path, version=law(table=raised)).reviews == {}


def test_a_provision_that_only_moved_is_reported_but_still_used(tmp_path):
    found = book(tmp_path, version=law(home_at="第14条第5項"))
    assert found.reviews == {}
    assert found.moved == {"home": ("規程 第14条第4項 → 第14条第5項",)}
    assert ask(found).status == "true"


def test_a_provision_that_disappeared_sends_the_decision_back(tmp_path):
    version = law()
    del version.laws["規程"].provisions["第9条第1項"]
    assert book(tmp_path, version=version).reviews == {"tax": ("規程 第9条第1項（決めた文）が無くなった",)}


def test_an_answer_that_only_moved_is_reported_but_still_used(tmp_path):
    """公式FAQ は版が変わると番号がずれる。元の番号に別の問いが入っていても、文で見つける。"""
    found = book(tmp_path)
    again = DecisionBook(found.decisions, found.program, law(), {"faq": {"7(6)": "別の答え。", "7(8)": ANSWER}})
    assert again.reviews == {}
    assert again.moved == {"home": ("公式FAQ 7(6) → 7(8)",)}


def test_an_answer_that_disappeared_sends_the_decision_back(tmp_path):
    found = book(tmp_path)
    again = DecisionBook(found.decisions, found.program, law(), {"faq": {}})
    assert again.reviews == {"home": ("公式FAQ 7(6) の答えが無くなった",)}


# --- 受け付けない記録 -------------------------------------------------------------


@pytest.mark.parametrize("fields, message", [
    ({"by": "traveller"}, "home: r_home/2 を決めるのは office です（記録では traveller）"),
    ({"source": None}, "home: source がありません"),
    ({"basis": []}, "home: basis がありません"),
    ({"decided": "maybe"}, "home: decided は yes / no / per_case / cannot_decide / waiting のいずれかです"),
    ({"decided": True}, "home: decided が文字列ではありません（yes や no は引用符で囲む）"),
    ({"choices": {True: "当たる", False: "当たらない"}}, "home: choices が文字列ではありません（yes や no は引用符で囲む）"),
    ({"choices": {"yes": "当たる", "perhaps": "場合による"}}, "home: 候補が規則と違います（規則は yes, no）"),
    ({"input": "r_house"}, "home: 規則に入力 r_house/2 の宣言がありません"),
    ({"key": ["s14_4", "x"]}, "home: 規則に入力 r_home/3 の宣言がありません"),
    ({"decided": "per_case"}, "home: ask_instead（だれに聞くか）がありません"),
    ({"decided": "cannot_decide"}, "home: ask_next（だれに聞くか）がありません"),
    ({"decided": "waiting"}, "home: asked_on（いつ聞いたか）がありません"),
    ({"effective_from": "令和7年4月"}, "home: effective_from は 2025-04-01 の形で書きます"),
    ({"confirmd_by": "x"}, "home: 知らない項目があります: confirmd_by"),
])
def test_records_that_cannot_be_trusted_are_refused(tmp_path, fields, message):
    with pytest.raises(DecisionError) as err:
        book(tmp_path, changed(**fields))
    assert message in str(err.value)


def test_a_faq_source_needs_the_fingerprint_of_its_answer(tmp_path):
    with pytest.raises(DecisionError, match="home: source に at と digest が要ります"):
        book(tmp_path, changed(source={"kind": "faq", "title": "公式FAQ"}))


def test_two_decisions_on_one_question_are_refused(tmp_path):
    with pytest.raises(DecisionError, match="同じ問い r_home\\(s14_4, _\\) に決めが2つあります: home、home2"):
        book(tmp_path, [*GOOD, {**GOOD[0], "id": "home2", "decided": "no"}])
    with pytest.raises(DecisionError, match="id が重なっています: home"):
        book(tmp_path, [GOOD[0], {**GOOD[1], "id": "home"}])


def test_an_unquoted_yes_in_the_file_is_refused(tmp_path):
    path = write(tmp_path, GOOD)
    path.write_text(path.read_text(encoding="utf-8").replace("decided: 'yes'", "decided: yes", 1), encoding="utf-8")
    with pytest.raises(DecisionError, match="文字列ではありません"):
        load_decisions(path)


def test_the_record_cannot_be_edited_after_loading(tmp_path):
    with pytest.raises(dataclasses.FrozenInstanceError):
        book(tmp_path).decisions[0].decided = "no"
