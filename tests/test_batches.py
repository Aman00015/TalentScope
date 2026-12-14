import json
from math import ceil
from threading import Barrier, Lock
from time import perf_counter, sleep
from types import SimpleNamespace

import httpx
import pytest
from conftest import FixtureJobs, ScriptedModel, start_and_approve, thread
from groq import RateLimitError

from app.agent.graph import compile_agent
from app.llm import Models
from app.schemas import SkillBatch


def analyse(settings, rows, model):
    settings = settings.model_copy(
        update={"min_postings": 1, "target_postings": max(1, rows), "tool_call_limit": 12}
    )
    graph = compile_agent(settings, model, FixtureJobs(rows=rows))
    return start_and_approve(graph, {"request_text": "Data Analyst, Bangalore"}, thread())


@pytest.mark.parametrize("rows", [0, 1, 40, 200, 201, 250])
def test_send_accounts_for_every_posting_and_matches_sequential(settings, rows):
    parallel = analyse(settings, rows, ScriptedModel())
    serial = analyse(settings.model_copy(update={"batch_workers": 1}), rows, ScriptedModel())
    report = parallel["report"]
    expected = [str(index) for index in range(rows)]
    extraction = report.run_notes.skill_extraction
    assert [row.posting_id for row in parallel["skills"]] == expected
    assert [posting.id for posting in report.sources] == expected
    assert extraction.batches == ceil(rows / settings.batch_size)
    assert len(parallel.get("batch_results", [])) == extraction.batches
    assert extraction.failed_batches == extraction.unexpected_failures == []
    assert extraction.processed_postings == report.statistics.skills_coverage == rows
    assert report.statistics == serial["report"].statistics


def test_parallel_workers_overlap_and_remain_bounded(settings):
    class LatencyModel(ScriptedModel):
        def __init__(self, synchronize):
            super().__init__()
            self.barrier = Barrier(2, timeout=5) if synchronize else None
            self.lock = Lock()
            self.active = 0
            self.peak = 0
            self.completion_order = []

        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is not SkillBatch:
                return super().structured(operation, schema, prompt, payload, validate)
            first = int(payload["postings"][0]["id"])
            with self.lock:
                self.active += 1
                self.peak = max(self.active, self.peak)
            try:
                if self.barrier and first in (0, 16):
                    self.barrier.wait()
                sleep(0.10 if first == 0 else 0.04)
                return super().structured(operation, schema, prompt, payload, validate)
            finally:
                with self.lock:
                    self.active -= 1
                    self.completion_order.append(first)

    serial, parallel = LatencyModel(False), LatencyModel(True)
    started = perf_counter()
    expected = analyse(settings.model_copy(update={"batch_workers": 1}), 250, serial)
    serial_time = perf_counter() - started
    started = perf_counter()
    actual = analyse(settings, 250, parallel)
    parallel_time = perf_counter() - started
    assert serial.peak == 1 and parallel.peak == 2
    assert parallel.completion_order.index(16) < parallel.completion_order.index(0)
    assert actual["report"].statistics == expected["report"].statistics
    assert actual["skills"] == expected["skills"]
    print(
        f"250 postings / 16 Send batches, sequential {serial_time:.3f}s, "
        f"two workers {parallel_time:.3f}s ({serial_time / parallel_time:.2f}x)"
    )


def test_parallel_batch_failures_malformed_output_and_quota_cooldown(settings, monkeypatch):
    monkeypatch.setattr("app.llm.sleep", lambda _: None)
    refused = httpx.Response(
        429, request=httpx.Request("POST", "https://example.com"), headers={"Retry-After": "60"}
    )

    class SkillProvider:
        def __init__(self, quota=False):
            self.quota = quota
            self.calls = 0
            self.lock = Lock()

        def with_structured_output(self, schema, *, method):
            assert schema is SkillBatch and method == "json_schema"
            return SimpleNamespace(invoke=self.invoke)

        def invoke(self, messages):
            with self.lock:
                self.calls += 1
            if self.quota:
                raise RateLimitError("quota", response=refused, body={})
            postings = json.loads(messages[-1].content)["postings"]
            if int(postings[0]["id"]) in (16, 24):
                return {"postings": [{"posting_id": "wrong-posting", "skills": []}]}
            return {"postings": [{"posting_id": row["id"], "skills": []} for row in postings]}

    primary, backup = SkillProvider(quota=True), SkillProvider()
    providers = Models(settings, {"gemini": primary, "groq": backup})

    class PartialFailureModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is not SkillBatch:
                return super().structured(operation, schema, prompt, payload, validate)
            if payload["postings"][0]["id"] == "32":
                raise RuntimeError("unexpected worker error")
            return providers.structured(operation, schema, prompt, payload, validate=validate)

    state = analyse(settings, 64, PartialFailureModel())
    report = state["report"]
    extraction = report.run_notes.skill_extraction
    assert 1 <= primary.calls <= settings.batch_workers
    assert backup.calls >= 6
    assert extraction.failed_batches == [2, 3]
    assert extraction.unexpected_failures == [3]
    assert extraction.fallback_postings == 32
    assert extraction.processed_postings == report.statistics.skills_coverage == 64
    assert report.statistics.skills[0].count == 32
    assert len({row.posting_id for row in state["skills"]}) == 64
