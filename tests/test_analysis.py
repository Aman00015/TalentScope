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
    literal_skills,
    skill_frequencies,
    skill_name,
)
from app.services.postings import relevant_postings, unique_postings, work_mode_match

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


@pytest.mark.parametrize("location", ["Portland, Maine", "Portland ME", "Portland, ME, USA"])
def test_relevance_requires_city_and_state_from_the_same_location(location):
    plan = SearchPlan(
        primary_title="Data Analyst",
        location=location,
        country="us",
        scope="local",
        max_days=30,
        target=8,
    )
    entries = [
        job("right", location="Portland", location_path=["United States", "Maine", "Portland"]),
        job("wrong", location="Portland, Oregon"),
        job("unknown", location="Portland"),
        job(
            "split",
            location="Portland, Oregon",
            location_groups=[["Portland, Oregon"], ["Augusta, Maine"]],
        ),
        job(
            "multi",
            location="Portland, Oregon",
            location_groups=[["Portland, Oregon"], ["Portland, ME"]],
        ),
    ]
    assert relevant_postings(entries, HiringRequest(role="Data Analyst"), plan, 0, TODAY) == [
        entries[0],
        entries[4],
    ]


def test_fallback_skills_use_literal_requirements_and_merge_aliases():
    entry = job(
        description="Experience with Postgres, PostgreSQL and Python. Java is not required. We sell Docker products."
    )
    skills = literal_skills(entry).skills
    assert [(skill.name, skill.quote) for skill in skills] == [
        ("PostgreSQL", "Postgres"),
        ("Python", "Python"),
    ]


def test_fallback_skills_support_literal_spanish_and_nontechnical_mentions():
    entry = job(
        description="Se requiere experiencia en visualización de datos y Excel. Required skills include stakeholder communication."
    )
    assert [(skill.name, skill.kind, skill.quote) for skill in literal_skills(entry).skills] == [
        ("Data Visualization", "technical", "visualización de datos"),
        ("Excel", "technical", "Excel"),
        ("Stakeholder Communication", "nontechnical", "stakeholder communication"),
    ]


def test_hybrid_office_days_do_not_satisfy_an_on_site_requirement():
    entry = job(description="This is a hybrid job with two on-site days per week.")
    assert work_mode_match(entry, "hybrid") is True
    assert work_mode_match(entry, "on-site") is False


@pytest.mark.parametrize(
    ("role", "matching", "unrelated"),
    [
        ("Software Engineer", "Staff Software Developer II", "Software Engineer, Backend"),
        ("Software Engineer", "Software Development Engineer", "Software Engineer in Test"),
        ("Software Engineer", "Sr. Software Engineer", "Software Engineer Intern"),
        ("Backend Engineer", "Senior Back-end Software Developer", "Software Engineer"),
        ("Backend Engineer", "Backend Engineer, Data Platform", "Backend and Frontend Engineer"),
        ("Frontend Developer", "Front-end Engineer", "Frontend Engineering Manager"),
        ("Full Stack Engineer", "Senior Fullstack Software Developer", "Backend Engineer"),
        ("Full Stack Engineer", "Full Stack Engineer (Frontend/Backend)", "Frontend Engineer"),
        ("Senior Data Analyst", "Sr. Analytics Analyst", "Junior Data Analyst"),
        ("C++ Developer", "Senior C++ Developer", "C# Developer"),
        ("C++ Developer", "Senior C++ Software Engineer", "C# Software Engineer"),
        ("C# Developer", "C# Developer (.NET)", "C Developer"),
        ("QA Engineer", "Quality Assurance Engineer", "Quality Engineer"),
        ("Site Reliability Engineer", "Senior SRE", "DevOps Engineer"),
        ("Product Manager", "Senior Product Manager", "Product Owner"),
        ("Registered Nurse", "RN - Intensive Care", "Nurse Practitioner"),
        ("Staff Accountant", "Staff Accountant", "Senior Accountant"),
        ("Lead Generation Specialist", "Lead Generation Specialist", "Generation Specialist"),
    ],
)
def test_role_relevance_uses_confirmed_title_even_with_old_search_plans(role, matching, unrelated):
    plan = SearchPlan(
        primary_title=unrelated,
        variants=[role],
        location="Bangalore",
        country="in",
        scope="local",
        max_days=30,
        target=8,
    )
    entries = [job("1", title=matching), job("2", title=unrelated)]
    assert relevant_postings(entries, HiringRequest(role=role), plan, 0, TODAY) == entries[:1]


def test_web_stack_evidence_supports_mern_and_distinguishes_react_native():
    plan = SearchPlan(
        primary_title="Full Stack Developer",
        location="Bangalore",
        country="in",
        scope="local",
        max_days=30,
        target=8,
    )
    request = HiringRequest(
        role=plan.primary_title, required_technologies=["JavaScript", "Node.js", "React"]
    )
    entries = [
        job("mern", title="MERN Stack Engineer", description="Build customer-facing applications."),
        job("qualified", title="JavaScript Developer - React.js / Node.js", description=""),
        job(
            "native",
            title="Full Stack Developer",
            description="Develop Node.js services and React Native mobile applications.",
        ),
        job(
            "react-only",
            title="Full Stack Developer",
            description="React and JavaScript with a Java backend.",
        ),
        job(
            "same-title-wrong-role",
            title="IT Trainer",
            description="Teach Node.js, React, and JavaScript.",
        ),
    ]
    assert relevant_postings(entries, request, plan, 0, TODAY) == entries[:2]


def test_deduplication_preserves_programming_language_in_titles():
    description = (
        "A shared recruiting template with identical wording about benefits and company culture."
    )
    entries = [
        job("1", title="C++ Developer", description=description),
        job("2", title="C# Developer", description=description),
    ]
    assert unique_postings(entries) == entries


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"description": "Build hybrid cloud products."}, None),
        ({"description": "Work location: hybrid."}, True),
        ({"title": "Data Analyst (Hybrid)"}, True),
        ({"description": "There is no hybrid work option."}, False),
        ({"description": "This is a fully remote role."}, False),
        ({"description": "Work in a cross-functional team.", "work_modes": ["hybrid"]}, True),
    ],
)
def test_hybrid_work_mode_evidence(values, expected):
    assert work_mode_match(job(**values), "hybrid") is expected


def test_internship_level_accepts_intern_posting_titles():
    request = HiringRequest(role="Software Development Engineer Intern", seniority="Internship")
    plan = SearchPlan(
        primary_title=request.role,
        location="Bangalore",
        country="in",
        scope="local",
        max_days=30,
        target=8,
    )
    entry = job(title="Software Engineering Intern")
    assert relevant_postings([entry], request, plan, 0, TODAY) == [entry]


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
