"""Batch extraction, aggregation and evidence-backed report generation."""

from collections import Counter

from app import prompts
from app.agent.search import AgentFailure
from app.agent.state import AgentState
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
)
from app.schemas import SkillBatch
from app.services.adzuna import MARKETS
from app.services.analysis import MIN_BAND_OBSERVATIONS, aggregate, confidence


class MarketNodes:
    def __init__(self, settings: Settings, models: Models) -> None:
        self.settings = settings
        self.models = models

    def analyse(self, state: AgentState) -> dict:
        """Extract skills in bounded sequential batches and record incomplete coverage."""
        searches = state.get("searches", [])
        if not any(event["error"] is None for event in searches):
            last_error = next(
                (event["error"] for event in reversed(searches) if event["error"]), None
            )
            raise AgentFailure(
                last_error or "No valid Adzuna search was executed. Try a more specific request."
            )
        jobs = [job for job in state["relevant"] if job.description]
        found = []
        skipped = 0
        for start in range(0, len(jobs), self.settings.batch_size):
            batch = jobs[start : start + self.settings.batch_size]
            expected = {job.id for job in batch}

            def validate(result: SkillBatch, expected: set[str] = expected) -> None:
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
            except ProviderFailure:
                skipped += len(batch)
                continue
            found.extend(extraction.postings)
        notes = list(state["notes"])
        if skipped:
            notes.append(
                f"Skills could not be extracted from {skipped} postings after provider retries."
            )
        return {"skills": found, "notes": notes}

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
        warnings = [
            "Search counts can overlap across titles. The Adzuna sample does not measure the whole market.",
            "Posting evidence describes employer activity. Candidate supply and time-to-hire were unavailable.",
            "Skill mentions come from available snippets, which can omit requirements.",
        ]
        if len(relevant) < self.settings.min_postings:
            warnings.append(
                f"Only {len(relevant)} relevant postings met the criteria. "
                f"The sufficiency threshold is {self.settings.min_postings}."
            )
        if state.get("search_stopped"):
            warnings.append(
                "Search ended early because Adzuna reported an access or rate-limit problem."
            )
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
            "Structured salaries use the market currency unless Adzuna supplies a currency. "
            "Unknown pay periods are excluded. Compatible monthly and hourly values are annualized "
            "using 12 months and 2,080 hours per year.",
            "Adzuna non-predicted amounts are treated as employer disclosures when numeric amounts are present.",
        ]
        if request.work_mode or request.seniority:
            assumptions.append(
                "Work mode and seniority are checked only when visible in the returned ad fields."
            )
        counts = [
            row["reported_count"] for row in state["searches"] if row["reported_count"] is not None
        ]
        brief = MarketBrief(
            request=state["request_text"],
            role=request.role,
            location=request.location,
            as_of=state["as_of"],
            summary=(
                f"The Adzuna search analysed {len(relevant)} relevant postings for {request.role} in {request.location}.",
                insights[draft.summary_focus].description,
            ),
            insights=[insights[key] for key in draft.insight_order],
            statistics=stats,
            recommendations=Recommendations(
                title=draft.suggested_title,
                priority_skills=draft.priority_skills,
                salary=pay.band if pay.usable >= MIN_BAND_OBSERVATIONS else None,
            ),
            outlook=outlook(state),
            run_notes=RunNotes(
                clarification=state.get("clarification", []),
                searches=state["searches"],
                modifications=state["notes"],
                assumptions=assumptions,
                warnings=warnings,
                unique_retrieved=len(state["unique"]),
                analysed=len(relevant),
                api_reported_max=max(counts, default=None),
                broadening_retries=state["retry"],
            ),
            sources=[
                Evidence.from_posting(job, state["annual_salaries"].get(job.id)) for job in relevant
            ],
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
        )
    return results


def outlook(state: AgentState) -> Outlook:
    """Describe posting-side competition without claiming labour supply or time-to-hire."""
    stats = state["statistics"].demand
    active_employers = sum(row.count >= 2 for row in stats.employers)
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
        reason="Planning baseline only: the sample has insufficient evidence to establish hiring difficulty.",
    )
