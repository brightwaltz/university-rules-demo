"""宿泊の規則（regulations/ryohi/）の検査。数字は、条文と別表・公式FAQ から手で計算した。"""

import pytest

from src.ryohi import Lodging, ScenarioError, load_vocabulary, to_facts

LODGING = Lodging()


def night(**fields):
    return {"date": "2026-10-05", "place": "hotel", "pref": "福岡県", "duty_pref": "福岡県", "room": 10000, **fields}


def trip(*nights, **fields):
    return {"ordered_on": "2026-10-01", "grade": "general", **fields, "nights": list(nights)}


def amount(scenario, goal="total", lodging=LODGING):
    verdict = lodging.judge(scenario, goal)
    return verdict.amount if verdict.status == "true" else [(q.owner, q.input) for q in verdict.questions]


# 2026年度の別表：福岡県は十級以下 18,000円、滋賀県 11,000円、京都府 19,000円 ではなく、値は写しから読む
def cap(pref, version="2026-04-01", grade="general"):
    return LODGING.base_amount(version, pref, grade)


def test_the_amounts_come_from_the_appended_tables():
    assert (cap("北海道"), cap("東京都"), cap("東京都", "2027-04-01-draft")) == (15000, 21000, 26000)
    assert (cap("北海道", "2025-04-01"), cap("北海道", grade="minister"), cap("北海道", grade="designated")) == (13000, 30000, 20000)
    assert LODGING.daily_amount("2026-04-01") == 2400


# --- ふつうの出張 --------------------------------------------------------------


def test_the_smaller_of_paid_and_cap_plus_the_daily_allowance():
    assert amount(trip(night(room=9000))) == 9000 + 2400
    assert amount(trip(night(room=cap("福岡県") + 1, exceed_reason="none"))) == cap("福岡県") + 2400
    assert amount(trip(night(), night(date="2026-10-06", room=8000))) == 18000 + 4800


def test_the_comparison_is_made_night_by_night():
    """2泊の合計では上限に収まっていても、超えた夜はその夜の上限まで（FAQ 第5の5(8) の考え方）。"""
    b = cap("福岡県")
    nights = trip(night(room=b + 3000, exceed_reason="none"), night(date="2026-10-06", room=b - 3000))
    assert amount(nights, "lodging_total") == b + b - 3000


@pytest.mark.parametrize("meals, expected", [
    ({"breakfast": "free"}, 1600), ({"breakfast": "free", "dinner": "free"}, 800),
    ({"breakfast": "free", "breakfast_eaten": "no"}, 1600), ({}, 2400),
])
def test_meals_from_the_hotel_reduce_the_allowance(meals, expected):
    assert amount(trip(night(**meals)), "allowance_total") == expected


@pytest.mark.parametrize("fields, lodging, allowance", [
    ({"plan_reason": "chosen", "meal_price_from": "receipt", "meal_price": 1500}, 8500, 2400),
    ({"plan_reason": "chosen", "meal_price_from": "website", "meal_price": 1500}, 8500, 2400),
    ({"plan_reason": "unavoidable", "meal_price_from": "receipt", "meal_price": 1500}, 8500, 2400),
    ({"plan_reason": "unavoidable", "meal_price_from": "website", "meal_price": 1500}, 8500, 2400),
    ({"plan_reason": "unavoidable", "meal_price_from": "nowhere"}, 10000, 1600),
])
def test_a_plan_with_meals(fields, lodging, allowance):
    scenario = trip(night(breakfast="plan", **fields))
    assert (amount(scenario, "lodging_total"), amount(scenario, "allowance_total")) == (lodging, allowance)


def test_a_chosen_plan_without_a_known_meal_price_is_still_undecided():
    """FAQ は「やむを得ず」のときしか答えていない。決めが無いので、所管に聞く。"""
    scenario = trip(night(breakfast="plan", plan_reason="chosen", meal_price_from="nowhere"))
    assert amount(scenario) == [("mof", "reading_unpriced_meal")]


def test_what_else_counts_as_lodging():
    b = cap("福岡県")
    assert amount(trip(night(room=9000, tax=200, amenity=300)), "lodging_total") == 9500
    assert amount(trip(night(room=9000, early_purpose="sleep", early_fee=2000)), "lodging_total") == 11000
    assert amount(trip(night(room=9000, early_purpose="waiting", early_fee=2000)), "lodging_total") == 9000
    assert amount(trip(night(room=b, tax=200, exceed_reason="none")), "lodging_total") == b


# --- 泊まった場所 ---------------------------------------------------------------


def test_the_cap_follows_where_the_traveller_slept():
    scenario = trip(night(pref="滋賀県", duty_pref="京都府", room=60000, exceed_reason="none"))
    assert amount(scenario, "lodging_total") == cap("滋賀県")


@pytest.mark.parametrize("place, expected", [("own_home", 0), ("family_home", 0), ("transit", 2400)])
def test_places_without_a_hotel_bill(place, expected):
    assert amount(trip({"date": "2026-10-05", "place": place})) == expected


def test_a_friends_home_is_undecided_and_transit_meals_leave_a_third():
    assert amount(trip({"date": "2026-10-05", "place": "friend_home"})) == [("mof", "reading_home")]
    assert amount(trip({"date": "2026-10-05", "place": "transit", "transit_meal": "yes"})) == 800


def test_a_monthly_flat_is_for_the_order_authority_to_judge_each_time():
    flat = {"billing": "total", "total_room": 50000}
    nights = [night(place="monthly", date=f"2026-10-{day:02}", room="不明") for day in range(5, 9)]
    assert amount(trip(*nights, **flat)) == [("order_authority", "monthly_ok")]
    assert amount(trip(*nights, **flat, monthly_ok="yes")) == 50000 + 4 * 2400
    assert amount(trip(*nights, **flat, monthly_ok="no")) == 4 * 2400


def test_a_total_bill_is_divided_by_the_nights():
    b = cap("福岡県")
    nights = [night(date=f"2026-10-{day:02}", room="不明") for day in (5, 6, 7)]
    assert amount(trip(*nights, billing="total", total_room=3 * b - 1), "lodging_total") == 3 * b - 1
    assert amount(trip(*nights, billing="total", total_room=50000), "lodging_total") == min(50000, 3 * b)


# --- 上限を超えたとき -------------------------------------------------------------


def test_above_the_cap_the_reason_and_the_authority_are_asked_in_turn():
    paid = cap("福岡県") + 5000
    assert amount(trip(night(room=paid))) == [("traveller", "exceed_reason")]
    search = night(room=paid, exceed_reason="search")
    assert amount(trip(search)) == [("order_authority", "search_ok")]
    assert amount(trip({**search, "search_ok": "yes"})) == [("order_authority", "search_needed")]
    assert amount(trip({**search, "search_ok": "yes", "search_needed": "yes"})) == paid + 2400
    assert amount(trip({**search, "search_ok": "yes", "search_needed": "no"})) == paid - 5000 + 2400
    assert amount(trip({**search, "search_ok": "no"})) == paid - 5000 + 2400
    assert amount(trip(night(room=paid, exceed_reason="conference"))) == [("order_authority", "conference_ok")]
    assert amount(trip(night(room=paid, exceed_reason="other"))) == [("mof", "mof_agreed")]


def test_everything_missing_is_asked_at_once_and_what_depends_on_it_comes_later():
    scenario = trip({"date": "2026-10-05", "place": "hotel", "breakfast": "plan"})
    verdict = LODGING.judge(scenario)
    assert {q.input for q in verdict.questions} == {"pref", "meal_price_from"}
    # 食事代が分かれば、プランを選んだ理由はどちらでも同じ。分からないときは理由と、所管の決めが要る
    assert {q.input for q in verdict.followups} == {
        "room", "plan_reason", "meal_price", "reading_unpriced_meal",
        "exceed_reason", "conference_ok", "search_ok", "search_needed", "mof_agreed"}
    [reason] = [q for q in verdict.followups if q.input == "exceed_reason"]
    assert (reason.owner_label, reason.night, reason.text) == ("旅行者", 1, "宿泊費基準額を超えた理由は何ですか")


def test_below_the_cap_nobody_is_asked_for_a_reason():
    assert amount(trip(night(room=cap("福岡県"), exceed_reason="不明"))) == cap("福岡県") + 2400


# --- 休日・私用・パック ------------------------------------------------------------


def test_nights_over_a_weekend_and_private_nights():
    assert amount(trip(night(), night(date="2026-10-06", night_for="holiday"))) == [("order_authority", "night_needed")]
    assert amount(trip(night(), night(date="2026-10-06", night_for="holiday", night_needed="yes"))) == 24800
    assert amount(trip(night(), night(date="2026-10-06", night_for="private"))) == 12400


def test_a_package_is_capped_by_transport_plus_the_caps_of_its_nights():
    b = cap("福岡県")
    pack = {"packaged": "yes", "package_transport": 40000}
    assert amount(trip(night(room="不明"), **pack, package_paid=45000)) == 45000 + 2400
    assert amount(trip(night(room="不明"), **pack, package_paid=99000)) == 40000 + b + 2400
    assert amount(trip(night(room="不明", breakfast="plan"), **pack, package_paid=45000)) == 45000 + 1600
    fee = {"agency_fee": 1000}
    assert amount(trip(night(room="不明"), **pack, **fee, package_paid=45000, agency_fee_kind="per_booking")) == 48400
    assert amount(trip(night(room="不明"), **pack, **fee, package_paid=45000, agency_fee_kind="contract")) == 47400


# --- 額の版 --------------------------------------------------------------------


def test_the_order_date_and_the_change_date_choose_the_amounts_night_by_night():
    def ask(ordered, changed="none"):
        nights = [night(date=day, pref="東京都", room=60000, exceed_reason="none") for day in ("2027-04-05", "2027-04-06")]
        return amount(trip(*nights, ordered_on=ordered, changed_on=changed), "lodging_total")

    assert ask("2027-03-31") == 21000 * 2
    assert ask("2027-04-01") == 26000 * 2
    assert ask("2027-03-31", "2027-04-06") == 21000 + 26000  # 変更の日以後の夜だけ新しい額
    assert ask("2027-03-01", "2027-03-31") == 21000 * 2  # 施行日より前の変更では変わらない


def test_an_order_before_the_first_version_is_out_of_scope():
    with pytest.raises(ScenarioError, match="2025-04-01 より前"):
        LODGING.judge(trip(night(), ordered_on="2025-03-31"))


# --- 書き方の誤り ----------------------------------------------------------------


@pytest.mark.parametrize("scenario, message", [
    (trip(night(plce="hotel")), "知らない項目です: plce"),
    (trip(night(place="ホテル")), "place の値は hotel / monthly / own_home / family_home / friend_home / transit / 不明 です"),
    (trip(night(room=-1)), "room は 0 以上の円で書きます"),
    (trip(night(pref="福岡")), "pref は都道府県の名前で書きます"),
    (trip(night(date="10/5")), "date は 2026-10-01 の形で書きます"),
    (trip(), "nights が空です"),
    (trip(night(meal_price=12000, breakfast="plan")), "meal_price が room より大きい"),
])
def test_mistakes_in_a_scenario_are_refused(scenario, message):
    with pytest.raises(ScenarioError, match=message.replace("/", "/")):
        LODGING.judge(scenario)


def test_the_vocabulary_and_the_rules_declare_the_same_inputs():
    vocabulary = load_vocabulary()
    declared = {key.split("/")[0]: (d.owner, set(d.choices)) for key, d in LODGING.program.inputs.items()}
    fields = {f.input[0]: (f.owner, set(f.choices)) for f in vocabulary.fields if not f.input[0].startswith("reading_")}
    assert set(fields) | set(vocabulary.readings) == set(declared)
    for name, expected in fields.items():
        assert declared[name] == expected, name


def test_unknown_values_are_left_out_and_defaults_are_filled_in():
    facts = to_facts(load_vocabulary(), trip(night(room="不明")))
    assert ("tax", ("t", 1, 0)) in facts and ("changed_on", ("t", "none")) in facts
    assert not any(name in ("room", "exceed_reason", "night_needed") for name, _args in facts)


def test_a_long_stay_with_no_bill_yet_is_answered_with_a_note_that_more_may_be_asked():
    """10連泊で総額も利用の可否も分からない。見通しを途中で切り上げ、切り上げたことを書く。"""
    nights = [{"date": f"2026-10-{day}", "place": "monthly", "pref": "新潟県", "duty_pref": "新潟県"} for day in range(12, 22)]
    verdict = LODGING.judge({**trip(*nights), "billing": "total"}, "lodging_total")
    assert [(q.owner, q.input) for q in verdict.questions] == [("order_authority", "monthly_ok")]
    assert "total_room" in {q.input for q in verdict.followups}
    assert verdict.notes == ("答えをもらった後に、ほかにも聞くことが出るかもしれません",)


# --- 規則が見ていない扱いと、書き誤り ----------------------------------------------

REDUCED = "自己都合で基準額を超えたときは、通常必要としない部分を減額して支給することもある（公式FAQ 第5の5(10)）。その減額は見ていない"
AGREED = "パック商品で上限を超えた分を、財務大臣との協議（旅費法8条2項）で支給する場合は見ていない"


def test_what_the_rules_do_not_look_at_is_said_only_when_it_could_matter():
    def notes(scenario, goal="total"):
        return LODGING.judge(scenario, goal).notes

    over = trip(night(room=cap("福岡県") + 1, exceed_reason="none"))
    assert notes(over) == notes(over, "lodging_total") == (REDUCED,)
    assert notes(over, "allowance_total") == ()
    assert notes(trip(night(room=cap("福岡県"), exceed_reason="none"))) == ()
    pack = {"packaged": "yes", "package_transport": 40000}
    assert notes(trip(night(room="不明"), **pack, package_paid=40001 + cap("福岡県"))) == (AGREED,)
    assert notes(trip(night(room="不明"), **pack, package_paid=40000 + cap("福岡県"))) == ()


def test_a_meal_price_above_the_nightly_share_of_the_total_is_refused():
    def stay(price):
        meal = {"room": "不明", "breakfast": "plan", "plan_reason": "chosen", "meal_price_from": "receipt", "meal_price": price}
        return trip(night(**meal), night(date="2026-10-06", **meal), billing="total", total_room=20000)

    assert amount(stay(10000), "lodging_total") == 0
    with pytest.raises(ScenarioError, match="1泊目：meal_price が"):
        amount(stay(10001), "lodging_total")


def test_the_date_of_a_night_is_asked_only_if_the_order_was_changed():
    verdict = LODGING.judge(trip(night(date="不明"), changed_on="不明"))
    assert [q.input for q in verdict.questions] == ["changed_on"]
    assert "date" in {q.input for q in verdict.followups}
