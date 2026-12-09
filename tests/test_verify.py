"""Offline tests for extraction quote and budget verification."""

from job_extraction.schema import Evidence, ExperienceLevel, JobExtraction, ProjectType, RedFlag
from job_extraction.verify import check


def make_extraction(**overrides) -> JobExtraction:
    data = {
        "project_type": ProjectType.DATA_ANALYSIS,
        "deliverables": ["clean CSV"],
        "tools": ["python"],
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
    assert problems == ["stated_budget numbers are not in the posting"]


def test_unclaimed_optional_fields_require_no_evidence():
    posting = "Need help building a Python automation script."
    extraction = make_extraction()
    assert check(extraction, posting) == []
