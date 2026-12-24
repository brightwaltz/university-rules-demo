"""宿泊の計算の参照モデル。規則（lodging.pl）を見ずに読める、素の手続きで書いた。

読みは引数で受け取る。既定は公式FAQ の考え方。要る読みが無い場面では None を返す。
"""

ORDER = ("breakfast", "dinner")
FAQ = {
    ("reading_area", "r9"): "stay", ("reading_tax", "r9"): "yes", ("reading_amenity", "r9"): "yes",
    ("reading_early", "sleep"): "yes", ("reading_early", "waiting"): "no",
    ("reading_priced_meal", "unavoidable"): "deduct", ("reading_priced_meal", "chosen"): "deduct",
    ("reading_unpriced_meal", "unavoidable"): "full",
    ("reading_price_website", "unavoidable"): "yes", ("reading_price_website", "chosen"): "yes",
    ("reading_compare", "r21_2"): "total", ("reading_span", "r21_2"): "night", ("reading_search", "r13_2"): "need_too",
    ("reading_agency_fee", "per_booking"): "yes", ("reading_agency_fee", "contract"): "no",
    ("reading_free_meal", "r14_2"): "yes", ("reading_uneaten", "r14_2"): "yes", ("reading_home", "family_home"): "yes",
}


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


def over_ok(night, readings):
    why = night["exceed_reason"]
    if why == "none":
        return False
    if why == "conference":
        return night["conference_ok"] == "yes"
    if why == "other":
        return night["mof_agreed"] == "yes"
    needed = readings["reading_search", "r13_2"] == "range_only" or night["search_needed"] == "yes"
    return night["search_ok"] == "yes" and needed


def after_meals(night, room, readings):
    """(食事を除いた後の宿泊料, プランの食事が宿泊費に残っているか)。"""
    if "plan" not in (night.get(meal) for meal in ORDER):
        return room, False
    why, where = night["plan_reason"], night["meal_price_from"]
    if where == "receipt" or (where == "website" and readings["reading_price_website", why] == "yes"):
        if readings["reading_priced_meal", why] == "deduct":
            return room - night["meal_price"], False
        return room, True
    return (room, True) if readings["reading_unpriced_meal", why] == "full" else (0, False)


def expected(trip, base_amount, daily_amount, version_of, readings=FAQ):
    """(宿泊費または包括宿泊費, 宿泊手当)。要る読みが無ければ None。"""
    try:
        return _expected(trip, base_amount, daily_amount, version_of, {
            ("reading_monthly", "r9"): trip.get("monthly_ok"), ("reading_early", "other"): trip.get("early_other_ok"),
            **readings})
    except KeyError as missing:
        if isinstance(missing.args[0], tuple):  # 読みが無い（項目の書き忘れなら、そのまま誤りにする）
            return None
        raise


def _expected(trip, base_amount, daily_amount, version_of, readings):
    nights, allowance = [], 0  # nights は宿に払った夜の（比べる額, 比べずに足す額, 上限, 超えてよいか）
    pack, caps = trip.get("packaged", "no") == "yes", 0
    for night, room in zip(trip["nights"], rooms(trip)):
        if not is_paid(night):
            continue
        version = version_of(rate_day(trip, night))
        daily, place = daily_amount(version), night["place"]
        if place == "own_home" or (place in ("family_home", "friend_home") and readings["reading_home", place] == "yes"):
            continue
        if place == "transit":
            allowance += daily // 3 if night.get("transit_meal", "no") == "yes" else daily
            continue
        if place in ("family_home", "friend_home") or (place == "monthly" and readings["reading_monthly", "r9"] == "no"):
            allowance += daily
            continue
        where = "pref" if readings["reading_area", "r9"] == "stay" else "duty_pref"
        base = base_amount(version, night[where], trip["grade"])
        if pack:
            caps += base
            kept = True
        else:
            cost, kept = after_meals(night, room, readings)
            extra = night.get("tax", 0) if readings["reading_tax", "r9"] == "yes" else 0
            extra += night.get("amenity", 0) if readings["reading_amenity", "r9"] == "yes" else 0
            purpose = night.get("early_purpose", "none")
            if purpose != "none" and readings["reading_early", purpose] == "yes":
                extra += night["early_fee"]
            pair = (cost + extra, 0) if readings["reading_compare", "r21_2"] == "total" else (cost, extra)
            nights.append((*pair, base, pair[0] > base and over_ok(night, readings)))
        counted = 0
        for meal in ORDER:
            how = night.get(meal, "none")
            inside = kept if how == "plan" else how == "free" and readings["reading_free_meal", "r14_2"] == "yes"
            eaten = night.get(f"{meal}_eaten", "yes") == "yes"
            counted += inside and (eaten or readings["reading_uneaten", "r14_2"] == "yes")
        allowance += daily * (3 - counted) // 3
    if pack:
        kind = trip.get("agency_fee_kind", "none")
        fee = trip["agency_fee"] if kind != "none" and readings["reading_agency_fee", kind] == "yes" else 0
        return min(trip["package_paid"] + fee, trip["package_transport"] + caps), allowance
    limits = [cost if ok else base for cost, _extra, base, ok in nights]
    if readings["reading_span", "r21_2"] == "night":
        lodging = sum(min(cost, limit) for (cost, *_), limit in zip(nights, limits))
    else:
        lodging = min(sum(cost for cost, *_ in nights), sum(limits))
    return lodging + sum(extra for _cost, extra, *_ in nights), allowance
