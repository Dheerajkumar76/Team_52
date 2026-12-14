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
