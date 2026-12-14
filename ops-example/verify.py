"""Check every record against its own document with plain string matching (no model call).

A record passes only if every value it claims has a quote that really is in the document, the
sample's business rules find nothing wrong, and the model did not ask for a person. Anything else
goes to review with the reason written down.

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


def number_in_quote(value: float, quote: str) -> bool:
    """True if the number is written in digits inside its quote. '4,500' counts as 4500."""
    numbers = re.findall(r"\d+(?:\.\d+)?", quote.replace(",", ""))
    return any(float(number) == float(value) for number in numbers)


MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4,
    "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
    "september": 9, "sept": 9, "sep": 9, "october": 10, "oct": 10, "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}  # fmt: skip
MONTH_NAME = re.compile(r"\b(" + "|".join(MONTHS) + r")\b")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")  # how dates are saved: 2026-03-01
NUMERIC_DATE = re.compile(r"\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}")  # 03/01/2026, 2026-03-01
TIME_OF_DAY = re.compile(r"\d{1,2}(:\d{2})?\s*(am|pm)\b|\d{1,2}:\d{2}")  # 2pm, 10:30


def is_date(value) -> bool:
    return isinstance(value, str) and ISO_DATE.fullmatch(value) is not None


def date_in_quote(value: str, quote: str) -> bool:
    """True if every part of the date that the quote writes down agrees with the value.

    "from 1 March 2026" backs 2026-03-01 but not 2026-02-01. A slash date like 03/01/2026 is
    accepted either way round (US or day first), since the sample sets which one it is. A quote
    with no day, month or year in it ("today", "Delivery Monday") can't be checked, so it passes.
    """
    year, month, day = (int(part) for part in value.split("-"))
    text = TIME_OF_DAY.sub(" ", quote.lower())  # "by 2pm" is a time, not the 2nd
    numbers = [int(number) for number in re.findall(r"\d+", text)]
    years = [n for n in numbers if n >= 1000]
    days_or_months = [n for n in numbers if 1 <= n <= 31]
    named_months = [MONTHS[name] for name in MONTH_NAME.findall(text)]

    if years and year not in years:
        return False
    if named_months and month not in named_months:
        return False
    if not named_months and NUMERIC_DATE.search(text):
        if month not in days_or_months:
            return False
        if month == day and days_or_months.count(month) < 2:
            return False
    # Last, a day number in the quote must include the value's day ("12-16 Jan" allows 12).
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
        elif isinstance(record[field], (int, float)) and not number_in_quote(record[field], quote):
            # Catches figures written in words or misread by a scanner: a person confirms them.
            problems.append(f"{field} is not written in digits in its quote")
        elif is_date(record[field]) and not date_in_quote(record[field], quote):
            problems.append(f"{field} does not match the date in its quote")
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
            checked = [
                {"data": record, "problems": check_record(record, text, schema)}
                for record in row["records"]
            ]
            row = {"document": row["document"], "tokens": row["tokens"], "records": checked}
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{sample}: checked {len(rows)} documents")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python verify.py <sample name>")
    run(sys.argv[1])
