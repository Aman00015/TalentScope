from types import SimpleNamespace

import httpx
import httpx2
import pytest
from groq import APIConnectionError, BadRequestError, RateLimitError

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


def test_quota_cooldown_falls_back_and_probes_provider_after_retry_after(settings, monkeypatch):
    now = 10.0
    monkeypatch.setattr("app.llm.monotonic", lambda: now)
    response = httpx.Response(
        429, request=httpx.Request("POST", "https://example.com"), headers={"Retry-After": "4"}
    )
    primary = StructuredModel(
        RateLimitError("rate limit", response=response, body={}), {"request": {"country": "gb"}}
    )
    backup = StructuredModel({"request": {"country": "us"}}, {"request": {"country": "in"}})
    models = Models(settings, {"gemini": primary, "groq": backup})
    assert models.structured("intake", Intake, "", {}).request.country == "us"
    assert models.structured("intake", Intake, "", {}).request.country == "in"
    assert primary.calls == 1
    now += 4
    assert models.structured("intake", Intake, "", {}).request.country == "gb"


def test_provider_rejection_of_generated_json_is_retryable(settings, monkeypatch):
    monkeypatch.setattr("app.llm.sleep", lambda _: None)
    response = httpx.Response(400, request=httpx.Request("POST", "https://example.com"))
    error = BadRequestError(
        "private payload", response=response, body={"code": "json_validate_failed"}
    )
    model = StructuredModel(error, {"request": {"country": "gb"}})
    assert (
        Models(settings, {"groq": model}).structured("intake", Intake, "", {}).request.country
        == "gb"
    )
    assert model.calls == 2


def test_both_providers_fail_without_exposing_the_error_payload(settings, monkeypatch):
    monkeypatch.setattr("app.llm.sleep", lambda _: None)
    primary = StructuredModel(RuntimeError("private"), RuntimeError("private"))
    backup = StructuredModel(RuntimeError("private"), RuntimeError("private"))
    with pytest.raises(ProviderFailure, match="unexpected provider error") as caught:
        Models(settings, {"gemini": primary, "groq": backup}).structured("intake", Intake, "", {})
    assert "private" not in str(caught.value)
    assert primary.calls == backup.calls == 2


def test_connection_errors_give_network_guidance(settings, monkeypatch):
    monkeypatch.setattr("app.llm.sleep", lambda _: None)
    gemini = httpx2.ConnectError("sensitive provider payload")
    groq = APIConnectionError(request=httpx.Request("POST", "https://example.com/private-url"))
    models = Models(
        settings,
        {
            "gemini": StructuredModel(gemini, gemini),
            "groq": StructuredModel(groq, groq),
        },
    )
    with pytest.raises(ProviderFailure, match="Check the backend's internet connection") as caught:
        models.structured("hiring request intake", Intake, "", {})
    message = str(caught.value)
    assert "Gemini (connection failed)" in message and "Groq (connection failed)" in message
    assert "sensitive provider payload" not in message and "private-url" not in message


def test_missing_model_keys_get_clear_configuration_guidance(settings):
    with pytest.raises(ProviderFailure, match="Configure GOOGLE_API_KEY or GROQ_API_KEY"):
        Models(settings, {}).structured("hiring request intake", Intake, "", {})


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


def test_adzuna_outage_is_reported_after_bounded_retries(settings, monkeypatch):
    delays = []
    monkeypatch.setattr("app.services.adzuna.sleep", delays.append)
    responses = httpx.MockTransport(lambda _: httpx.Response(503))
    with httpx.Client(transport=responses) as client:
        with pytest.raises(JobsFailure, match=r"HTTP 503.*Try again later"):
            Adzuna(settings, client).search(plan(), "Data Analyst", 1)
    assert delays == [0.5]


def test_adzuna_nationwide_remote_search_uses_keywords_without_a_city(settings):
    def handle(request):
        assert "where" not in request.url.params
        assert "remote" in request.url.params["what_or"].split()
        assert request.url.params["what"] == "Data Analyst"
        return httpx.Response(200, json={"results": [], "count": 0})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        remote = plan().model_copy(update={"scope": "country", "work_mode": "remote"})
        assert Adzuna(settings, client).search(remote, "Data Analyst", 1).postings == []


def test_provider_credentials_removed_from_source_links():
    url = "https://example.com/job/7?utm_source=api-test-id&v=7&app_key=test-key"
    assert source_link(url, ("test-id", "test-key")) == "https://example.com/job/7?v=7"
    assert source_link("https://example.com/test-key/job", ("test-key",)) is None
