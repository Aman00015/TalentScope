import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.agent.graph import thread_config
from app.api import ApproveRun, Runs, create_app
from app.runtime import AgentRuntime


def test_serves_compiled_ui_and_limits_large_bodies(settings, tmp_path):
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text('<script src="/assets/main.js"></script>', encoding="utf-8")
    (assets / "main.js").write_text("document.title = 'TalentScope'", encoding="utf-8")
    settings = settings.model_copy(
        update={"frontend_dist": dist, "memory_path": tmp_path / "preferences.sqlite3"}
    )

    with TestClient(create_app(settings)) as client:
        assert "/assets/main.js" in client.get("/").text
        assert "TalentScope" in client.get("/assets/main.js").text
        assert client.get("/health").json()["status"] == "ok"
        assert client.get("/api/runs/not-a-uuid").status_code == 422
        assert client.get("/api/unknown").status_code == 404
        assert client.get("/.env").status_code == 404
        oversized = b"x" * settings.max_request_bytes
        for content in (oversized + b"x", iter([oversized, b"x"])):
            response = client.post("/api/runs", content=content)
            assert response.status_code == 413
            assert response.headers["cache-control"] == "no-store"
        preflight = client.options(
            "/api/preferences",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "X-TalentScope-Profile, Content-Type",
            },
        )
        assert preflight.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_busy_run_slot_preserves_pending_approval_and_hourly_caps(settings, agent):
    graph, models, _ = agent
    runtime = object.__new__(AgentRuntime)
    runtime.graph, runtime.models = graph, models
    settings = settings.model_copy(
        update={"max_active_runs": 1, "run_starts_per_ip_hour": 1, "run_starts_per_hour": 2}
    )
    runs = Runs(runtime, settings)
    first = runs.start("Data Analyst, Bangalore", "first")
    runs.execute(first)
    approval = runs.status(first.thread_id).approval
    assert approval
    with pytest.raises(HTTPException) as blocked:
        runs.start("Data Analyst, Bangalore", "first")
    assert blocked.value.status_code == 429

    second = runs.start("Data Analyst, Bangalore", "second")
    body = ApproveRun(interrupt_id=approval.interrupt_id)
    with pytest.raises(HTTPException) as busy:
        runs.claim_approval(first.thread_id, body)
    assert busy.value.status_code == 429
    assert runs.status(first.thread_id).approval == approval
    runs.update(second.thread_id, status="failed")
    with pytest.raises(HTTPException) as global_limit:
        runs.start("Data Analyst, Bangalore", "third")
    assert global_limit.value.status_code == 429
    assert runs.claim_approval(first.thread_id, body).status == "running"


def test_expiry_clears_run_checkpoint(settings, agent, monkeypatch):
    graph, models, _ = agent
    runtime = object.__new__(AgentRuntime)
    runtime.graph, runtime.models = graph, models
    runs = Runs(runtime, settings)
    now = 1.0
    monkeypatch.setattr("app.api.monotonic", lambda: now)
    view = runs.start("Data Analyst, Bangalore")
    runs.execute(view)
    config = thread_config(str(view.thread_id))
    assert graph.get_state(config).interrupts
    now += settings.run_ttl_seconds
    with pytest.raises(HTTPException) as expired:
        runs.status(view.thread_id)
    assert expired.value.status_code == 404
    assert not graph.get_state(config).values


def test_cli_reprompts_after_invalid_edit(agent, monkeypatch):
    from main import prompt_for_approval

    graph, _, jobs = agent
    config = thread_config("cli-approval-test")
    run = graph.invoke({"request_text": "Data Analyst, Bangalore"}, config)
    pending = run["__interrupt__"][0].value
    answers = iter(["e", "Accountant", "", "", "", "e", "Analytics Analyst", "-", "14", "5", "y"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert prompt_for_approval(pending) == {
        "primary_title": "Analytics Analyst",
        "variants": [],
        "max_days": 14,
        "target": 5,
    }
    assert not jobs.calls
