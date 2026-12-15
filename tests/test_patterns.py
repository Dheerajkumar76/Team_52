"""Tests for the tolerant second extraction pass (app/patterns.py)."""

from datetime import date, time
from decimal import Decimal

import pytest

from app.patterns import (
    dates_in,
    find_bill_date,
    find_category,
    find_total,
    find_vendor,
    normalise_class,
    parse_time_loose,
    tolerant_fill,
)
from app.schemas import Category, ExtractedBill


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Receipt # M-23834 dated 2026-08-03  2:30 PM", date(2026, 8, 3)),
        ("Inv: M-1  Dt 15th Jul '26", date(2026, 7, 15)),
        ("Date of Journey: Jul 15, 2026", date(2026, 7, 15)),
        ("No.M-4 03.11.2026", date(2026, 11, 3)),
        ("Aug  5, 2026  No.M-55683", date(2026, 8, 5)),
        ("2026/11/03", date(2026, 11, 3)),
        ("03-Nov-2026", date(2026, 11, 3)),
    ],
)
def test_dates_in_common_formats(text, expected):
    assert dates_in(text) == [expected]


def test_words_and_bill_numbers_are_not_dates():
    assert dates_in("Receipt # M-23834 dated soon") == []
    assert dates_in("Bill No : CB-12345") == []


def test_booking_date_is_not_the_journey_date():
    lines = ["Booked on 2026-07-06", "Date of Journey: 25/07/2026"]
    assert find_bill_date(lines) == date(2026, 7, 25)


def test_stay_dates_are_not_the_bill_date():
    assert find_bill_date(["Check-in: 04 Oct 2026", "Check-out: 07/10/2026"]) is None


@pytest.mark.parametrize(
    "lines,expected",
    [
        (["Sub Total 1,142.86", "CGST @2.5% 28.57", "NET PAYABLE 1,200.00"], Decimal("1200.00")),
        (["Grand Ttl  ₹ 6,9O3.OO"], Decimal("6903.00")),  # letter O read for zero
        (["Amt Payable 4720/-"], Decimal("4720.00")),
        (["Bill Amount    Rs.1186.00"], Decimal("1186.00")),
    ],
)
def test_totals(lines, expected):
    assert find_total(lines) == (expected, False)


def test_two_different_totals_or_a_smudge_are_unclear():
    assert find_total(["TOTAL (INR) 1,240.00", "Amount received 1,420.00"]) == (None, True)
    assert find_total(["NET PAYABLE 1,2#0.00"]) == (None, True)


def test_subtotal_alone_is_not_a_total():
    assert find_total(["Sub Total 500.00"]) == (None, False)


@pytest.mark.parametrize(
    "value,expected",
    [("9:15 PM", time(21, 15)), ("21.15 hrs", time(21, 15)), ("2115", time(21, 15))],
)
def test_times(value, expected):
    assert parse_time_loose(value) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("PNR 7640830524\nDate of Journey: 25/07/2026", Category.TRAIN),
        ("towards cab hire from Brigade Rd to Hotel.", Category.CAB),
        ("Stay: 2N / 3D\nRoom tariff 2,000 x 2", Category.HOTEL),
        ("Kiran Garments\n  Kurta set", Category.OTHER),
        ("HOTEL RAMYA\nNo.M-55683 8:30 AM Tbl 30\nItem Qty Amt", Category.MEAL),
    ],
)
def test_category_from_content_not_vendor_name(text, expected):
    assert find_category(text) == expected


@pytest.mark.parametrize(
    "value,expected",
    [("AC 3 Tier", "3A"), ("THIRD AC", "3A"), ("2AC", "2A"), ("First AC", "1A"),
     ("SLEEPER CLASS", "SL"), ("CC Coach B8 / Berth 49", "CC"), ("Business", None)],
)  # fmt: skip
def test_train_class_names(value, expected):
    assert normalise_class(value) == expected


def test_generic_header_and_address_are_not_vendors():
    assert find_vendor(["E-RESERVATION SLIP", "RailConnect e-Ticket"]) == "RailConnect e-Ticket"
    assert find_vendor(["TAX INVOICE", "Ph: 9999999999"]) is None
    assert find_vendor(["12, Sarkar Circle, Mumbai"]) is None


def test_fill_never_overwrites_a_clean_first_pass_value():
    first = ExtractedBill(bill_id="B1", vendor="Kaveri Mess", bill_date=date(2026, 11, 3))
    filled = tolerant_fill(first, "Kaveri Mess\nDt 05/11/2026\nTOTAL: Rs 400.00")
    assert filled.bill_date == date(2026, 11, 3)
    assert filled.amount == Decimal("400.00")


def test_fill_cleans_vendor_spacing_and_long_bill_numbers():
    first = ExtractedBill(
        bill_id="B1", vendor="ANNAPOORNA  FOODS & CO", bill_number="M-24283 dated 23/07/2026"
    )
    filled = tolerant_fill(first, "ANNAPOORNA  FOODS & CO\nBill No : M-24283 dated 23/07/2026")
    assert filled.vendor == "ANNAPOORNA FOODS & CO"
    assert filled.bill_number == "M-24283"
