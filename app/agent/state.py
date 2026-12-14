"""Checkpointed inputs, tool exchange, and search evidence."""

from datetime import date
from operator import add
from typing import Annotated, TypedDict

from langchain_core.messages import BaseMessage

from app.report import MarketBrief, MarketStatistics, SkillExtractionNotes
from app.schemas import (
    Clarification,
    Employment,
    Intake,
    JobPosting,
    JobProvider,
    PlanApproval,
    PostingSkills,
    SearchArea,
    SearchEvent,
    SearchPlan,
    SkillSnippet,
)


class SkillBatchState(TypedDict):
    index: int
    snippets: list[SkillSnippet]


class SkillBatchResult(TypedDict):
    index: int
    postings: list[PostingSkills]
    fallback_ids: list[str]
    worker_failed: bool


class AgentState(TypedDict, total=False):
    request_text: str
    profile_id: str | None
    remembered_preferences: list[str]
    preferred_employment: Employment | None
    as_of: date
    intake: Intake
    clarification: list[Clarification]
    plan: SearchPlan
    plan_approval: PlanApproval
    retry: int
    messages: list[BaseMessage]
    provider_index: int
    direct_search: bool
    job_provider: JobProvider
    search_area: SearchArea
    blocked_job_providers: list[JobProvider]
    calls: int
    searches: list[SearchEvent]
    postings: list[JobPosting]
    unique: list[JobPosting]
    relevant: list[JobPosting]
    search_stopped: bool
    notes: list[str]
    skill_batches: list[SkillBatchState]
    batch_results: Annotated[list[SkillBatchResult], add]
    skills: list[PostingSkills]
    skills_fallback: int
    skill_extraction: SkillExtractionNotes
    statistics: MarketStatistics
    annual_salaries: dict[str, float]
    report: MarketBrief
