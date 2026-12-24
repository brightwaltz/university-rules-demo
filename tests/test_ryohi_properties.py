"""宿泊の規則が、無作為に作った出張で参照モデルと一致し、欠けや書き順で黙って間違えないことの検査。"""

import dataclasses
import random

import pytest

from src.decisions import DecisionBook
from src.horn import FactBase, HornError, Program, Solver, parse_goal
from src.judgment import judge
from src.ryohi import GRADES, Lodging
from tests.ryohi_reference import expected

LODGING = Lodging()
PREFS = ("東京都", "京都府", "滋賀県", "沖縄県")
CHUNKS = 4
WHY = ("unavoidable", "chosen")
KEYS = {
    "reading_area": ["r9"], "reading_tax": ["r9"], "reading_amenity": ["r9"], "reading_monthly": ["r9"],
    "reading_early": ["sleep", "waiting", "other"], "reading_priced_meal": WHY, "reading_unpriced_meal": WHY,
    "reading_price_website": WHY, "reading_compare": ["r21_2"], "reading_span": ["r21_2"], "reading_search": ["r13_2"],
    "reading_agency_fee": ["per_booking", "contract"], "reading_free_meal": ["r14_2"], "reading_uneaten": ["r14_2"],
    "reading_home": ["family_home", "friend_home"],
}


def version_of(day):
    return [v.name for v in LODGING.versions if v.from_date <= day][-1]


def scenario(rng):
    """書いてよい項目を全部埋めた出張。上限の前後に金額を寄せる。"""
    month = rng.choice(["2025-06", "2026-04", "2026-10", "2027-03", "2027-04"])
    trip = {
        "ordered_on": rng.choice([f"{month}-01", "2027-03-31"] if month > "2027" else [f"{month}-01"]),
        "changed_on": rng.choice(["none", "none", f"{month}-06"]),
        "grade": rng.choice(["general", "general", *GRADES]),
        "packaged": rng.choice(["no", "no", "no", "yes"]),
        "billing": rng.choice(["per_night", "per_night", "total"]),
        "agency_fee_kind": rng.choice(["none", "per_booking", "contract"]), "agency_fee": rng.choice([500, 3000]),
        "package_transport": rng.choice([20000, 40000]),
        "monthly_ok": rng.choice(["yes", "no"]), "early_other_ok": rng.choice(["yes", "no"]),
        "nights": [],
    }
    for day in range(5, 5 + rng.choice([1, 1, 2, 3])):
        yes_no = lambda: rng.choice(["yes", "no"])  # noqa: E731
        meal = lambda: rng.choice(["none", "none", "plan", "free"])  # noqa: E731
        room = rng.choice([7000, 9999, 11000, 14000, 18000, 21000, 26000, 40000])
        trip["nights"].append({
            "date": f"{month}-{day:02}", "place": rng.choice(
                ["hotel"] * 6 + ["monthly", "own_home", "family_home", "friend_home", "transit"]),
            "night_for": rng.choice(["duty"] * 4 + ["holiday", "private"]), "night_needed": yes_no(),
            "pref": rng.choice(PREFS), "duty_pref": rng.choice(PREFS), "room": room,
            "tax": rng.choice([0, 0, 200]), "amenity": rng.choice([0, 0, 300]),
            "early_purpose": rng.choice(["none"] * 3 + ["sleep", "waiting", "other"]), "early_fee": 2000,
            "breakfast": meal(), "dinner": meal(), "breakfast_eaten": yes_no(), "dinner_eaten": yes_no(),
            "plan_reason": rng.choice(["unavoidable", "chosen"]),
            "meal_price_from": rng.choice(["receipt", "website", "nowhere"]), "meal_price": rng.choice([1000, 2500]),
            "exceed_reason": rng.choice(["conference", "search", "other", "none"]),
            "conference_ok": yes_no(), "search_ok": yes_no(), "search_needed": yes_no(), "mof_agreed": yes_no(),
            "transit_meal": yes_no(),
        })
    trip["total_room"] = sum(night["room"] for night in trip["nights"]) + rng.choice([0, 1])
    trip["package_paid"] = rng.choice([30000, 60000, 90000])
    return trip


@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_every_night_has_exactly_one_amount(chunk):
    """同じ夜の額が2通りに証明されると、合計で2度数えてしまう。"""
    for trip in cases(400 + chunk, 40):
        facts, decided = with_decisions(trip)
        for number in range(1, len(trip["nights"]) + 1):
            for goal in ("lodging", "allowance"):
                solver = Solver(LODGING.program, FactBase([*facts, *decided]))
                rows = list(solver.solve(parse_goal(f"{goal}(t, {number}, X)")))
                assert len(rows) == 1 or solver.unresolved, (goal, number, trip)


def cases(seed, count):
    rng = random.Random(seed)
    return [scenario(rng) for _ in range(count)]


def with_decisions(trip, skip=None):
    """場面の事実・額の表・効いている決め（skip のものを除く）。"""
    facts = LODGING.facts(trip)
    book = LODGING.books[LODGING.version_for(facts).name]
    decided = book.facts(trip["ordered_on"])
    return facts, [item for item in decided if skip is None or item[1] != (*skip.key, skip.decided) or item[0] != skip.input]


def solve(facts, goal, program=LODGING.program):
    return judge(program, FactBase(facts), parse_goal(f"{goal}(t, X)"))


def value(result):
    [solution] = result.solutions
    return solution["X"]


# --- 参照モデルとの一致 ------------------------------------------------------------


@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_the_rules_agree_with_the_reference_model(chunk):
    undecided = 0
    for trip in cases(chunk, 100):
        facts, decided = with_decisions(trip)
        results = [solve([*facts, *decided], goal) for goal in ("lodging_total", "allowance_total")]
        wanted = expected(trip, LODGING.base_amount, LODGING.daily_amount, version_of)
        if wanted is None:
            undecided += 1
            assert "pending" in [result.status for result in results], trip
        else:
            assert tuple(value(result) for result in results) == wanted, trip
    assert 5 <= undecided <= 50  # 決まらない場面と決まる場面の両方を試した


@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_the_readings_that_were_not_chosen_are_also_computed_correctly(chunk):
    """選ばれなかった読みの額も正しくないと、「結論が変わるか」を間違え、聞くべきことを聞かなくなる。"""
    rng = random.Random(f"readings {chunk}")
    choices = {(d.predicate, key): d.choices for d in LODGING.program.inputs.values() if d.predicate.startswith("reading_")
               for key in KEYS[d.predicate]}
    for trip in cases(500 + chunk, 300):
        trip = {name: item for name, item in trip.items() if name not in ("monthly_ok", "early_other_ok")}
        readings = {at: rng.choice(options) for at, options in choices.items()}
        facts = [*LODGING.facts(trip), *[(name, (key, value)) for (name, key), value in readings.items()]]
        results = [solve(facts, goal) for goal in ("lodging_total", "allowance_total", "total")]
        wanted = expected(trip, LODGING.base_amount, LODGING.daily_amount, version_of, readings)
        assert tuple(value(result) for result in results) == (*wanted, sum(wanted)), (trip, readings)


# --- 欠け：事実を1つ抜いたとき、間違った額を言い切らない ----------------------------------


STRUCTURE = {"trip", "night"}  # 何泊の出張かは、分からない入力にはならない


@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_a_missing_fact_is_never_answered_with_another_amount(chunk):
    asked = silent = 0
    for trip in cases(100 + chunk, 5):
        facts, decided = with_decisions(trip)
        whole = solve([*facts, *decided], "total")
        for fact in facts:
            if fact[0] in STRUCTURE or fact[0] not in {key.split("/")[0] for key in LODGING.program.inputs}:
                continue
            result = solve([*(f for f in facts if f != fact), *decided], "total")
            if result.status == "pending":
                asked += 1
            else:
                silent += 1  # その値は、この出張の額に関わらない
                assert (result.status, result.solutions) == (whole.status, whole.solutions), (fact, trip)
    assert asked > 20 and silent > 20


# --- 書き順：条件を並べ替えても、答えが黙って変わらない ------------------------------------


@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_reordering_the_conditions_never_changes_an_answer_silently(chunk):
    rng = random.Random(chunk)
    trips = []
    for trip in cases(200, 12):
        facts, decided = with_decisions(trip)
        base = [*facts, *decided]
        trips.append((base, list(Solver(LODGING.program, FactBase(base)).solve(parse_goal("total(t, X)")))))
    clauses = LODGING.program.clauses
    same = stopped = 0
    for index, clause in list(enumerate(clauses))[chunk::CHUNKS]:
        if len(clause.body) < 2:
            continue
        shuffled = rng.sample(clause.body, len(clause.body))
        for body in {tuple(reversed(clause.body)), tuple(shuffled)} - {clause.body}:
            changed = [*clauses[:index], dataclasses.replace(clause, body=body), *clauses[index + 1:]]
            program = Program(changed, LODGING.program.origins, LODGING.program.inputs.values())
            for base, before in trips:
                solver = Solver(program, FactBase(base))
                try:
                    after = list(solver.solve(parse_goal("total(t, X)")))
                except HornError:
                    stopped += 1  # 値が決まる前に読んだと言って止まる
                    continue
                if solver.unresolved:
                    stopped += 1  # 要らない入力まで待つ（額は言わない）
                    continue
                same += 1
                assert after == before, (clause.source, body)
    assert same and stopped


# --- 決め：1件ごとに、効く場面が2つ以上ある ----------------------------------------------


@pytest.mark.parametrize("decision", LODGING.decisions, ids=lambda d: d.id)
def test_each_decision_settles_at_least_two_trips(decision):
    """入れる前は所管に聞き、入れると正しく決まり、外すとまた聞く。案件ごとの決めは、聞く相手が権限者に変わる。"""
    per_case = decision.decided == "per_case"
    field = {"reading_monthly": "monthly_ok", "reading_early": "early_other_ok"}.get(decision.input) if per_case else None
    found = 0
    for trip in cases(300, 400):
        wanted = expected(trip, LODGING.base_amount, LODGING.daily_amount, version_of)
        if wanted is None:
            continue
        if per_case:
            trip = {key: item for key, item in trip.items() if key != field}
        without = [d for d in LODGING.decisions if d != decision]
        facts, _decided = with_decisions(trip)
        version = LODGING.version_for(facts)
        book = DecisionBook(without, LODGING.program, version, LODGING.sources)
        before = book.judge(facts, parse_goal("total(t, X)"), trip["ordered_on"], None) if solve(
            [*facts, *book.facts(trip["ordered_on"])], "total").status == "pending" else None
        if before is None:
            continue
        assert (decision.goal, "mof") in [(q.goal, q.owner) for q in (*before.questions, *before.followups)]
        after = LODGING.judge(trip)
        if per_case:
            assert ("order_authority", field) in [(q.owner, q.input) for q in after.questions]
        else:
            assert after.amount == sum(wanted)
            assert decision in after.grounds
        found += 1
        if found == 2:
            return
    pytest.fail(f"{decision.id} が効く場面が {found} つしかない")
