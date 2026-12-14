"""Intake and bounded, model-directed job search nodes."""

import json
import re
from datetime import UTC, datetime
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.config import get_store
from langgraph.types import interrupt
from pydantic import Field, ValidationError

from app import prompts
from app.agent.state import AgentState
from app.config import Settings
from app.llm import Models, ProviderFailure
from app.schemas import (
    Clarification,
    HiringRequest,
    Intake,
    IntakeDraft,
    JobProvider,
    PlanApproval,
    PlanEdits,
    Schema,
    SearchArea,
    SearchDraft,
    SearchEvent,
    SearchPlan,
    ShortText,
    WorkMode,
)
from app.services.adzuna import MARKETS
from app.services.intake import (
    LOCATION_QUESTION,
    LOCATION_WORDING,
    ROLE_QUESTION,
    SINGLE_CITY_QUESTION,
    WORK_MODE_QUESTION,
    bare_city_request,
    explicit_preferences,
    latest_answer,
    local_intake,
    multiple_cities,
    parse_location,
)
from app.services.jobs import JOB_PROVIDERS, JobsFailure, JobSource
from app.services.postings import (
    canonical,
    employment_match,
    relevant_postings,
    unique_postings,
    work_mode_match,
)
from app.services.preferences import apply_preferences, read_preferences
from app.services.titles import (
    equivalent_title,
    known_title_variants,
    mentions_internship,
    role_words,
    seniority_in_title,
    title_query_key,
)
from app.services.web_stack import confirmed_web_stack, web_stack_queries

MAX_CLARIFICATIONS = 2
MAX_BROADENING = 2
MAX_SEARCH_PAGE = 15
GENERIC_ROLES = {
    "analyst",
    "consultant",
    "designer",
    "developer",
    "engineer",
    "intern",
    "manager",
    "specialist",
    "technician",
}
ROLE_SHORTHAND = {
    "backend": "Backend Engineer",
    "frontend": "Frontend Engineer",
    "fullstack": "Full Stack Engineer",
}
INTERNSHIP_LEVELS = {"intern", "internship", "intern level", "internship level", "internship role"}
WORK_MODE_WORDS = (
    r"remote(?! sensing)|work from home|wfh|hybrid|on site|onsite|in office|office based"
)
WORK_MODE_NAMES = {
    "work from home": "remote",
    "wfh": "remote",
    "on site": "on-site",
    "onsite": "on-site",
    "in office": "on-site",
    "office based": "on-site",
}
REQUIRED_MODE = re.compile(
    rf"\b(?:(?:only|must be) (?:fully )?({WORK_MODE_WORDS})|"
    rf"({WORK_MODE_WORDS}) (?:only|required))\b"
)
WORK_MODE_CLAUSE = re.compile(rf"^(?:fully )?({WORK_MODE_WORDS})(?: work(?: arrangement)?)?$")
WORK_MODE_MENTION = re.compile(rf"\b(?:{WORK_MODE_WORDS})\b")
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
    "whole region",
    "entire region",
)


class AgentFailure(RuntimeError):
    """An actionable failure safe to return to the user."""


class SearchArguments(Schema):
    title: ShortText = Field(description="A permitted title from the current search plan.")
    page: int = Field(default=1, ge=1, le=MAX_SEARCH_PAGE, description="One-based results page.")


def _input(prompt: str, payload: dict) -> list:
    return [SystemMessage(content=prompt), HumanMessage(content=json.dumps(payload))]


def _pass_searches(
    provider: JobProvider, area: SearchArea, days: int, searches: list[SearchEvent]
) -> list[SearchEvent]:
    return [
        event
        for event in searches
        if event.get("provider", "adzuna") == provider
        and event.get("area", "market") == area
        and (provider == "adzuna" or event["days"] == days)
    ]


def _area_plan(plan: SearchPlan, area: SearchArea) -> SearchPlan:
    if area == "market":
        return plan
    return plan.model_copy(update={"scope": "country", "work_mode": "remote"})


def _work_options(request: HiringRequest, user_texts: list[str]) -> HiringRequest:
    place = canonical((request.location or "").partition(",")[0])
    for raw in reversed(user_texts):
        text = canonical(raw)
        required = REQUIRED_MODE.search(text)
        if required:
            mode = required[1] or required[2]
            return request.model_copy(
                update={
                    "work_mode": WORK_MODE_NAMES.get(mode, mode),
                    "preferred_work_mode": None,
                    "remote_alternative": False,
                }
            )
        alternative = re.search(rf"\bor (?:fully )?({WORK_MODE_WORDS})\b", text)
        if (
            alternative
            and place
            and re.search(rf"\b{re.escape(place)}\b", text[: alternative.start()])
        ):
            mode = WORK_MODE_NAMES.get(alternative[1], alternative[1])
            if mode == "remote":
                local_mode = request.work_mode if request.work_mode != "remote" else None
                return request.model_copy(
                    update={"work_mode": local_mode, "remote_alternative": True}
                )
            return request.model_copy(
                update={"work_mode": None, "preferred_work_mode": mode, "remote_alternative": False}
            )
        preference = re.search(
            rf"\b(?:prefer ({WORK_MODE_WORDS})|({WORK_MODE_WORDS}) (?:work )?preferred)\b", text
        )
        if preference:
            mode = preference[1] or preference[2]
            return request.model_copy(
                update={"work_mode": None, "preferred_work_mode": WORK_MODE_NAMES.get(mode, mode)}
            )
        for clause in re.split(r"[,;.!?]", raw):
            if match := WORK_MODE_CLAUSE.fullmatch(canonical(clause)):
                mode = WORK_MODE_NAMES.get(match[1], match[1])
                return request.model_copy(
                    update={
                        "work_mode": mode,
                        "preferred_work_mode": None,
                        "remote_alternative": False,
                    }
                )
    return request


def _has_work_mode_conflict(text: str) -> bool:
    modes = [first or second for first, second in REQUIRED_MODE.findall(canonical(text))]
    return len({WORK_MODE_NAMES.get(mode, mode) for mode in modes}) > 1


def _clarified_work_mode(history: list[Clarification]) -> tuple[bool, WorkMode | None]:
    for exchange in reversed(history):
        for question, answer in zip(exchange.questions, exchange.answers, strict=True):
            if question != WORK_MODE_QUESTION:
                continue
            text = canonical(answer)
            if text in {
                "any",
                "any arrangement",
                "any work arrangement",
                "no preference",
                "either",
            }:
                return True, None
            match = re.fullmatch(
                rf"(?:fully |only )?({WORK_MODE_WORDS})(?: only|required| please)?", text
            )
            if match:
                return True, WORK_MODE_NAMES.get(match[1], match[1])
    return False, None


def _asks_about_regional_scope(question: str) -> bool:
    text = canonical(question)
    return "across all of" in text or any(wording in text for wording in REGIONAL_SCOPE_WORDING)


def _confirms_region(clarification: Clarification, region: str) -> bool:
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
    return any(
        _asks_about_regional_scope(question)
        and (canonical(answer) in accepted or _explicit_region(answer, region))
        for question, answer in zip(clarification.questions, clarification.answers, strict=True)
    )


def _explicit_region(text: str, region: str) -> bool:
    text = canonical(text)
    place = re.escape(region)
    if not place or not re.search(rf"\b{place}\b", text):
        return False
    if re.search(
        r"\b(?:not|no)(?: a| search)? "
        r"(?:(?:state|province|region) ?wide|throughout|across|anywhere in|all of|only in)\b",
        text,
    ):
        return False
    return _asks_about_regional_scope(text) or bool(
        re.search(rf"\b(?:throughout|across|anywhere in|all of|only in) {place}\b", text)
    )


class SearchNodes:
    def __init__(
        self,
        settings: Settings,
        models: Models,
        jobs: JobSource | None,
        theirstack: JobSource | None = None,
    ) -> None:
        self.settings = settings
        self.models = models
        self.jobs: dict[JobProvider, JobSource] = {}
        if jobs is not None:
            self.jobs["adzuna"] = jobs
        if theirstack is not None:
            self.jobs["theirstack"] = theirstack

    def interpret(self, state: AgentState) -> dict:
        """Interpret the original request and all answers together."""
        history = state.get("clarification", [])
        previous = state.get("intake")
        region = None
        if history and previous:
            prior = previous.request
            if (
                prior.location
                and prior.country
                and prior.scope in (None, "region")
                and _confirms_region(history[-1], canonical(prior.location.partition(",")[0]))
            ):
                region = prior.location
        try:
            intake = self.models.structured(
                "hiring request intake",
                IntakeDraft,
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
        except ProviderFailure:
            intake = local_intake(
                state["request_text"], history, previous.request if previous else None
            )
        user_texts = [
            state["request_text"],
            *(answer for exchange in history for answer in exchange.answers),
        ]
        request = _work_options(intake.request, user_texts).model_copy(
            update=explicit_preferences(user_texts)
        )
        confirmed_mode, mode = _clarified_work_mode(history)
        work_question = None
        if confirmed_mode:
            request = request.model_copy(
                update={"work_mode": mode, "preferred_work_mode": None, "remote_alternative": False}
            )
        elif (
            intake.work_mode_question
            or (previous and WORK_MODE_QUESTION in previous.questions)
            or any(_has_work_mode_conflict(text) for text in user_texts)
        ):
            request = request.model_copy(
                update={"work_mode": None, "preferred_work_mode": None, "remote_alternative": False}
            )
            work_question = WORK_MODE_QUESTION
        assumptions = list(intake.assumptions)
        location_question = intake.location_question
        location_answer = latest_answer(history, LOCATION_WORDING)
        if bare := bare_city_request(state["request_text"]):
            clean_role, city = bare
            if not request.role or bare_city_request(request.role):
                request = request.model_copy(update={"role": clean_role})
            if place := parse_location(location_answer or city):
                location, country, scope = place
                request = request.model_copy(
                    update={"location": location, "country": country, "scope": scope}
                )
                location_question = None
        if region and previous:
            request = request.model_copy(
                update={
                    "location": region,
                    "country": previous.request.country,
                    "scope": "region",
                }
            )
            location_question = None
            assumptions = [
                f"The clarification confirmed a region-wide search in {region}.",
                *assumptions,
            ][:5]
        if multiple_cities(location_answer or state["request_text"]) or multiple_cities(
            request.location or ""
        ):
            request = request.model_copy(update={"location": None, "country": None, "scope": None})
            location_question = SINGLE_CITY_QUESTION
        if request.role:
            words = role_words(request.role)
            role = ROLE_SHORTHAND.get(" ".join(sorted(words)), request.role)
            seniority = request.seniority or seniority_in_title(request.role)
            internship = (
                "intern" in words
                or any(
                    canonical(value) in INTERNSHIP_LEVELS
                    for value in (seniority or "", *request.requirements)
                )
                or any(mentions_internship(text, request.role) for text in user_texts)
            )
            if internship:
                if "intern" not in words:
                    role = f"{role[:133].rstrip()} Intern"
                seniority = "intern"
            request = request.model_copy(update={"role": role, "seniority": seniority})
        request = confirmed_web_stack(request, user_texts)
        role_question = None
        if not request.role or not (role_words(request.role) - GENERIC_ROLES):
            role_question = intake.role_question or ROLE_QUESTION
        if request.scope == "region" and request.location and request.country:
            place = canonical(request.location.partition(",")[0])
            explicitly_regional = _explicit_region(state["request_text"], place) or any(
                _confirms_region(exchange, place) for exchange in history
            )
            asks_scope = location_question and _asks_about_regional_scope(location_question)
            if explicitly_regional and asks_scope:
                location_question = None
            elif not explicitly_regional and not asks_scope:
                location_question = (
                    f"Which city in {request.location} should the search cover, "
                    "or should it cover the whole region?"
                )
        if not (request.location and request.country and request.scope):
            location_question = location_question or LOCATION_QUESTION
        remembered = []
        preferred_employment = None
        explicit_request = request
        if profile_id := state.get("profile_id"):
            preferences = read_preferences(get_store(), profile_id)
            can_default_market = (
                not (request.location or request.country or location_answer)
                and location_question != SINGLE_CITY_QUESTION
                and not re.search(
                    r"[,]|\b(?:in|near|around|across|within|throughout|wherever|anywhere)\b",
                    state["request_text"],
                    re.I,
                )
            )
            request, remembered, preferred_employment = apply_preferences(
                request,
                preferences,
                user_texts,
                market_unspecified=can_default_market,
                work_mode_unspecified=not (
                    confirmed_mode
                    or work_question
                    or any(WORK_MODE_MENTION.search(canonical(text)) for text in user_texts)
                ),
            )
            if can_default_market and request.location:
                location_question = None
        questions = list(
            dict.fromkeys(q for q in (role_question, location_question, work_question) if q)
        )
        return {
            "intake": Intake(
                request=explicit_request if questions else request,
                questions=questions,
                assumptions=assumptions,
            ),
            "remembered_preferences": remembered,
            "preferred_employment": preferred_employment,
            "as_of": state.get("as_of") or datetime.now(UTC).date(),
        }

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
                f"TalentScope does not support {request.location} ({request.country.upper()}). "
                "Start a new run for a supported market."
            )
        if not self.jobs:
            raise JobsFailure("Configure Adzuna or TheirStack before searching.", stop_search=True)
        notes = []
        try:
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
        except ProviderFailure:
            draft = SearchDraft(
                primary_title=request.role,
                max_days=30,
                target=self.settings.target_postings,
                location=request.location,
                country=request.country,
            )
            notes.append(
                "Search planning was unavailable. Searched using the confirmed role title."
            )
        titles = {title_query_key(request.role): request.role}
        for query in web_stack_queries(request):
            titles.setdefault(title_query_key(query), query)
        for title in (draft.primary_title, *known_title_variants(request.role), *draft.variants):
            if equivalent_title(title, request.role, request.seniority):
                titles.setdefault(title_query_key(title), title)
        plan = SearchPlan(
            primary_title=request.role,
            variants=list(titles.values())[1:7],
            max_days=request.search_days or draft.max_days,
            target=max(
                self.settings.min_postings, min(draft.target, self.settings.target_postings)
            ),
            location=request.location,
            country=request.country,
            scope=request.scope,
            employment=request.employment,
            work_mode=request.work_mode,
            remote_alternative=request.remote_alternative,
        )
        if plan.remote_alternative:
            notes.append(
                f"Accepts the confirmed market or remote jobs across {plan.country.upper()}."
            )
        if request.required_technologies:
            notes.append(
                f"Required stack: {', '.join(request.required_technologies)}. "
                "Matched against posting titles and descriptions. React with Node.js or a MERN stack "
                "counts as evidence of the JavaScript ecosystem."
            )
        if request.requirements:
            notes.append(
                "Additional requirements informed intake and title planning. The sample does not "
                "verify each requirement against every ad."
            )
        return {"plan": plan, "retry": 0, "notes": notes}

    def approve_plan(self, state: AgentState) -> dict:
        original = state["plan"]
        submitted = interrupt(
            {
                "kind": "plan_approval",
                "plan": original.model_dump(mode="json"),
                "min_target": self.settings.min_postings,
                "max_target": self.settings.target_postings,
                "preferred_work_mode": state["intake"].request.preferred_work_mode,
                "confirmed_seniority": state["intake"].request.seniority,
            }
        )
        edits = PlanEdits.model_validate(submitted)
        plan = validate_plan_edits(
            original,
            edits,
            self.settings.min_postings,
            self.settings.target_postings,
            state["intake"].request.seniority,
        )
        modifications = [
            f"Changed {label} from {getattr(original, field)} to {getattr(plan, field)}."
            for field, label in (
                ("primary_title", "primary query title"),
                ("variants", "alternative query titles"),
                ("max_days", "initial date window in days"),
                ("target", "posting target"),
            )
            if getattr(original, field) != getattr(plan, field)
        ]
        provider = self._job_providers(plan, [])[0]
        scope = "nationwide" if plan.scope == "country" else plan.scope
        initial = (
            f"Initial search on {JOB_PROVIDERS[provider][0]}: {plan.location} ({scope}), candidate titles "
            f"{', '.join(plan.titles(0))}, {plan.days(0)} days, target {plan.target} postings."
        )
        return {
            "plan": plan,
            "plan_approval": PlanApproval(
                original=original, approved=plan, modifications=modifications
            ),
            "notes": [*state["notes"], *modifications, initial],
            **self._new_pass(plan, 0, provider),
        }

    def _job_providers(self, plan: SearchPlan, blocked: list[JobProvider]) -> list[JobProvider]:
        preference: tuple[JobProvider, ...] = (
            ("theirstack", "adzuna") if plan.work_mode else ("adzuna", "theirstack")
        )
        return [
            provider for provider in preference if provider in self.jobs and provider not in blocked
        ]

    @staticmethod
    def _new_pass(
        plan: SearchPlan,
        retry: int,
        provider: JobProvider,
        searches: list[SearchEvent] | None = None,
        area: SearchArea = "market",
    ) -> dict:
        days = plan.days(retry)
        return {
            "calls": 0,
            "provider_index": 0,
            "job_provider": provider,
            "search_area": area,
            "search_stopped": False,
            "messages": _input(
                prompts.TOOLS,
                {
                    "titles": plan.titles(retry),
                    "location": plan.location
                    if area == "market"
                    else f"Remote across {plan.country.upper()}",
                    "country": plan.country,
                    "effective_days": days,
                    "target": plan.target,
                    "employment": plan.employment,
                    "completed_searches": _pass_searches(provider, area, days, searches or []),
                },
            ),
        }

    def _tool(self, state: AgentState):
        plan = state["plan"]
        allowed = {title.casefold(): title for title in plan.titles(state["retry"])}
        days = plan.days(state["retry"])
        provider = state["job_provider"]
        area = state["search_area"]
        events = _pass_searches(provider, area, days, state.get("searches", []))

        @tool("search_jobs", args_schema=SearchArguments, response_format="content_and_artifact")
        def search_jobs(title: str, page: int = 1) -> tuple[str, tuple | None]:
            """Search one page of real jobs for a planned title in the confirmed market."""
            approved = allowed.get(title.casefold())
            if approved is None:
                return "Choose a title from the current search plan.", None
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
                provider=provider,
                area=area,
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
                result = self.jobs[provider].search(
                    _area_plan(plan, area), approved, page, days=days
                )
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

    def _direct_search(self, state: AgentState) -> AIMessage:
        plan, retry = state["plan"], state["retry"]
        searches = state.get("searches", [])
        area = state["search_area"]
        events = _pass_searches(state["job_provider"], area, plan.days(retry), searches)
        titles = plan.titles(retry)
        attempted = {(event["title"], event["page"]) for event in events}
        relevant = relevant_postings(
            unique_postings(state.get("postings", [])),
            state["intake"].request,
            plan,
            retry,
            state["as_of"],
        )
        area_searched = any(
            event.get("area", "market") == area and event["error"] is None for event in searches
        )
        original_target = state["plan_approval"].original.target
        direct_target = (
            plan.target if plan.target != original_target else self.settings.min_postings
        )
        if len(relevant) >= direct_target and (not plan.remote_alternative or area_searched):
            return AIMessage(content="Enough relevant postings were collected.")
        first_pages = [(title, 1) for title in titles]
        next_pages = [
            (event["title"], event["page"] + 1)
            for event in events
            if event["title"] in titles and event["has_more"] and event["page"] < MAX_SEARCH_PAGE
        ]
        query = next(
            (candidate for candidate in [*first_pages, *next_pages] if candidate not in attempted),
            None,
        )
        if query is None:
            return AIMessage(content="The approved searches for this pass are complete.")
        title, page = query
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_jobs",
                    "args": {"title": title, "page": page},
                    "id": f"direct-{retry}-{state['calls']}",
                }
            ],
        )

    def decide_tools(self, state: AgentState) -> dict:
        """Continue one provider's conversation or start a fresh one on fallback."""
        if state["calls"] >= self.settings.tool_call_limit or state.get("search_stopped"):
            return {"messages": [*state["messages"], AIMessage(content="Search pass ended.")]}
        messages = state["messages"]
        if state.get("direct_search"):
            return {"messages": [*messages, self._direct_search(state)]}
        provider_index = state["provider_index"]
        while provider_index < len(self.models.providers):
            provider = self.models.providers[provider_index]
            try:
                turn = self.models.tool_turn(
                    provider, self._tool(state), messages, required=len(messages) == 2
                )
                if turn.tool_calls:
                    return {"messages": [*messages, turn], "provider_index": provider_index}
                remaining = self._direct_search(state)
                if remaining.tool_calls:
                    return {"messages": [*messages, remaining], "direct_search": True}
                return {"messages": [*messages, turn], "provider_index": provider_index}
            except ProviderFailure:
                provider_index += 1
                messages = self._new_pass(
                    state["plan"],
                    state["retry"],
                    state["job_provider"],
                    state.get("searches"),
                    area=state["search_area"],
                )["messages"]
        return {
            "messages": [*messages, self._direct_search(state)],
            "direct_search": True,
            "notes": [
                *state["notes"],
                "Tool planning was unavailable. Continued with the approved titles and pages.",
            ],
        }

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
        blocked = list(state.get("blocked_job_providers", []))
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
                if stopped:
                    blocked.append(state["job_provider"])
            messages.append(result.model_copy(update={"artifact": None}))
        return {
            "messages": messages,
            "searches": searches,
            "postings": postings,
            "calls": calls,
            "search_stopped": stopped,
            "blocked_job_providers": blocked,
        }

    def filter_postings(self, state: AgentState) -> dict:
        unique = unique_postings(state.get("postings", []))
        request = state["intake"].request
        relevant = relevant_postings(unique, request, state["plan"], state["retry"], state["as_of"])
        if employment := state.get("preferred_employment"):
            relevant.sort(key=lambda posting: employment_match(posting, employment) is not True)
        if mode := request.preferred_work_mode:
            relevant.sort(key=lambda posting: work_mode_match(posting, mode) is not True)
        return {"unique": unique, "relevant": relevant}

    def route_evidence(self, state: AgentState) -> Literal["broaden", "prepare_batches"]:
        if not self._job_providers(state["plan"], state.get("blocked_job_providers", [])):
            return "prepare_batches"
        covered = {
            event.get("area", "market")
            for event in state.get("searches", [])
            if event["error"] is None
        }
        if len(state["relevant"]) >= self.settings.min_postings and (
            not state["plan"].remote_alternative or covered == {"market", "remote"}
        ):
            return "prepare_batches"
        return "broaden" if state["retry"] < MAX_BROADENING else "prepare_batches"

    def broaden(self, state: AgentState) -> dict:
        """Widen the date window and enable additional equivalent titles."""
        retry = state["retry"] + 1
        plan = state["plan"]
        searches = state.get("searches", [])
        remote_searched = any(
            event.get("area") == "remote" and event["error"] is None for event in searches
        )
        area: SearchArea = "remote" if plan.remote_alternative and not remote_searched else "market"
        providers = self._job_providers(
            _area_plan(plan, area), state.get("blocked_job_providers", [])
        )
        attempted = {
            event.get("provider", "adzuna")
            for event in searches
            if event.get("area", "market") == area
        }
        provider = next((name for name in providers if name not in attempted), providers[0])
        label = f"remote across {plan.country.upper()}" if area == "remote" else plan.location
        note = (
            f"Retry {retry}: expanded the analysis window to {plan.days(retry)} days for {label} "
            f"on {JOB_PROVIDERS[provider][0]}, with candidate queries {', '.join(plan.titles(retry))}."
        )
        return {
            "retry": retry,
            "notes": [*state["notes"], note],
            **self._new_pass(plan, retry, provider, searches, area=area),
        }


def validate_plan_edits(
    original: SearchPlan,
    edits: PlanEdits,
    min_target: int,
    max_target: int,
    seniority: str | None = None,
) -> SearchPlan:
    """Validate query edits while retaining the confirmed role and hiring constraints."""
    plan = SearchPlan.model_validate(original.model_dump() | edits.model_dump(exclude_none=True))
    if not min_target <= plan.target <= max_target:
        raise ValueError(f"Target postings must be between {min_target} and {max_target}.")
    titles = [plan.primary_title, *plan.variants]
    keys = [title_query_key(title) for title in titles]
    if len(set(keys)) != len(keys):
        raise ValueError("Use distinct primary and alternative titles.")
    planned_keys = {
        title_query_key(title) for title in [original.primary_title, *original.variants]
    }
    if any(
        title_query_key(title) not in planned_keys
        and not equivalent_title(title, original.primary_title, seniority)
        for title in titles
    ):
        raise ValueError("Search titles must match the confirmed role and seniority.")
    return plan
