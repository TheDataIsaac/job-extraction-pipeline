"""Check an extraction against the posting text with string matching (no model call)."""

import math
import re

from job_extraction.schema import ExperienceLevel, JobExtraction

# How many days one of each unit can be. A month is 30 days or a twelfth of a year, so
# "3 months" can be 90 and "12 months" can be 365.
DAYS_PER_UNIT = {
    "hour": [1 / 24],
    "hr": [1 / 24],
    "day": [1],
    "week": [7],
    "month": [30, 365 / 12],
    "year": [365],
}
NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}  # fmt: skip
# Other names a posting may use for a tool. Kept short on purpose: a tool that is not found only
# sends the posting to review, where a person decides.
TOOL_ALIASES = {
    "javascript": ["js"],
    "google sheets": ["google sheet", "gsheet"],
    "postgresql": ["postgres"],
    "postgres": ["postgresql"],
    "mysql": ["my sql"],
    "r": ["rstudio"],
    "jupyter notebook": ["jupyter"],
}
_NUMBER = r"\d+(?:\.\d+)?|" + "|".join(NUMBER_WORDS)
# A duration written in a quote: "7 days", "two weeks", "1-2 weeks", "3 to 4 months", "48hrs",
# "a 6-months", "10 business days", "a week or two".
DURATION = re.compile(
    rf"""
    \b({_NUMBER})                                    # a number: 7, 1.5, two, a
    (?:\s*(?:-|\u2013|to|and|or)\s*({_NUMBER}))?      # maybe the top of a range: -2, to 4
    [\s-]*(?:business\ |working\ |calendar\ )?
    (hour|hr|day|week|month|year)s?\b                # the unit
    (?:\s+or\s+({_NUMBER})\b(?![\s-]*(?:hour|hr|day|week|month|year)))?  # "a week or two"
    """,
    re.VERBOSE,
)


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower().strip()


def _as_number(word: str) -> float:
    return float(NUMBER_WORDS.get(word, word))


def names_word(text: str, word: str) -> bool:
    """True if the word appears whole: "r" is found in "use r daily" but not in "report"."""
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None


def numbers_in(text: str) -> set[float]:
    """Every number written in digits. "1,500" is 1500, but "50,60" stays two numbers: a comma
    counts as a thousands separator only when exactly three digits follow it."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}


def days_in_quote(quote: str) -> set[int]:
    """Every day count the quote's durations could mean. Empty if it states no duration.

    "within 7 days" gives {7}, "1-2 weeks" gives {7, 14}, "36 hours" gives {1, 2} because the
    model may round a part day either way.
    """
    days = set()
    for low, high, unit, also in DURATION.findall(_normalise(quote)):
        for number in (low, high, also):
            if not number:
                continue  # that part of the pattern matched nothing
            for unit_days in DAYS_PER_UNIT[unit]:
                exact = _as_number(number) * unit_days
                days.update({math.floor(exact), math.ceil(exact)})
    return days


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
        "experience_level": extraction.experience_level != ExperienceLevel.NOT_STATED,
        "timeline_days": extraction.timeline_days is not None,
        "stated_budget": extraction.stated_budget is not None,
        "red_flags": bool(extraction.red_flags),
    }
    for field, claimed in claims.items():
        if claimed and field not in quoted:
            problems.append(f"{field} has no supporting quote")

    # Every tool must be named in the posting as a whole word (or by a known alias), so a
    # "salesforce" the posting never mentions is caught.
    for tool in extraction.tools:
        name = _normalise(tool)
        if name and not any(names_word(text, n) for n in [name, *TOOL_ALIASES.get(name, [])]):
            problems.append(f"tool {name!r} is not named in the posting")

    # Every number in the budget must be written in the budget's own quote, not just somewhere
    # in the posting: "$500" backed by "Budget is flexible" fails even if the posting says
    # "500 rows". "$1500" and "$1,500" are the same number.
    budget_quotes = [e.quote for e in evidence if e.field == "stated_budget"]
    if extraction.stated_budget and budget_quotes:
        in_quotes = set().union(*(numbers_in(q) for q in budget_quotes))
        if not numbers_in(extraction.stated_budget) <= in_quotes:
            problems.append("stated_budget numbers are not in its quote")

    # The timeline has to agree with a duration written in its quote: 30 days can't be backed
    # by "within 7 days". A quote with no duration ("ASAP", "by Friday") can't be checked.
    if extraction.timeline_days is not None:
        stated = set()
        for item in evidence:
            if item.field == "timeline_days":
                stated |= days_in_quote(item.quote)
        if stated and extraction.timeline_days not in stated:
            problems.append("timeline_days does not match the time in its quote")

    return problems
