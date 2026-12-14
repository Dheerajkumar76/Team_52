"""Generate the synthetic dataset for the Expense Claim Checker. Owner: Member 1.

One seeded run creates everything, so the same seed always gives the same data:

    python -m scripts.generate_data            # default seed 52
    python -m scripts.generate_data --seed 7

Outputs (all under data/raw/, which is gitignored and recreated by this script):
    employees.csv          employees and grades
    claims_history.csv     about 50,000 past reimbursed bills
    claims.jsonl           one claim per line, in the app.schemas.ClaimInput shape
    bills_pdf/*.pdf        bills that are submitted as PDFs only
    labels_all.csv         claim_id, decision, rule_id, scenario (split.py divides it)

Every claim starts from a clean trip that follows the policy. A scenario then
breaks one rule (sometimes two) on purpose. The label is NOT taken from the
scenario: scripts/policy_oracle.py works it out from the true bill facts, so
accidental violations are labelled correctly too.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import string
from dataclasses import replace
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path

from faker import Faker
from reportlab.lib.pagesizes import A5
from reportlab.pdfgen import canvas

from scripts.policy_oracle import (
    MAX_TRAIN_RANK,
    MEAL_CAP,
    TRAIN_CLASS_RANK,
    BillFacts,
    ClaimFacts,
    HistoryIndex,
    label_claim,
)

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"

N_EMPLOYEES = 300
N_CLAIM_EMPLOYEES = 60  # claims come from a subset, so history overlaps with them
N_HISTORY = 50_000
N_CLAIMS = 130
HISTORY_START = date(2024, 10, 1)
HISTORY_END = date(2026, 9, 30)
TRIPS_START = date(2026, 10, 1)
TRIPS_END = date(2026, 11, 25)

# Invented vendors only: no real companies.
CITIES = {
    "Chennai": ("33", "Chennai International Airport", "Chennai Central Railway Station"),
    "Coimbatore": ("33", "Coimbatore International Airport", "Coimbatore Junction"),
    "Bengaluru": ("29", "Kempegowda Airport Terminal 2", "Bengaluru City Railway Station"),
    "Hyderabad": ("36", "Hyderabad Airport Departures", "Secunderabad Junction"),
    "Mumbai": ("27", "Mumbai Airport Terminal 2", "Mumbai Central Railway Station"),
    "Kochi": ("32", "Kochi Airport Arrivals", "Ernakulam Junction"),
}
MEAL_VENDORS = [
    "Sri Ganesh Bhavan",
    "Spice Route Kitchen",
    "Green Leaf Veg Restaurant",
    "Annam Tiffin Centre",
    "Kaveri Mess",
    "Coastal Curry House",
    "Urban Tandoor",
    "Brew and Bite Cafe",
    "Royal Biryani Point",
    "Malgudi Meals",
]
CAB_VENDORS = [
    "CityRide Cabs",
    "QuickGo Taxi",
    "MetroCab Services",
    "SafeRide Travels",
    "Nila Call Taxi",
]
HOTEL_VENDORS = [
    "Hotel Sapphire Inn",
    "Lotus Residency",
    "Grand Orchid Suites",
    "Hotel Silverline",
    "Palm Grove Business Hotel",
    "Lakeview Comfort Stay",
]
TRAIN_VENDOR = "RailConnect e-Ticket"
OTHER_VENDORS = [
    ("StyleMart Apparel", ["Formal shirt", "Trousers"]),
    ("QuickWash Laundry", ["Laundry - 8 pcs"]),
    ("Funzone Cinemas", ["Movie ticket x2", "Popcorn combo"]),
]
FOOD_ITEMS = [
    "Masala dosa",
    "Idli vada",
    "Veg meals",
    "Chicken biryani",
    "Paneer butter masala",
    "Butter naan x2",
    "Filter coffee",
    "Fresh lime soda",
    "Curd rice",
    "Parotta x2",
    "Veg pulao",
    "Gobi manchurian",
]
ALCOHOL_ITEMS = ["Beer 650ml", "Red wine glass", "Whisky 60ml", "Cocktail - mojito"]
LOCAL_PLACES = [
    "Tidel Park",
    "Guindy Industrial Estate",
    "Client office, MG Road",
    "City Mall",
    "Tech Park Gate 3",
]
TRIP_PURPOSES = [
    "Client visit",
    "Vendor audit",
    "Implementation support",
    "Training workshop",
    "Quarterly review meeting",
    "Hospital onboarding",
    "Sales demo",
]

# Scenario weights. "clean" claims follow every rule; the rest break one on purpose.
SCENARIOS = {
    "clean": 30,
    "clean_edge": 9,  # at a limit but still allowed: meals at cap, cab at 21:00, approved hotel
    "dup_in_claim": 3,
    "dup_history": 3,
    "missing_field": 5,
    "gst_missing": 5,
    "unclear_total": 4,
    "date_outside_trip": 4,
    "late_submission": 4,
    "meal_cap": 4,
    "meal_cap_history": 3,
    "alcohol": 4,
    "cab_daytime": 5,
    "cab_no_time": 3,
    "cab_over_cap": 3,
    "hotel_no_approval": 4,
    "hotel_no_nights": 3,
    "train_class": 4,
    "other_expense": 3,
    "combo": 5,
}


class Generator:
    def __init__(self, seed: int):
        self.seed = seed
        self.rng = random.Random(seed)
        Faker.seed(seed)
        self.fake = Faker("en_IN")
        self.bill_counter = 0
        self.history_rows: list[dict] = []
        self.history = HistoryIndex()
        self.used_dates: dict[str, set] = {}
        # Vocabulary and settings on the instance, so scripts/generate_hard.py can swap them.
        self.bill_prefix = "B"
        self.trips_start, self.trips_end = TRIPS_START, TRIPS_END
        self.cities = CITIES
        self.meal_vendors, self.cab_vendors = MEAL_VENDORS, CAB_VENDORS
        self.hotel_vendors, self.other_vendors = HOTEL_VENDORS, OTHER_VENDORS
        self.food_items, self.alcohol_items = FOOD_ITEMS, ALCOHOL_ITEMS
        self.local_places = LOCAL_PLACES

    # ----- helpers -----------------------------------------------------------------

    def money(self, low: int, high: int, paise: bool = False) -> Decimal:
        value = Decimal(self.rng.randint(low, high))
        if paise and self.rng.random() < 0.3:
            value += Decimal(self.rng.choice([25, 50, 75])) / 100
        return value.quantize(Decimal("0.01"))

    def gstin(self, state: str) -> str:
        letters = "".join(self.rng.choice(string.ascii_uppercase) for _ in range(5))
        digits = "".join(self.rng.choice(string.digits) for _ in range(4))
        entity = self.rng.choice(string.ascii_uppercase)
        number = self.rng.choice("123456789")
        check = self.rng.choice(string.digits + string.ascii_uppercase)
        return f"{state}{letters}{digits}{entity}{number}Z{check}"

    def malformed_gstin(self, state: str) -> str:
        good = self.gstin(state)
        return self.rng.choice([good[:-1], good.replace("Z", "X"), good[:2] + "12" + good[4:]])

    def next_bill_id(self) -> str:
        self.bill_counter += 1
        return f"{self.bill_prefix}{self.bill_counter:05d}"

    def bill_number(self, prefix: str) -> str:
        return f"{prefix}-{self.rng.randint(1000, 99999)}"

    # ----- employees and history ---------------------------------------------------

    def make_employees(self) -> list[dict]:
        grades = ["G1"] * 35 + ["G2"] * 35 + ["G3"] * 20 + ["G4"] * 10
        return [
            {"employee_id": f"E{i:04d}", "name": self.fake.name(), "grade": self.rng.choice(grades)}
            for i in range(1, N_EMPLOYEES + 1)
        ]

    def add_history(self, employee_id, claim_date, vendor, bill_number, amount, category):
        self.history_rows.append(
            {
                "employee_id": employee_id,
                "claim_date": claim_date.isoformat(),
                "vendor": vendor,
                "bill_number": bill_number,
                "amount": str(amount),
                "category": category,
            }
        )
        self.history.add(employee_id, claim_date, vendor, bill_number, amount, category)

    def make_history(self, employees: list[dict]) -> None:
        span = (HISTORY_END - HISTORY_START).days
        categories = ["meal"] * 50 + ["cab"] * 25 + ["hotel"] * 12 + ["train"] * 13
        for _ in range(N_HISTORY):
            emp = self.rng.choice(employees)
            day = HISTORY_START + timedelta(days=self.rng.randint(0, span))
            category = self.rng.choice(categories)
            if category == "meal":
                vendor, amount, prefix = (
                    self.rng.choice(MEAL_VENDORS),
                    self.money(90, 450, True),
                    "M",
                )
            elif category == "cab":
                vendor, amount, prefix = self.rng.choice(CAB_VENDORS), self.money(150, 1400), "CB"
            elif category == "hotel":
                vendor, amount, prefix = self.rng.choice(HOTEL_VENDORS), self.money(1800, 7800), "H"
            else:
                vendor, amount, prefix = TRAIN_VENDOR, self.money(400, 3800), "PNR"
            self.add_history(
                emp["employee_id"], day, vendor, self.bill_number(prefix), amount, category
            )

    # ----- a clean trip ------------------------------------------------------------

    def pick_trip_dates(self, employee_id: str) -> tuple[date, date]:
        used = self.used_dates.setdefault(employee_id, set())
        span = (self.trips_end - self.trips_start).days
        for _ in range(200):
            length = self.rng.choice([1, 2, 2, 3, 3, 4])
            start = self.trips_start + timedelta(days=self.rng.randint(0, span))
            days = {start + timedelta(days=d) for d in range(length)}
            if not days & used:
                used |= days
                return start, start + timedelta(days=length - 1)
        raise RuntimeError(f"no free trip dates for {employee_id}")

    def meal_bill(self, city: str, day: date, amount: Decimal) -> BillFacts:
        state = self.cities[city][0]
        items = self.rng.sample(self.food_items, self.rng.randint(1, 3))
        return BillFacts(
            bill_id=self.next_bill_id(),
            category="meal",
            vendor=self.rng.choice(self.meal_vendors),
            bill_number=self.bill_number("M"),
            bill_date=day,
            amount=amount,
            gstin=self.gstin(state) if (amount >= 1000 or self.rng.random() < 0.6) else None,
            bill_time=time(self.rng.choice([8, 13, 14, 20, 21]), self.rng.choice([0, 15, 30, 45])),
            line_items=items,
        )

    def cab_bill(self, city: str, day: date) -> BillFacts:
        _, airport, station = self.cities[city]
        if self.rng.random() < 0.5:
            hub = self.rng.choice([airport, station])
            pickup, drop = (hub, "Hotel") if self.rng.random() < 0.5 else ("Hotel", hub)
            start = time(self.rng.randint(6, 20), self.rng.choice([0, 10, 25, 40, 55]))
        else:
            pickup, drop = self.rng.choice(self.local_places), "Hotel"
            start = time(self.rng.choice([21, 21, 22, 23]), self.rng.choice([5, 20, 35, 50]))
        amount = self.money(180, 1300)
        return BillFacts(
            bill_id=self.next_bill_id(),
            category="cab",
            vendor=self.rng.choice(self.cab_vendors),
            bill_number=self.bill_number("CB"),
            bill_date=day,
            amount=amount,
            gstin=self.gstin(self.cities[city][0])
            if (amount >= 1000 or self.rng.random() < 0.5)
            else None,
            bill_time=start,
            pickup=pickup,
            drop=drop,
        )

    def hotel_bill(self, city: str, start: date, end: date) -> BillFacts:
        nights = (end - start).days
        per_night = self.money(1800, 3900)
        return BillFacts(
            bill_id=self.next_bill_id(),
            category="hotel",
            vendor=self.rng.choice(self.hotel_vendors),
            bill_number=self.bill_number("H"),
            bill_date=end,
            amount=per_night * nights,
            gstin=self.gstin(self.cities[city][0]),
            nights=nights,
        )

    def train_bill(self, grade: str, day: date) -> BillFacts:
        allowed = [c for c, rank in TRAIN_CLASS_RANK.items() if rank <= MAX_TRAIN_RANK[grade]]
        travel_class = self.rng.choice(allowed)
        fare = {
            "SL": (350, 700),
            "CC": (600, 1200),
            "3A": (900, 1800),
            "2A": (1400, 2600),
            "1A": (2400, 3900),
        }
        amount = self.money(*fare[travel_class])
        return BillFacts(
            bill_id=self.next_bill_id(),
            category="train",
            vendor=TRAIN_VENDOR,
            bill_number=f"PNR-{self.rng.randint(1000000000, 9999999999)}",
            bill_date=day,
            amount=amount,
            gstin=self.gstin("07") if (amount >= 1000 or self.rng.random() < 0.5) else None,
            travel_class=travel_class,
        )

    def clean_trip(self, claim_id: str, emp: dict) -> tuple[ClaimFacts, str]:
        city = self.rng.choice(list(self.cities))
        start, end = self.pick_trip_dates(emp["employee_id"])
        bills: list[BillFacts] = []
        if self.rng.random() < 0.5:
            bills.append(self.train_bill(emp["grade"], start))
        if end > start:
            bills.append(self.hotel_bill(city, start, end))
        for _ in range(self.rng.randint(1, 2)):
            bills.append(
                self.cab_bill(city, start + timedelta(days=self.rng.randint(0, (end - start).days)))
            )
        cap = int(MEAL_CAP[emp["grade"]])
        meal_days = self.rng.sample(
            [start + timedelta(days=d) for d in range((end - start).days + 1)],
            k=min(2, (end - start).days + 1),
        )
        for day in meal_days:
            if len(bills) >= 5:
                break
            bills.append(self.meal_bill(city, day, self.money(120, cap - 150, True)))
        claim = ClaimFacts(
            claim_id=claim_id,
            employee_id=emp["employee_id"],
            grade=emp["grade"],
            travel_start=start,
            travel_end=end,
            submitted_on=end + timedelta(days=self.rng.randint(1, 20)),
            prior_approval_id=None,
            bills=bills,
        )
        return claim, city

    # ----- scenarios that break a rule ---------------------------------------------

    def bills_of(self, claim: ClaimFacts, category: str) -> list[BillFacts]:
        return [b for b in claim.bills if b.category == category]

    def ensure(self, claim: ClaimFacts, city: str, category: str) -> BillFacts:
        found = self.bills_of(claim, category)
        if found:
            return self.rng.choice(found)
        if category == "meal":
            bill = self.meal_bill(city, claim.travel_start, self.money(150, 400))
        elif category == "cab":
            bill = self.cab_bill(city, claim.travel_start)
        elif category == "hotel":
            if claim.travel_end == claim.travel_start:
                claim.travel_end += timedelta(days=1)
                claim.submitted_on += timedelta(days=1)
                self.used_dates[claim.employee_id].add(claim.travel_end)
            bill = self.hotel_bill(city, claim.travel_start, claim.travel_end)
        else:
            bill = self.train_bill(claim.grade, claim.travel_start)
        claim.bills.append(bill)
        return bill

    def apply(self, scenario: str, claim: ClaimFacts, city: str) -> None:
        rng = self.rng
        state = self.cities[city][0]
        if scenario == "clean_edge":
            edge = rng.choice(["meal_at_cap", "cab_at_21", "hotel_approved", "gst_just_below"])
            if edge == "meal_at_cap":
                for b in self.bills_of(claim, "meal"):
                    claim.bills.remove(b)
                cap = MEAL_CAP[claim.grade]
                first = self.money(200, int(cap) - 200)
                claim.bills.append(self.meal_bill(city, claim.travel_start, first))
                claim.bills.append(self.meal_bill(city, claim.travel_start, cap - first))
            elif edge == "cab_at_21":
                cab = self.ensure(claim, city, "cab")
                cab.bill_time, cab.pickup, cab.drop = (
                    time(21, 0),
                    rng.choice(self.local_places),
                    "Hotel",
                )
            elif edge == "hotel_approved":
                hotel = self.ensure(claim, city, "hotel")
                hotel.amount = self.money(4300, 7500) * hotel.nights
                claim.prior_approval_id = f"PA-{rng.randint(10000, 99999)}"
            else:
                cab = self.ensure(claim, city, "cab")
                cab.amount, cab.gstin = Decimal("999.00"), None
        elif scenario == "dup_in_claim":
            original = rng.choice(claim.bills)
            claim.bills.append(
                replace(original, bill_id=self.next_bill_id(), line_items=list(original.line_items))
            )
        elif scenario == "dup_history":
            bill = rng.choice(claim.bills)
            self.add_history(
                claim.employee_id,
                bill.bill_date,
                bill.vendor,
                bill.bill_number,
                bill.amount,
                bill.category,
            )
        elif scenario == "missing_field":
            bill = rng.choice(claim.bills)
            what = rng.choice(["vendor", "date", "amount"])
            if what == "vendor":
                bill.vendor_visible = False
            elif what == "date":
                bill.date_visible = False
            else:
                bill.amount_state = "missing"
        elif scenario == "gst_missing":
            bill = rng.choice([b for b in claim.bills if b.amount >= 1000] or claim.bills)
            if bill.amount < 1000:
                bill.amount = self.money(1000, 1400)
            bill.gstin = None if rng.random() < 0.5 else self.malformed_gstin(state)
        elif scenario == "unclear_total":
            rng.choice(claim.bills).amount_state = "unclear"
        elif scenario == "date_outside_trip":
            bill = rng.choice(claim.bills)
            shift = rng.choice([-1, 1]) * rng.randint(2, 6)
            bill.bill_date = (claim.travel_start if shift < 0 else claim.travel_end) + timedelta(
                days=shift
            )
        elif scenario == "late_submission":
            claim.submitted_on = claim.travel_end + timedelta(days=rng.randint(31, 60))
        elif scenario == "meal_cap":
            cap = MEAL_CAP[claim.grade]
            first = self.money(int(cap) // 2, int(cap) - 100)
            claim.bills.append(self.meal_bill(city, claim.travel_end, first))
            claim.bills.append(
                self.meal_bill(city, claim.travel_end, cap - first + self.money(20, 400))
            )
        elif scenario == "meal_cap_history":
            meal = self.ensure(claim, city, "meal")
            past = MEAL_CAP[claim.grade] - meal.amount + self.money(30, 300)
            self.add_history(
                claim.employee_id,
                meal.bill_date,
                rng.choice(self.meal_vendors),
                self.bill_number("M"),
                past,
                "meal",
            )
        elif scenario == "alcohol":
            self.ensure(claim, city, "meal").line_items.append(rng.choice(self.alcohol_items))
        elif scenario == "cab_daytime":
            cab = self.ensure(claim, city, "cab")
            cab.pickup, cab.drop = rng.choice(self.local_places), "Client office"
            cab.bill_time = rng.choice([time(20, 45), time(11, 30), time(15, 10), time(18, 40)])
        elif scenario == "cab_no_time":
            self.ensure(claim, city, "cab").time_visible = False
        elif scenario == "cab_over_cap":
            cab = self.ensure(claim, city, "cab")
            cab.amount, cab.gstin = self.money(1550, 2400), self.gstin(state)
        elif scenario == "hotel_no_approval":
            hotel = self.ensure(claim, city, "hotel")
            hotel.amount = self.money(4200, 7500) * hotel.nights
        elif scenario == "hotel_no_nights":
            self.ensure(claim, city, "hotel").nights_visible = False
        elif scenario == "train_class":
            # run() never gives this scenario to a G4 employee: no class is above 1A.
            train = self.ensure(claim, city, "train")
            allowed = MAX_TRAIN_RANK[claim.grade]
            train.travel_class = rng.choice([c for c, r in TRAIN_CLASS_RANK.items() if r > allowed])
            train.amount, train.gstin = self.money(1500, 3900), self.gstin("07")
        elif scenario == "other_expense":
            vendor, items = rng.choice(self.other_vendors)
            amount = self.money(300, 1800)
            claim.bills.append(
                BillFacts(
                    bill_id=self.next_bill_id(),
                    category="other",
                    vendor=vendor,
                    bill_number=self.bill_number("R"),
                    bill_date=claim.travel_start,
                    amount=amount,
                    gstin=self.gstin(state),
                    line_items=list(items),
                )
            )
        elif scenario == "combo":
            breakers = [
                "missing_field",
                "gst_missing",
                "alcohol",
                "cab_daytime",
                "hotel_no_approval",
                "late_submission",
                "train_class",
                "dup_in_claim",
                "unclear_total",
            ]
            if claim.grade == "G4":
                breakers.remove("train_class")
            for name in rng.sample(breakers, 2):
                self.apply(name, claim, city)

    # ----- rendering ---------------------------------------------------------------

    def fmt_date(self, d: date) -> str:
        return self.rng.choice(
            [d.strftime("%d/%m/%Y"), d.isoformat(), d.strftime("%d %b %Y"), d.strftime("%d-%m-%y")]
        )

    def fmt_amount(self, a: Decimal) -> str:
        whole = f"{a:,.2f}"
        return self.rng.choice([f"Rs. {whole}", f"₹{a}", f"INR {whole}", f"Rs {a}"])

    def total_lines(self, bill: BillFacts) -> list[str]:
        if bill.amount_state == "missing":
            return []
        if bill.amount_state == "unclear":
            if self.rng.random() < 0.5:
                garbled = f"{bill.amount:,.2f}"
                pos = self.rng.randrange(len(garbled))
                garbled = garbled[:pos] + self.rng.choice("#?*") + garbled[pos + 1 :]
                return [f"TOTAL: Rs {garbled}"]
            other = bill.amount + self.money(40, 300)
            return [
                f"TOTAL: {self.fmt_amount(bill.amount)}",
                "-" * 24,
                f"Amount payable: {self.fmt_amount(other)}",
            ]
        label = self.rng.choice(["TOTAL", "Grand Total", "Net Amount", "Total Amount"])
        return [f"{label}: {self.fmt_amount(bill.amount)}"]

    def render(self, bill: BillFacts, city: str) -> str:
        lines: list[str] = []
        if bill.vendor_visible:
            name = bill.vendor.upper() if self.rng.random() < 0.4 else bill.vendor
            lines += [name, f"{self.fake.street_name()}, {city}"]
        if bill.gstin:
            lines.append(f"{self.rng.choice(['GSTIN', 'GST No', 'GSTIN/UIN'])}: {bill.gstin}")
        lines.append(
            f"{self.rng.choice(['Bill No', 'Invoice No', 'Receipt #'])}: {bill.bill_number}"
        )
        if bill.date_visible:
            lines.append(f"Date: {self.fmt_date(bill.bill_date)}")

        if bill.category == "meal":
            if bill.bill_time:
                lines.append(f"Time: {bill.bill_time.strftime('%H:%M')}")
            lines.append("Items:")
            lines += [f"  {item}" for item in bill.line_items]
        elif bill.category == "cab":
            lines += [f"Pickup: {bill.pickup}", f"Drop: {bill.drop}"]
            if bill.time_visible and bill.bill_time:
                lines.append(
                    f"Trip start: {bill.bill_time.strftime(self.rng.choice(['%H:%M', '%I:%M %p']))}"
                )
            lines.append(f"Distance: {self.rng.randint(4, 38)} km")
        elif bill.category == "hotel":
            if bill.nights_visible:
                check_in = bill.bill_date - timedelta(days=bill.nights)
                if self.rng.random() < 0.5:
                    lines.append(f"Room nights: {bill.nights}")
                else:
                    lines += [
                        f"Check-in: {self.fmt_date(check_in)}",
                        f"Check-out: {self.fmt_date(bill.bill_date)}",
                    ]
            lines.append(f"Room type: {self.rng.choice(['Standard', 'Deluxe', 'Executive'])}")
        elif bill.category == "train":
            lines += [f"Class: {bill.travel_class}", f"Passenger: {self.fake.name()}"]
        else:
            lines += [f"  {item}" for item in bill.line_items]

        lines += self.total_lines(bill)
        lines.append(
            self.rng.choice(["Thank you, visit again", "This is a computer generated bill", ""])
        )
        return "\n".join(line for line in lines if line is not None)

    def write_pdf(self, path: Path, text: str) -> None:
        pdf = canvas.Canvas(str(path), pagesize=A5, invariant=1)
        y = A5[1] - 40
        for line in text.splitlines():
            pdf.setFont("Helvetica", 10)
            pdf.drawString(30, y, line.replace("₹", "Rs "))
            y -= 14
        pdf.save()

    # ----- main --------------------------------------------------------------------

    def run(self) -> None:
        RAW.mkdir(parents=True, exist_ok=True)
        pdf_dir = RAW / "bills_pdf"
        pdf_dir.mkdir(exist_ok=True)

        employees = self.make_employees()
        self.make_history(employees)
        claimants = self.rng.sample(employees, N_CLAIM_EMPLOYEES)

        # Fixed counts per scenario (not random draws), so every rule appears often enough
        # to land in both dev and test. Rounding leftovers go to "clean".
        total = sum(SCENARIOS.values())
        plan = [name for name, w in SCENARIOS.items() for _ in range(w * N_CLAIMS // total)]
        plan += ["clean"] * (N_CLAIMS - len(plan))
        self.rng.shuffle(plan)

        built = []
        for i, scenario in enumerate(plan, start=1):
            pool = (
                [e for e in claimants if e["grade"] != "G4"]
                if scenario == "train_class"
                else claimants
            )
            emp = self.rng.choice(pool)
            claim, city = self.clean_trip(f"C{i:04d}", emp)
            self.apply(scenario, claim, city)
            self.rng.shuffle(claim.bills)
            built.append((claim, city, scenario))

        # Label after all history rows exist, so planted history affects labels.
        rows, claims_out = [], []
        for claim, city, scenario in built:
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
                if self.rng.random() < 0.25:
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
                    "trip_purpose": f"{self.rng.choice(TRIP_PURPOSES)}, {city}",
                    "travel_start": claim.travel_start.isoformat(),
                    "travel_end": claim.travel_end.isoformat(),
                    "submitted_on": claim.submitted_on.isoformat(),
                    "prior_approval_id": claim.prior_approval_id,
                    "bills": bills_out,
                }
            )

        write_csv(RAW / "employees.csv", employees, ["employee_id", "name", "grade"])
        write_csv(
            RAW / "claims_history.csv",
            self.history_rows,
            ["employee_id", "claim_date", "vendor", "bill_number", "amount", "category"],
        )
        write_csv(
            RAW / "labels_all.csv",
            rows,
            ["claim_id", "decision", "rule_id", "scenario", "triggered"],
        )
        with open(RAW / "claims.jsonl", "w", encoding="utf-8", newline="\n") as f:
            for c in claims_out:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")

        print(
            f"seed={self.seed} employees={len(employees)} "
            f"history={len(self.history_rows)} claims={len(claims_out)}"
        )


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=52)
    Generator(parser.parse_args().seed).run()


if __name__ == "__main__":
    main()
