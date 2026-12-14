from uuid import uuid4

from conftest import FixtureJobs
from fastapi.testclient import TestClient

from app.agent.graph import compile_agent, thread_config
from app.api import create_app
from app.llm import Models
from app.runtime import AgentRuntime


def test_profile_preferences_survive_restart_and_respect_explicit_requests(settings, tmp_path):
    settings = settings.model_copy(update={"memory_path": tmp_path / "memory.sqlite3"})
    profile = {"X-TalentScope-Profile": str(uuid4())}
    other_profile = {"X-TalentScope-Profile": str(uuid4())}
    runtimes = []

    def runtime_factory(settings, client, store):
        runtime = AgentRuntime(settings, client, store)
        runtime.models = Models(settings, {})
        runtime.graph = compile_agent(settings, runtime.models, FixtureJobs(), store=store)
        runtimes.append(runtime)
        return runtime

    def start(client, request, headers=profile):
        result = client.post("/api/runs", json={"request": request}, headers=headers)
        assert result.status_code == 202
        thread = result.json()["thread_id"]
        paused = client.get(f"/api/runs/{thread}").json()
        state = runtimes[-1].graph.get_state(thread_config(thread)).values
        return thread, paused, state["intake"].request

    with TestClient(create_app(settings, runtime_factory)) as client:
        first, paused, request = start(client, "Data Analyst, Bangalore")
        assert paused["remembered_preferences"] == []
        assert request.currency is None
        saved = client.put(
            "/api/preferences",
            headers=profile,
            json={
                "currency": "inr",
                "markets": ["Bangalore", "London"],
                "search_days": 45,
                "employment": "full_time",
                "work_mode": "hybrid",
            },
        )
        assert saved.status_code == 200
        assert saved.json()["currency"] == "INR"
        assert saved.headers["cache-control"] == "no-store"
        assert client.get("/api/preferences").status_code == 422

    with TestClient(create_app(settings, runtime_factory)) as client:
        assert client.get(f"/api/runs/{first}").status_code == 404
        assert client.get("/api/preferences", headers=profile).json() == saved.json()
        second, paused, request = start(client, "Data Analyst")
        assert first != second
        assert paused["status"] == "awaiting_plan_approval"
        assert request.currency == "INR"
        assert request.location == "Bangalore"
        assert request.preferred_work_mode == "hybrid" and request.work_mode is None
        assert request.employment is None
        assert paused["approval"]["plan"]["max_days"] == 45
        assert len(paused["remembered_preferences"]) == 5
        response = client.post(
            f"/api/runs/{second}/approve", json={"interrupt_id": paused["approval"]["interrupt_id"]}
        )
        assert response.status_code == 202
        report = client.get(f"/api/runs/{second}/result").json()
        assert report["run_notes"]["remembered_preferences"] == paused["remembered_preferences"]

        _, paused, request = start(
            client, "Data Analyst, London. Use USD. Contract, remote only, last 14 days."
        )
        assert request.currency == "USD"
        assert request.location == "London"
        assert request.employment == "contract" and request.work_mode == "remote"
        assert paused["approval"]["plan"]["max_days"] == 14
        assert paused["remembered_preferences"] == []
        assert client.get("/api/preferences", headers=profile).json()["currency"] == "INR"

        _, paused, request = start(client, "Data Analyst, London. Remote.")
        assert request.work_mode == "remote"
        assert request.preferred_work_mode is None
        assert not any("saved hybrid" in note.lower() for note in paused["remembered_preferences"])

        assert client.get("/api/preferences", headers=other_profile).json()["currency"] is None
        _, paused, request = start(client, "Data Analyst, Bangalore", other_profile)
        assert paused["remembered_preferences"] == []
        assert request.currency is None
        _, paused, request = start(client, "Data Analyst, Bangalore", {})
        assert paused["remembered_preferences"] == []
        assert request.currency is None

        assert client.delete("/api/preferences", headers=profile).status_code == 204
        assert client.get("/api/preferences", headers=profile).json()["currency"] is None
        _, paused, request = start(client, "Data Analyst, Bangalore")
        assert paused["remembered_preferences"] == []
        assert request.currency is None


def test_saved_market_cannot_override_an_ambiguous_explicit_location(settings, tmp_path):
    settings = settings.model_copy(update={"memory_path": tmp_path / "memory.sqlite3"})
    profile = {"X-TalentScope-Profile": str(uuid4())}

    def runtime_factory(settings, client, store):
        runtime = AgentRuntime(settings, client, store)
        runtime.graph = compile_agent(settings, Models(settings, {}), FixtureJobs(), store=store)
        return runtime

    with TestClient(create_app(settings, runtime_factory)) as client:
        assert (
            client.put(
                "/api/preferences", headers=profile, json={"markets": ["London"]}
            ).status_code
            == 200
        )
        result = client.post(
            "/api/runs", json={"request": "Engineer, Texas"}, headers=profile
        ).json()
        path = f"/api/runs/{result['thread_id']}"
        paused = client.get(path).json()
        assert paused["status"] == "awaiting_clarification"
        assert len(paused["clarification"]["questions"]) == 2
        assert paused["remembered_preferences"] == []
        client.post(f"{path}/resume", json={"round": 1, "answers": ["Software", "Austin"]})
        accepted = client.get(path).json()
        assert accepted["status"] == "awaiting_plan_approval"
        assert accepted["approval"]["plan"]["location"] == "Austin, Texas"
