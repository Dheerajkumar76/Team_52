"""Extraction: regex first, LLM only for critical gaps, never a guessed value."""

from datetime import date, time
from decimal import Decimal

import pytest

from app import extract as ex
from app.llm import LLMUnavailable
from app.schemas import BillInput, Category

MEAL = """Kaveri Mess
Deep Marg, Mumbai
GSTIN/UIN: 27NPQPS5642P3ZH
Bill No: M-43210
Date: 11-11-26
Time: 13:45
Items:
  Paneer butter masala
  Fresh lime soda
Total Amount: INR 1,476.25
This is a computer generated bill"""

CAB = """QuickGo Taxi
Rau Zila, Hyderabad
Bill No: CB-1
Date: 21 Nov 2026
Pickup: Hyderabad Airport
Drop: Hotel
Trip start: 09:20 PM
Total Amount: ₹262.00"""

HOTEL = """Palm Grove Business Hotel
Kale Chowk, Hyderabad
GSTIN: 36NZACL9732N6ZX
Invoice No: H-20570
Date: 31/10/2026
Check-in: 30/10/2026
Check-out: 2026-11-01
Room type: Deluxe
Grand Total: Rs 2980.00"""

TRAIN = """RAILCONNECT E-TICKET
Bhatia, Bengaluru
Receipt #: PNR-1
Date: 2026-11-08
Class: 3a
Total: Rs. 1,282.00"""


def bill(text):
    return BillInput(bill_id="B1", raw_text=text)


def run(text):
    return ex.extract(bill(text), use_llm=False)


def test_meal_bill_fields():
    b = run(MEAL)
    assert b.vendor == "Kaveri Mess"
    assert b.bill_number == "M-43210"
    assert b.bill_date == date(2026, 11, 11)
    assert b.amount == Decimal("1476.25")
    assert b.category == Category.MEAL
    assert b.gst_number == "27NPQPS5642P3ZH"
    assert b.line_items == ["Paneer butter masala", "Fresh lime soda"]
    assert b.missing_fields == []


def test_cab_bill_time_and_places():
    b = run(CAB)
    assert b.category == Category.CAB
    assert b.bill_time == time(21, 20)
    assert b.pickup == "Hyderabad Airport"
    assert b.amount == Decimal("262.00")
    assert "gst_number" in b.missing_fields


def test_hotel_nights_from_check_in_and_check_out():
    b = run(HOTEL)
    assert b.category == Category.HOTEL
    assert b.nights == 2
    assert b.bill_date == date(2026, 10, 31)  # the bill date, not the check-in date


def test_hotel_nights_from_a_count():
    b = run(HOTEL.replace("Check-in: 30/10/2026\nCheck-out: 2026-11-01", "Room nights: 3"))
    assert b.nights == 3


def test_hotel_without_nights_is_flagged():
    b = run(HOTEL.replace("Check-in: 30/10/2026\nCheck-out: 2026-11-01\n", ""))
    assert b.nights is None and "nights" in b.missing_fields


def test_train_class_is_upper_cased():
    b = run(TRAIN)
    assert b.category == Category.TRAIN and b.travel_class == "3A"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Date: 2026-11-12", date(2026, 11, 12)),
        ("Date: 12-11-26", date(2026, 11, 12)),
        ("Date: 12/11/2026", date(2026, 11, 12)),
        ("Date: 12 Nov 2026", date(2026, 11, 12)),
        ("Date: 2 Nov 2026", date(2026, 11, 2)),
    ],
)
def test_four_date_formats(text, expected):
    assert run("Some Cafe\n" + text + "\nItems:\n  Tea\nTotal: Rs 50").bill_date == expected


@pytest.mark.parametrize("total", ["Rs 450", "Rs. 450.00", "₹450", "INR 450.0", "450"])
def test_amount_formats(total):
    assert run(f"Some Cafe\nDate: 2026-11-12\nItems:\n  Tea\nTotal: {total}").amount == Decimal(
        "450.00"
    )


@pytest.mark.parametrize("label", ["Total", "TOTAL", "Grand Total", "Net Amount", "Total Amount"])
def test_total_labels(label):
    assert run(f"Some Cafe\nDate: 2026-11-12\nItems:\n  Tea\n{label}: Rs 99").amount == Decimal(
        "99.00"
    )


def test_two_different_totals_are_unclear_not_guessed():
    b = run(HOTEL + "\n------\nAmount payable: INR 3,101.00")
    assert b.amount is None
    assert "amount_unclear" in b.missing_fields


def test_unreadable_total_is_unclear():
    b = run("Some Cafe\nDate: 2026-11-12\nItems:\n  Tea\nTotal: Rs 4?5#")
    assert b.amount is None and "amount_unclear" in b.missing_fields


def test_no_total_line_is_missing_not_unclear():
    b = run("\n".join(line for line in MEAL.splitlines() if "Total" not in line))
    assert b.amount is None
    assert "amount" in b.missing_fields and "amount_unclear" not in b.missing_fields


def test_address_line_is_not_taken_as_vendor():
    b = run(MEAL.replace("Kaveri Mess\n", ""))
    assert b.vendor is None and "vendor" in b.missing_fields


def test_missing_date_is_flagged():
    b = run(MEAL.replace("Date: 11-11-26\n", ""))
    assert b.bill_date is None and "bill_date" in b.missing_fields


def test_malformed_gstin_is_kept_for_the_rule_to_judge():
    assert run(MEAL.replace("27NPQPS5642P3ZH", "27NPQPS56")).gst_number == "27NPQPS56"


def test_laundry_is_other():
    assert (
        run(
            "QUICKWASH LAUNDRY\nA Road, Pune\nDate: 2026-11-12\n  Laundry - 8 pcs\nTotal: Rs 276"
        ).category
        == Category.OTHER
    )


def test_unrecognisable_bill_has_no_category():
    assert run("Mystery Shop\nDate: 2026-11-12\nTotal: Rs 276").category is None


def test_empty_pdf_path_gives_an_unreadable_bill(tmp_path):
    b = ex.extract(BillInput(bill_id="B9", pdf_path=str(tmp_path / "nope.pdf")))
    assert "unreadable" in b.missing_fields and b.amount is None


def test_pdf_text_is_read(tmp_path):
    from reportlab.pdfgen import canvas

    path = tmp_path / "bill.pdf"
    pdf = canvas.Canvas(str(path))
    y = 800
    for line in MEAL.splitlines():
        pdf.drawString(50, y, line.replace("₹", "Rs"))
        y -= 14
    pdf.save()
    b = ex.extract(BillInput(bill_id="B2", pdf_path=str(path)), use_llm=False)
    assert b.vendor == "Kaveri Mess" and b.amount == Decimal("1476.25")


# ---- LLM fallback


def no_vendor():
    return MEAL.replace("Kaveri Mess\n", "")


def test_llm_is_not_called_when_regex_finds_everything(monkeypatch):
    def boom(*args):
        raise AssertionError("LLM called for a clean bill")

    monkeypatch.setattr(ex, "chat_json", boom)
    assert ex.extract(bill(MEAL)).vendor == "Kaveri Mess"


def test_llm_value_found_on_the_bill_is_accepted(monkeypatch):
    # The first line is an address, so regex finds no vendor; the name is further down.
    text = "Deep Marg, Mumbai\nOpen daily at Spice Hut\n" + MEAL.split("\n", 2)[2]
    monkeypatch.setattr(ex, "chat_json", lambda *a: {"vendor": "Spice Hut"})
    assert ex.extract(bill(text)).vendor == "Spice Hut"


def test_llm_value_not_on_the_bill_is_dropped(monkeypatch):
    monkeypatch.setattr(ex, "chat_json", lambda *a: {"vendor": "Totally Invented Ltd"})
    b = ex.extract(bill(no_vendor()))
    assert b.vendor is None and "vendor" in b.missing_fields


def test_llm_cannot_overwrite_a_regex_value(monkeypatch):
    monkeypatch.setattr(ex, "chat_json", lambda *a: {"vendor": "Other", "amount": 1})
    b = ex.extract(bill(MEAL.replace("Date: 11-11-26\n", "")))
    assert b.vendor == "Kaveri Mess" and b.amount == Decimal("1476.25")


def test_llm_amount_must_appear_on_the_bill(monkeypatch):
    text = MEAL.replace("Total Amount: INR 1,476.25\n", "")
    monkeypatch.setattr(ex, "chat_json", lambda *a: {"amount": 999})
    assert ex.extract(bill(text)).amount is None


def test_llm_unavailable_leaves_the_field_missing(monkeypatch):
    def down(*args):
        raise LLMUnavailable("no key")

    monkeypatch.setattr(ex, "chat_json", down)
    b = ex.extract(bill(no_vendor()))
    assert b.vendor is None and "vendor" in b.missing_fields


def test_llm_crash_does_not_break_extraction(monkeypatch):
    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(ex, "chat_json", broken)
    assert ex.extract(bill(no_vendor())).amount == Decimal("1476.25")


# ---- messy real-world layouts (the hard set): the same facts in other shapes

HARD_CAB = """ROADRUNNER FLEET SVCS
49, Dua Circle, Kochi
Ph: 8728704555
GSTIN/UIN : 32ZUJBU7684X6ZO
11 Jul 2026  No.CB-32586
towards cab hire from Orion Tech Park to Hotel.
Booked at 20:42
Journey began: 9:50 PM
Dist 29.4 km  Wait 6 min
Amt Payable INR874.OO"""

HARD_HOTEL = """Sapphire Stays
99/07, Hora, Chennai
GSTIN: 33QTWEW6970G8ZP
Inv: H-74344  Dt 2026-08-05  Room 605
Arrival 03/08/2026 14:48
Departure 05-Aug-2026 10:10
Room tariff 1,801.79 x 2
Sub Total 3,603.58
CGST @6%  216.21
Total Rs.   4000/-
Checkout time 11 AM."""

HARD_TRAIN = """E-RESERVATION SLIP
RailConnect e-Ticket
PNR 4759736918
Train 15483 / RAIGANJ EXP
Booked on Jun 2, 2026
Date of Journey: 4th Aug '26
Ref: PNR-4759736918
GSTIN 07LVIKO4604G1ZF
Class: AC 3 Tier   Coach B8 / Berth 40
Ticket fare 2,029.50  Conv. fee 29.50
Grand Ttl    2,059.00"""

HARD_MEAL = """BAWARCHI EXPRESS
86/80, Shetty Ganj, Kochi
GST# 32RHIQB1881A3ZZ
Receipt # M-78846 dated 12.07.2026 1415 Tbl 30
Item                  Qty   Amt
  Tea x2                1 x  144.61
  Draught 500ml         1 x  558.36
Sub Total 920.00
NET PAYABLE Rs 966.OO"""


def test_hard_cab_bill():
    b = run(HARD_CAB)
    assert b.category == Category.CAB
    assert b.vendor == "ROADRUNNER FLEET SVCS"
    assert b.bill_number == "CB-32586"
    assert b.bill_date == date(2026, 7, 11)
    assert b.bill_time == time(21, 50)  # the trip start, not the 20:42 booking time
    assert (b.pickup, b.drop) == ("Orion Tech Park", "Hotel")
    assert b.amount == Decimal("874.00")  # "874.OO": OCR wrote the letter O for zero
    assert b.missing_fields == []


def test_hard_hotel_nights_come_from_arrival_and_departure():
    b = run(HARD_HOTEL)
    assert b.category == Category.HOTEL
    assert b.bill_date == date(2026, 8, 5)
    assert b.nights == 2
    assert b.amount == Decimal("4000")  # "4000/-", and not the Sub Total
    assert b.bill_number == "H-74344"


def test_hard_hotel_departure_is_not_taken_as_the_bill_date():
    text = HARD_HOTEL.replace("Inv: H-74344  Dt 2026-08-05  Room 605", "Inv: H-74344  Room 605")
    b = run(text)
    assert b.bill_date is None and "bill_date" in b.missing_fields


def test_hard_train_ignores_the_booking_date_and_reads_the_class_name():
    b = run(HARD_TRAIN)
    assert b.category == Category.TRAIN
    assert b.vendor == "RailConnect e-Ticket"
    assert b.bill_date == date(2026, 8, 4)  # Date of Journey, not "Booked on"
    assert b.travel_class == "3A"
    assert b.bill_number == "PNR-4759736918"
    assert b.amount == Decimal("2059.00")


def test_hard_meal_items_hide_alcohol_by_style_not_by_word():
    b = run(HARD_MEAL)
    assert b.category == Category.MEAL
    assert b.bill_date == date(2026, 7, 12)
    assert b.line_items == ["Tea x2", "Draught 500ml"]
    assert b.gst_number == "32RHIQB1881A3ZZ"
    assert b.amount == Decimal("966.00")


@pytest.mark.parametrize(
    "printed, expected",
    [
        ("2026-08-03", date(2026, 8, 3)),
        ("03/08/2026", date(2026, 8, 3)),
        ("03.08.2026", date(2026, 8, 3)),
        ("2026/08/03", date(2026, 8, 3)),
        ("03-Aug-2026", date(2026, 8, 3)),
        ("3rd Aug '26", date(2026, 8, 3)),
        ("Aug 3, 2026", date(2026, 8, 3)),
        ("03-08-26", date(2026, 8, 3)),
    ],
)
def test_every_printed_date_layout_is_read(printed, expected):
    assert run(f"Spice Hut\nBill No: M-1\nDt {printed} 1415\nTotal: Rs 100").bill_date == expected


def test_a_bare_date_that_starts_a_line_is_the_bill_date():
    assert run("Spice Hut\n02/08/2026  No.CB-7\nTotal: Rs 100").bill_date == date(2026, 8, 2)


@pytest.mark.parametrize(
    "label",
    ["NET PAYABLE", "Amt Payable", "Bill Amount", "TOTAL (INR)", "Grand Ttl", "Total Rs."],
)
def test_other_total_labels(label):
    assert run(f"Spice Hut\n{label}   Rs.525.00").amount == Decimal("525.00")


def test_a_smudged_total_is_unclear():
    b = run("Spice Hut\nBill No: M-1\nTOTAL (INR)  4#4.00")
    assert b.amount is None and "amount_unclear" in b.missing_fields


def test_amount_received_that_differs_from_the_total_is_two_totals():
    b = run("Spice Hut\nGrand Ttl  Rs.525.00\nAmount received  Rs.640.00")
    assert b.amount is None and "amount_unclear" in b.missing_fields


def test_a_title_line_is_not_the_vendor():
    b = run("TAX INVOICE\nPh: 9876543210\nBill No: M-1\nTotal: Rs 100")
    assert b.vendor is None and "vendor" in b.missing_fields


def test_uneven_spacing_does_not_change_the_vendor():
    assert run("KIRAN  GARMENTS\nBill  No : R-1\nTotal: Rs 100").vendor == "KIRAN GARMENTS"


@pytest.mark.parametrize(
    "vendor, items",
    [
        ("Kiran Garments", ["Kurta set  1 x 659.95"]),
        ("Sparkle Dry Cleaners", ["Dry clean - suit  1 x 300.00"]),
        ("Galaxy Multiplex", ["Recliner x2  1 x 700.00"]),
    ],
)
def test_non_travel_bills_are_other(vendor, items):
    assert run("\n".join([vendor, "Bill No: R-1", *items, "Grand Ttl 100.00"])).category == (
        Category.OTHER
    )


def test_llm_date_is_accepted_when_the_bill_prints_it_in_another_layout(monkeypatch):
    # The model answers YYYY-MM-DD; the bill prints "4th Aug '26". Any printed layout grounds it.
    text = "Spice Hut\nBill No: M-1\nTotal: Rs 100\nBilled 4th Aug '26"
    monkeypatch.setattr(ex, "chat_json", lambda *a: {"bill_date": "2026-08-04"})
    assert ex.extract(bill(text)).bill_date == date(2026, 8, 4)


def test_llm_date_not_printed_on_the_bill_is_dropped(monkeypatch):
    text = "Spice Hut\nBill No: M-1\nTotal: Rs 100\nBilled 4th Aug '26"
    monkeypatch.setattr(ex, "chat_json", lambda *a: {"bill_date": "2026-08-05"})
    assert ex.extract(bill(text)).bill_date is None


def test_gstin_line_is_not_read_as_the_bill_number():
    # "GST Reg No. 27..." carries a number after "No." too; the bill number is further down.
    text = (
        "SPICE GARDEN\n99/148, Thaman Street, Mumbai\nGST Reg No. 27DWKQW0186I2Z1\n"
        "09/07/2026 No.M-74530 20.45 hrs Tbl 26\nItem Qty Amt\n  Pongal vada 1 x 448.57\n"
        "Bill Amount 471/-"
    )
    b = run(text)
    assert b.bill_number == "M-74530"
    assert b.gst_number == "27DWKQW0186I2Z1"


def test_room_and_table_numbers_are_not_bill_numbers():
    assert run("Spice Hut\nRoom No. 12A\nTbl No. 5\nTotal: Rs 100").bill_number is None


def test_house_number_in_the_address_is_not_the_bill_number():
    text = (
        "ZOOM MOBILITY PVT LTD\nH.No. 015, Dey Circle, Bengaluru\n2026/07/26 No.CB-4925\n"
        "Amt Payable INR330.00"
    )
    assert run(text).bill_number == "CB-4925"
