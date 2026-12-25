"""Check every record against its own document with plain string matching (no model call).

A record passes only if every value it claims has a quote that really is in the document, the quote
comes from that record's own lines when there are several records, the sample's business rules find
nothing wrong, and the model did not ask for a person. Anything else goes to review with the reason
written down.

Run it as `python verify.py oyster_payroll_changes`, after extract.py.
"""

import json
import re
import sys

from extract import load_sample, read_documents, read_jsonl

# Curly quotes become straight ones, so a quote typed with ' or " still matches a document
# written with ‘ ’ or “ ”, and the other way round.
STRAIGHT_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def normalise(text: str) -> str:
    """Make quote characters and runs of spaces or line breaks the same. Nothing else changes."""
    return re.sub(r"\s+", " ", text.translate(STRAIGHT_QUOTES)).strip()


def quote_in_text(quote: str, text: str) -> bool:
    """True if the quote appears in the (already normalised) text as whole words.

    So "31" doesn't match inside "310", and "500" doesn't match inside "4,500" or "500.75".
    """
    # Not next to a letter or digit, and not next to a comma or point that joins digits.
    pattern = r"(?<!\w)(?<!\d[.,])" + re.escape(normalise(quote)) + r"(?!\w)(?![.,]\d)"
    return re.search(pattern, text) is not None


GROUPED_NUMBER = re.compile(r"(?<!\d)(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?!\d)")


def number_in_quote(value: float, quote: str) -> bool:
    """True if the number is written in digits inside its quote.

    '4,500', glued currency codes like 'USD4,500', and Indian lakh format '1,85,000' match their
    numeric values; '50,60' stays two numbers; and signed figures like '-250' or '-$250' keep
    their sign while hyphenated codes like 'INV-250' or 'USD-4,500' stay positive.
    """
    cleaned = GROUPED_NUMBER.sub(
        lambda m: m.group(0).replace(",", ""), quote.replace("\u2212", "-")
    )
    matches = re.findall(r"(?:(?<![A-Za-z0-9])(-)[\$€£¥₹]?)?(\d+(?:\.\d+)?|(?<!\w)\.\d+)", cleaned)
    numbers = [float(f"{sign}{digits}") for sign, digits in matches]
    return any(number == float(value) for number in numbers)


MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4,
    "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
    "september": 9, "sept": 9, "sep": 9, "october": 10, "oct": 10, "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}  # fmt: skip
_MONTH_PATTERN = "|".join(MONTHS)
MONTH_NAME = re.compile(rf"\b({_MONTH_PATTERN})\b")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")  # how dates are saved: 2026-03-01
YEAR_FIRST_DATE = re.compile(r"(?<!\d)(\d{4})([/.-])(\d{1,2})\2(\d{1,2})(?!\d)")
NUMERIC_DATE_TOKEN = re.compile(r"(?<!\d)(\d{1,2})([/.-])(\d{1,2})\2(\d{2}|\d{4})(?!\d)")
SHORT_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})(?![/\d])")
GARBLED_SLASH_DATE = re.compile(r"\b(?=[0-9a-z/]*\d)[0-9a-z]{1,4}/[0-9a-z]{1,2}/[0-9a-z]{2,4}\b")
DAY_MONTH_TOKEN = re.compile(
    rf"(?<!\w)(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*[-–]\s*(\d{{1,2}})(?:st|nd|rd|th)?)?"
    rf"(?:[\s/.-]+|\s+of\s+|(?=[a-z]))({_MONTH_PATTERN})(?![a-z])"
    rf"(?:(?:[,\s/.-]+|(?=\d))(\d{{4}})(?!\d))?"
)
MONTH_DAY_TOKEN = re.compile(
    rf"(?<![a-z])({_MONTH_PATTERN})(?:[.\s/-]+|(?=\d))(\d{{1,2}})(?:st|nd|rd|th)?"
    rf"(?:\s*[-–]\s*(\d{{1,2}})(?:st|nd|rd|th)?)?(?!\d)"
    rf"(?:(?:[,\s/.-]+|(?=\d))(\d{{4}})(?!\d))?"
)
TIME_OF_DAY = re.compile(r"\d{1,2}(:\d{2})?\s*(am|pm)\b|\d{1,2}:\d{2}")  # 2pm, 10:30


def is_date(value) -> bool:
    return isinstance(value, str) and ISO_DATE.fullmatch(value) is not None


def _year_matches(expected_year: int, raw_year: str | None) -> bool:
    if raw_year is None:
        return True
    parsed = int(raw_year)
    return expected_year % 100 == parsed if len(raw_year) == 2 else expected_year == parsed


def date_in_quote(value: str, quote: str) -> bool:
    """True if at least one date written in the quote agrees with the value.

    "from 1 March 2026" backs 2026-03-01 but not 2026-02-01, and unrelated numbers elsewhere in
    the quote ("Job 12 ships on 1 March 2026") do not count as days. A slash date like 03/01/2026
    is accepted either way round (US or day first), since the sample sets which one it is. When no
    explicit date pattern appears, falls back to checking any standalone year, month or day number
    in the quote ("FY 2026", "Thursday the 19th"); quotes with none ("today", "by 2pm") pass.
    """
    year, month, day = (int(part) for part in value.split("-"))
    text = TIME_OF_DAY.sub(" ", quote.lower())  # "by 2pm" is a time, not the 2nd

    # Parse structured date tokens: each candidate records whether it agrees with (year, month, day).
    matches: list[bool] = []

    for m in YEAR_FIRST_DATE.finditer(text):
        y, mo, d = int(m.group(1)), int(m.group(3)), int(m.group(4))
        matches.append((y, mo, d) == (year, month, day))
    rest = YEAR_FIRST_DATE.sub(" ", text)

    for m in NUMERIC_DATE_TOKEN.finditer(rest):
        first, second, raw_y = int(m.group(1)), int(m.group(3)), m.group(4)
        matches.append(
            _year_matches(year, raw_y) and (month, day) in {(first, second), (second, first)}
        )
    rest = NUMERIC_DATE_TOKEN.sub(" ", rest)

    for m in SHORT_NUMERIC_DATE.finditer(rest):
        first, second = int(m.group(1)), int(m.group(2))
        if 1 <= first <= 31 and 1 <= second <= 31:
            matches.append((month, day) in {(first, second), (second, first)})

    for m in DAY_MONTH_TOKEN.finditer(rest):
        days = {int(m.group(1))}
        if m.group(2):
            days.add(int(m.group(2)))
        matches.append(
            _year_matches(year, m.group(4)) and MONTHS[m.group(3)] == month and day in days
        )
    rest_after_day_month = DAY_MONTH_TOKEN.sub(" ", rest)

    for m in MONTH_DAY_TOKEN.finditer(rest_after_day_month):
        days = {int(m.group(2))}
        if m.group(3):
            days.add(int(m.group(3)))
        matches.append(
            _year_matches(year, m.group(4)) and MONTHS[m.group(1)] == month and day in days
        )

    if matches:
        return any(matches)

    # A garbled scanned date such as "11/0l/2025" or "O8/22/2O16" needs human review.
    if GARBLED_SLASH_DATE.search(text):
        return False

    # Fallback when no explicit date token matched: check any standalone year, month or day number
    # ("FY 2026", "in March", "Thursday the 19th"). Quotes with none ("today", "by 2pm") pass.
    numbers = [int(number) for number in re.findall(r"\d+", text)]
    years = [n for n in numbers if n >= 1000]
    days_or_months = [n for n in numbers if 1 <= n <= 31]
    named_months = [MONTHS[name] for name in MONTH_NAME.findall(text)]

    if years and year not in years:
        return False
    if named_months and month not in named_months:
        return False
    return not days_or_months or day in days_or_months


def check_quotes(record: dict, document_text: str) -> list[str]:
    """Every value that has a matching *_quote field must be backed by that quote."""
    text = normalise(document_text)
    problems = []
    for key, quote in record.items():
        if not key.endswith("_quote"):
            continue
        field = key.removesuffix("_quote")
        if record[field] is None:
            continue
        # A blank quote would always match ("" is in every string), so it counts as no quote.
        if not quote or not quote.strip():
            problems.append(f"no quote for {field}")
        elif not quote_in_text(quote, text):
            problems.append(f"quote for {field} is not in the document")
        elif (
            isinstance(record[field], (int, float))
            and not isinstance(record[field], bool)
            and not number_in_quote(record[field], quote)
        ):
            # Catches figures written in words or misread by a scanner: a person confirms them.
            problems.append(f"{field} is not written in digits in its quote")
        elif is_date(record[field]) and not date_in_quote(record[field], quote):
            problems.append(f"{field} does not match the date in its quote")
    return problems


def own_text(position: int, names: list[str], document_text: str) -> str | None:
    """The part of the document one record may quote: the opening lines plus its own lines.

    names holds each record's name quote, such as "Job 48199". A record's lines start where its
    name appears and run until another record is named. Returns None if any record has no lines of
    its own, since they could be mixed into the lines of the record above.
    """
    owner = None  # no record has been named yet
    found = set()
    opening, own = [], []
    for line in document_text.splitlines():
        named = [i for i, name in enumerate(names) if quote_in_text(name, normalise(line))]
        if len(named) > 1:
            # This line could be about either record, and so could the lines under it, so they back
            # nobody. Above the first record it's an introduction, so the opening lines carry on.
            owner = None if owner is None else "unclear"
            continue
        if named:
            owner = named[0]
            found.add(owner)
        if owner is None:
            opening.append(line)
        elif owner == position:
            own.append(line)
    if len(found) < len(names):
        return None
    return normalise("\n".join(opening + own))


def name_in_quote(name: str, quote: str) -> bool:
    """True if every word of the name is in its quote. "Renee Hall" matches "HALL, RENEE"."""
    words = set(re.findall(r"\w+", name.lower()))
    return bool(words) and words <= set(re.findall(r"\w+", quote.lower()))


def check_right_record(position: int, records: list[dict], document_text: str, schema):
    """In a document with several records, find values that were taken from a different record.

    check_quotes only asks if a quote is somewhere in the document, so job 48203 could carry the
    piece count and quote of job 48199. Here each quote must come from the record's own lines.
    """
    if len(records) < 2:
        return []
    name, quote = schema.NAME_FIELD, schema.NAME_FIELD + "_quote"
    if not all(name_in_quote(record[name] or "", record[quote] or "") for record in records):
        return [f"can't separate the records: an {name} is missing or not in its quote"]
    own = own_text(position, [record[quote] for record in records], document_text)
    if own is None:
        return ["can't separate the records: one has no lines of its own"]

    whole = normalise(document_text)
    problems = []
    for key, value_quote in records[position].items():
        field = key.removesuffix("_quote")
        if not key.endswith("_quote") or field in schema.SHARED_FIELDS or not value_quote:
            continue
        # A quote that is nowhere in the document is already reported by check_quotes.
        if quote_in_text(value_quote, whole) and not quote_in_text(value_quote, own):
            problems.append(f"quote for {field} is outside this record's lines")
    return problems


def check_record(record: dict, document_text: str, schema) -> list[str]:
    """Return every reason this record needs a person. An empty list means it passed."""
    problems = check_quotes(record, document_text)
    problems += schema.rules(record)
    if record["needs_human"]:
        problems.append("flagged by the model")
    return problems


def run(sample: str) -> None:
    schema, folder = load_sample(sample)
    documents = read_documents(folder)
    rows = read_jsonl(folder / "output" / "extractions.jsonl")

    with (folder / "output" / "checked.jsonl").open("w", encoding="utf-8") as out:
        for row in rows:
            text = documents[row["document"]]
            checked = []
            for position, record in enumerate(row["records"]):
                problems = check_right_record(position, row["records"], text, schema)
                problems += check_record(record, text, schema)
                checked.append({"data": record, "problems": problems})
            row = {"document": row["document"], "tokens": row["tokens"], "records": checked}
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{sample}: checked {len(rows)} documents")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python verify.py <sample name>")
    run(sys.argv[1])
