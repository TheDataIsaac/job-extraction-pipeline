"""Offline tests for the ops example's checks. No model is called."""

import pytest
from extract import load_sample, read_documents, read_jsonl
from verify import (
    check_quotes,
    check_record,
    check_right_record,
    date_in_quote,
    number_in_quote,
    quote_in_text,
)

EMAIL = (
    "Hi team, Ana Ferreira's salary goes up to EUR 4,500 a month from 1 March 2026. "
    "Her bonus of 500.75 is paid with the March run."
)


def payroll_record(**overrides) -> dict:
    record = {
        "employee_name": "Ana Ferreira",
        "employee_name_quote": "Ana Ferreira",
        "amount": 4500,
        "amount_quote": "EUR 4,500",
        "effective_date": "2026-03-01",
        "effective_date_quote": "from 1 March 2026",
        "needs_human": False,
    }
    record.update(overrides)
    return record


def test_correct_record_passes():
    assert check_quotes(payroll_record(), EMAIL) == []


def test_date_that_disagrees_with_its_quote_is_flagged():
    # The quote is really in the email, but it says March, not February.
    record = payroll_record(effective_date="2026-02-01")
    assert check_quotes(record, EMAIL) == ["effective_date does not match the date in its quote"]


def test_date_checks_day_month_and_year_separately():
    assert date_in_quote("2026-03-01", "from 1 March 2026")
    assert not date_in_quote("2027-03-01", "from 1 March 2026")  # wrong year
    assert not date_in_quote("2026-03-02", "from 1 March 2026")  # wrong day
    assert date_in_quote("2027-03-01", "1 March")  # no year written, so none to check
    assert date_in_quote("2027-01-12", "12-16 Jan 2027")  # the start of a range
    assert date_in_quote("2026-11-19", "delivery is Thursday the 19th")


def test_slash_and_iso_dates_in_quotes():
    assert date_in_quote("2026-03-02", "hired 03/02/2026")  # US style
    assert not date_in_quote("2026-02-01", "hired 03/02/2026")
    assert not date_in_quote("2026-03-03", "hired 03/01/2026")  # 3 appears once, not twice
    assert date_in_quote("2026-03-03", "hired 03/03/2026")
    assert date_in_quote("2026-11-18", "shipped: 2026-11-18")
    assert not date_in_quote("2026-11-17", "shipped: 2026-11-18")


def test_date_ignores_stray_numbers_and_checks_two_digit_years():
    # "12" is a job number, not a day of March.
    assert date_in_quote("2026-03-01", "Job 12 ships on 1 March 2026")
    assert not date_in_quote("2026-03-12", "Job 12 ships on 1 March 2026")
    # Two-digit year "26" is checked as the year, never as a day.
    assert date_in_quote("2026-01-15", "effective 1/15/26")
    assert not date_in_quote("2026-01-26", "effective 1/15/26")
    assert not date_in_quote("2027-01-15", "effective 1/15/26")
    # Month-first dates work structurally too.
    assert date_in_quote("2026-03-01", "effective March 1, 2026")
    assert not date_in_quote("2026-03-12", "Job 12 effective March 1, 2026")
    # Garbled scanned slash dates are flagged for human review.
    assert not date_in_quote("2025-11-01", "11/0l/2025")
    assert not date_in_quote("2016-08-22", "O8/22/2O16")


@pytest.mark.parametrize(
    "quote",
    ["01-Dec-2026", "Dec-01-2026", "2026.12.01", "2026/12/01", "01Dec2026"],
)
def test_date_supports_hyphen_dot_slash_and_compact_formats(quote):
    assert date_in_quote("2026-12-01", quote)
    assert not date_in_quote("2026-12-02", quote)  # wrong day
    assert not date_in_quote("2026-11-01", quote)  # wrong month
    assert not date_in_quote("2025-12-01", quote)  # wrong year


def test_date_supports_short_slash_and_fiscal_year_quotes():
    assert date_in_quote("2026-12-01", "12/1")
    assert not date_in_quote("2026-12-02", "12/1")
    assert not date_in_quote("2026-11-01", "12/1")
    assert date_in_quote("2026-12-01", "12/1/26")
    assert not date_in_quote("2027-12-01", "12/1/26")
    assert not date_in_quote("2026-12-26", "12/1/26")
    assert date_in_quote("2026-12-01", "FY 2026")
    assert not date_in_quote("2025-12-01", "FY 2026")


def test_times_and_relative_days_are_not_read_as_dates():
    assert date_in_quote("2026-11-20", "by 2pm")  # 2pm is not the 2nd
    assert date_in_quote("2026-11-21", "new ETA tomorrow 10am")
    assert date_in_quote("2026-11-16", "left the Orlando branch today")


def test_quote_must_be_in_the_document_as_whole_words():
    text = "Paid EUR 4,500 on 31 March, invoice 310."
    assert quote_in_text("EUR 4,500", text)
    assert not quote_in_text("500", text)  # inside 4,500
    assert not quote_in_text("31", "invoice 310")  # inside 310


def test_number_must_be_written_in_digits_in_its_quote():
    assert number_in_quote(4500, "EUR 4,500")
    assert not number_in_quote(2500, "two thousand five hundred")
    record = payroll_record(amount=2500, amount_quote="EUR 4,500")
    assert check_quotes(record, EMAIL) == ["amount is not written in digits in its quote"]


def test_signed_numbers_thousands_commas_and_bool_fields():
    assert number_in_quote(-250, "adjustment of -250")
    assert number_in_quote(-250, "credit -$250")
    assert number_in_quote(-1250.5, "EUR -1,250.50")
    assert number_in_quote(185000, "monthly gross of ₹1,85,000")
    assert not number_in_quote(250, "adjustment of -250")
    # Glued currency prefixes and hyphenated codes parse cleanly without leaking partial numbers.
    assert number_in_quote(4500, "USD4,500")
    assert not number_in_quote(500, "USD4,500")
    assert number_in_quote(4500, "EUR4,500")
    assert number_in_quote(4500, "Rs4,500")
    assert number_in_quote(185000, "INR1,85,000")
    assert number_in_quote(4500, "USD-4,500")
    assert number_in_quote(250, "INV-250")
    # A comma with only two digits after it is not a thousands separator.
    assert not number_in_quote(5060, "50,60")
    assert number_in_quote(50, "50,60")
    assert number_in_quote(60, "50,60")

    # Booleans subclass int in Python and must not trigger the numeric digit check.
    record = {**payroll_record(), "approved": True, "approved_quote": "Ana Ferreira"}
    assert check_quotes(record, EMAIL) == []


def test_blank_quote_and_missing_value():
    assert check_quotes(payroll_record(amount_quote="  "), EMAIL) == ["no quote for amount"]
    # A null value needs no quote.
    assert check_quotes(payroll_record(amount=None, amount_quote=None), EMAIL) == []


class NoRules:
    """A stand-in for a sample's schema module with no business rules."""

    @staticmethod
    def rules(record: dict) -> list[str]:
        return []


def test_check_record_adds_the_model_flag():
    record = payroll_record(needs_human=True)
    assert check_record(record, EMAIL, NoRules) == ["flagged by the model"]


# Documents that hold several records. "Out today" and the signature are true for both jobs.
TWO_JOBS = """Out today, Thu 19 Nov:

Job 48201 - 12 cases - our truck
Job 48205 - 57 cases - Ridgeway Freight -
   delivery Mon 23 Nov

Toronto branch"""


SHIPMENTS, _ = load_sample("christie_lites_shipments")
BAD_NAME = "can't separate the records: an order_number is missing or not in its quote"
NO_LINES = "can't separate the records: one has no lines of its own"


def job(number: str, count: int) -> dict:
    return {
        "order_number": number,
        "order_number_quote": f"Job {number}",
        "branch": "Toronto",
        "branch_quote": "Toronto branch",
        "ship_date": "2026-11-19",
        "ship_date_quote": "Out today, Thu 19 Nov",
        "item_count": count,
        "item_count_quote": f"{count} cases",
    }


def check_job(position: int, jobs: list[dict], document_text: str = TWO_JOBS) -> list[str]:
    return check_right_record(position, jobs, document_text, SHIPMENTS)


def test_opening_lines_own_lines_and_shared_fields_pass():
    jobs = [job("48201", 12), job("48205", 57)]
    assert check_job(0, jobs) == []
    assert check_job(1, jobs) == []


def test_value_and_quote_from_another_record_are_flagged():
    # 57 cases is a real quote, but it belongs to job 48205.
    jobs = [job("48201", 57), job("48205", 57)]
    assert check_quotes(jobs[0], TWO_JOBS) == []
    assert check_job(0, jobs) == ["quote for item_count is outside this record's lines"]
    assert check_job(1, jobs) == []


def test_swapped_job_numbers_send_the_document_to_review():
    jobs = [job("48201", 57), job("48205", 12)]
    jobs[0]["order_number_quote"], jobs[1]["order_number_quote"] = "Job 48205", "Job 48201"
    assert check_job(0, jobs) == [BAD_NAME]
    assert check_job(1, jobs) == [BAD_NAME]


def test_record_with_no_name_sends_the_document_to_review():
    jobs = [job("48201", 12), {**job("48205", 57), "order_number": None}]
    assert check_job(0, jobs) == [BAD_NAME]


def test_record_that_cannot_be_found_sends_the_document_to_review():
    # Without this, job 48201 would take over the lines of job 48205 and pass with its count.
    jobs = [job("48201", 57), {**job("48205", 57), "order_number_quote": "Job no. 48205"}]
    assert check_job(0, jobs) == [NO_LINES]


def test_records_that_share_a_line_go_to_review():
    text = "Job 48201 has 12 cases and Job 48205 has 57 cases."
    jobs = [job("48201", 12), job("48205", 57)]
    assert check_job(0, jobs, text) == [NO_LINES]


def test_lines_after_a_shared_line_belong_to_no_record():
    text = TWO_JOBS + "\n\nUpdate for Job 48201 and Job 48205:\n90 cases"
    jobs = [job("48201", 12), job("48205", 90)]
    assert check_job(1, jobs, text) == ["quote for item_count is outside this record's lines"]


def test_single_record_can_quote_the_whole_document():
    assert check_job(0, [job("48201", 57)]) == []


@pytest.mark.parametrize(
    "sample", ["christie_lites_shipments", "nova_401k_census", "oyster_payroll_changes"]
)
def test_every_swap_between_saved_records_is_flagged(sample):
    """Give each saved record another record's value and quote, one field at a time."""
    schema, folder = load_sample(sample)
    documents = read_documents(folder)
    swaps = 0
    for row in read_jsonl(folder / "output" / "extractions.jsonl"):
        records, text = row["records"], documents[row["document"]]
        for position, record in enumerate(records):
            assert check_right_record(position, records, text, schema) == []
            for other in records:
                for quote in [key for key in record if key.endswith("_quote")]:
                    field = quote.removesuffix("_quote")
                    same = other[quote] is None or other[quote] == record[quote]
                    if same or field in schema.SHARED_FIELDS:
                        continue
                    wrong = {**record, field: other[field], quote: other[quote]}
                    mixed = [*records[:position], wrong, *records[position + 1 :]]
                    assert check_right_record(position, mixed, text, schema) != []
                    swaps += 1
    assert swaps > 0
