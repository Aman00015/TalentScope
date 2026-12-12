from types import SimpleNamespace

import httpx
import pytest

from app.llm import Models, ProviderFailure
from app.schemas import Intake, SearchPlan
from app.services.adzuna import Adzuna, JobsFailure, source_link


class StructuredModel:
    def __init__(self, *outcomes):
        self.outcomes = iter(outcomes)
        self.calls = 0

    def with_structured_output(self, schema, *, method):
        assert schema is Intake
        assert method == "json_schema"
        return SimpleNamespace(invoke=self.invoke)

    def invoke(self, _):
        self.calls += 1
        value = next(self.outcomes)
        if isinstance(value, Exception):
            raise value
        return value


def test_temporary_gemini_failure_falls_back_to_groq(settings, monkeypatch):
    monkeypatch.setattr("app.llm.sleep", lambda _: None)
    primary = StructuredModel(TimeoutError(), TimeoutError())
    backup = StructuredModel({"request": {"role": "Data Analyst"}})
    models = Models(settings, {"gemini": primary, "groq": backup})
    result = models.structured("intake", Intake, "Extract a hiring request", {})
    assert result.request.role == "Data Analyst"
    assert primary.calls == 2 and backup.calls == 1


def test_invalid_structured_result_is_retried(settings, monkeypatch):
    monkeypatch.setattr("app.llm.sleep", lambda _: None)
    primary = StructuredModel({"bad": "schema"}, {"request": {"country": "GB"}})
    models = Models(settings, {"gemini": primary})
    assert models.structured("intake", Intake, "", {}).request.country == "gb"
    assert primary.calls == 2


def test_both_providers_fail_without_exposing_the_error_payload(settings, monkeypatch):
    monkeypatch.setattr("app.llm.sleep", lambda _: None)
    primary = StructuredModel(RuntimeError("private"), RuntimeError("private"))
    backup = StructuredModel(RuntimeError("private"), RuntimeError("private"))
    with pytest.raises(ProviderFailure, match="No configured LLM") as caught:
        Models(settings, {"gemini": primary, "groq": backup}).structured("intake", Intake, "", {})
    assert "private" not in str(caught.value)
    assert primary.calls == backup.calls == 2


def plan():
    return SearchPlan(
        primary_title="Data Analyst",
        country="gb",
        location="London",
        scope="local",
        employment="full_time",
        max_days=30,
        target=20,
    )


def test_adzuna_timeout_retries_then_returns_results(settings, monkeypatch):
    monkeypatch.setattr("app.services.adzuna.sleep", lambda _: None)
    calls = []

    def handle(request):
        calls.append(request)
        assert request.url.path.endswith("/jobs/gb/search/1")
        assert request.url.params["where"] == "London"
        assert request.url.params["full_time"] == "1"
        if len(calls) == 1:
            raise httpx.ReadTimeout("test", request=request)
        return httpx.Response(200, json={"results": [], "count": 0})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        page = Adzuna(settings, client).search(plan(), "Data Analyst", 1)
    assert len(calls) == 2
    assert page.count == 0 and not page.has_more


def test_adzuna_retry_after_honored_and_exhaustion_is_actionable(settings, monkeypatch):
    delays = []
    monkeypatch.setattr("app.services.adzuna.sleep", delays.append)
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(429, headers={"Retry-After": "2"}))
    ) as client:
        with pytest.raises(JobsFailure, match="rate limit") as caught:
            Adzuna(settings, client).search(plan(), "Data Analyst", 1)
    assert delays == [2]
    assert caught.value.stop_search


def test_provider_credentials_removed_from_source_links():
    url = "https://example.com/job/7?utm_source=api-test-id&v=7&app_key=test-key"
    assert source_link(url, ("test-id", "test-key")) == "https://example.com/job/7?v=7"
    assert source_link("https://example.com/test-key/job", ("test-key",)) is None
