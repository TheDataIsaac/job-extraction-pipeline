"""Offline tests for the ops example's checks. No model is called."""

from verify import check_quotes, check_record, date_in_quote, number_in_quote, quote_in_text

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
