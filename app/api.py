"""Run contracts and one-process execution for the React client."""

import json
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from threading import RLock
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from langgraph.store.base import BaseStore
from pydantic import UUID4, Field, StringConstraints, field_validator

from app.agent.search import AgentFailure, validate_plan_edits
from app.config import Settings
from app.limits import HourlyLimit, LimitApiBody
from app.llm import ProviderFailure
from app.report import MarketBrief, render_markdown
from app.runtime import AgentRuntime, Stage, configure_logging
from app.schemas import Clarification, PlanEdits, Question, Schema, SearchPlan, WorkMode
from app.services.jobs import JobsFailure
from app.services.preferences import Preferences, open_store, read_preferences, save_preferences

logger = logging.getLogger(__name__)
RunStatus = Literal[
    "running", "awaiting_clarification", "awaiting_plan_approval", "completed", "failed"
]
Answer = Annotated[str, StringConstraints(strip_whitespace=True, max_length=700)]
ProfileHeader = Annotated[UUID4, Header(alias="X-TalentScope-Profile")]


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


class ApprovalPrompt(Schema):
    kind: Literal["plan_approval"]
    interrupt_id: str
    plan: SearchPlan
    min_target: int
    max_target: int
    preferred_work_mode: WorkMode | None
    confirmed_seniority: str | None = None


class ApproveRun(Schema):
    interrupt_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    edits: PlanEdits = Field(default_factory=PlanEdits)


class RunView(Schema):
    thread_id: UUID
    request: str
    status: RunStatus = "running"
    stage: Stage = "intake"
    clarification: ClarificationPrompt | None = None
    approval: ApprovalPrompt | None = None
    clarification_history: list[Clarification] = Field(default_factory=list)
    remembered_preferences: list[str] = Field(default_factory=list)
    error: str | None = None


class Runs:
    """Atomically claim a resume before starting work on its checkpoint."""

    def __init__(self, runtime: AgentRuntime, settings: Settings | None = None) -> None:
        self.runtime = runtime
        self.settings = settings or Settings()
        self.views: dict[UUID, RunView] = {}
        self.reports: dict[UUID, MarketBrief] = {}
        self.expiry: dict[UUID, float] = {}
        self.lock = RLock()
        self.starts = HourlyLimit(
            self.settings.run_starts_per_ip_hour, self.settings.run_starts_per_hour
        )

    def _prune_expired(self) -> None:
        now = monotonic()
        expired = [
            thread_id
            for thread_id, expires in self.expiry.items()
            if expires <= now and self.views[thread_id].status != "running"
        ]
        for thread_id in expired:
            self.runtime.graph.checkpointer.delete_thread(str(thread_id))
            del self.views[thread_id], self.expiry[thread_id]
            self.reports.pop(thread_id, None)

    def _check_capacity(self) -> None:
        if (
            sum(view.status == "running" for view in self.views.values())
            >= self.settings.max_active_runs
        ):
            raise HTTPException(
                429, "All run slots are busy. Try again shortly.", headers={"Retry-After": "10"}
            )

    def start(self, request: str, client: str = "local") -> RunView:
        view = RunView(thread_id=uuid4(), request=request)
        with self.lock:
            self._prune_expired()
            self._check_capacity()
            self.starts.claim(client)
            self.views[view.thread_id] = view
            self.expiry[view.thread_id] = monotonic() + self.settings.run_ttl_seconds
        return view

    def status(self, thread_id: UUID) -> RunView:
        with self.lock:
            self._prune_expired()
            view = self.views.get(thread_id)
            if view is None:
                raise HTTPException(
                    404, "Run not found. It may have expired or the server restarted."
                )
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
            self._check_capacity()
            view = view.model_copy(update={"status": "running", "clarification": None})
            self.views[thread_id] = view
            return view

    def claim_approval(self, thread_id: UUID, body: ApproveRun) -> RunView:
        with self.lock:
            view = self.status(thread_id)
            pending = view.approval
            if view.status != "awaiting_plan_approval" or pending is None:
                raise HTTPException(409, "This run is not awaiting plan approval.")
            if body.interrupt_id != pending.interrupt_id:
                raise HTTPException(409, "This approval is for an earlier plan.")
            try:
                validate_plan_edits(
                    pending.plan,
                    body.edits,
                    pending.min_target,
                    pending.max_target,
                    pending.confirmed_seniority,
                )
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
            self._check_capacity()
            view = view.model_copy(update={"status": "running", "approval": None})
            self.views[thread_id] = view
            return view

    def update(self, thread_id: UUID, **changes) -> None:
        with self.lock:
            self.views[thread_id] = self.views[thread_id].model_copy(update=changes)
            self.expiry[thread_id] = monotonic() + self.settings.run_ttl_seconds

    def execute(
        self,
        view: RunView,
        answers: list[str] | None = None,
        approval: PlanEdits | None = None,
        profile_id: str | None = None,
    ) -> None:
        try:
            state, pending = self.runtime.advance(
                str(view.thread_id),
                request=view.request,
                profile_id=profile_id,
                answers=answers,
                approval=approval.model_dump(exclude_none=True) if approval is not None else None,
                on_stage=lambda stage: self.update(view.thread_id, stage=stage),
            )
            if pending:
                history = state.get("clarification", [])
                remembered = state.get("remembered_preferences", [])
                if pending.get("kind") == "plan_approval":
                    self.update(
                        view.thread_id,
                        status="awaiting_plan_approval",
                        approval=ApprovalPrompt.model_validate(pending),
                        clarification_history=history,
                        remembered_preferences=remembered,
                    )
                    return
                self.update(
                    view.thread_id,
                    status="awaiting_clarification",
                    clarification=ClarificationPrompt(
                        round=pending["round"], questions=pending["questions"]
                    ),
                    clarification_history=history,
                    remembered_preferences=remembered,
                )
                return
            report = state.get("report")
            if report is None:
                raise AgentFailure("The run ended without a market brief.")
            with self.lock:
                self.reports[view.thread_id] = report
                self.update(
                    view.thread_id,
                    status="completed",
                    stage="report",
                    clarification_history=state.get("clarification", []),
                    remembered_preferences=state.get("remembered_preferences", []),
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
    runtime_factory: Callable[[Settings, httpx.Client, BaseStore], AgentRuntime] = AgentRuntime,
) -> FastAPI:
    settings = settings or Settings.load()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        configure_logging()
        with httpx.Client() as client, open_store(settings.memory_path) as store:
            application.state.preferences = store
            application.state.runs = Runs(runtime_factory(settings, client, store), settings)
            application.state.preference_writes = HourlyLimit(30, 120)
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

    app.add_middleware(LimitApiBody, limit=settings.max_request_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()
        ],
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "X-TalentScope-Profile"],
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
    def start(
        request: Request,
        body: StartRun,
        tasks: BackgroundTasks,
        profile: Annotated[UUID4 | None, Header(alias="X-TalentScope-Profile")] = None,
    ) -> RunView:
        runs: Runs = app.state.runs
        view = runs.start(body.request, request.client.host if request.client else "unknown")
        tasks.add_task(runs.execute, view, profile_id=str(profile) if profile else None)
        return view

    @app.get("/api/preferences", response_model=Preferences)
    def preferences(profile: ProfileHeader, response: Response) -> Preferences:
        response.headers["Cache-Control"] = "no-store"
        return read_preferences(app.state.preferences, str(profile))

    @app.put("/api/preferences", response_model=Preferences)
    def update_preferences(
        request: Request, profile: ProfileHeader, body: Preferences, response: Response
    ) -> Preferences:
        app.state.preference_writes.claim(request.client.host if request.client else "unknown")
        response.headers["Cache-Control"] = "no-store"
        save_preferences(app.state.preferences, str(profile), body)
        return body

    @app.delete("/api/preferences", status_code=204)
    def clear_preferences(request: Request, profile: ProfileHeader) -> Response:
        app.state.preference_writes.claim(request.client.host if request.client else "unknown")
        save_preferences(app.state.preferences, str(profile), Preferences())
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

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

    @app.post("/api/runs/{thread_id}/approve", response_model=RunView, status_code=202)
    def approve(thread_id: UUID, body: ApproveRun, tasks: BackgroundTasks) -> RunView:
        runs: Runs = app.state.runs
        view = runs.claim_approval(thread_id, body)
        tasks.add_task(runs.execute, view, approval=body.edits)
        return view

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

    if (settings.frontend_dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")
    return app
