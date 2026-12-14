"""Generate the HARD held-out set: messier bills where reading them takes real work.

    python -m scripts.generate_data      # the main set first: this reuses its employees and history
    python -m scripts.generate_hard      # seed 2027: writes data/raw_hard/

Why it exists: on the main set, rules plus regex scored 100% without any LLM call,
because the main bills come from a few fixed templates. This set keeps the same policy,
scenarios and labelling (scripts/policy_oracle.py), but changes how bills look:

- free-form layouts: itemised tables with CGST/SGST and round-off, "received with thanks"
  receipts with the amount in words, one-line POS slips
- distractor numbers: subtotals, pre-tax room tariff, booking time vs trip start time,
  booking date vs journey date, phone, table, PNR and train numbers
- OCR-style noise: O for 0 in totals, uneven spacing, upper-case headers
- categories never stated: "Hotel Ramya" is a restaurant, "Sapphire Stays" is a hotel
- hubs without the words "airport" or "station" ("KIA Terminal 2", "ERS Jn")
- drinks named by style only ("LIIT", "Breezer"), hotel nights only as arrival/departure

Outputs in data/raw_hard/ (gitignored, recreated by this script):
    claims.jsonl                 80 claims, IDs H0001..., bill IDs HB00001...
    bills_pdf/*.pdf              about 40% of bills, PDF only
    claims_history_extra.csv     past bills planted for duplicate and meal-cap scenarios
    labels_all.csv               claim_id, decision, rule_id, scenario, triggered
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path

from scripts.generate_data import RAW, SCENARIOS, Generator, write_csv
from scripts.policy_oracle import BillFacts, label_claim

ROOT = Path(__file__).resolve().parent.parent
HARD = ROOT / "data" / "raw_hard"
N_HARD = 80
N_HARD_CLAIMANTS = 60

HARD_CITIES = {
    "Chennai": ("33", "MAA Intl T1 - Departures", "Chennai Egmore Stn"),
    "Coimbatore": ("33", "CJB Arrivals Gate 2", "CBE Jn"),
    "Bengaluru": ("29", "KIA Terminal 2", "SBC City Stn (KSR)"),
    "Hyderabad": ("36", "RGIA Departure Ramp", "SC Stn Platform 1 exit"),
    "Mumbai": ("27", "BOM T2 Dep Level", "Mumbai Ctrl Stn"),
    "Kochi": ("32", "COK Intl Arrivals", "ERS Jn"),
}
HUBS = {name for _, airport, station in HARD_CITIES.values() for name in (airport, station)}
HARD_MEAL_VENDORS = [
    "Annapoorna Foods & Co",
    "The Tiffin Box",
    "Ruchi Caterers",
    "Spice Garden",
    "Cafe 9",
    "Hotel Ramya",
    "Sree Krishna Sweets",
    "Bawarchi Express",
]
HARD_CAB_VENDORS = [
    "Zoom Mobility Pvt Ltd",
    "RoadRunner Fleet Svcs",
    "Sri Murugan Travels",
    "GoEasy Rides",
]
HARD_HOTEL_VENDORS = [
    "Sapphire Stays",
    "The Orchid Residency",
    "Silver Oak Retreat",
    "Hotel Meenakshi Grand",
    "Bluebell Serviced Apartments",
]
HARD_OTHER_VENDORS = [
    ("Kiran Garments", ["Kurta set", "Belt"]),
    ("Sparkle Dry Cleaners", ["Dry clean - suit"]),
    ("Galaxy Multiplex", ["Recliner x2", "Nachos"]),
    ("TechZone Electronics", ["Power bank 10000mAh"]),
]
HARD_FOOD_ITEMS = [
    "Mini tiffin",
    "Ghee roast dosa",
    "Thali (unltd)",
    "Kothu parotta",
    "Mutton chukka",
    "Paneer tikka",
    "Sweet lassi",
    "Mineral water 1L",
    "Tea x2",
    "Pongal vada",
    "Fish curry meals",
    "Jeera rice",
]
HARD_ALCOHOL_ITEMS = [
    "Draught 500ml",
    "House red (glass)",
    "Single malt 30ml",
    "LIIT",
    "Pint - lager",
    "Breezer",
]
PURPOSES = ["Site visit", "Client meeting", "Go-live support", "Audit"]
HARD_LOCAL_PLACES = [
    "Orion Tech Park",
    "Client site, Anna Salai",
    "Brigade Rd",
    "Ritchie St",
    "Infopark Ph 2",
]

TRAIN_CLASS_NAMES = {
    "SL": ["Sleeper (SL)", "SLEEPER CLASS"],
    "CC": ["AC Chair Car", "CC"],
    "3A": ["AC 3 Tier", "3AC", "THIRD AC"],
    "2A": ["AC 2 Tier", "2AC", "SECOND AC"],
    "1A": ["First AC", "AC FIRST CLASS"],
}

ONES = [
    "",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
    "Eleven",
    "Twelve",
    "Thirteen",
    "Fourteen",
    "Fifteen",
    "Sixteen",
    "Seventeen",
    "Eighteen",
    "Nineteen",
]
TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def words_below_100(n: int) -> str:
    return ONES[n] if n < 20 else (TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else ""))


def rupees_in_words(n: int) -> str:
    """Whole rupees in Indian-style words, up to 99,99,999."""
    parts = []
    for value, name in ((100000, "Lakh"), (1000, "Thousand"), (100, "Hundred")):
        if n >= value:
            parts.append(f"{words_below_100(n // value)} {name}")
            n %= value
    if n:
        parts.append(words_below_100(n))
    return " ".join(parts) or "Zero"


class HardGenerator(Generator):
    def __init__(self, seed: int):
        super().__init__(seed)
        self.bill_prefix = "HB"
        self.trips_start, self.trips_end = date(2026, 7, 1), date(2026, 9, 10)
        self.cities = HARD_CITIES
        self.meal_vendors, self.cab_vendors = HARD_MEAL_VENDORS, HARD_CAB_VENDORS
        self.hotel_vendors, self.other_vendors = HARD_HOTEL_VENDORS, HARD_OTHER_VENDORS
        self.food_items, self.alcohol_items = HARD_FOOD_ITEMS, HARD_ALCOHOL_ITEMS
        self.local_places = HARD_LOCAL_PLACES

    # ----- formatting with noise ---------------------------------------------------

    def fmt_date(self, d: date) -> str:
        day = d.day
        suffix = "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
        common = [d.strftime("%d/%m/%Y"), d.isoformat(), d.strftime("%d %b %Y")]
        unusual = [
            d.strftime("%d.%m.%Y"),
            f"{day}{suffix} {d.strftime('%b')} '{d.strftime('%y')}",
            f"{d.strftime('%b')} {day}, {d.year}",
            d.strftime("%Y/%m/%d"),
            d.strftime("%d-%b-%Y"),
        ]
        return self.rng.choice(common if self.rng.random() < 0.5 else unusual)

    def fmt_time(self, t: time) -> str:
        return self.rng.choice(
            [
                t.strftime("%I:%M %p").lstrip("0"),
                t.strftime("%H.%M hrs"),
                t.strftime("%H%M"),
                t.strftime("%H:%M"),
            ]
        )

    def fmt_amount(self, a: Decimal) -> str:
        whole = f"{a:,.2f}"
        text = self.rng.choice(
            [
                whole,
                f"{int(a)}/-" if a == a.to_integral() else whole,
                f"Rs.{a}",
                f"₹ {whole}",
                f"INR{a}",
            ]
        )
        if self.rng.random() < 0.2:  # OCR reads zeros as the letter O
            text = text.replace("0", "O")
        return text

    def split_amount(self, total: Decimal, parts: int) -> list[Decimal]:
        if parts <= 1:
            return [total]
        cents = int(total * 100)
        cuts = sorted(self.rng.sample(range(1, cents), parts - 1))
        edges = [0, *cuts, cents]
        return [Decimal(edges[i + 1] - edges[i]) / 100 for i in range(parts)]

    def tax_lines(self, total: Decimal, rate: Decimal) -> tuple[Decimal, list[str]]:
        """Subtotal and tax lines that add up exactly to total (amounts include GST)."""
        subtotal = (total * 100 / (100 + rate)).quantize(Decimal("0.01"))
        tax = total - subtotal
        cgst = (tax / 2).quantize(Decimal("0.01"))
        half = rate / 2
        return subtotal, [
            f"Sub Total{' ' * self.rng.randint(1, 6)}{subtotal:,.2f}",
            f"CGST @{half}%  {cgst:,.2f}",
            f"SGST @{half}%  {tax - cgst:,.2f}",
        ]

    def total_block(self, bill: BillFacts, rate: Decimal) -> list[str]:
        if bill.amount_state == "missing":
            return []
        label = self.rng.choice(
            ["NET PAYABLE", "Amt Payable", "Bill Amount", "TOTAL (INR)", "Grand Ttl", "Total Rs."]
        )
        subtotal, taxes = self.tax_lines(bill.amount, rate)
        lines = taxes if self.rng.random() < 0.6 else []
        if bill.amount_state == "unclear":
            if self.rng.random() < 0.5:
                smudged = f"{bill.amount:,.2f}"
                pos = self.rng.randrange(len(smudged) - 3)
                smudged = smudged[:pos] + self.rng.choice("#?~") + smudged[pos + 1 :]
                return lines + [f"{label}  {smudged}"]
            other = bill.amount + self.money(40, 300)
            return lines + [
                f"{label}  {self.fmt_amount(bill.amount)}",
                f"Amount received  {self.fmt_amount(other)}",
            ]
        return lines + [f"{label}{' ' * self.rng.randint(1, 5)}{self.fmt_amount(bill.amount)}"]

    def header(self, bill: BillFacts, city: str) -> list[str]:
        lines = []
        if bill.vendor_visible:
            lines.append(bill.vendor.upper() if self.rng.random() < 0.5 else bill.vendor)
            lines.append(f"{self.fake.building_number()}, {self.fake.street_name()}, {city}")
        else:
            lines.append(self.rng.choice(["TAX INVOICE", "CASH BILL", "RECEIPT"]))
        lines.append(f"Ph: {self.rng.randint(6000000000, 9999999999)}")
        if bill.gstin:
            lines.append(
                f"{self.rng.choice(['GSTIN:', 'GST#', 'GSTIN/UIN :', 'GST Reg No.'])} {bill.gstin}"
            )
        return lines

    def ref_line(self, bill: BillFacts, extra: str = "") -> str:
        """Bill number and date in one of several real-world styles (one or two lines)."""
        number, shown = bill.bill_number, bill.date_visible
        when = self.fmt_date(bill.bill_date) if shown else ""
        style = self.rng.randrange(4)
        if style == 0:
            ref = f"Bill No : {number}" + (f"\nDate    : {when}" if shown else "")
        elif style == 1:
            ref = f"Inv: {number}" + (f"  Dt {when}" if shown else "")
        elif style == 2:
            ref = f"Receipt # {number}" + (f" dated {when}" if shown else "")
        else:
            ref = f"{when}  " * shown + f"No.{number}"
        return ref + extra

    # ----- one renderer per category -----------------------------------------------

    def render(self, bill: BillFacts, city: str) -> str:
        renderer = {
            "meal": self.render_meal,
            "cab": self.render_cab,
            "hotel": self.render_hotel,
            "train": self.render_train,
        }.get(bill.category, self.render_other)
        lines = renderer(bill, city)
        if self.rng.random() < 0.3:  # uneven spacing, as OCR often produces
            lines = [line.replace(" ", "  ", 1) for line in lines]
        return "\n".join(lines)

    def item_lines(self, items: list[str], amounts: list[Decimal] | None) -> list[str]:
        if amounts is None:
            return [f"  {item}" for item in items]
        return [
            f"  {item:<22}{self.rng.randint(1, 2)} x  {amt:,.2f}"
            for item, amt in zip(items, amounts)
        ]

    def render_meal(self, bill: BillFacts, city: str) -> list[str]:
        lines = self.header(bill, city)
        extra = f"  {self.fmt_time(bill.bill_time)}" if bill.bill_time else ""
        lines.append(self.ref_line(bill, extra) + f"  Tbl {self.rng.randint(1, 30)}")
        amounts = None
        if bill.amount_state != "missing":
            subtotal, _ = self.tax_lines(bill.amount, Decimal(5))
            amounts = self.split_amount(subtotal, len(bill.line_items))
        lines += ["Item                  Qty   Amt"] + self.item_lines(bill.line_items, amounts)
        lines += self.total_block(bill, Decimal(5))
        lines.append(self.rng.choice(["Thank you! Visit again", "** No exchange **", ""]))
        return lines

    def render_cab(self, bill: BillFacts, city: str) -> list[str]:
        lines = self.header(bill, city)
        lines.append(self.ref_line(bill))
        if self.rng.random() < 0.5:
            name = self.fake.name()
            words = rupees_in_words(int(bill.amount))
            if bill.amount_state == "ok" and self.rng.random() < 0.6:
                lines.append(f"Received with thanks from {name} a sum of Rupees {words} only")
            lines.append(f"towards cab hire from {bill.pickup} to {bill.drop}.")
        else:
            lines += [f"From : {bill.pickup}", f"To   : {bill.drop}"]
        if bill.time_visible and bill.bill_time:
            booked = (
                bill.bill_time.hour * 60 + bill.bill_time.minute - self.rng.randint(30, 200)
            ) % 1440
            if self.rng.random() < 0.5:
                lines.append(f"Booked at {booked // 60:02d}:{booked % 60:02d}")
            label = self.rng.choice(["Trip start", "Pick-up at", "Journey began", "Start time"])
            lines.append(f"{label}: {self.fmt_time(bill.bill_time)}")
        lines.append(
            f"Dist {self.rng.randint(4, 38)}.{self.rng.randint(0, 9)} km  "
            f"Wait {self.rng.randint(0, 25)} min"
        )
        lines += self.total_block(bill, Decimal(5))
        return lines

    def render_hotel(self, bill: BillFacts, city: str) -> list[str]:
        lines = self.header(bill, city)
        lines.append(self.ref_line(bill) + f"  Room {self.rng.randint(101, 815)}")
        if bill.nights_visible and bill.nights:
            arrival = bill.bill_date - timedelta(days=bill.nights)
            style = self.rng.random()
            if style < 0.5:
                lines.append(
                    f"Arrival {self.fmt_date(arrival)} "
                    f"{self.rng.randint(11, 22)}:{self.rng.choice(['05', '30', '48'])}"
                )
                lines.append(
                    f"Departure {self.fmt_date(bill.bill_date)} "
                    f"{self.rng.randint(7, 11)}:{self.rng.choice(['10', '25', '55'])}"
                )
            elif style < 0.8:
                lines.append(f"Stay: {bill.nights}N / {bill.nights + 1}D")
            else:
                lines.append(f"No. of nights: {bill.nights}")
            if bill.amount_state == "ok":
                pre_tax = (bill.amount * 100 / 112 / bill.nights).quantize(Decimal("0.01"))
                lines.append(f"Room tariff {pre_tax:,.2f} x {bill.nights}")
        lines += self.total_block(bill, Decimal(12))
        lines.append("Checkout time 11 AM. Subject to local jurisdiction.")
        return lines

    def render_train(self, bill: BillFacts, city: str) -> list[str]:
        lines = [
            "E-RESERVATION SLIP",
            bill.vendor if bill.vendor_visible else "",
            f"PNR {bill.bill_number[4:]}",
        ]
        lines.append(f"Train {self.rng.randint(12001, 22999)} / {self.fake.city().upper()} EXP")
        if bill.date_visible:
            booked = bill.bill_date - timedelta(days=self.rng.randint(2, 40))
            lines.append(f"Booked on {self.fmt_date(booked)}")
            lines.append(f"Date of Journey: {self.fmt_date(bill.bill_date)}")
        lines.append(f"Ref: {bill.bill_number}")
        if bill.gstin:
            lines.append(f"GSTIN {bill.gstin}")
        cls = self.rng.choice(TRAIN_CLASS_NAMES[bill.travel_class])
        lines.append(
            f"Class: {cls}   Coach B{self.rng.randint(1, 9)} / Berth {self.rng.randint(1, 72)}"
        )
        if bill.amount_state == "ok":
            fee = Decimal(self.rng.choice(["11.80", "17.70", "29.50"]))
            lines.append(f"Ticket fare {bill.amount - fee:,.2f}  Conv. fee {fee}")
        lines += self.total_block(bill, Decimal(0))[-2:] if bill.amount_state != "missing" else []
        return [line for line in lines if line]

    def render_other(self, bill: BillFacts, city: str) -> list[str]:
        lines = self.header(bill, city)
        lines.append(self.ref_line(bill))
        amounts = None
        if bill.amount_state != "missing":
            subtotal, _ = self.tax_lines(bill.amount, Decimal(18))
            amounts = self.split_amount(subtotal, len(bill.line_items))
        lines += self.item_lines(bill.line_items, amounts)
        lines += self.total_block(bill, Decimal(18))
        return lines

    # ----- main --------------------------------------------------------------------

    def load_base(self) -> list[dict]:
        missing = [n for n in ("employees.csv", "claims_history.csv") if not (RAW / n).exists()]
        if missing:
            raise SystemExit(
                f"missing {missing} in data/raw: run python -m scripts.generate_data first"
            )
        with open(RAW / "employees.csv", encoding="utf-8", newline="") as f:
            employees = list(csv.DictReader(f))
        with open(RAW / "claims_history.csv", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):  # base history counts for duplicates and meal caps
                self.history.add(
                    row["employee_id"],
                    date.fromisoformat(row["claim_date"]),
                    row["vendor"],
                    row["bill_number"],
                    Decimal(row["amount"]),
                    row["category"],
                )
        return employees

    def run(self) -> None:
        HARD.mkdir(parents=True, exist_ok=True)
        pdf_dir = HARD / "bills_pdf"
        pdf_dir.mkdir(exist_ok=True)
        employees = self.load_base()
        claimants = self.rng.sample(employees, N_HARD_CLAIMANTS)

        total = sum(SCENARIOS.values())
        plan = [name for name, w in SCENARIOS.items() for _ in range(w * N_HARD // total)]
        plan += ["clean"] * (N_HARD - len(plan))
        self.rng.shuffle(plan)

        built = []
        for i, scenario in enumerate(plan, start=1):
            pool = (
                [e for e in claimants if e["grade"] != "G4"]
                if scenario == "train_class"
                else claimants
            )
            claim, city = self.clean_trip(f"H{i:04d}", self.rng.choice(pool))
            self.apply(scenario, claim, city)
            self.rng.shuffle(claim.bills)
            built.append((claim, city, scenario))

        rows, claims_out = [], []
        for claim, city, scenario in built:
            for bill in claim.bills:  # ground truth the oracle's keyword checks cannot read
                if bill.category == "meal":
                    bill.has_alcohol = any(item in HARD_ALCOHOL_ITEMS for item in bill.line_items)
                if bill.category == "cab":
                    bill.at_transport_hub = bill.pickup in HUBS or bill.drop in HUBS
            decision, rule_id, triggered = label_claim(claim, self.history)
            rows.append(
                {
                    "claim_id": claim.claim_id,
                    "decision": decision,
                    "rule_id": rule_id,
                    "scenario": scenario,
                    "triggered": " ".join(triggered),
                }
            )
            bills_out = []
            for bill in claim.bills:
                text = self.render(bill, city)
                if self.rng.random() < 0.4:
                    pdf_path = pdf_dir / f"{bill.bill_id}.pdf"
                    self.write_pdf(pdf_path, text)
                    bills_out.append(
                        {
                            "bill_id": bill.bill_id,
                            "raw_text": None,
                            "pdf_path": pdf_path.relative_to(ROOT).as_posix(),
                        }
                    )
                else:
                    bills_out.append({"bill_id": bill.bill_id, "raw_text": text, "pdf_path": None})
            claims_out.append(
                {
                    "claim_id": claim.claim_id,
                    "employee_id": claim.employee_id,
                    "grade": claim.grade,
                    "trip_purpose": f"{self.rng.choice(PURPOSES)}, {city}",
                    "travel_start": claim.travel_start.isoformat(),
                    "travel_end": claim.travel_end.isoformat(),
                    "submitted_on": claim.submitted_on.isoformat(),
                    "prior_approval_id": claim.prior_approval_id,
                    "bills": bills_out,
                }
            )

        write_csv(
            HARD / "claims_history_extra.csv",
            self.history_rows,
            ["employee_id", "claim_date", "vendor", "bill_number", "amount", "category"],
        )
        write_csv(
            HARD / "labels_all.csv",
            rows,
            ["claim_id", "decision", "rule_id", "scenario", "triggered"],
        )
        with open(HARD / "claims.jsonl", "w", encoding="utf-8", newline="\n") as f:
            for c in claims_out:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
        print(
            f"hard seed={self.seed} claims={len(claims_out)} "
            f"bills={sum(len(c['bills']) for c in claims_out)} "
            f"extra_history={len(self.history_rows)}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=2027)
    HardGenerator(parser.parse_args().seed).run()


if __name__ == "__main__":
    main()
