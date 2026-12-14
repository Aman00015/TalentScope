"""Batch extraction, aggregation and evidence-backed report generation."""

import logging
from collections import Counter
from threading import BoundedSemaphore
from typing import Literal

from langgraph.types import Send

from app import prompts
from app.agent.search import AgentFailure
from app.agent.state import AgentState, SkillBatchResult, SkillBatchState
from app.config import Settings
from app.llm import Models, ProviderFailure
from app.report import (
    BriefDraft,
    Evidence,
    Insight,
    MarketBrief,
    Outlook,
    Recommendations,
    RunNotes,
    SkillExtractionNotes,
)
from app.schemas import PostingSkills, SkillBatch, SkillSnippet
from app.services.adzuna import MARKETS
from app.services.analysis import MIN_BAND_OBSERVATIONS, aggregate, confidence, literal_skills
from app.services.jobs import JOB_PROVIDERS
from app.services.postings import relevant_postings, work_mode_match

logger = logging.getLogger(__name__)


class MarketNodes:
    def __init__(self, settings: Settings, models: Models) -> None:
        self.settings = settings
        self.models = models
        self.worker_slots = BoundedSemaphore(settings.batch_workers)

    def prepare_batches(self, state: AgentState) -> dict:
        searches = state.get("searches", [])
        if not any(event["error"] is None for event in searches):
            last_error = next(
                (event["error"] for event in reversed(searches) if event["error"]), None
            )
            raise AgentFailure(
                last_error or "No valid job search was executed. Try a more specific request."
            )
        snippets = [
            SkillSnippet(id=job.id, description=job.description)
            for job in state["relevant"]
            if job.description.strip()
        ]
        size = self.settings.batch_size
        return {
            "skill_batches": [
                SkillBatchState(index=index, snippets=snippets[start : start + size])
                for index, start in enumerate(range(0, len(snippets), size), start=1)
            ]
        }

    @staticmethod
    def dispatch_batches(state: AgentState) -> list[Send] | Literal["merge_batches"]:
        batches = state["skill_batches"]
        return [Send("analyse_batch", batch) for batch in batches] if batches else "merge_batches"

    def analyse_batch(self, batch: SkillBatchState) -> dict:
        snippets = batch["snippets"]
        worker_failed = False
        # The graph caps workers per invocation. This semaphore also caps concurrent runs.
        with self.worker_slots:
            try:
                postings, fallback_ids = self._extract_skills(snippets)
            except Exception as failure:
                logger.error("Skill batch %d failed (%s)", batch["index"], type(failure).__name__)
                postings = [literal_skills(snippet) for snippet in snippets]
                fallback_ids = [snippet.id for snippet in snippets]
                worker_failed = True
        result = SkillBatchResult(
            index=batch["index"],
            postings=postings,
            fallback_ids=fallback_ids,
            worker_failed=worker_failed,
        )
        return {"batch_results": [result]}

    @staticmethod
    def merge_batches(state: AgentState) -> dict:
        found: dict[str, PostingSkills] = {}
        fallback_ids: set[str] = set()
        failed_batches: set[int] = set()
        unexpected_failures: set[int] = set()
        for result in sorted(state.get("batch_results", []), key=lambda batch: batch["index"]):
            for posting in result["postings"]:
                found.setdefault(posting.posting_id, posting)
            if result["fallback_ids"]:
                failed_batches.add(result["index"])
                fallback_ids.update(result["fallback_ids"])
            if result["worker_failed"]:
                unexpected_failures.add(result["index"])
        skills = [found[job.id] for job in state["relevant"] if job.id in found]
        fallback = len(fallback_ids & found.keys())
        notes = list(state["notes"])
        if fallback:
            notes.append(
                f"Used a limited skill vocabulary on {fallback} postings after model extraction failed."
            )
        return {
            "skills": skills,
            "skills_fallback": fallback,
            "skill_extraction": SkillExtractionNotes(
                batches=len(state["skill_batches"]),
                failed_batches=sorted(failed_batches),
                unexpected_failures=sorted(unexpected_failures),
                fallback_postings=fallback,
                processed_postings=len(skills),
            ),
            "notes": notes,
        }

    def _extract_skills(
        self, batch: list[SkillSnippet], *, allow_split: bool = True
    ) -> tuple[list[PostingSkills], list[str]]:
        expected = {job.id for job in batch}

        def validate(result: SkillBatch) -> None:
            ids = [posting.posting_id for posting in result.postings]
            if len(ids) != len(expected) or set(ids) != expected:
                raise ValueError("The skill batch must cover each input posting exactly once")

        try:
            extraction = self.models.structured(
                "posting skills extraction",
                SkillBatch,
                prompts.SKILLS,
                {
                    "postings": [
                        {"id": job.id, "description": job.description[:700]} for job in batch
                    ]
                },
                validate=validate,
            )
            validate(extraction)
            return extraction.postings, []
        except ProviderFailure as failure:
            if allow_split and failure.problem == "response" and len(batch) > 1:
                middle = len(batch) // 2
                left, left_ids = self._extract_skills(batch[:middle], allow_split=False)
                right, right_ids = self._extract_skills(batch[middle:], allow_split=False)
                return left + right, left_ids + right_ids
            return [literal_skills(job) for job in batch], [job.id for job in batch]

    @staticmethod
    def aggregate(state: AgentState) -> dict:
        """Use the requested currency or the market currency for all annual statistics."""
        currency = state["intake"].request.currency or MARKETS[state["plan"].country]
        stats, annual_salaries = aggregate(
            state["relevant"], state["skills"], currency, state["as_of"]
        )
        return {"statistics": stats, "annual_salaries": annual_salaries}

    def write_brief(self, state: AgentState) -> dict:
        """Use model choices over verified facts, then validate and assemble the final brief."""
        request, plan = state["intake"].request, state["plan"]
        stats, relevant = state["statistics"], state["relevant"]
        insights = build_insights(state)
        pay = stats.compensation
        title_counts = Counter(job.title for job in relevant)
        title_options = list(
            dict.fromkeys(
                [
                    request.role,
                    plan.primary_title,
                    *(title for title, _ in title_counts.most_common(6)),
                ]
            )
        )
        skill_options = {row.name: row.count for row in stats.skills[:25]}

        def validate(draft: BriefDraft) -> None:
            if (
                set(draft.insight_order) != set(insights)
                or len(draft.insight_order) != len(insights)
                or draft.summary_focus not in insights
                or draft.suggested_title not in title_options
                or len(set(draft.priority_skills)) != len(draft.priority_skills)
                or not set(draft.priority_skills) <= set(skill_options)
            ):
                raise ValueError("Brief choices must refer to the verified evidence options")

        warnings = [
            "Search counts can overlap across titles and providers. The sample does not measure the whole market.",
            "Posting evidence describes employer activity. Candidate supply and time-to-hire were unavailable.",
            "Skill mentions come from available snippets, which can omit requirements.",
        ]
        try:
            draft = self.models.structured(
                "market brief generation",
                BriefDraft,
                prompts.BRIEF,
                {
                    "role": request.role,
                    "location": request.location,
                    "title_options": title_options,
                    "skill_options": skill_options,
                    "available_insights": {
                        key: value.model_dump(exclude={"posting_ids"})
                        for key, value in insights.items()
                    },
                },
                validate=validate,
            )
        except ProviderFailure:
            draft = BriefDraft(
                summary_focus="demand",
                insight_order=list(insights),
                suggested_title=request.role,
                priority_skills=list(skill_options)[:5],
            )
            warnings.append(
                "Brief customization was unavailable. The report uses the confirmed title and ranks skills by posting frequency."
            )
        if len(relevant) < self.settings.min_postings:
            warnings.append(
                f"Only {len(relevant)} relevant postings met the criteria. "
                f"The sufficiency threshold is {self.settings.min_postings}."
            )
        unverified = None
        if (work_mode := request.work_mode) and not plan.remote_alternative:
            otherwise_relevant = relevant_postings(
                state["unique"],
                request.model_copy(update={"work_mode": None}),
                plan,
                state["retry"],
                state["as_of"],
            )
            unverified = sum(work_mode_match(job, work_mode) is None for job in otherwise_relevant)
        for event in state["searches"]:
            if (issue := event["error"]) and issue not in warnings:
                warnings.append(issue)
        if request.currency and request.currency != MARKETS[plan.country]:
            warnings.append(
                "Currency conversion is unavailable. Different-currency observations were excluded."
            )
        if pay.excluded_disclosed:
            warnings.append(
                f"{pay.excluded_disclosed} disclosed salaries had unknown periods, "
                "incompatible currency, invalid or one-sided ranges, or hourly part-time terms."
            )
        if pay.usable < MIN_BAND_OBSERVATIONS:
            warnings.append(
                f"A recommended salary band needs {MIN_BAND_OBSERVATIONS} usable employer disclosures."
            )
        if len(relevant) != stats.demand.dated:
            warnings.append(
                "Undated ads were retained in the sample and omitted from the date distribution."
            )
        assumptions = [
            *state["intake"].assumptions,
            "Unknown pay periods are excluded. Compatible monthly and hourly values are annualized "
            "using 12 months and 2,080 hours per year.",
        ]
        providers = list(
            dict.fromkeys(
                event.get("provider", "adzuna")
                for event in state["searches"]
                if event["error"] is None
            )
        )
        if "adzuna" in providers:
            assumptions.append(
                "Adzuna salaries use the market currency when none is supplied. Non-predicted numeric amounts are treated as employer disclosures."
            )
        if "theirstack" in providers:
            assumptions.append(
                "TheirStack salary amounts have unverified disclosure provenance and are excluded from salary benchmarks."
            )
        if request.work_mode or request.seniority:
            assumptions.append(
                "Work mode uses provider workplace tags or posting text. Seniority is checked against the title."
            )
        counts = [
            row["reported_count"] for row in state["searches"] if row["reported_count"] is not None
        ]
        attribution, attribution_url = JOB_PROVIDERS[providers[0]]
        detail = insights[draft.summary_focus].description
        if request.work_mode and not relevant and not plan.remote_alternative:
            detail = (
                f"No postings met the confirmed criteria with verified {request.work_mode} work."
            )
        if unverified:
            noun = "posting matched" if unverified == 1 else "postings matched"
            message = f"{unverified} {noun} the other criteria with an unverified work arrangement."
            if relevant:
                warnings.append(message)
            else:
                detail += f" {message}"
        preferred = request.preferred_work_mode
        preferred_count = None
        if preferred:
            preferred_count = sum(work_mode_match(job, preferred) is True for job in relevant)
            detail += f" {preferred.capitalize()} was a preference. {preferred_count} of {len(relevant)} matching postings verified it."
        remote_country = plan.country.upper() if plan.remote_alternative else None
        if remote_country and not any(
            event.get("area") == "remote" and event["error"] is None for event in state["searches"]
        ):
            warnings.append("The search for remote alternatives could not be completed.")
        market = f"{request.location} or nationwide remote" if remote_country else request.location
        stack = (
            f" requiring {', '.join(request.required_technologies)}"
            if request.required_technologies
            else ""
        )
        requested_modes = dict.fromkeys(
            mode
            for mode in (request.work_mode, preferred, "remote" if remote_country else None)
            if mode
        )
        sources = []
        for job in relevant:
            modes = job.work_modes or [
                mode for mode in requested_modes if work_mode_match(job, mode) is True
            ]
            sources.append(Evidence.from_posting(job, state["annual_salaries"].get(job.id), modes))
        verified_stack = request.required_technologies if relevant else []
        priority_skills = list(dict.fromkeys([*verified_stack, *draft.priority_skills]))[:5]
        brief = MarketBrief(
            request=state["request_text"],
            role=request.role,
            location=request.location,
            remote_alternative_country=remote_country,
            as_of=state["as_of"],
            attribution=attribution,
            attribution_url=attribution_url,
            data_providers=providers,
            summary=(
                f"The search analysed {len(relevant)} relevant postings for {request.role} in {market}{stack}.",
                detail,
            ),
            insights=[insights[key] for key in draft.insight_order],
            statistics=stats,
            recommendations=Recommendations(
                title=draft.suggested_title,
                priority_skills=priority_skills,
                salary=pay.band if pay.usable >= MIN_BAND_OBSERVATIONS else None,
            ),
            outlook=outlook(state),
            run_notes=RunNotes(
                clarification=state.get("clarification", []),
                plan_approval=state.get("plan_approval"),
                skill_extraction=state.get("skill_extraction"),
                remembered_preferences=state.get("remembered_preferences", []),
                searches=state["searches"],
                modifications=state["notes"],
                assumptions=assumptions,
                warnings=warnings,
                unique_retrieved=len(state["unique"]),
                analysed=len(relevant),
                work_mode_unverified=unverified,
                preferred_work_mode=preferred,
                preferred_work_mode_confirmed=preferred_count,
                api_reported_max=max(counts, default=None),
                broadening_retries=state["retry"],
            ),
            sources=sources,
        )
        return {"report": brief}


def build_insights(state: AgentState) -> dict[str, Insight]:
    jobs, stats = state["relevant"], state["statistics"]
    n = len(jobs)
    demand, pay = stats.demand, stats.compensation

    def insight(
        category: str,
        title: str,
        description: str,
        ids: list[str],
        coverage: float,
        *,
        consistent: bool = True,
    ) -> Insight:
        return Insight(
            category=category,
            title=title,
            description=description,
            posting_ids=ids,
            supporting_count=len(ids),
            confidence=confidence(len(ids), coverage, consistent=consistent),
        )

    if demand.dated:
        demand_text = (
            f"{demand.recent} of {demand.dated} dated postings appeared in the last 14 days."
        )
        demand_ids = [job.id for job in jobs if job.published]
    elif n:
        demand_text = "The relevant postings had no usable dates for measuring recency."
        demand_ids = [job.id for job in jobs]
    else:
        demand_text = "The search yielded no postings that matched the confirmed criteria."
        demand_ids = []
    results = {
        "demand": insight(
            "demand", "Demand and recency", demand_text, demand_ids, demand.dated / n if n else 0
        )
    }
    if demand.employers:
        top = demand.employers[0]
        tied = len(demand.employers) > 1 and demand.employers[1].count == top.count
        title = f"{top.name} {'was tied for the most sampled ads' if tied else 'had the most sampled ads'}"
        results["employers"] = insight(
            "employers",
            "Hiring employers",
            f"{title}, with {top.count}.",
            top.posting_ids,
            demand.known_employer / n,
            consistent=not tied,
        )
    if pay.band:
        q1, q3 = pay.band.p25, pay.band.p75
        results["compensation"] = insight(
            "compensation",
            "Disclosed compensation",
            f"Usable employer disclosures had a median of {pay.band.currency} {pay.band.median:,.0f} per year.",
            pay.posting_ids,
            pay.usable / n,
            consistent=bool(q1 and q3 and q3 <= 2 * q1),
        )
    if stats.skills:
        top = stats.skills[0]
        results["skills"] = insight(
            "skills",
            "Frequently requested skills",
            f"{top.name} appeared in {top.count} of {n} relevant postings ({top.percent:.1f}%).",
            top.posting_ids,
            stats.skills_coverage / n,
            consistent=not state.get("skills_fallback"),
        )
    return results


def outlook(state: AgentState) -> Outlook:
    """Describe posting-side competition without claiming labour supply or time-to-hire."""
    stats = state["statistics"].demand
    active_employers = sum(row.count >= 2 for row in stats.employers)
    if stats.recent >= 30 and stats.recent * 2 >= stats.dated and active_employers >= 5:
        return Outlook(
            classification="Hard to fill",
            reason="Many recent ads and several repeat advertisers indicate high demand-side pressure; candidate supply is unknown.",
        )
    if stats.recent >= 15 and active_employers >= 3:
        return Outlook(
            classification="Competitive",
            reason="Recent ads from multiple repeat advertisers suggest competition; candidate supply is unknown.",
        )
    if (
        stats.dated >= 20
        and stats.recent * 4 <= stats.dated
        and stats.known_employer * 2 >= stats.dated
    ):
        return Outlook(
            classification="Favourable",
            reason="Recent advertising pressure appears limited in the dated sample; candidate supply is unknown.",
        )
    return Outlook(
        classification="Competitive",
        reason="Using Competitive as a planning baseline until stronger evidence establishes hiring difficulty.",
        provisional=True,
    )
