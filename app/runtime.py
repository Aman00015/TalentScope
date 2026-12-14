"""Graph runtime shared by CLI and FastAPI."""

import logging
from collections.abc import Callable
from typing import Literal

import httpx
from langgraph.store.base import BaseStore
from langgraph.types import Command

from app.agent.graph import compile_agent, thread_config
from app.config import Settings
from app.llm import Models
from app.services.adzuna import Adzuna
from app.services.theirstack import TheirStack

Stage = Literal["intake", "planning", "collecting", "analysis", "report"]
STAGES: dict[str, Stage] = {
    "interpret": "intake",
    "clarify": "intake",
    "stop": "intake",
    "plan": "planning",
    "approve_plan": "planning",
    "decide_tools": "collecting",
    "execute_tools": "collecting",
    "filter_postings": "collecting",
    "broaden": "collecting",
    "prepare_batches": "analysis",
    "analyse_batch": "analysis",
    "merge_batches": "analysis",
    "aggregate": "analysis",
    "write_brief": "report",
}


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    # Adzuna authentication is in query parameters. Avoid HTTP request URL logging.
    for name in ("httpx", "httpx2", "httpcore", "httpcore2"):
        logging.getLogger(name).setLevel(logging.WARNING)


class AgentRuntime:
    def __init__(
        self, settings: Settings, client: httpx.Client, store: BaseStore | None = None
    ) -> None:
        self.models = Models(settings)
        adzuna = Adzuna(settings, client) if settings.adzuna_configured else None
        theirstack = TheirStack(settings, client) if settings.theirstack_configured else None
        self.graph = compile_agent(settings, self.models, adzuna, theirstack, store=store)

    def advance(
        self,
        thread_id: str,
        *,
        request: str | None = None,
        profile_id: str | None = None,
        answers: list[str] | None = None,
        approval: dict | None = None,
        on_stage: Callable[[Stage], None] | None = None,
    ) -> tuple[dict, dict | None]:
        """Start or resume one thread and return its snapshot and any pending input."""
        config = thread_config(thread_id)
        submitted = answers
        if approval is not None:
            pending = self.graph.get_state(config).interrupts[0]
            submitted = {pending.id: approval}
        payload = (
            Command(resume=submitted)
            if submitted is not None
            else {"request_text": request, "profile_id": profile_id}
        )
        for event in self.graph.stream(payload, config, stream_mode="tasks"):
            if on_stage and "input" in event:
                stage = STAGES.get(event["name"])
                if stage:
                    on_stage(stage)
        snapshot = self.graph.get_state(config)
        if snapshot.interrupts:
            pending = snapshot.interrupts[0]
            return snapshot.values, pending.value | {"interrupt_id": pending.id}
        return snapshot.values, None
