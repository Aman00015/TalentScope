from datetime import date

import pytest
from pydantic import ValidationError

from app.api import ResumeRun, StartRun
from app.schemas import HiringRequest, JobPosting, PostingSkills, SearchPlan
from app.services.adzuna import normalize
from app.services.analysis import (
    annual_salary,
    compensation,
    confidence,
    skill_frequencies,
    skill_name,
)
from app.services.postings import relevant_postings, unique_postings

TODAY = date(2026, 12, 12)


def job(id_="1", **values):
    defaults = dict(
        title="Senior Data Analyst",
        company="Example",
        location="Bengaluru",
        published=TODAY,
        description="Build analytics with Python, Postgres, PostgreSQL and React.js.",
    )
    return JobPosting(id=id_, **(defaults | values))


def test_request_validation():
    assert StartRun(request="  Data Analyst  ").request == "Data Analyst"
    assert HiringRequest(country="IN", currency="inr").model_dump()["currency"] == "INR"
    with pytest.raises(ValidationError):
        StartRun(request="  ")
    with pytest.raises(ValidationError):
        ResumeRun(round=1, answers=[" "])
    with pytest.raises(ValidationError):
        HiringRequest(currency="INR1")


def test_normalization_cleans_and_preserves_provenance():
    entry = normalize(
        {
            "id": 1,
            "title": "<b>Data Analyst</b>",
            "company": {"display_name": "A &amp; B"},
            "location": {"display_name": "Bangalore", "area": ["India", "Karnataka", "Bangalore"]},
            "description": "Pay: 50,000–60,000 per month.",
            "salary_min": 50000,
            "salary_max": "60000",
            "salary_is_predicted": "0",
            "created": "2026-12-12T22:10:00Z",
            "redirect_url": "https://example.com/job/1",
        },
        "in",
    )
    assert entry.company == "A & B"
    assert entry.title == "Data Analyst"
    assert entry.salary_period == "monthly"
    assert entry.salary_source == "disclosed"
    assert entry.currency == "INR"
    assert entry.published == TODAY
    assert str(entry.source_url) == "https://example.com/job/1"


def test_normalization_tolerates_dirty_fields():
    assert normalize({"title": ""}, "gb") is None
    entry = normalize(
        {
            "id": "7",
            "title": "Role",
            "description": {},
            "company": 4,
            "created": "invalid",
            "salary_min": "NaN",
            "redirect_url": "javascript:alert(1)",
        },
        "gb",
    )
    assert entry.company is None
    assert entry.published is None
    assert entry.salary_min is None
    assert entry.source_url is None


def test_source_id_and_secondary_dedupe():
    description = (
        "The role involves dashboard development, stakeholder interviews and reporting with Python."
    )
    first = job(description=description)
    duplicate_id = job(title="New title")
    duplicate_content = job("2", description=description)
    different = job("3", description=description, company="Other employer")
    assert unique_postings([first, duplicate_id, duplicate_content, different]) == [
        first,
        different,
    ]


def test_relevance_protects_role_market_and_requirements():
    plan = SearchPlan(
        primary_title="Data Analyst",
        location="Bangalore",
        country="in",
        scope="local",
        max_days=30,
        target=8,
    )
    request = HiringRequest(role="Data Analyst", seniority="Senior", work_mode="remote")
    entries = [
        job("1", description="Remote role"),
        job("2", title="Junior Data Analyst", description="Remote role"),
        job("3", location="Mumbai", description="Remote role"),
        job("4", title="Senior Data Engineer", description="Remote role"),
        job("5", description="This position is not remote"),
        job("6", description="Remote role", published=date(2026, 10, 20)),
    ]
    assert [entry.id for entry in relevant_postings(entries, request, plan, 0, TODAY)] == ["1"]
    assert [entry.id for entry in relevant_postings(entries, request, plan, 1, TODAY)] == ["1", "6"]


def test_compensation_quartiles_and_disclosure():
    pay = dict(salary_source="disclosed", currency="GBP")
    entries = [
        job("1", salary_min=10, salary_max=20, salary_period="hourly", **pay),
        job("2", salary_min=3000, salary_max=3500, salary_period="monthly", **pay),
        job("3", salary_min=45000, salary_max=49000, salary_period="annual", **pay),
        job("4", salary_min=54000, salary_max=56000, salary_period="annual", **pay),
        job("5", salary_min=54000, salary_max=56000, salary_period=None, **pay),
        job(
            "6",
            salary_min=61000,
            salary_max=65000,
            salary_period="annual",
            salary_source="provider_estimated",
            currency="GBP",
        ),
        job("7"),
    ]
    summary, values = compensation(entries, "GBP")
    assert values == {"1": 31200, "2": 39000, "3": 47000, "4": 55000}
    assert (summary.band.median, summary.band.p25, summary.band.p75) == (43000, 37050, 49000)
    assert summary.disclosure_percent == 71.4
    assert (summary.provider_estimated, summary.excluded_disclosed, summary.usable) == (1, 1, 4)


@pytest.mark.parametrize(
    "overrides",
    [
        {"currency": "USD"},
        {"salary_period": None},
        {"salary_max": 1},
        {"salary_max": None},
        {"salary_source": "unknown"},
        {"salary_period": "hourly", "contract_time": "part_time"},
    ],
)
def test_incompatible_salaries_excluded(overrides):
    values = dict(
        salary_min=100,
        salary_max=200,
        currency="GBP",
        salary_period="annual",
        salary_source="disclosed",
    )
    assert annual_salary(job(**(values | overrides)), "GBP") is None


def test_skill_aliases_unique_per_posting_and_exact_quotes():
    assert skill_name(" nodeJS ") == "Node.js"
    assert skill_name("react.js") == "React"
    jobs = [job("1"), job("2", description="Experience with Postgres and collaboration."), job("3")]
    rows = [
        PostingSkills.model_validate(
            {
                "posting_id": "1",
                "skills": [
                    {"name": "Postgres", "kind": "technical", "quote": "Postgres"},
                    {"name": "PostgreSQL", "kind": "technical", "quote": "PostgreSQL"},
                    {"name": "AI", "kind": "technical", "quote": "generative AI"},
                ],
            }
        ),
        PostingSkills.model_validate(
            {
                "posting_id": "2",
                "skills": [
                    {"name": "PostgreSQL", "kind": "technical", "quote": "Postgres"},
                    {"name": "Collaboration", "kind": "nontechnical", "quote": "collaboration"},
                ],
            }
        ),
    ]
    stats = skill_frequencies(jobs, rows)
    assert [(skill.name, skill.count, skill.percent) for skill in stats] == [
        ("PostgreSQL", 2, 66.7),
        ("Collaboration", 1, 33.3),
    ]
    assert stats[0].posting_ids == ["1", "2"]


def test_confidence_thresholds_and_consistency():
    assert confidence(20, 0.6) == "High"
    assert confidence(20, 0.6, consistent=False) == "Medium"
    assert confidence(5, 0.25) == "Medium"
    assert confidence(20, 0.24) == confidence(4, 1) == "Low"
