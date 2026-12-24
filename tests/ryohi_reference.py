"""宿泊の計算の参照モデル。規則（lodging.pl）を見ずに読める、素の手続きで書いた。

公式FAQ の考え方をそのまま埋め込んである。決まらない場面（所管の答えが無いもの）は None を返す。
"""

ORDER = ("breakfast", "dinner")


def rate_day(trip, night):
    changed = trip.get("changed_on", "none")
    return changed if changed != "none" and night["date"] >= changed else trip["ordered_on"]


def is_paid(night):
    why = night.get("night_for", "duty")
    return why == "duty" or (why == "holiday" and night["night_needed"] == "yes")


def rooms(trip):
    """各夜の宿泊料。総額しか分からないときは、泊まった夜に等しく分ける。"""
    if trip.get("billing", "per_night") == "per_night":
        return [night.get("room") for night in trip["nights"]]
    hotel = [index for index, night in enumerate(trip["nights"]) if night["place"] in ("hotel", "monthly")]
    share = dict.fromkeys(hotel, 0)
    for step in range(len(hotel)):  # 端数は初めの夜から1円ずつ
        share[hotel[step]] = (trip["total_room"] + len(hotel) - 1 - step) // len(hotel)
    return [share.get(index) for index in range(len(trip["nights"]))]


def over_ok(night):
    why = night["exceed_reason"]
    return {
        "none": lambda: False,
        "conference": lambda: night["conference_ok"] == "yes",
        "other": lambda: night["mof_agreed"] == "yes",
        "search": lambda: night["search_ok"] == "yes" and night["search_needed"] == "yes",
    }[why]()


def expected(trip, base_amount, daily_amount, version_of):
    """(宿泊費または包括宿泊費, 宿泊手当)。所管の答えが無い読みに当たれば None。"""
    lodging, allowance, caps = 0, 0, 0
    pack = trip.get("packaged", "no") == "yes"
    for night, room in zip(trip["nights"], rooms(trip)):
        if not is_paid(night):
            continue
        version = version_of(rate_day(trip, night))
        daily, place = daily_amount(version), night["place"]
        if place in ("own_home", "family_home"):
            continue
        if place == "friend_home":
            return None
        if place == "transit":
            allowance += daily // 3 if night.get("transit_meal", "no") == "yes" else daily
            continue
        if place == "monthly" and trip["monthly_ok"] == "no":
            allowance += daily
            continue
        base = base_amount(version, night["pref"], trip["grade"])
        plan = [meal for meal in ORDER if night.get(meal, "none") == "plan"]
        meals = sum(night.get(meal, "none") == "free" for meal in ORDER)
        if pack:
            caps += base
            meals += len(plan)
        else:
            cost = room
            if plan and night["meal_price_from"] in ("receipt", "website"):
                cost -= night["meal_price"]
            elif plan and night["plan_reason"] == "chosen":
                return None
            else:
                meals += len(plan)
            cost += night.get("tax", 0) + night.get("amenity", 0)
            purpose = night.get("early_purpose", "none")
            if purpose == "sleep" or (purpose == "other" and trip["early_other_ok"] == "yes"):
                cost += night["early_fee"]
            lodging += cost if cost <= base or over_ok(night) else base
        allowance += daily * (3 - meals) // 3
    if pack:
        fee = trip["agency_fee"] if trip.get("agency_fee_kind", "none") == "per_booking" else 0
        lodging = min(trip["package_paid"] + fee, trip["package_transport"] + caps)
    return lodging, allowance
