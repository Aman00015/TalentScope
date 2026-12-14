"""Run contracts and one-process execution for the React client."""

import json
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import Field, StringConstraints, field_validator

from app.agent.search import AgentFailure
from app.config import Settings
from app.llm import ProviderFailure
from app.report import MarketBrief, render_markdown
from app.runtime import AgentRuntime, Stage, configure_logging
from app.schemas import Clarification, Question, Schema
from app.services.jobs import JobsFailure

logger = logging.getLogger(__name__)
RunStatus = Literal["running", "awaiting_clarification", "completed", "failed"]
Answer = Annotated[str, StringConstraints(strip_whitespace=True, max_length=700)]


class StartRun(Schema):
    request: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]


class ResumeRun(Schema):
    round: int = Field(ge=1, le=2)
    answers: list[Answer] = Field(min_length=1, max_length=3)

    @field_validator("answers")
    @classmethod
    def at_least_one_answer(cls, answers: list[str]) -> list[str]:
        if not any(answers):
            raise ValueError("Provide at least one answer.")
        return answers


class ClarificationPrompt(Schema):
    round: int
    questions: list[Question]


class RunView(Schema):
    thread_id: UUID
    request: str
    status: RunStatus = "running"
    stage: Stage = "intake"
    clarification: ClarificationPrompt | None = None
    clarification_history: list[Clarification] = Field(default_factory=list)
    error: str | None = None


class Runs:
    """Atomically claim a resume before starting work on its checkpoint."""

    def __init__(self, runtime: AgentRuntime) -> None:
        self.runtime = runtime
        self.views: dict[UUID, RunView] = {}
        self.reports: dict[UUID, MarketBrief] = {}
        self.lock = Lock()

    def start(self, request: str) -> RunView:
        view = RunView(thread_id=uuid4(), request=request)
        with self.lock:
            self.views[view.thread_id] = view
        return view

    def status(self, thread_id: UUID) -> RunView:
        view = self.views.get(thread_id)
        if view is None:
            raise HTTPException(404, "Run not found. It may have expired after a server restart.")
        return view

    def claim_resume(self, thread_id: UUID, body: ResumeRun) -> RunView:
        with self.lock:
            view = self.status(thread_id)
            pending = view.clarification
            if view.status != "awaiting_clarification" or pending is None:
                raise HTTPException(409, "This run is not awaiting clarification.")
            if body.round != pending.round:
                raise HTTPException(409, "These answers are for an earlier clarification round.")
            if len(body.answers) != len(pending.questions):
                raise HTTPException(
                    422, "Submit one answer per question. An individual answer may be blank."
                )
            view = view.model_copy(update={"status": "running", "clarification": None})
            self.views[thread_id] = view
            return view

    def update(self, thread_id: UUID, **changes) -> None:
        with self.lock:
            self.views[thread_id] = self.views[thread_id].model_copy(update=changes)

    def execute(self, view: RunView, answers: list[str] | None = None) -> None:
        try:
            state, clarification = self.runtime.advance(
                str(view.thread_id),
                request=view.request,
                answers=answers,
                on_stage=lambda stage: self.update(view.thread_id, stage=stage),
            )
            if clarification:
                self.update(
                    view.thread_id,
                    status="awaiting_clarification",
                    clarification=ClarificationPrompt.model_validate(clarification),
                    clarification_history=state.get("clarification", []),
                )
                return
            report = state.get("report")
            if report is None:
                raise AgentFailure("The run ended without a market brief.")
            with self.lock:
                self.reports[view.thread_id] = report
                self.views[view.thread_id] = self.views[view.thread_id].model_copy(
                    update={
                        "status": "completed",
                        "stage": "report",
                        "clarification_history": state.get("clarification", []),
                    }
                )
        except (AgentFailure, ProviderFailure, JobsFailure) as error:
            self.update(view.thread_id, status="failed", error=str(error))
        except Exception as error:
            logger.error("Run %s failed (%s)", view.thread_id, type(error).__name__)
            self.update(
                view.thread_id,
                status="failed",
                error="An unexpected error ended this run. Try again.",
            )

    def report(self, thread_id: UUID) -> MarketBrief:
        with self.lock:
            view = self.status(thread_id)
            if view.status != "completed":
                raise HTTPException(409, "The market brief is unavailable for this run.")
            return self.reports[thread_id]


def create_app(
    settings: Settings | None = None,
    runtime_factory: Callable[[Settings, httpx.Client], AgentRuntime] = AgentRuntime,
) -> FastAPI:
    settings = settings or Settings.load()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        configure_logging()
        with httpx.Client() as client:
            application.state.runs = Runs(runtime_factory(settings, client))
            yield

    app = FastAPI(title="TalentScope", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError) -> JSONResponse:
        # Validation errors can contain the original input, including invalid Unicode.
        details = [{key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()]
        # An invalid object key can also appear in the field path.
        for item in details:
            item["loc"] = [
                part.encode("utf-8", "replace").decode("utf-8") if isinstance(part, str) else part
                for part in item["loc"]
            ]
        return JSONResponse(status_code=422, content={"detail": details})

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()
        ],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "jobs_configured": settings.jobs_configured,
            "job_providers": [
                name
                for name, configured in (
                    ("adzuna", settings.adzuna_configured),
                    ("theirstack", settings.theirstack_configured),
                )
                if configured
            ],
            "model_providers": list(app.state.runs.runtime.models.providers),
        }

    @app.post("/api/runs", response_model=RunView, status_code=202)
    def start(body: StartRun, tasks: BackgroundTasks) -> RunView:
        runs: Runs = app.state.runs
        view = runs.start(body.request)
        tasks.add_task(runs.execute, view)
        return view

    @app.get("/api/runs/{thread_id}", response_model=RunView)
    def status(thread_id: UUID) -> RunView:
        return app.state.runs.status(thread_id)

    @app.post("/api/runs/{thread_id}/resume", response_model=RunView, status_code=202)
    def resume(thread_id: UUID, body: ResumeRun, tasks: BackgroundTasks) -> RunView:
        runs: Runs = app.state.runs
        view = runs.claim_resume(thread_id, body)
        tasks.add_task(runs.execute, view, body.answers)
        return view

    @app.get("/api/runs/{thread_id}/result", response_model=MarketBrief)
    def result(thread_id: UUID) -> MarketBrief:
        return app.state.runs.report(thread_id)

    @app.get("/api/runs/{thread_id}/export/{format}")
    def export(thread_id: UUID, format: Literal["json", "md"]) -> Response:
        brief = app.state.runs.report(thread_id)
        content = json.dumps(brief.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
        if format == "md":
            content = render_markdown(brief)
        return Response(
            content,
            media_type="text/markdown" if format == "md" else "application/json",
            headers={
                "Content-Disposition": f'attachment; filename="talentscope-{thread_id}.{format}"'
            },
        )

    return app
