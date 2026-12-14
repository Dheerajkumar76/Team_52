# Travel and Expense Reimbursement Policy

Policy version: 2026.12-v1 (DRAFT: review as a team before labelling data)

This policy is synthetic and written for the ValueHealth AI hackathon. It applies to
business travel by all employees. Every decision must cite one rule number from this
document. Amounts are in Indian rupees (₹) and include GST.

## How a claim is decided

A claim gets one decision for the whole claim: APPROVE, REJECT or NEEDS_INFO.
Each bill is checked against every rule that applies to it. When more than one rule
is triggered, the decision and the cited rule come from the first match in this order:

1. A duplicate bill (R1.5): REJECT.
2. Missing or unreadable information (R1.1, R1.2, R1.6, R3.2, R4.3): NEEDS_INFO.
3. Any other rule broken: REJECT, citing the lowest rule number broken.
4. Nothing broken: APPROVE, citing R0.

Partial approval is not offered: an employee whose claim is rejected may resubmit
without the bill that broke the rule.

## R0. Approval

R0. A claim is approved when every bill satisfies every rule that applies to it.

## R1. Rules for every bill

R1.1 Every bill must show the vendor name, the bill date and the total amount.
If any of these is missing, the claim needs more information.

R1.2 A bill of ₹1,000 or more must show the vendor's GST number (GSTIN), a
15-character code. A missing or malformed GSTIN means the claim needs more information.

R1.3 The bill date must fall between the travel start date and the travel end date,
inclusive. A bill dated outside the trip is rejected.

R1.4 A claim must be submitted within 30 days of the travel end date. Later claims
are rejected.

R1.5 A bill already claimed before, in this claim or an earlier one, is a duplicate
and is rejected. Two bills are the same bill when vendor, bill number, bill date and
amount all match.

R1.6 If the total on a bill cannot be read, or the bill shows two different totals,
the claim needs more information.

## R2. Meals

R2.1 Meals are capped per employee per calendar day, summed across all of that
day's meal bills, including bills in other claims:

| Grade | Daily meal cap |
| --- | --- |
| G1, G2 | ₹800 |
| G3, G4 | ₹1,200 |

A claim that takes the day's total above the cap is rejected.

R2.2 Alcohol is never reimbursed. A meal bill with any alcoholic item (beer, wine,
spirits, cocktails) is rejected.

## R3. Cabs and taxis

R3.1 A local cab is reimbursed only if the trip starts at 21:00 or later, or if
the trip starts or ends at an airport or a railway station. Other cab trips are
rejected.

R3.2 A cab bill must show the trip start time. If it does not, the claim needs
more information.

R3.3 A single cab trip is capped at ₹1,500. A trip above the cap is rejected.

## R4. Hotels

R4.1 Hotel stays are reimbursed up to ₹4,000 per night.

R4.2 A stay above ₹4,000 per night is reimbursed only with prior approval: the
claim form must carry a prior approval ID. Without one, the claim is rejected.
Approval cannot be given after the stay.

R4.3 A hotel bill must show the number of nights or the check-in and check-out
dates. If it does not, the claim needs more information.

## R5. Train travel

R5.1 Train travel is reimbursed up to the class the employee's grade allows:

| Grade | Highest class allowed |
| --- | --- |
| G1, G2 | Third AC (3A) |
| G3 | Second AC (2A) |
| G4 | First AC (1A) |

A ticket in a higher class is rejected. Sleeper (SL) and chair car (CC) are allowed
for every grade.

## R6. Expenses not covered

R6.1 Only meals, cabs, hotels and train travel are covered. Any other expense, for
example personal shopping, laundry, entertainment or flights booked without the
travel desk, is rejected.
