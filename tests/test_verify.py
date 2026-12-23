"""Offline tests for extraction quote, tool and budget verification."""

from job_extraction.schema import Evidence, ExperienceLevel, JobExtraction, ProjectType, RedFlag
from job_extraction.verify import check


def make_extraction(**overrides) -> JobExtraction:
    data = {
        "project_type": ProjectType.DATA_ANALYSIS,
        "deliverables": ["clean CSV"],
        "tools": [],
        "experience_level": ExperienceLevel.NOT_STATED,
        "timeline_days": None,
        "is_urgent": False,
        "is_ongoing": False,
        "stated_budget": None,
        "red_flags": [],
        "evidence": [],
    }
    data.update(overrides)
    return JobExtraction(**data)


def test_clean_extraction_with_matching_quotes_passes():
    posting = (
        "Looking for an intermediate Python analyst to clean sales data within 7 days. "
        "Budget is $150 fixed. Please share a free sample first."
    )
    extraction = make_extraction(
        experience_level=ExperienceLevel.INTERMEDIATE,
        timeline_days=7,
        stated_budget="$150",
        red_flags=[RedFlag.FREE_WORK_REQUESTED],
        evidence=[
            Evidence(field="experience_level", quote="intermediate   Python analyst"),
            Evidence(field="timeline_days", quote="within 7 days"),
            Evidence(field="stated_budget", quote="Budget is $150 fixed"),
            Evidence(field="red_flags", quote="share a free sample first"),
        ],
    )

    assert check(extraction, posting) == []


def test_missing_or_blank_quote_is_flagged():
    posting = "Need an expert SQL developer for a quick dashboard."
    extraction = make_extraction(
        experience_level=ExperienceLevel.EXPERT,
        evidence=[Evidence(field="experience_level", quote="   ")],
    )

    problems = check(extraction, posting)
    assert problems == ["experience_level has no supporting quote"]


def test_fabricated_quote_is_flagged():
    posting = "Need a Python script to parse invoices."
    extraction = make_extraction(
        timeline_days=3,
        evidence=[Evidence(field="timeline_days", quote="must finish in 3 days")],
    )

    problems = check(extraction, posting)
    assert problems == ["quote for timeline_days is not in the posting"]


def test_budget_digits_must_match_whole_numbers():
    posting = "Budget is $150 for the full script."
    # "15" appears inside "150", so whole-number matching must reject "$15".
    bad_budget = make_extraction(
        stated_budget="$15",
        evidence=[Evidence(field="stated_budget", quote="Budget is $150")],
    )

    problems = check(bad_budget, posting)
    assert problems == ["stated_budget numbers are not in its quote"]


def test_unclaimed_optional_fields_require_no_evidence():
    posting = "Need help building a Python automation script."
    extraction = make_extraction()
    assert check(extraction, posting) == []


def test_timeline_must_match_the_duration_in_its_quote():
    posting = "Clean our sales data within 7 days."
    # The quote is real, but it says 7 days, not 30.
    wrong = make_extraction(
        timeline_days=30,
        evidence=[Evidence(field="timeline_days", quote="within 7 days")],
    )
    right = make_extraction(
        timeline_days=7,
        evidence=[Evidence(field="timeline_days", quote="within 7 days")],
    )

    assert check(wrong, posting) == ["timeline_days does not match the time in its quote"]
    assert check(right, posting) == []


def test_timeline_accepts_words_ranges_and_other_units():
    cases = [
        ("Deliver in two weeks.", "in two weeks", 14),
        ("Final delivery: within 30 days.", "within 30 days", 30),
        ("The timeline is 1-2 weeks.", "1-2 weeks", 14),
        ("Due in 36-48 hours.", "36-48 hours", 2),
        ("A 1-year contract.", "1-year contract", 365),
        ("Duration: 12 months.", "12 months", 365),
        ("It should take a week or two.", "a week or two", 14),
    ]
    for posting, quote, days in cases:
        extraction = make_extraction(
            timeline_days=days, evidence=[Evidence(field="timeline_days", quote=quote)]
        )
        assert check(extraction, posting) == [], quote


def test_timeline_quote_without_a_duration_is_not_checked():
    # "by Friday" can't be turned into days without knowing today's date, so it passes.
    posting = "Need this finished by Friday."
    extraction = make_extraction(
        timeline_days=3, evidence=[Evidence(field="timeline_days", quote="finished by Friday")]
    )
    assert check(extraction, posting) == []


def test_tools_must_be_named_in_the_posting():
    posting = "Need a Python and Postgres analyst to build a dashboard in JS."
    extraction = make_extraction(tools=["python", "postgresql", "javascript", "salesforce"])
    assert check(extraction, posting) == ["tool 'salesforce' is not named in the posting"]


def test_tool_must_match_a_whole_word():
    # "r" is inside "report" and "sql" is inside "mysql", but neither tool is named.
    extraction = make_extraction(tools=["r", "sql"])
    assert check(extraction, "Write a report from our mysql tables.") == [
        "tool 'r' is not named in the posting",
        "tool 'sql' is not named in the posting",
    ]


def test_budget_must_be_in_its_quote_not_elsewhere_in_the_posting():
    posting = "Budget is flexible. Clean 500 rows of sales data."
    extraction = make_extraction(
        stated_budget="$500",
        evidence=[Evidence(field="stated_budget", quote="Budget is flexible")],
    )
    assert check(extraction, posting) == ["stated_budget numbers are not in its quote"]


def test_budget_with_thousands_separator_matches_whole_number():
    right = make_extraction(
        stated_budget="$1500",
        evidence=[Evidence(field="stated_budget", quote="Budget: $1,500")],
    )
    assert check(right, "Budget: $1,500 for the dashboard.") == []

    # "1" and "500" are both in the posting, but $1,500 is not.
    split = make_extraction(
        stated_budget="$1,500",
        evidence=[Evidence(field="stated_budget", quote="1 dashboard, 500 rows")],
    )
    assert check(split, "Need 1 dashboard, 500 rows.") == [
        "stated_budget numbers are not in its quote"
    ]


def test_comma_between_two_small_numbers_is_not_a_thousands_separator():
    extraction = make_extraction(
        stated_budget="$50/hr",
        evidence=[Evidence(field="stated_budget", quote="$50,60/hr depending on skill")],
    )
    assert check(extraction, "Pay is $50,60/hr depending on skill.") == []
