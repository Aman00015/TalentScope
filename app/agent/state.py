"""Checkpointed inputs, tool exchange, and search evidence."""

from datetime import date
from typing import TypedDict

from langchain_core.messages import BaseMessage

from app.report import MarketBrief, MarketStatistics
from app.schemas import (
    Clarification,
    Intake,
    JobPosting,
    JobProvider,
    PostingSkills,
    SearchArea,
    SearchEvent,
    SearchPlan,
)


class AgentState(TypedDict, total=False):
    request_text: str
    as_of: date
    intake: Intake
    clarification: list[Clarification]
    plan: SearchPlan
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
    skills: list[PostingSkills]
    skills_fallback: int
    statistics: MarketStatistics
    annual_salaries: dict[str, float]
    report: MarketBrief
