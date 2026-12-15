"""Tests for helpers in scripts/generate_hard.py."""

import pytest

from scripts.generate_hard import HUBS, rupees_in_words


@pytest.mark.parametrize(
    "amount,words",
    [
        (7, "Seven"),
        (536, "Five Hundred Thirty Six"),
        (1200, "One Thousand Two Hundred"),
        (45019, "Forty Five Thousand Nineteen"),
        (250000, "Two Lakh Fifty Thousand"),
    ],
)
def test_rupees_in_words(amount, words):
    assert rupees_in_words(amount) == words


def test_some_hubs_are_named_without_airport_or_station():
    plain = [h for h in HUBS if "airport" not in h.lower() and "station" not in h.lower()]
    assert len(plain) == len(HUBS)
