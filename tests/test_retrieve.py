from app import retrieve


def test_policy_is_split_into_one_chunk_per_rule():
    ids = [c.rule_id for c in retrieve.load_chunks()]
    assert len(ids) == len(set(ids))
    for expected in ("R0", "R1.1", "R1.5", "R2.1", "R3.2", "R4.2", "R5.1", "R6.1"):
        assert expected in ids


def test_table_stays_with_its_rule():
    chunk = next(c for c in retrieve.load_chunks() if c.rule_id == "R2.1")
    assert "1,200" in chunk.text and "800" in chunk.text


def test_alcohol_question_finds_the_alcohol_rule():
    ids = [c.rule_id for c in retrieve.retrieve("a pint of lager beer on the meal bill")]
    assert "R2.2" in ids


def test_unplanned_expense_finds_the_not_covered_rule():
    ids = [c.rule_id for c in retrieve.retrieve("laundry and entertainment expense")]
    assert "R6.1" in ids


def test_always_includes_requested_rules():
    ids = [c.rule_id for c in retrieve.retrieve("train class", always=("R0", "R1.4"))]
    assert {"R0", "R1.4"} <= set(ids)


def test_result_is_small():
    assert len(retrieve.retrieve("cab taxi airport night", k=3)) <= 4
