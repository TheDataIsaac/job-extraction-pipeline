"""Offline tests for extraction quote, tool and budget verification."""

import pytest
from pydantic import ValidationError

from job_extraction.schema import Evidence, ExperienceLevel, JobExtraction, ProjectType, RedFlag
from job_extraction.verify import check, days_in_quote, names_word, numbers_in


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


def test_short_or_partial_word_quotes_are_rejected():
    posting = "Need an expert developer on Monday. Budget is $4,500."
    one_char = make_extraction(
        experience_level=ExperienceLevel.EXPERT,
        evidence=[Evidence(field="experience_level", quote="a")],
    )
    assert check(one_char, posting) == ["quote for experience_level is too short"]

    partial_number = make_extraction(
        stated_budget="$500",
        evidence=[Evidence(field="stated_budget", quote="500")],
    )
    assert check(partial_number, posting) == ["quote for stated_budget is not in the posting"]

    partial_word = make_extraction(
        timeline_days=1,
        evidence=[Evidence(field="timeline_days", quote="day")],
    )
    assert check(partial_word, posting) == ["quote for timeline_days is not in the posting"]


def test_curly_quotes_match_straight_quotes():
    posting = "We’re looking for an “expert” Python analyst."
    extraction = make_extraction(
        experience_level=ExperienceLevel.EXPERT,
        evidence=[Evidence(field="experience_level", quote='We\'re looking for an "expert"')],
    )
    assert check(extraction, posting) == []


def test_non_numeric_budget_is_rejected_and_leading_decimals_parse_correctly():
    posting = "Budget is negotiable for the right candidate."
    extraction = make_extraction(
        stated_budget="negotiable",
        evidence=[Evidence(field="stated_budget", quote="Budget is negotiable")],
    )
    assert check(extraction, posting) == ["stated_budget must include a number"]

    assert numbers_in("$.50 per row") == {0.5}
    decimal_budget = make_extraction(
        stated_budget="$0.50",
        evidence=[Evidence(field="stated_budget", quote="$.50 per row")],
    )
    assert check(decimal_budget, "Pay is $.50 per row.") == []


def test_rate_phrases_do_not_count_as_project_durations():
    assert days_in_quote("Work 5 days a week for 3 months") == {90, 91, 92}
    assert days_in_quote("20-30 hours per week for 2 weeks") == {14}
    assert days_in_quote("5 days a week") == set()

    posting = "Work 5 days a week for 3 months on our analytics stack."
    wrong = make_extraction(
        timeline_days=5,
        evidence=[Evidence(field="timeline_days", quote="Work 5 days a week for 3 months")],
    )
    right = make_extraction(
        timeline_days=90,
        evidence=[Evidence(field="timeline_days", quote="Work 5 days a week for 3 months")],
    )
    assert check(wrong, posting) == ["timeline_days does not match the time in its quote"]
    assert check(right, posting) == []

    rate_only = make_extraction(
        timeline_days=5,
        evidence=[Evidence(field="timeline_days", quote="Work 5 days a week")],
    )
    assert check(rate_only, "Work 5 days a week on support tickets.") == [
        "timeline_days quote states a rate, not a duration"
    ]


@pytest.mark.parametrize("bad_days", [-1, -5])
def test_timeline_days_schema_allows_zero_and_rejects_negative(bad_days):
    # Same-day work ("Deadline today", "within two hours") legitimately uses 0 days.
    assert make_extraction(timeline_days=0).timeline_days == 0
    with pytest.raises(ValidationError):
        make_extraction(timeline_days=bad_days)


def test_special_char_tool_boundaries():
    assert not names_word("need a c++ and c# developer", "c")
    assert not names_word("c-level reporting in objective-c", "c")
    assert names_word("strong c/c++ systems engineer", "c")
    assert names_word("need a c++11 developer", "c++")
    assert names_word("build a c# backend", "c#")
    assert names_word("maintain our asp.net api", ".net")
    assert names_word("build a .net service", ".net")
    # Real posting separators (+, #, -) around non-"c" tools still match.
    assert names_word("power bi+python dashboard", "power bi")
    assert names_word("power bi+python dashboard", "python")
    assert names_word("redis+mysql caching", "redis")
    assert names_word("redis+mysql caching", "mysql")
    assert names_word("#zoho #sql #excel", "sql")
    assert names_word("aws sagemaker+textract pipeline", "aws sagemaker")
    assert names_word("r-studio and r-code scripts", "r")
    assert names_word("python/r data analyst", "r")

    extraction = make_extraction(tools=["c", "c++", "c#", ".net"])
    assert check(extraction, "Build an ASP.NET service with C++11 and C#.") == [
        "tool 'c' is not named in the posting"
    ]
