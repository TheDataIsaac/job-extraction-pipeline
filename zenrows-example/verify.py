"""Check an extraction against the posting text with string matching (no model call).

Copied from job-extraction-pipeline's verify.py. The list of claimed fields matches the
full-time schema, and there is no tool or timeline check.
"""

import re

from schema import JobExtraction, RemoteScope, Seniority


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower().strip()


def numbers_in(text: str) -> set[float]:
    """Every number written in digits. "1,500" is 1500, but "50,60" stays two numbers: a comma
    counts as a thousands separator only when exactly three digits follow it."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}


def check(extraction: JobExtraction, posting_text: str) -> list[str]:
    """Return a list of problems. An empty list means the extraction passed."""
    text = _normalise(posting_text)
    problems = []

    # A blank quote would always match ("" is in every string), so it is treated as no quote.
    evidence = [e for e in extraction.evidence if e.quote.strip()]
    quoted = {e.field for e in evidence}
    for item in evidence:
        if _normalise(item.quote) not in text:
            problems.append(f"quote for {item.field} is not in the posting")

    # A claimed fact with no quote at all is also a problem.
    claims = {
        "seniority": extraction.seniority != Seniority.NOT_STATED,
        "remote_scope": extraction.remote_scope != RemoteScope.NOT_STATED,
        "eligible_locations": bool(extraction.eligible_locations),
        "required_timezone": extraction.required_timezone is not None,
        "stated_pay": extraction.stated_pay is not None,
    }
    for field, claimed in claims.items():
        if claimed and field not in quoted:
            problems.append(f"{field} has no supporting quote")

    # Every number in the pay must be written in the pay's own quote, not just somewhere in the
    # posting. "$150,000" and "$150000" are the same number.
    pay_quotes = [e.quote for e in evidence if e.field == "stated_pay"]
    if extraction.stated_pay and pay_quotes:
        in_quotes = set().union(*(numbers_in(q) for q in pay_quotes))
        if not numbers_in(extraction.stated_pay) <= in_quotes:
            problems.append("stated_pay numbers are not in its quote")

    return problems
