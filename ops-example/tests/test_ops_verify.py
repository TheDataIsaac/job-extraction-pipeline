"""Offline tests for the ops example's checks. No model is called."""

from verify import check_quotes, check_record, number_in_quote, quote_in_text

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
