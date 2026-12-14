import json
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from conftest import ScriptedModel, start_and_approve

from app.agent.graph import compile_agent, thread_config
from app.config import Settings
from app.report import render_markdown
from app.schemas import HiringRequest, IntakeDraft, JobPosting, SearchPlan
from app.services.jobs import JobPage, JobsFailure
from app.services.theirstack import TheirStack

TODAY = datetime.now(UTC).date()
TITLE = "Software Development Engineer Intern"
ORIGINAL_URL = "https://example.com/jobs/1"
MUMBAI = {"id": 1275339, "name": "Mumbai", "country_code": "IN", "feature_code": "PPLA"}


def posting():
    return {
        "id": 1,
        "job_title": "Software Engineering Intern",
        "company": "Example",
        "locations": [MUMBAI | {"display_name": "Mumbai, Maharashtra, India"}],
        "date_posted": TODAY.isoformat(),
        "description": "Build tools with Python.",
        "workplace_types": ["hybrid"],
        "employment_statuses": ["internship"],
        "final_url": ORIGINAL_URL,
        "min_salary": 1000,
        "max_salary": 2000,
        "salary_currency": "INR",
        "salary_period": "month",
    }


def plan():
    return SearchPlan(
        primary_title=TITLE,
        location="Mumbai, India",
        country="in",
        scope="local",
        max_days=30,
        target=30,
        work_mode="hybrid",
    )


def test_theirstack_resolves_city_searches_hybrid_and_paginates():
    requests = []

    def respond(request):
        requests.append(request)
        assert request.headers["Authorization"] == "Bearer fixture-key"
        if request.method == "GET":
            assert request.url.path == "/v0/catalog/locations"
            assert request.url.params["country_code"] == "IN"
            return httpx.Response(200, json=[MUMBAI | {"id": 2, "feature_code": "ADM2"}, MUMBAI])
        assert request.url.path == "/v1/jobs/search"
        return httpx.Response(
            200, json={"data": [posting(), {"id": 999}], "metadata": {"total_results": 10}}
        )

    settings = Settings(
        theirstack_api_key="fixture-key",
        min_postings=3,
        target_postings=30,
        jobs_page_size=2,
        llm_attempts=1,
    )
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        provider = TheirStack(settings, client)
        first = provider.search(plan(), TITLE, 1, days=60)
        second = provider.search(plan(), "Software Engineering Intern", 2, days=60)

    assert settings.jobs_configured and not settings.adzuna_configured
    assert len(requests) == 3
    first_query = json.loads(requests[1].content)
    assert first_query == {
        "job_title_or": [TITLE],
        "job_country_code_or": ["IN"],
        "posted_at_max_age_days": 60,
        "include_total_results": True,
        "limit": 2,
        "page": 0,
        "job_location_or": [{"id": MUMBAI["id"]}],
        "workplace_types_or": ["hybrid"],
    }
    assert json.loads(requests[2].content)["page"] == 1
    assert not json.loads(requests[2].content)["include_total_results"]
    assert first.count == 10 and first.raw_count == 2 and first.has_more
    assert second.count is None and second.has_more
    (job,) = first.postings
    assert job.id == "theirstack:1"
    assert job.provider == "theirstack"
    assert job.work_modes == ["hybrid"]
    assert job.location == "Mumbai, Maharashtra, India"
    assert job.salary_source == "unknown"
    assert str(job.source_url) == ORIGINAL_URL


def test_theirstack_credits_error_is_safe():
    def respond(_request):
        return httpx.Response(402, text="fixture-key")

    settings = Settings(theirstack_api_key="fixture-key")
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(JobsFailure, match="insufficient API credits") as raised:
            TheirStack(settings, client).search(
                plan().model_copy(update={"scope": "country"}), TITLE, 1
            )
    assert raised.value.stop_search
    assert "fixture-key" not in str(raised.value)


class HybridInternModel(ScriptedModel):
    def structured(self, operation, schema, prompt, payload, validate=None):
        if schema is IntakeDraft:
            return IntakeDraft(
                request=HiringRequest(
                    role=TITLE,
                    location="Mumbai",
                    country="in",
                    scope="local",
                    work_mode="hybrid",
                )
            )
        return super().structured(operation, schema, prompt, payload, validate)


class FixtureAdzuna:
    def __init__(self):
        self.calls = []

    def search(self, plan, title, page, *, days=None):
        self.calls.append((title, page, days))
        rows = [
            JobPosting(
                id="5",
                title="Software Engineer Intern",
                location="Mumbai",
                published=TODAY,
                description="This is a hybrid role.",
                source_url=ORIGINAL_URL,
            ),
            JobPosting(
                id="6",
                title="Software Developer Intern",
                location="Mumbai",
                published=TODAY,
                description="Hybrid work in Mumbai.",
            ),
        ]
        return JobPage(2, len(rows), rows, False)


@pytest.mark.parametrize("status", [200, 402])
def test_hybrid_search_uses_theirstack_and_falls_back_to_adzuna(status):
    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json=[MUMBAI])
        return httpx.Response(status, json={"data": [posting()], "metadata": {"total_results": 1}})

    settings = Settings(theirstack_api_key="fixture-key", min_postings=2, target_postings=3)
    adzuna = FixtureAdzuna()
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        graph = compile_agent(settings, HybridInternModel(), adzuna, TheirStack(settings, client))
        state = start_and_approve(
            graph, {"request_text": "hybrid intern sde in Mumbai"}, thread_config(str(uuid4()))
        )

    assert adzuna.calls[0] == (TITLE, 1, 60)
    assert state["plan"].variants == [
        "Software Engineer Intern",
        "Software Engineering Intern",
        "SDE Intern",
        "Software Developer Intern",
        "Software Development Intern",
    ]
    assert state["searches"][0]["provider"] == "theirstack"
    assert state["searches"][-1]["provider"] == "adzuna"
    brief = state["report"]
    assert brief.run_notes.unique_retrieved == brief.run_notes.analysed == 2
    if status == 200:
        assert brief.data_providers == ["theirstack", "adzuna"]
        assert brief.sources[0].id == "theirstack:1"
        assert brief.sources[0].work_modes == ["hybrid"]
        assert "[TheirStack]" in render_markdown(brief)
    else:
        assert brief.data_providers == ["adzuna"]
        assert any("insufficient API credits" in warning for warning in brief.run_notes.warnings)
    assert "[The Adzuna API]" in render_markdown(brief)


def test_theirstack_works_as_the_only_jobs_provider():
    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json=[MUMBAI])
        return httpx.Response(200, json={"data": [posting()]})

    settings = Settings(theirstack_api_key="fixture-key", min_postings=1, target_postings=3)
    assert not settings.adzuna_configured
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        graph = compile_agent(settings, HybridInternModel(), None, TheirStack(settings, client))
        state = start_and_approve(
            graph, {"request_text": "hybrid intern sde in Mumbai"}, thread_config(str(uuid4()))
        )

    brief = state["report"]
    assert brief.data_providers == ["theirstack"]
    assert brief.attribution == "TheirStack"
    assert brief.run_notes.analysed == 1
    assert brief.run_notes.broadening_retries == 0
