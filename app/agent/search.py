"""Intake and bounded, model-directed Adzuna search nodes."""

import json
from datetime import UTC, datetime
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.types import interrupt
from pydantic import Field, ValidationError

from app import prompts
from app.agent.state import AgentState
from app.config import Settings
from app.llm import Models, Problem, ProviderFailure
from app.schemas import (
    Clarification,
    Intake,
    Schema,
    SearchDraft,
    SearchEvent,
    SearchPlan,
    ShortText,
)
from app.services.adzuna import MARKETS, Adzuna, JobsFailure
from app.services.postings import canonical, relevant_postings, unique_postings

MAX_CLARIFICATIONS = 2
MAX_BROADENING = 2
GENERIC_ROLES = {"engineer", "developer", "analyst", "manager"}
REGIONAL_SCOPE_WORDING = (
    "statewide",
    "state wide",
    "provincewide",
    "province wide",
    "regionwide",
    "region wide",
    "whole state",
    "entire state",
    "whole province",
    "entire province",
    "entire region",
)


class AgentFailure(RuntimeError):
    """An actionable failure safe to return to the user."""


class SearchArguments(Schema):
    title: ShortText = Field(description="A permitted title from the current search plan.")
    page: int = Field(default=1, ge=1, le=15, description="One-based results page.")


def _input(prompt: str, payload: dict) -> list:
    return [SystemMessage(content=prompt), HumanMessage(content=json.dumps(payload))]


def _asks_about_regional_scope(question: str) -> bool:
    text = canonical(question)
    return "across all of" in text or any(wording in text for wording in REGIONAL_SCOPE_WORDING)


def _confirmed_region(previous: Intake | None, clarification: Clarification | None) -> str | None:
    """Recognize a repeated region name when the user was asked to narrow its scope."""
    if previous is None or clarification is None:
        return None
    request = previous.request
    if not request.location or not request.country or request.scope not in (None, "region"):
        return None
    region = canonical(request.location)
    if not region:
        return None
    accepted = {
        region,
        f"in {region}",
        f"only in {region}",
        f"only {region}",
        f"{region} only",
        f"just {region}",
        f"anywhere in {region}",
        f"across {region}",
        f"throughout {region}",
        f"{region} statewide",
        f"statewide across {region}",
        *REGIONAL_SCOPE_WORDING,
    }
    for question, answer in zip(clarification.questions, clarification.answers, strict=True):
        if _asks_about_regional_scope(question) and canonical(answer) in accepted:
            return request.location
    return None


class SearchNodes:
    def __init__(self, settings: Settings, models: Models, jobs: Adzuna) -> None:
        self.settings = settings
        self.models = models
        self.jobs = jobs

    def interpret(self, state: AgentState) -> dict:
        """Interpret the original request and all answers together."""
        history = state.get("clarification", [])
        previous = state.get("intake")
        region = _confirmed_region(previous, history[-1] if history else None)
        intake = self.models.structured(
            "hiring request intake",
            Intake,
            prompts.INTAKE,
            {
                "request": state["request_text"],
                "clarification": [entry.model_dump(mode="json") for entry in history],
                "previous_requirements": previous.request.model_dump(mode="json")
                if previous
                else None,
                "confirmed_region": region,
            },
        )
        request = intake.request
        questions = list(intake.questions)
        assumptions = list(intake.assumptions)
        if region and previous:
            request = request.model_copy(
                update={
                    "location": region,
                    "country": previous.request.country,
                    "scope": "region",
                }
            )
            questions = [
                question for question in questions if not _asks_about_regional_scope(question)
            ]
            assumptions = [
                f"The clarification confirmed a region-wide search in {region}.",
                *assumptions,
            ][:5]
        if request.role and canonical(request.role) in {"fullstack", "full stack"}:
            request = request.model_copy(update={"role": "Full Stack Engineer"})
        if not request.role or canonical(request.role) in GENERIC_ROLES:
            if not questions:
                questions.append("Which role or specialty are you hiring for?")
        if not (request.location and request.country and request.scope) and not intake.questions:
            questions.append("Which city, region or country should the search cover?")
        intake = intake.model_copy(
            update={"request": request, "questions": questions, "assumptions": assumptions}
        )
        return {"intake": intake, "as_of": state.get("as_of") or datetime.now(UTC).date()}

    @staticmethod
    def route_intake(state: AgentState) -> Literal["clarify", "plan", "stop"]:
        if not state["intake"].questions:
            return "plan"
        return "stop" if len(state.get("clarification", [])) >= MAX_CLARIFICATIONS else "clarify"

    @staticmethod
    def stop(state: AgentState) -> dict:
        questions = " ".join(state["intake"].questions)
        raise AgentFailure(
            f"The hiring request still needs clarification. Start a new run. {questions}"
        )

    @staticmethod
    def clarify(state: AgentState) -> dict:
        """Suspend before any I/O so resuming this node is safe."""
        questions = state["intake"].questions
        submitted = interrupt(
            {"questions": questions, "round": len(state.get("clarification", [])) + 1}
        )
        try:
            entry = Clarification(questions=questions, answers=submitted)
        except ValidationError:
            raise AgentFailure("Submit one answer per clarification question.") from None
        if len(entry.answers) != len(questions) or not any(entry.answers):
            raise AgentFailure("Submit one answer per question with at least one response.")
        return {"clarification": [*state.get("clarification", []), entry]}

    def plan(self, state: AgentState) -> dict:
        """Fix the confirmed market and bound the model's requested sample size."""
        request = state["intake"].request
        if request.country not in MARKETS:
            raise AgentFailure(
                f"Adzuna does not support {request.location} ({request.country.upper()}). "
                "Start a new run for a supported market."
            )
        if not self.settings.jobs_configured:
            raise JobsFailure("Add the Adzuna app ID and key before searching.", stop_search=True)
        draft = self.models.structured(
            "search planning",
            SearchDraft,
            prompts.PLAN,
            {
                "confirmed_request": request.model_dump(mode="json"),
                "min_target": self.settings.min_postings,
                "max_target": self.settings.target_postings,
            },
        )
        titles = {canonical(draft.primary_title)}
        variants = []
        for variant in draft.variants:
            if canonical(variant) and canonical(variant) not in titles:
                titles.add(canonical(variant))
                variants.append(variant)
        plan = SearchPlan(
            primary_title=draft.primary_title,
            variants=variants,
            max_days=draft.max_days,
            target=max(
                self.settings.min_postings, min(draft.target, self.settings.target_postings)
            ),
            location=request.location,
            country=request.country,
            scope=request.scope,
            employment=request.employment,
        )
        scope = "nationwide" if plan.scope == "country" else plan.scope
        notes = [
            f"Initial search: {plan.location} ({scope}), candidate titles "
            f"{', '.join(plan.titles(0))}, {plan.days(0)} days, target {plan.target} postings."
        ]
        if request.requirements:
            notes.append(
                "Additional requirements informed intake and title planning. The sample does not "
                "verify each requirement against every ad."
            )
        return {"plan": plan, "retry": 0, "notes": notes, **self._new_pass(plan, 0)}

    @staticmethod
    def _new_pass(plan: SearchPlan, retry: int, searches: list[SearchEvent] | None = None) -> dict:
        return {
            "calls": 0,
            "provider_index": 0,
            "messages": _input(
                prompts.TOOLS,
                {
                    "titles": plan.titles(retry),
                    "location": plan.location,
                    "country": plan.country,
                    "effective_days": plan.days(retry),
                    "target": plan.target,
                    "employment": plan.employment,
                    "completed_searches": searches or [],
                },
            ),
        }

    def _tool(self, state: AgentState):
        plan = state["plan"]
        allowed = {title.casefold(): title for title in plan.titles(state["retry"])}
        events = state.get("searches", [])
        days = plan.days(state["retry"])

        @tool("search_jobs", args_schema=SearchArguments, response_format="content_and_artifact")
        def search_jobs(title: str, page: int = 1) -> tuple[str, tuple | None]:
            """Search one page of real jobs for a planned title in the confirmed Adzuna market."""
            approved = allowed.get(title.casefold())
            if approved is None:
                return "Choose a title from the current search plan.", None
            # The provider search uses the same geographic query across date windows.
            previous = next(
                (
                    event
                    for event in events
                    if (event["title"] == approved and event["page"] == page and not event["error"])
                ),
                None,
            )
            if previous is not None:
                return json.dumps(previous | {"cached": True}), None
            if page > 1 and not any(
                event["title"] == approved and event["page"] == page - 1 and event["has_more"]
                for event in events
            ):
                return "Search the preceding page first and check whether more results exist.", None
            event = SearchEvent(
                title=approved,
                page=page,
                days=days,
                reported_count=None,
                returned=0,
                normalized=0,
                has_more=False,
                error=None,
            )
            try:
                result = self.jobs.search(plan, approved, page)
            except JobsFailure as error:
                event["error"] = str(error)
                return json.dumps(event), (event, [], error.stop_search)
            event.update(
                reported_count=result.count,
                returned=result.raw_count,
                normalized=len(result.postings),
                has_more=result.has_more,
            )
            candidates = [*state.get("postings", []), *result.postings]
            unique = unique_postings(candidates)
            relevant = relevant_postings(
                unique, state["intake"].request, plan, state["retry"], state["as_of"]
            )
            summary = event | {
                "unique_candidates": len(unique),
                "relevant_candidates": len(relevant),
            }
            return json.dumps(summary), (event, result.postings, False)

        return search_jobs

    def decide_tools(self, state: AgentState) -> dict:
        """Continue one provider's conversation or start a fresh one on fallback."""
        if state["calls"] >= self.settings.tool_call_limit or state.get("search_stopped"):
            return {"messages": [*state["messages"], AIMessage(content="Search pass ended.")]}
        messages = state["messages"]
        provider_index = state["provider_index"]
        problems: dict[str, Problem] = {}
        while provider_index < len(self.models.providers):
            provider = self.models.providers[provider_index]
            try:
                turn = self.models.tool_turn(
                    provider, self._tool(state), messages, required=len(messages) == 2
                )
                return {"messages": [*messages, turn], "provider_index": provider_index}
            except ProviderFailure as failure:
                problems[provider] = failure.problem
                provider_index += 1
                messages = self._new_pass(
                    state["plan"],
                    state["retry"],
                    state.get("searches"),
                )["messages"]
        if any(event["error"] is None for event in state.get("searches", [])):
            return {
                "messages": [*state["messages"], AIMessage(content="Provider unavailable.")],
                "notes": [
                    *state["notes"],
                    "Tool planning provider unavailable. Used collected evidence.",
                ],
            }
        raise ProviderFailure.exhausted("jobs tool selection", problems)

    def route_tools(self, state: AgentState) -> Literal["execute_tools", "filter_postings"]:
        last = state["messages"][-1]
        if isinstance(last, AIMessage) and last.tool_calls:
            return "execute_tools"
        return "filter_postings"

    def execute_tools(self, state: AgentState) -> dict:
        """Execute only validated calls and pair each tool message with its original ID."""
        messages = list(state["messages"])
        searches = list(state.get("searches", []))
        postings = list(state.get("postings", []))
        calls, stopped = state["calls"], state.get("search_stopped", False)
        for call in messages[-1].tool_calls:
            if stopped or calls >= self.settings.tool_call_limit:
                messages.append(
                    ToolMessage(content="Search budget ended.", tool_call_id=call["id"])
                )
                continue
            calls += 1
            search_tool = self._tool(state | {"searches": searches, "postings": postings})
            try:
                if call["name"] != search_tool.name:
                    raise ValueError("Unknown tool")
                result = search_tool.invoke(call)
            except (ValueError, ValidationError):
                result = ToolMessage(
                    content="Invalid jobs search arguments.", tool_call_id=call["id"]
                )
            if result.artifact:
                event, found, stopped = result.artifact
                searches.append(event)
                postings.extend(found)
            messages.append(result.model_copy(update={"artifact": None}))
        return {
            "messages": messages,
            "searches": searches,
            "postings": postings,
            "calls": calls,
            "search_stopped": stopped,
        }

    def filter_postings(self, state: AgentState) -> dict:
        unique = unique_postings(state.get("postings", []))
        relevant = relevant_postings(
            unique, state["intake"].request, state["plan"], state["retry"], state["as_of"]
        )
        return {"unique": unique, "relevant": relevant}

    def route_evidence(self, state: AgentState) -> Literal["broaden", "analyse"]:
        if len(state["relevant"]) >= self.settings.min_postings or state.get("search_stopped"):
            return "analyse"
        return "broaden" if state["retry"] < MAX_BROADENING else "analyse"

    def broaden(self, state: AgentState) -> dict:
        """Widen the date window and enable additional equivalent titles."""
        retry = state["retry"] + 1
        plan = state["plan"]
        note = f"Retry {retry}: widened to {plan.days(retry)} days, with titles {', '.join(plan.titles(retry))}."
        return {
            "retry": retry,
            "notes": [*state["notes"], note],
            **self._new_pass(plan, retry, state.get("searches")),
        }
