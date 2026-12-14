import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import ClarificationPrompt, ResumeRun, Runs, create_app
from app.runtime import AgentRuntime


@pytest.fixture
def client(settings, agent):
    graph, models, _ = agent

    def runtime_factory(*_):
        runtime = object.__new__(AgentRuntime)
        runtime.graph, runtime.models = graph, models
        return runtime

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
    assert client.get(path).json()["status"] == "completed"
    assert (
        client.post(
            f"{path}/resume", json={"round": 1, "answers": ["software", "Austin"]}
        ).status_code
        == 409
    )
    report = client.get(f"{path}/result").json()
    assert report["run_notes"]["clarification"][0]["answers"] == ["Software", "Austin"]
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
