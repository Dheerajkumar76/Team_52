"""One test group per policy rule, including the edge cases."""

from datetime import date, time
from decimal import Decimal

import pytest

from app import rules
from app.rules import Status
from tests.conftest import FakeConn, make_bill, make_claim

G = "29ABCDE1234F1Z5"


# ---- R1.1 missing vendor / date / amount


@pytest.mark.parametrize("field", ["vendor", "bill_date", "amount"])
def test_r1_1_missing_field_fails(field):
    bill = make_bill(**{field: None, "missing_fields": [field]})
    assert rules.check_r1_1(make_claim(), bill).status == Status.FAIL


def test_r1_1_complete_bill_passes():
    assert rules.check_r1_1(make_claim(), make_bill()).status == Status.PASS


def test_r1_1_unclear_total_is_not_r1_1():
    bill = make_bill(amount=None, missing_fields=["amount_unclear", "amount"])
    assert rules.check_r1_1(make_claim(), bill).status == Status.PASS


# ---- R1.2 GST


def test_r1_2_missing_gst_at_1000_fails():
    bill = make_bill(amount=Decimal("1000"), gst_number=None)
    assert rules.check_r1_2(make_claim(), bill).status == Status.FAIL


def test_r1_2_missing_gst_at_999_passes():
    bill = make_bill(amount=Decimal("999"), gst_number=None)
    assert rules.check_r1_2(make_claim(), bill).status == Status.PASS


def test_r1_2_malformed_gst_fails():
    bill = make_bill(amount=Decimal("2000"), gst_number="29ABCDE1234")
    assert rules.check_r1_2(make_claim(), bill).status == Status.FAIL


def test_r1_2_valid_gst_passes():
    bill = make_bill(amount=Decimal("2000"), gst_number=G)
    assert rules.check_r1_2(make_claim(), bill).status == Status.PASS


# ---- R1.3 date inside the trip


@pytest.mark.parametrize(
    "day, expected",
    [
        (date(2026, 11, 3), Status.PASS),
        (date(2026, 11, 5), Status.PASS),
        (date(2026, 11, 2), Status.FAIL),
        (date(2026, 11, 6), Status.FAIL),
    ],
)
def test_r1_3_trip_dates_are_inclusive(day, expected):
    assert rules.check_r1_3(make_claim(), make_bill(bill_date=day)).status == expected


# ---- R1.4 late submission


@pytest.mark.parametrize(
    "submitted, expected",
    [
        (date(2026, 12, 5), Status.PASS),  # exactly 30 days after 5 Nov
        (date(2026, 12, 6), Status.FAIL),
    ],
)
def test_r1_4_thirty_day_limit(submitted, expected):
    result = rules.check_r1_4(make_claim(submitted_on=submitted), [make_bill()])[0]
    assert result.status == expected


# ---- R1.5 duplicates


def test_r1_5_same_bill_twice_in_a_claim_fails():
    bills = [make_bill(bill_id="B1"), make_bill(bill_id="B2")]
    results = rules.check_r1_5(make_claim(), bills)
    assert [r.status for r in results] == [Status.FAIL]
    assert results[0].bill_id == "B2"


def test_r1_5_vendor_case_does_not_matter():
    bills = [make_bill(bill_id="B1"), make_bill(bill_id="B2", vendor="KAVERI MESS")]
    assert rules.check_r1_5(make_claim(), bills)[0].status == Status.FAIL


def test_r1_5_different_amount_is_not_a_duplicate():
    bills = [make_bill(bill_id="B1"), make_bill(bill_id="B2", amount=Decimal("501"))]
    assert rules.check_r1_5(make_claim(), bills)[0].status == Status.PASS


def test_r1_5_bill_in_history_fails():
    conn = FakeConn(seen_before=True)
    assert rules.check_r1_5(make_claim(), [make_bill()], conn)[0].status == Status.FAIL


def test_r1_5_uses_sql_not_python_loops():
    conn = FakeConn()
    rules.check_r1_5(make_claim(), [make_bill()], conn)
    assert "claims_history" in conn.queries[0]


def test_r1_5_bill_without_number_cannot_be_matched():
    bills = [make_bill(bill_id="B1", bill_number=None), make_bill(bill_id="B2", bill_number=None)]
    assert rules.check_r1_5(make_claim(), bills)[0].status == Status.PASS


# ---- R1.6 unclear total


def test_r1_6_unclear_total_fails():
    bill = make_bill(amount=None, missing_fields=["amount_unclear"])
    assert rules.check_r1_6(make_claim(), bill).status == Status.FAIL


# ---- R2.1 daily meal cap


def test_r2_1_cap_exactly_800_passes():
    bills = [
        make_bill(bill_id="B1", amount=Decimal("500")),
        make_bill(bill_id="B2", amount=Decimal("300"), bill_number="M-2"),
    ]
    assert rules.check_r2_1(make_claim(), bills)[0].status == Status.PASS


def test_r2_1_801_fails():
    bills = [
        make_bill(bill_id="B1", amount=Decimal("500")),
        make_bill(bill_id="B2", amount=Decimal("301"), bill_number="M-2"),
    ]
    assert rules.check_r2_1(make_claim(), bills)[0].status == Status.FAIL


def test_r2_1_grade_g3_cap_is_1200():
    bills = [make_bill(amount=Decimal("1200"))]
    assert rules.check_r2_1(make_claim(grade="G3"), bills)[0].status == Status.PASS
    assert rules.check_r2_1(make_claim(grade="G2"), bills)[0].status == Status.FAIL


def test_r2_1_adds_meals_already_claimed_in_the_database():
    bills = [make_bill(amount=Decimal("500"))]
    conn = FakeConn(past_meals=Decimal("301"))
    assert rules.check_r2_1(make_claim(), bills, conn)[0].status == Status.FAIL
    assert (
        rules.check_r2_1(make_claim(), bills, FakeConn(past_meals=Decimal("300")))[0].status
        == Status.PASS
    )


def test_r2_1_different_days_are_separate():
    bills = [
        make_bill(bill_id="B1", amount=Decimal("700")),
        make_bill(
            bill_id="B2", amount=Decimal("700"), bill_date=date(2026, 11, 5), bill_number="M-2"
        ),
    ]
    assert rules.check_r2_1(make_claim(), bills)[0].status == Status.PASS


def test_r2_1_ignores_non_meal_bills():
    bills = [make_bill(category="hotel", amount=Decimal("3000"))]
    assert rules.check_r2_1(make_claim(), bills)[0].status == Status.PASS


# ---- R2.2 alcohol


@pytest.mark.parametrize("item", ["Beer", "Red wine x2", "Vodka shot", "Cocktail"])
def test_r2_2_alcohol_fails(item):
    assert (
        rules.check_r2_2(make_claim(), make_bill(line_items=["Veg meals", item])).status
        == Status.FAIL
    )


def test_r2_2_soft_drinks_pass():
    bill = make_bill(line_items=["Fresh lime soda", "Filter coffee"])
    assert rules.check_r2_2(make_claim(), bill).status == Status.PASS


def test_r2_2_ambiguous_item_is_unknown():
    assert (
        rules.check_r2_2(make_claim(), make_bill(line_items=["House brew"])).status
        == Status.UNKNOWN
    )


# ---- R3 cabs


def cab(**kw):
    base = {
        "category": "cab",
        "bill_time": time(21, 0),
        "pickup": "City Mall",
        "drop": "Hotel",
        "amount": Decimal("500"),
    }
    base.update(kw)
    return make_bill(**base)


def test_r3_1_cab_at_exactly_21_00_passes():
    assert rules.check_r3_1(make_claim(), cab()).status == Status.PASS


def test_r3_1_cab_at_20_59_fails():
    assert rules.check_r3_1(make_claim(), cab(bill_time=time(20, 59))).status == Status.FAIL


def test_r3_1_daytime_cab_to_airport_passes():
    bill = cab(bill_time=time(9, 0), drop="Chennai International Airport")
    assert rules.check_r3_1(make_claim(), bill).status == Status.PASS


def test_r3_1_daytime_cab_from_railway_station_passes():
    bill = cab(bill_time=time(9, 0), pickup="Bengaluru City Railway Station")
    assert rules.check_r3_1(make_claim(), bill).status == Status.PASS


def test_r3_1_daytime_cab_with_no_places_is_unknown():
    bill = cab(bill_time=time(9, 0), pickup=None, drop=None)
    assert rules.check_r3_1(make_claim(), bill).status == Status.UNKNOWN


def test_r3_2_missing_start_time_fails():
    assert rules.check_r3_2(make_claim(), cab(bill_time=None)).status == Status.FAIL


def test_r3_2_not_asked_of_non_cab_bills():
    assert rules.check_r3_2(make_claim(), make_bill()).status == Status.PASS


@pytest.mark.parametrize("amount, expected", [("1500", Status.PASS), ("1500.01", Status.FAIL)])
def test_r3_3_trip_cap(amount, expected):
    assert rules.check_r3_3(make_claim(), cab(amount=Decimal(amount))).status == expected


# ---- R4 hotels


def hotel(**kw):
    base = {"category": "hotel", "nights": 2, "amount": Decimal("8000")}
    base.update(kw)
    return make_bill(**base)


def test_r4_2_exactly_4000_a_night_passes():
    assert rules.check_r4_2(make_claim(), hotel()).status == Status.PASS


def test_r4_2_above_4000_without_approval_fails():
    assert rules.check_r4_2(make_claim(), hotel(amount=Decimal("8002"))).status == Status.FAIL


def test_r4_2_above_4000_with_approval_passes():
    claim = make_claim(prior_approval_id="PA-77")
    assert rules.check_r4_2(claim, hotel(amount=Decimal("9000"))).status == Status.PASS


def test_r4_3_missing_nights_fails():
    assert rules.check_r4_3(make_claim(), hotel(nights=None)).status == Status.FAIL


# ---- R5 trains


@pytest.mark.parametrize(
    "grade, cls, expected",
    [
        ("G1", "3A", Status.PASS),
        ("G1", "2A", Status.FAIL),
        ("G2", "SL", Status.PASS),
        ("G3", "2A", Status.PASS),
        ("G3", "1A", Status.FAIL),
        ("G4", "1A", Status.PASS),
        ("G1", "CC", Status.PASS),
    ],
)
def test_r5_1_class_by_grade(grade, cls, expected):
    bill = make_bill(category="train", travel_class=cls)
    assert rules.check_r5_1(make_claim(grade=grade), bill).status == expected


def test_r5_1_unrecognised_class_is_unknown():
    assert (
        rules.check_r5_1(make_claim(), make_bill(category="train", travel_class="EXEC")).status
        == Status.UNKNOWN
    )


# ---- R6.1 other expenses


def test_r6_1_other_category_fails():
    assert rules.check_r6_1(make_claim(), make_bill(category="other")).status == Status.FAIL


def test_r6_1_unclassified_is_unknown():
    assert rules.check_r6_1(make_claim(), make_bill(category=None)).status == Status.UNKNOWN


def test_r6_1_covered_category_passes():
    assert rules.check_r6_1(make_claim(), make_bill(category="meal")).status == Status.PASS


# ---- evaluate()


def test_evaluate_clean_claim_has_no_failures():
    results = rules.evaluate(make_claim(), [make_bill()])
    assert all(r.status == Status.PASS for r in results)


def test_evaluate_results_are_in_rule_order():
    results = rules.evaluate(make_claim(), [make_bill()])
    keys = [rules.rule_sort_key(r.rule_id) for r in results]
    assert keys == sorted(keys)


# ---- hubs and drinks as the hard set prints them


@pytest.mark.parametrize(
    "place",
    [
        "KIA Terminal 2",
        "ERS Jn",
        "Chennai Egmore Stn",
        "MAA Intl T1 - Departures",
        "BOM T2 Dep Level",
    ],
)
def test_r3_1_abbreviated_hubs_count_as_airport_or_station(place):
    bill = cab(bill_time=time(9, 0), pickup="Orion Tech Park", drop=place)
    assert rules.check_r3_1(make_claim(), bill).status == Status.PASS


@pytest.mark.parametrize("place", ["Bus Terminal", "Station Road", "Brigade Rd"])
def test_r3_1_a_bus_terminal_or_a_road_is_not_a_hub(place):
    bill = cab(bill_time=time(9, 0), pickup="Orion Tech Park", drop=place)
    assert rules.check_r3_1(make_claim(), bill).status == Status.FAIL


@pytest.mark.parametrize("item", ["LIIT", "House red (glass)", "Single malt 30ml", "Breezer"])
def test_r2_2_drinks_named_by_style_are_alcohol(item):
    bill = make_bill(line_items=["Veg meals", item])
    assert rules.check_r2_2(make_claim(), bill).status == Status.FAIL


def test_r2_2_malted_milk_is_not_alcohol():
    bill = make_bill(line_items=["Malted milk", "Red chilli chutney"])
    assert rules.check_r2_2(make_claim(), bill).status == Status.PASS
