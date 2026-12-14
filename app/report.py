"""The public report schema and its Markdown representation."""

import re
from datetime import date
from typing import Literal

from pydantic import Field

from app.schemas import (
    Clarification,
    JobPosting,
    JobProvider,
    PlanApproval,
    Schema,
    SearchEvent,
    WebUrl,
    WorkMode,
)
from app.services.jobs import JOB_PROVIDERS

Confidence = Literal["High", "Medium", "Low"]
Category = Literal["demand", "employers", "compensation", "skills"]
Classification = Literal["Favourable", "Competitive", "Hard to fill"]


class Frequency(Schema):
    name: str
    count: int
    percent: float
    posting_ids: list[str]
    kind: Literal["technical", "nontechnical"] | None = None


class Demand(Schema):
    dated: int
    recent: int
    date_distribution: dict[str, int]
    employers: list[Frequency]
    known_employer: int


class SalaryBand(Schema):
    currency: str
    period: Literal["annual"] = "annual"
    median: float
    p25: float | None
    p75: float | None


class Compensation(Schema):
    disclosed: int
    disclosure_percent: float | None
    provider_estimated: int
    unknown_provenance: int
    usable: int
    excluded_disclosed: int
    band: SalaryBand | None
    posting_ids: list[str]


class MarketStatistics(Schema):
    demand: Demand
    compensation: Compensation
    skills: list[Frequency]
    skills_coverage: int


class Insight(Schema):
    category: Category
    title: str
    description: str
    confidence: Confidence
    supporting_count: int
    posting_ids: list[str]


class Recommendations(Schema):
    title: str
    salary: SalaryBand | None
    priority_skills: list[str]


class Outlook(Schema):
    classification: Classification
    reason: str
    provisional: bool = False


class Evidence(Schema):
    id: str
    provider: JobProvider = "adzuna"
    title: str
    company: str | None
    location: str | None
    published: date | None
    source_url: WebUrl | None
    annual_disclosed_salary: float | None
    work_modes: list[WorkMode] = Field(default_factory=list)

    @classmethod
    def from_posting(
        cls,
        posting: JobPosting,
        annual_salary: float | None,
        work_modes: list[WorkMode] | None = None,
    ) -> "Evidence":
        return cls(
            **posting.model_dump(
                include={
                    "id",
                    "provider",
                    "title",
                    "company",
                    "location",
                    "published",
                    "source_url",
                }
            ),
            annual_disclosed_salary=annual_salary,
            work_modes=posting.work_modes if work_modes is None else work_modes,
        )


class SkillExtractionNotes(Schema):
    batches: int
    failed_batches: list[int]
    unexpected_failures: list[int]
    fallback_postings: int
    processed_postings: int


class RunNotes(Schema):
    clarification: list[Clarification]
    plan_approval: PlanApproval | None = None
    skill_extraction: SkillExtractionNotes | None = None
    remembered_preferences: list[str] = Field(default_factory=list)
    searches: list[SearchEvent]
    modifications: list[str]
    assumptions: list[str]
    warnings: list[str]
    unique_retrieved: int
    analysed: int
    work_mode_unverified: int | None = None
    preferred_work_mode: WorkMode | None = None
    preferred_work_mode_confirmed: int | None = None
    api_reported_max: int | None
    broadening_retries: int


class BriefDraft(Schema):
    summary_focus: Category
    insight_order: list[Category] = Field(min_length=1, max_length=4)
    suggested_title: str = Field(min_length=1, max_length=140)
    priority_skills: list[str] = Field(max_length=5)


class MarketBrief(Schema):
    request: str
    role: str
    location: str
    remote_alternative_country: str | None = None
    as_of: date
    attribution: str = "The Adzuna API"
    attribution_url: WebUrl = "https://www.adzuna.co.uk/"
    data_providers: list[JobProvider] = Field(default_factory=list)
    summary: tuple[str, str]
    insights: list[Insight]
    recommendations: Recommendations
    outlook: Outlook
    statistics: MarketStatistics
    run_notes: RunNotes
    sources: list[Evidence]


def _text(value: str) -> str:
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", " ".join(value.split()))


def _band(band: SalaryBand | None) -> str:
    if band is None:
        return "Unavailable"
    median = f"{band.currency} {band.median:,.0f} annual median"
    if band.p25 is None or band.p75 is None:
        return median
    return f"{median} (middle 50% {band.p25:,.0f}–{band.p75:,.0f})"


def render_markdown(brief: MarketBrief) -> str:
    """Render directly from the exact object served as JSON."""
    stats, notes = brief.statistics, brief.run_notes
    pay = stats.compensation
    disclosure = (
        f"{pay.disclosure_percent:.1f}%" if pay.disclosure_percent is not None else "Unavailable"
    )
    attributions = [JOB_PROVIDERS[provider] for provider in brief.data_providers] or [
        (brief.attribution, brief.attribution_url)
    ]
    attribution_links = ", ".join(f"[{name}]({url})" for name, url in attributions)
    lines = [
        f"# {_text(brief.role)} · {_text(brief.location)}",
        "",
        f"- **Hiring request** · {_text(brief.request)}",
        f"- **As of** · {brief.as_of.isoformat()}",
        f"- **Data sources** · {attribution_links}",
        "",
        "## Market summary",
        "",
        " ".join(_text(sentence) for sentence in brief.summary),
        "",
        f"**Hiring outlook** · {brief.outlook.classification}. {_text(brief.outlook.reason)}",
        "",
        "## Insights",
        "",
    ]
    for insight in brief.insights:
        lines += [
            f"### {_text(insight.title)}",
            "",
            f"{_text(insight.description)} **{insight.confidence} confidence** · "
            f"{insight.supporting_count} supporting postings.",
            "",
        ]
        if insight.posting_ids:
            lines += ["Evidence IDs: " + ", ".join(_text(id_) for id_ in insight.posting_ids), ""]
    lines += [
        "## Recommendations",
        "",
        f"- Suggested title: {_text(brief.recommendations.title)}",
        f"- Salary benchmark: {_band(brief.recommendations.salary)}",
        "- Job description priorities: "
        + (
            ", ".join(_text(name) for name in brief.recommendations.priority_skills)
            or "Unavailable"
        ),
        "",
        "## Market statistics",
        "",
        f"- Largest count reported for one query: {notes.api_reported_max if notes.api_reported_max is not None else 'Unavailable'}. Search counts may overlap.",
        f"- Unique retrieved: {notes.unique_retrieved}. Relevant analysed: {notes.analysed}.",
        f"- Posted in the last 14 days: {stats.demand.recent} of {stats.demand.dated} dated ads.",
        "- Posting dates by month: "
        + (
            ", ".join(
                f"{month} ({count})" for month, count in stats.demand.date_distribution.items()
            )
            or "Unavailable"
        ),
        f"- Salary disclosure: {disclosure} ({pay.disclosed} postings). "
        f"Usable observations: {pay.usable}. Provider estimates excluded: {pay.provider_estimated}. "
        f"Unknown provenance: {pay.unknown_provenance}. Incompatible disclosures: {pay.excluded_disclosed}.",
        f"- Observed salary: {_band(pay.band)}.",
        f"- Skill extraction processed snippets on {stats.skills_coverage} relevant postings.",
        "",
        "### Employers",
        "",
    ]
    lines += _frequency_rows(stats.demand.employers)
    lines += ["", "### Skills", ""]
    lines += _frequency_rows(stats.skills)
    lines += ["", "## Run notes", ""]
    for exchange in notes.clarification:
        lines += [
            f"- {_text(question)} **Answer:** {_text(answer) if answer else 'Skipped'}"
            for question, answer in zip(exchange.questions, exchange.answers, strict=True)
        ]
    if not notes.clarification:
        lines.append("- No clarification was needed.")
    if approval := notes.plan_approval:
        for label, plan in (("Original", approval.original), ("Approved", approval.approved)):
            lines.append(
                f"- {label} plan · {_text(plan.primary_title)} in {_text(plan.location)} "
                f"({plan.country.upper()}, {plan.scope}), {plan.max_days} days, target {plan.target}, "
                f"{_text(plan.employment or 'any employment type')}, {plan.work_mode or 'any work arrangement'}. "
                f"Alternatives: {', '.join(_text(title) for title in plan.variants) or 'None'}."
            )
    if extraction := notes.skill_extraction:
        failed = ", ".join(map(str, extraction.failed_batches)) or "None"
        unexpected = ", ".join(map(str, extraction.unexpected_failures)) or "None"
        lines += [
            f"- Skill extraction processed {extraction.processed_postings} of {notes.analysed} "
            f"relevant postings in {extraction.batches} batches. "
            f"Literal fallback covered {extraction.fallback_postings} postings.",
            f"- Batches using fallback: {failed}. Unexpected worker failures: {unexpected}.",
        ]
    lines += [f"- Search broadening retries: {notes.broadening_retries}.", ""]
    lines += [
        f"- {_text(note)}"
        for note in [
            *notes.remembered_preferences,
            *notes.modifications,
            *notes.assumptions,
            *notes.warnings,
        ]
    ]
    lines += ["", "### Search activity", ""]
    for search in notes.searches:
        outcome = (
            search["error"] or f"{search['returned']} returned, {search['normalized']} normalized"
        )
        reported = (
            f", API reported {search['reported_count']:,}"
            if search["reported_count"] is not None
            else ""
        )
        area = " · nationwide remote" if search.get("area") == "remote" else ""
        lines.append(
            f"- {JOB_PROVIDERS[search.get('provider', 'adzuna')][0]}{area} · {_text(search['title'])}, page {search['page']} "
            f"({search['days']}-day analysis window): {_text(outcome)}{reported}."
        )
    lines += ["", "## Supporting postings", ""]
    if not brief.sources:
        lines.append("No relevant postings were available.")
    for source in brief.sources:
        details = " · ".join(
            _text(value)
            for value in (
                source.company,
                source.location,
                source.published.isoformat() if source.published else None,
                ", ".join(source.work_modes),
                JOB_PROVIDERS[source.provider][0],
            )
            if value
        )
        title = _text(source.title)
        if source.source_url:
            title = f"[{title}](<{source.source_url}>)"
        lines.append(f"- {_text(source.id)} · {title}" + (f" · {details}" if details else ""))
    return "\n".join(lines) + "\n"


def _frequency_rows(rows: list[Frequency]) -> list[str]:
    if not rows:
        return ["Unavailable"]
    return [
        f"- {_text(row.name)}{f' ({row.kind})' if row.kind else ''}: "
        f"{row.count} ({row.percent:.1f}%). Evidence IDs: "
        + ", ".join(_text(id_) for id_ in row.posting_ids)
        for row in rows
    ]
