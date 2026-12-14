import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import ApprovalPrompt, ApproveRun, ClarificationPrompt, ResumeRun, Runs, create_app
from app.runtime import AgentRuntime
from app.schemas import SearchPlan


@pytest.fixture
def client(settings, agent, tmp_path):
    graph, models, _ = agent

    def runtime_factory(*_):
        runtime = object.__new__(AgentRuntime)
        runtime.graph, runtime.models = graph, models
        return runtime

    settings = settings.model_copy(update={"memory_path": tmp_path / "preferences.sqlite3"})
    with TestClient(create_app(settings, runtime_factory)) as client:
        yield client


def test_http_lifecycle_exports_the_same_brief(client):
    assert client.get("/health").json()["status"] == "ok"
    started = client.post("/api/runs", json={"request": "Engineer, Texas"})
    assert started.status_code == 202
    data = started.json()
    assert data["status"] == "running"
    path = f"/api/runs/{data['thread_id']}"
    paused = client.get(path).json()
    assert paused["status"] == "awaiting_clarification"
    assert paused["clarification"]["round"] == 1
    assert client.get(f"{path}/result").status_code == 409
    assert (
        client.post(f"{path}/resume", json={"round": 1, "answers": ["software"]}).status_code == 422
    )
    assert (
        client.post(
            f"{path}/resume", json={"round": 2, "answers": ["software", "Austin"]}
        ).status_code
        == 409
    )
    resumed = client.post(f"{path}/resume", json={"round": 1, "answers": ["Software", "Austin"]})
    assert resumed.status_code == 202
    assert resumed.json()["thread_id"] == data["thread_id"]
    pending = client.get(path).json()
    assert pending["status"] == "awaiting_plan_approval"
    assert pending["approval"]["plan"]["location"] == "Austin, Texas"
    approval = {"interrupt_id": pending["approval"]["interrupt_id"]}
    assert client.post(f"{path}/approve", json=approval).status_code == 202
    assert client.get(path).json()["status"] == "completed"
    assert client.post(f"{path}/approve", json=approval).status_code == 409
    assert (
        client.post(
            f"{path}/resume", json={"round": 1, "answers": ["software", "Austin"]}
        ).status_code
        == 409
    )
    report = client.get(f"{path}/result").json()
    assert report["run_notes"]["clarification"][0]["answers"] == ["Software", "Austin"]
    audit = report["run_notes"]["plan_approval"]
    assert audit["original"] == audit["approved"]
    exported = client.get(f"{path}/export/json")
    assert exported.json() == report
    assert "attachment" in exported.headers["content-disposition"]
    markdown = client.get(f"{path}/export/md")
    assert "# Software Engineer · Austin, Texas" in markdown.text
    assert "text/markdown" in markdown.headers["content-type"]


def test_unknown_and_invalid_run_ids(client):
    assert client.get(f"/api/runs/{uuid4()}").status_code == 404
    assert client.get("/api/runs/invalid").status_code == 422
    assert client.post("/api/runs", json={"request": "  "}).status_code == 422


def test_clear_run_validates_edits_before_claiming_checkpoint(client, agent):
    _, _, jobs = agent
    started = client.post("/api/runs", json={"request": "Data Analyst, Bangalore"}).json()
    path = f"/api/runs/{started['thread_id']}"
    paused = client.get(path).json()
    assert paused["status"] == "awaiting_plan_approval"
    token = paused["approval"]["interrupt_id"]
    assert not jobs.calls
    assert client.post(f"{path}/approve", json={"interrupt_id": "stale"}).status_code == 409
    for invalid in (
        {"country": "us"},
        {"primary_title": "Accountant"},
        {"max_days": 91},
        {"target": 2},
        {"target": 31},
    ):
        response = client.post(f"{path}/approve", json={"interrupt_id": token, "edits": invalid})
        assert response.status_code == 422
        assert client.get(path).json() == paused
        assert not jobs.calls
    edited = {"primary_title": "Analytics Analyst", "variants": [], "max_days": 14, "target": 5}
    response = client.post(f"{path}/approve", json={"interrupt_id": token, "edits": edited})
    assert response.status_code == 202
    assert response.json()["thread_id"] == started["thread_id"]
    report = client.get(f"{path}/result").json()
    notes = report["run_notes"]
    assert len(notes["searches"]) == 1
    assert notes["searches"][0]["title"] == "Analytics Analyst"
    assert notes["searches"][0]["days"] == 14
    assert notes["plan_approval"]["original"]["target"] == 30
    assert notes["plan_approval"]["approved"]["target"] == 5
    assert len(notes["plan_approval"]["modifications"]) == 4


def test_invalid_unicode_returns_a_readable_validation_error(client):
    headers = {"Content-Type": "application/json"}
    malformed = "\ud800"
    for body in (
        {"request": f"Data Analyst {malformed}"},
        {"request": "Engineer, Texas", malformed: 1},
    ):
        response = client.post("/api/runs", content=json.dumps(body), headers=headers)
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"][0] == "body"
    run = client.post("/api/runs", json={"request": "Engineer, Texas"}).json()
    assert (
        client.post(
            f"/api/runs/{run['thread_id']}/resume",
            content=json.dumps({"round": 1, "answers": [f"Austin {malformed}", "Software"]}),
            headers=headers,
        ).status_code
        == 422
    )
    assert client.get(f"/api/runs/{run['thread_id']}").json()["status"] == "awaiting_clarification"


def test_concurrent_resume_only_claims_once(settings, agent):
    graph, models, _ = agent
    runtime = object.__new__(AgentRuntime)
    runtime.graph, runtime.models = graph, models
    runs = Runs(runtime)
    view = runs.start("Engineer, Texas")
    runs.update(
        view.thread_id,
        status="awaiting_clarification",
        clarification=ClarificationPrompt(round=1, questions=["Which discipline?"]),
    )

    def claim(_):
        try:
            return runs.claim_resume(
                view.thread_id, ResumeRun(round=1, answers=["software"])
            ).status
        except HTTPException as error:
            return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(claim, range(2)))
    assert outcomes.count("running") == 1 and outcomes.count(409) == 1


def test_concurrent_approval_only_claims_once(agent):
    graph, models, _ = agent
    runtime = object.__new__(AgentRuntime)
    runtime.graph, runtime.models = graph, models
    runs = Runs(runtime)
    view = runs.start("Data Analyst, Bangalore")
    runs.update(
        view.thread_id,
        status="awaiting_plan_approval",
        approval=ApprovalPrompt(
            kind="plan_approval",
            interrupt_id="current",
            min_target=3,
            max_target=30,
            preferred_work_mode=None,
            plan=SearchPlan(
                primary_title="Data Analyst",
                location="Bangalore",
                country="in",
                scope="local",
                max_days=30,
                target=30,
            ),
        ),
    )

    def claim(_):
        try:
            return runs.claim_approval(view.thread_id, ApproveRun(interrupt_id="current")).status
        except HTTPException as error:
            return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(map(str, pool.map(claim, range(2)))) == ["409", "running"]
