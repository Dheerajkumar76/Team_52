-- Migration 001: PDF-only bills, and marking duplicate bills. Owner: Member 1.
--
-- Why: about 25% of bills arrive only as a PDF, so bills.raw_text cannot be NOT NULL.
-- A bill must still carry something to read: its text or a PDF path.
-- duplicate_of records which earlier bill a duplicate repeats (R1.5). A duplicate keeps
-- its key columns (vendor, bill_number, bill_date, amount) NULL, so the unique index
-- bills_no_duplicates still holds and the duplicate is not counted twice in meal totals.
--
-- Safe to run more than once.

ALTER TABLE bills ALTER COLUMN raw_text DROP NOT NULL;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS pdf_path TEXT;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS duplicate_of TEXT REFERENCES bills (bill_id);

DO $$
BEGIN
    ALTER TABLE bills ADD CONSTRAINT bills_has_content
        CHECK (raw_text IS NOT NULL OR pdf_path IS NOT NULL);
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;
