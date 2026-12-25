% 国内出張の宿泊費・包括宿泊費・宿泊手当（国家公務員等の旅費制度）。
% 根拠：旅費法、同法施行令（以下「令」）9〜11条・21条2項、支給規程13条・14条と別表第二・第三、改正附則2条1項。
% 別表の額（base_amount、daily_amount、rate_period）は、条文の写しから src/ryohi.py が作って渡す。
% 金額は円、日付は8桁の数（20261001）。分からない入力は渡さない（「分からない」まま待つ）。

% ---- 旅行者が出す事実 ----
:- input(ordered_on(+Trip, -Date), traveller).
:- input(changed_on(+Trip, -Date), traveller).
:- input(grade(+Trip, -Grade), traveller, [minister, designated, general]).
:- input(billing(+Trip, -How), traveller, [per_night, total]).
:- input(total_room(+Trip, -Yen), traveller).
:- input(packaged(+Trip, -Is), traveller, [yes, no]).
:- input(package_paid(+Trip, -Yen), traveller).
:- input(agency_fee_kind(+Trip, -Kind), traveller, [none, per_booking, contract]).
:- input(agency_fee(+Trip, -Yen), traveller).
:- input(night_date(+Trip, +Night, -Date), traveller).
:- input(night_for(+Trip, +Night, -Why), traveller, [duty, holiday, private]).
:- input(place(+Trip, +Night, -Kind), traveller, [hotel, monthly, own_home, family_home, friend_home, transit]).
:- input(pref(+Trip, +Night, -Pref), traveller).
:- input(duty_pref(+Trip, +Night, -Pref), traveller).
:- input(room(+Trip, +Night, -Yen), traveller).
:- input(tax(+Trip, +Night, -Yen), traveller).
:- input(amenity(+Trip, +Night, -Yen), traveller).
:- input(early_purpose(+Trip, +Night, -Why), traveller, [none, sleep, waiting, other]).
:- input(early_fee(+Trip, +Night, -Yen), traveller).
:- input(meal(+Trip, +Night, +Meal, -How), traveller, [none, plan, free]).
:- input(eaten(+Trip, +Night, +Meal, -Ate), traveller, [yes, no]).
:- input(plan_reason(+Trip, +Night, -Why), traveller, [unavoidable, chosen]).
:- input(meal_price_from(+Trip, +Night, -Where), traveller, [receipt, website, nowhere]).
:- input(meal_price(+Trip, +Night, -Yen), traveller).
:- input(exceed_reason(+Trip, +Night, -Why), traveller, [conference, search, other, none]).
:- input(transit_meal(+Trip, +Night, -Included), traveller, [yes, no]).

% ---- 精算の係が計算する額 ----
:- input(package_transport(+Trip, -Yen), office).            % 令10条：その移動の「交通費の額」

% ---- 旅行命令権者が、出張ごとに決めること ----
:- input(night_needed(+Trip, +Night, -Is), order_authority, [yes, no]).
:- input(conference_ok(+Trip, +Night, -Is), order_authority, [yes, no]).   % 規程13条2項1号
:- input(search_ok(+Trip, +Night, -Is), order_authority, [yes, no]).       % 規程13条2項2号
:- input(search_needed(+Trip, +Night, -Is), order_authority, [yes, no]).

% ---- 財務大臣との協議（旅費法8条2項） ----
:- input(mof_agreed(+Trip, +Night, -Is), mof, [yes, no]).

% ---- 文だけでは決まらない読み。決め（decisions.yaml）が値を与える ----
:- input(reading_area(+Rule, -Area), mof, [stay, duty]).                 % 令9条：どこの基準額か
:- input(reading_tax(+Rule, -Counts), mof, [yes, no]).                   % 令9条：宿泊税・入湯税
:- input(reading_amenity(+Rule, -Counts), mof, [yes, no]).               % 令9条：アメニティ・シーツ交換
:- input(reading_early(+Purpose, -Counts), mof, [yes, no]).              % 令9条：早い入室・遅い退室
:- input(reading_monthly(+Rule, -Counts), mof, [yes, no]).               % 令9条：週・月ぎめの部屋
:- input(reading_priced_meal(+Why, -How), mof, [deduct, full]).          % 令9条：食事代が分かるとき
:- input(reading_unpriced_meal(+Why, -How), mof, [full, none]).          % 令9条：食事代が分からないとき
:- input(reading_price_website(+Why, -Clear), mof, [yes, no]).           % 令9条：宿や予約サイトの表示で分かる額
:- input(reading_compare(+Rule, -What), mof, [total, room_only]).        % 令21条2項：何を基準額と比べるか
:- input(reading_span(+Rule, -Span), mof, [night, trip]).                % 令21条2項：1泊ごとか、出張の合計か
:- input(reading_search(+Rule, -Checks), mof, [range_only, need_too]).   % 規程13条2項2号：何を確かめるか
:- input(reading_agency_fee(+Kind, -Counts), mof, [yes, no]).            % 令10条：旅行代理店の手数料
:- input(reading_free_meal(+Rule, -Counts), mof, [yes, no]).             % 規程14条2項：無料の食事
:- input(reading_uneaten(+Rule, -Counts), mof, [yes, no]).               % 規程14条2項：食べなかった食事
:- input(reading_home(+Place, -Same), mof, [yes, no]).                   % 規程14条4項：自宅に相当する場所

mealtime(breakfast).
mealtime(dinner).

% ---- どの版の額か（改正附則2条1項。変更した旅行は、変更の日以後の分だけ新しい額） ----
rate_date(T, N, D) :- night(T, N), changed_on(T, none), ordered_on(T, D).
rate_date(T, N, D) :- night(T, N), changed_on(T, C), C \= none, night_date(T, N, X), X < C, ordered_on(T, D).
rate_date(T, N, C) :- night(T, N), changed_on(T, C), C \= none, night_date(T, N, X), X >= C.
version(T, N, V) :- rate_date(T, N, D), rate_period(V, From, Until), D >= From, D < Until.

% ---- 旅費を払う夜か。休日をはさむ夜は、公務のために引き続き泊まる必要があるかを権限者が決める ----
paid_night(T, N, yes) :- night(T, N), night_for(T, N, duty).
paid_night(T, N, no) :- night(T, N), night_for(T, N, private).
paid_night(T, N, Is) :- night(T, N), night_for(T, N, holiday), night_needed(T, N, Is).

% ---- 宿泊費基準額（令9条、規程13条1項、別表第二） ----
base_pref(T, N, P) :- night(T, N), reading_area(r9, stay), pref(T, N, P).
base_pref(T, N, P) :- night(T, N), reading_area(r9, duty), duty_pref(T, N, P).
base(T, N, B) :- base_pref(T, N, P), grade(T, G), version(T, N, V), base_amount(V, P, G, B).

% ---- 宿に払った夜か ----
charged_place(T, N) :- night(T, N), place(T, N, hotel).
charged_place(T, N) :- night(T, N), place(T, N, monthly).
lodged(T, N) :- night(T, N), place(T, N, hotel).
lodged(T, N) :- night(T, N), place(T, N, monthly), reading_monthly(r9, yes).

% ---- 宿泊料。総額しか分からないときは泊数で割り、端数は初めの夜から1円ずつ足す ----
room_charge(T, N, Y) :- night(T, N), billing(T, per_night), room(T, N, Y).
room_charge(T, N, Y) :- shared(T, N, Q, R, K), K =< R, Y is Q + 1.
room_charge(T, N, Q) :- shared(T, N, Q, R, K), K > R.
shared(T, N, Q, R, K) :-
    charged_place(T, N), billing(T, total), total_room(T, S),
    aggregate_all(count, charged_place(T, _M), L), Q is floor(S / L), R is S - Q * L,
    aggregate_all(count, (charged_place(T, I), I =< N), K).

% ---- 食事付きプラン（令9条は「宿泊に要する費用」） ----
% 朝食と夕食が両方入っていても、証明は1通りにする（2通りあると、合計で同じ夜を2度数える）
has_plan(T, N) :- night(T, N), meal(T, N, breakfast, plan).
has_plan(T, N) :- night(T, N), meal(T, N, breakfast, K), K \= plan, meal(T, N, dinner, plan).
price_clear(T, N, yes) :- night(T, N), meal_price_from(T, N, receipt).
price_clear(T, N, no) :- night(T, N), meal_price_from(T, N, nowhere).
price_clear(T, N, C) :- night(T, N), meal_price_from(T, N, website), plan_reason(T, N, W), reading_price_website(W, C).
plan_handling(T, N, How) :- price_clear(T, N, yes), plan_reason(T, N, W), reading_priced_meal(W, How).
plan_handling(T, N, How) :- price_clear(T, N, no), plan_reason(T, N, W), reading_unpriced_meal(W, How).
room_cost(T, N, Y) :- night(T, N), \+ has_plan(T, N), room_charge(T, N, Y).
room_cost(T, N, Y) :- has_plan(T, N), plan_handling(T, N, full), room_charge(T, N, Y).
room_cost(T, N, 0) :- has_plan(T, N), plan_handling(T, N, none).
room_cost(T, N, Y) :-
    has_plan(T, N), plan_handling(T, N, deduct), room_charge(T, N, C), meal_price(T, N, P), Y is C - P.

% ---- 宿泊料のほかの費用 ----
tax_part(T, N, Y) :- night(T, N), reading_tax(r9, yes), tax(T, N, Y).
tax_part(T, N, 0) :- night(T, N), reading_tax(r9, no).
amenity_part(T, N, Y) :- night(T, N), reading_amenity(r9, yes), amenity(T, N, Y).
amenity_part(T, N, 0) :- night(T, N), reading_amenity(r9, no).
early_part(T, N, 0) :- night(T, N), early_purpose(T, N, none).
early_part(T, N, Y) :- night(T, N), early_purpose(T, N, W), W \= none, reading_early(W, yes), early_fee(T, N, Y).
early_part(T, N, 0) :- night(T, N), early_purpose(T, N, W), W \= none, reading_early(W, no).
extras(T, N, E) :- tax_part(T, N, A), amenity_part(T, N, B), early_part(T, N, C), E is A + B + C.

% ---- 基準額と比べる額 C と、比べずに足す額 E（令21条2項） ----
compared(T, N, C, 0) :- night(T, N), reading_compare(r21_2, total), room_cost(T, N, R), extras(T, N, X), C is R + X.
compared(T, N, R, E) :- night(T, N), reading_compare(r21_2, room_only), room_cost(T, N, R), extras(T, N, E).

% ---- 基準額を超えてよいか（令9条ただし書、規程13条2項、旅費法8条2項） ----
over_allowed(T, N, no) :- night(T, N), exceed_reason(T, N, none).
over_allowed(T, N, Is) :- night(T, N), exceed_reason(T, N, conference), conference_ok(T, N, Is).
over_allowed(T, N, Is) :- night(T, N), exceed_reason(T, N, other), mof_agreed(T, N, Is).
over_allowed(T, N, no) :- night(T, N), exceed_reason(T, N, search), search_ok(T, N, no).
over_allowed(T, N, yes) :- night(T, N), exceed_reason(T, N, search), search_ok(T, N, yes), reading_search(r13_2, range_only).
over_allowed(T, N, Is) :-
    night(T, N), exceed_reason(T, N, search), search_ok(T, N, yes), reading_search(r13_2, need_too), search_needed(T, N, Is).

% ---- その夜の上限 ----
cap(T, N, B) :- compared(T, N, C, _E), base(T, N, B), C =< B.
cap(T, N, C) :- compared(T, N, C, _E), base(T, N, B), C > B, over_allowed(T, N, yes).
cap(T, N, B) :- compared(T, N, C, _E), base(T, N, B), C > B, over_allowed(T, N, no).

% ---- 宿泊費（1泊分） ----
pays_lodging(T, N) :- paid_night(T, N, yes), lodged(T, N).
lodging(T, N, 0) :- night(T, N), \+ pays_lodging(T, N).
lodging(T, N, Y) :- pays_lodging(T, N), compared(T, N, C, E), cap(T, N, L), Y is min(C, L) + E.

% ---- 宿泊費・包括宿泊費（出張の合計） ----
agency_part(T, 0) :- trip(T), agency_fee_kind(T, none).
agency_part(T, Y) :- trip(T), agency_fee_kind(T, K), K \= none, reading_agency_fee(K, yes), agency_fee(T, Y).
agency_part(T, 0) :- trip(T), agency_fee_kind(T, K), K \= none, reading_agency_fee(K, no).
lodging_total(T, S) :-
    trip(T), packaged(T, no), reading_span(r21_2, night), forall(night(T, N), lodging(T, N, _Y)),
    aggregate_all(sum(Y), lodging(T, _K, Y), S).
lodging_total(T, S) :-
    trip(T), packaged(T, no), reading_span(r21_2, trip), forall(night(T, N), lodging(T, N, _Y)),
    aggregate_all(sum(C), (pays_lodging(T, I), compared(T, I, C, _E)), A),
    aggregate_all(sum(L), (pays_lodging(T, J), cap(T, J, L)), B),
    aggregate_all(sum(X), (pays_lodging(T, K), compared(T, K, _C, X)), D), S is min(A, B) + D.
% 令10条・21条2項：移動と宿が一体の商品は、交通費の額と基準額の合計が上限
lodging_total(T, S) :-
    trip(T), packaged(T, yes), package_paid(T, P), agency_part(T, F), package_transport(T, M),
    forall(pays_lodging(T, N), base(T, N, _B)),
    aggregate_all(sum(B), (pays_lodging(T, K), base(T, K, B)), L), S is min(P + F, M + L).

% ---- この規則が見ていない扱い（額は変えず、注記を出す） ----
% 自己都合で基準額を超えたときの減額（旅費法8条1項）
unseen(T, reduction) :- packaged(T, no), pays_lodging(T, N), compared(T, N, C, _E), base(T, N, B), C > B, exceed_reason(T, N, none).
% 上限を超えたパック商品の、財務大臣との協議（旅費法8条2項）
unseen(T, package_agreed) :-
    packaged(T, yes), package_paid(T, P), agency_part(T, F), package_transport(T, M),
    aggregate_all(sum(B), (pays_lodging(T, K), base(T, K, B)), L), P + F > M + L.

% ---- 宿泊手当（令11条、規程14条、別表第三） ----
like_home(T, N, yes) :- night(T, N), place(T, N, own_home).
like_home(T, N, Is) :- night(T, N), place(T, N, family_home), reading_home(family_home, Is).
like_home(T, N, Is) :- night(T, N), place(T, N, friend_home), reading_home(friend_home, Is).
like_home(T, N, no) :- charged_place(T, N).
% 支給する宿泊費に、食事の費用に相当するものが含まれるか（規程14条2項）
taken(T, N, M) :- night(T, N), mealtime(M), eaten(T, N, M, yes).
taken(T, N, M) :- night(T, N), mealtime(M), eaten(T, N, M, no), reading_uneaten(r14_2, yes).
plan_in_cost(T, N) :- lodged(T, N), packaged(T, yes).
plan_in_cost(T, N) :- lodged(T, N), packaged(T, no), plan_handling(T, N, full).
meal_in_cost(T, N, M) :- night(T, N), mealtime(M), meal(T, N, M, plan), plan_in_cost(T, N), taken(T, N, M).
meal_in_cost(T, N, M) :- lodged(T, N), mealtime(M), meal(T, N, M, free), reading_free_meal(r14_2, yes), taken(T, N, M).
meals_in_cost(T, N, C) :- night(T, N), aggregate_all(count, meal_in_cost(T, N, _M), C).

daily(T, N, A) :- version(T, N, V), daily_amount(V, A).
allowance(T, N, 0) :- paid_night(T, N, no).
allowance(T, N, 0) :- paid_night(T, N, yes), like_home(T, N, yes).
allowance(T, N, A) :- paid_night(T, N, yes), like_home(T, N, no), meals_in_cost(T, N, C), daily(T, N, D), A is floor(D * (3 - C) / 3).
allowance(T, N, D) :- paid_night(T, N, yes), place(T, N, transit), transit_meal(T, N, no), daily(T, N, D).
allowance(T, N, A) :- paid_night(T, N, yes), place(T, N, transit), transit_meal(T, N, yes), daily(T, N, D), A is floor(D / 3).
allowance_total(T, S) :-
    trip(T), forall(night(T, N), allowance(T, N, _A)), aggregate_all(sum(A), allowance(T, _N, A), S).

% ---- 出張の合計（セットの商品のときは、交通費を含む） ----
total(T, X) :- lodging_total(T, A), allowance_total(T, B), X is A + B.
