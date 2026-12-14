from datetime import UTC, datetime, timedelta

import pytest
from conftest import FixtureJobs, ScriptedModel, approve, start_and_approve, thread
from langgraph.types import Command

from app.agent.graph import compile_agent
from app.agent.search import AgentFailure
from app.llm import Models, ProviderFailure
from app.report import BriefDraft, MarketBrief, render_markdown
from app.schemas import HiringRequest, IntakeDraft, JobPosting, SearchDraft, SkillBatch
from app.services.intake import WORK_MODE_QUESTION, local_intake
from app.services.jobs import JobPage


def test_clear_request_calls_tool_twice_and_builds_report(agent):
    graph, models, jobs = agent
    state = start_and_approve(graph, {"request_text": "Data Analyst, Bangalore"}, thread())
    assert not state.get("__interrupt__")
    assert [(job[0], job[3]) for job in jobs.calls] == [("in", 1), ("in", 2)]
    assert len(models.tool_results) == 2
    assert all(message.artifact is None for message in models.tool_results)
    brief = state["report"]
    assert isinstance(brief, MarketBrief)
    assert brief.run_notes.analysed == brief.run_notes.unique_retrieved == 30
    assert brief.run_notes.api_reported_max == 30
    assert brief.run_notes.broadening_retries == 0
    assert brief.statistics.skills[0].percent == 100
    for insight in brief.insights:
        assert insight.supporting_count == len(insight.posting_ids)
        assert set(insight.posting_ids) <= {source.id for source in brief.sources}
    markdown = render_markdown(brief)
    assert "# Data Analyst · Bangalore" in markdown
    assert "Salary benchmark: Unavailable" in markdown
    assert "[The Adzuna API](https://" in markdown
    assert "(<https://example.com/job/0>)" in markdown


@pytest.mark.parametrize("model_available", [True, False])
def test_mumbai_react_node_request_searches_standard_titles_and_keeps_stack(
    settings, model_available
):
    class CompoundTitleModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is IntakeDraft:
                return IntakeDraft(
                    request=HiringRequest(
                        role="JavaScript Node.js React.js Developer",
                        location="Mumbai",
                        country="in",
                        scope="local",
                    )
                )
            return super().structured(operation, schema, prompt, payload, validate)

    class MumbaiJobs:
        queries = []

        def search(self, plan, title, page, *, days=None):
            assert plan.location.lower() == "mumbai"
            self.queries.append(title)
            if title != "Full Stack Developer React Node":
                return JobPage(0, 0, [], False)
            today = datetime.now(UTC).date()
            matches = [
                JobPosting(
                    id="matching",
                    title="Full Stack Engineer",
                    location="Mumbai",
                    published=today - timedelta(days=65),
                    description="Required: experience with NodeJS and React.js.",
                ),
                JobPosting(
                    id="missing-node",
                    title="Full Stack Engineer",
                    location="Mumbai",
                    published=today,
                    description="Required: experience with React.js, JavaScript and Python.",
                ),
                JobPosting(
                    id="java-primary",
                    title="Java Full Stack Developer",
                    location="Mumbai",
                    published=today,
                    description="Required: Java; some teams use React.js and Node.js.",
                ),
                JobPosting(
                    id="wrong-city",
                    title="Full Stack Engineer",
                    location="Pune",
                    published=today,
                    description="Required: experience with Node.js and React.js.",
                ),
                JobPosting(
                    id="old",
                    title="JavaScript Developer - Node.js/React.js",
                    location="Mumbai",
                    published=today - timedelta(days=365),
                ),
            ]
            return JobPage(len(matches), len(matches), matches, False)

    models = CompoundTitleModel() if model_available else Models(settings, {})
    jobs = MumbaiJobs()
    state = start_and_approve(
        compile_agent(settings, models, jobs),
        {"request_text": "so i am looking a javascript nodejs reactjs developer based in mumbai"},
        thread(),
    )
    brief = state["report"]
    assert brief.role == "Full Stack Developer"
    assert brief.run_notes.broadening_retries == 2
    assert jobs.queries.count("Full Stack Developer React Node") == 1
    assert state["intake"].request.required_technologies == ["JavaScript", "Node.js", "React"]
    assert [source.id for source in brief.sources] == ["matching"]
    assert brief.recommendations.priority_skills[:3] == ["JavaScript", "Node.js", "React"]


def test_technology_only_request_can_pause_for_a_role(settings):
    graph = compile_agent(settings, Models(settings, {}), FixtureJobs())
    config = thread()
    paused = graph.invoke({"request_text": "React and Node.js in Mumbai"}, config)
    assert paused["__interrupt__"][0].value["questions"] == [
        "Which role or specialty are you hiring for?"
    ]
    assert graph.get_state(config).values["intake"].request.role is None


def test_same_thread_pause_resume_and_isolation(agent):
    graph, _, jobs = agent
    first, second = thread(), thread()
    paused = graph.invoke({"request_text": "Engineer, Texas"}, first)
    assert len(paused["__interrupt__"][0].value["questions"]) == 2
    assert not jobs.calls
    unrelated = start_and_approve(graph, {"request_text": "Data Analyst, Bangalore"}, second)
    assert unrelated["report"].location == "Bangalore"
    complete = graph.invoke(Command(resume=["Software engineer", "Austin"]), first)
    complete = approve(graph, first, complete)
    assert complete["report"].location == "Austin, Texas"
    assert complete["report"].run_notes.clarification[0].answers == ["Software engineer", "Austin"]
    assert graph.get_state(second).values["request_text"] == "Data Analyst, Bangalore"


@pytest.mark.parametrize("reply, expected", [("hybrid", "hybrid"), ("any", None)])
def test_conflicting_work_modes_pause_and_preserve_the_answer(settings, reply, expected):
    jobs = FixtureJobs()
    graph = compile_agent(settings, ScriptedModel(), jobs)
    config = thread()
    paused = graph.invoke(
        {"request_text": "Data Analyst, Bangalore. Fully remote only and on-site only."}, config
    )
    assert paused["__interrupt__"][0].value["questions"] == [WORK_MODE_QUESTION]
    assert jobs.calls == []
    run = graph.invoke(Command(resume=[reply]), config)
    run = approve(graph, config, run)
    assert run["plan"].work_mode == expected
    assert run["report"].run_notes.clarification[0].answers == [reply]


def test_no_model_providers_still_allow_search_and_skills_after_clarification(settings):
    settings = settings.model_copy(update={"min_postings": 30})
    jobs = FixtureJobs()
    graph = compile_agent(settings, Models(settings, {}), jobs)
    config = thread()
    paused = graph.invoke({"request_text": "Engineer, Texas"}, config)
    assert len(paused["__interrupt__"][0].value["questions"]) == 2
    assert jobs.calls == []
    result = graph.invoke(Command(resume=["Software engineering", "Austin"]), config)
    result = approve(graph, config, result)
    brief = result["report"]
    assert brief.role == "Software Engineer"
    assert brief.location == "Austin, Texas"
    assert "Python" in brief.recommendations.priority_skills
    assert brief.statistics.skills_coverage == brief.run_notes.analysed == 30
    assert any("limited skill vocabulary" in note for note in brief.run_notes.modifications)
    assert (
        next(insight for insight in brief.insights if insight.category == "skills").confidence
        == "Medium"
    )
    assert brief.outlook.classification == "Hard to fill"
    assert not brief.outlook.provisional


def test_schema_failure_retries_batch_in_smaller_groups(settings):
    class SizeLimitedModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is SkillBatch and len(payload["postings"]) > 8:
                raise ProviderFailure("Batch response invalid", "response")
            return super().structured(operation, schema, prompt, payload, validate)

    llm = SizeLimitedModel()
    graph = compile_agent(settings, llm, FixtureJobs())
    state = start_and_approve(graph, {"request_text": "Data Analyst, Bangalore"}, thread())
    assert sorted(llm.batch_sizes) == [7, 7, 8, 8]
    assert state["skills_fallback"] == 0
    assert state["report"].statistics.skills_coverage == 30


def test_local_intake_keeps_remote_sensing_as_a_role_specialty():
    intake = local_intake("Remote Sensing Analyst in Bangalore", [], None)
    assert intake.request.role == "Remote Sensing Analyst"
    assert intake.request.work_mode is None


@pytest.mark.parametrize("model_available", [True, False])
def test_city_after_role_is_used_without_clarification(settings, model_available):
    class MisparsedLocationModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is IntakeDraft:
                return IntakeDraft(
                    request=HiringRequest(role="Software Developer Mumbai"),
                    location_question="Which city should the search cover?",
                )
            return super().structured(operation, schema, prompt, payload, validate)

    jobs = FixtureJobs()
    models = MisparsedLocationModel() if model_available else Models(settings, {})
    result = start_and_approve(
        compile_agent(settings, models, jobs),
        {"request_text": "software developer mumbai"},
        thread(),
    )
    assert not result.get("__interrupt__")
    assert result["report"].role == "Software Developer"
    assert result["report"].location == "Mumbai"
    assert jobs.calls and all(call[:2] == ("in", "Mumbai") for call in jobs.calls)


def test_clarification_rejects_multiple_cities_before_searching(settings):
    jobs = FixtureJobs()
    graph = compile_agent(settings, Models(settings, {}), jobs)
    config = thread()
    graph.invoke({"request_text": "software developer"}, config)
    paused = graph.invoke(Command(resume=["mumbai, delhi, banglore"]), config)
    assert paused["__interrupt__"][0].value["questions"] == [
        "Which one of those cities should this search cover?"
    ]
    assert not jobs.calls
    result = graph.invoke(Command(resume=["delhi"]), config)
    result = approve(graph, config, result)
    assert result["report"].role == "Software Developer"
    assert result["report"].location == "Delhi"


def test_vague_answers_can_pause_once_more_then_fail(agent):
    graph, _, jobs = agent
    config = thread()
    graph.invoke({"request_text": "Engineer, Texas"}, config)
    paused = graph.invoke(Command(resume=["Any", "Anywhere"]), config)
    assert paused["__interrupt__"][0].value["round"] == 2
    with pytest.raises(AgentFailure, match="still needs clarification"):
        graph.invoke(Command(resume=["Any", "Anywhere"]), config)
    assert not jobs.calls


@pytest.mark.parametrize(
    ("location_answer", "scope_question"),
    [
        ("only in texas", "Are you looking statewide across Texas or for a specific city?"),
        ("Texas", "Are you looking across all of Texas, or within a specific city or metro?"),
        ("statewide", "Are you looking statewide across Texas or for a specific city?"),
        (
            "Let's search across all of Texas",
            "Are you looking statewide across Texas or for a specific city?",
        ),
    ],
)
def test_regional_clarification_resolves_the_repeated_scope_question(
    settings, location_answer, scope_question
):
    role_question = "Which role or specialty are you hiring for?"

    class RegionModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is not IntakeDraft:
                return super().structured(operation, schema, prompt, payload, validate)
            history = payload["clarification"]
            if len(history) == 2:
                assert payload["confirmed_region"] == "Texas"
                assert payload["previous_requirements"]["role"] == "Full Stack Engineer"
            return IntakeDraft(
                request=HiringRequest(
                    role="Fullstack" if history else "Engineer",
                    location="Texas",
                    country="us",
                    scope="region",
                ),
                role_question=role_question if not history else None,
                location_question=scope_question if history else None,
            )

    jobs = FixtureJobs()
    graph = compile_agent(settings, RegionModel(), jobs)
    config = thread()
    state = graph.invoke({"request_text": "Engineer, Texas"}, config)
    questions = state["__interrupt__"][0].value["questions"]
    assert questions == [
        role_question,
        "Which city in Texas should the search cover, or should it cover the whole region?",
    ]
    assert not jobs.calls
    state = graph.invoke(Command(resume=["fullstack\\", ""]), config)
    assert state["__interrupt__"][0].value["questions"] == [scope_question]
    state = graph.invoke(Command(resume=[location_answer]), config)
    state = approve(graph, config, state)
    assert not state.get("__interrupt__")
    assert state["plan"].scope == "region"
    assert state["plan"].location == "Texas"
    assert all(call[:2] == ("us", "Texas") for call in jobs.calls)
    brief = state["report"]
    assert brief.role == "Full Stack Engineer"
    assert brief.run_notes.clarification[1].answers == [location_answer]
    assert any("region-wide search in Texas" in note for note in brief.run_notes.assumptions)


def test_blank_answers_rejected_at_graph_boundary(agent):
    graph, _, jobs = agent
    config = thread()
    graph.invoke({"request_text": "Engineer, Texas"}, config)
    with pytest.raises(AgentFailure, match="at least one response"):
        graph.invoke(Command(resume=["", " "]), config)
    assert not jobs.calls


@pytest.mark.parametrize("size,irrelevant,expected", [(0, False, 0), (1, False, 1), (9, True, 0)])
def test_finite_broadening_and_sparse_reports(settings, size, irrelevant, expected):
    jobs = FixtureJobs(size, irrelevant=irrelevant)
    graph = compile_agent(settings, ScriptedModel(), jobs)
    state = start_and_approve(graph, {"request_text": "Data Analyst, Bangalore"}, thread())
    notes = state["report"].run_notes
    assert notes.broadening_retries == 2
    assert notes.analysed == expected
    assert any("sufficiency threshold" in warning for warning in notes.warnings)
    assert len(set(jobs.calls)) == len(jobs.calls)
    assert all(call[:2] == ("in", "Bangalore") for call in jobs.calls)
    if not expected:
        assert state["report"].statistics.compensation.disclosure_percent is None
        assert state["report"].recommendations.salary is None


def test_unsupported_geography_never_calls_jobs(agent):
    graph, _, jobs = agent
    with pytest.raises(AgentFailure, match="does not support"):
        graph.invoke({"request_text": "Data Analyst, Sweden"}, thread())
    assert jobs.calls == []


def test_over_200_postings_analysed_in_bounded_batches(settings):
    settings = settings.model_copy(
        update={"min_postings": 201, "target_postings": 225, "tool_call_limit": 10}
    )
    jobs, llm = FixtureJobs(225), ScriptedModel()
    graph = compile_agent(settings, llm, jobs)
    state = start_and_approve(graph, {"request_text": "Data Analyst, Bangalore"}, thread())
    assert sum(llm.batch_sizes) == 225
    assert max(llm.batch_sizes) <= settings.batch_size
    assert state["report"].run_notes.analysed == 225
    assert state["report"].statistics.skills[0].count == 225


def test_separate_tool_budget(settings):
    settings = settings.model_copy(update={"tool_call_limit": 1})
    models, jobs = ScriptedModel(), FixtureJobs(200)
    graph = compile_agent(settings, models, jobs)
    state = start_and_approve(graph, {"request_text": "Data Analyst, Bangalore"}, thread())
    assert state["calls"] == 1
    assert len(jobs.calls) == 1


@pytest.mark.parametrize(
    ("role", "alternative", "different_role"),
    [
        ("Software Engineer", "Software Developer", "Backend Engineer"),
        ("Backend Engineer", "Back-end Software Developer", "Frontend Engineer"),
        ("Frontend Developer", "Front-end Engineer", "Full Stack Engineer"),
        ("Full Stack Engineer", "Fullstack Developer", "Backend Engineer"),
        ("Data Analyst", "Analytics Analyst", "Business Analyst"),
        ("Data Engineer", "Data Engineer", "Data Scientist"),
        ("UX Designer", "User Experience Designer", "UX Researcher"),
        ("Product Manager", "Product Manager", "Product Owner"),
        ("Site Reliability Engineer", "SRE", "DevOps Engineer"),
        ("QA Engineer", "Quality Assurance Engineer", "Software Engineer"),
        ("Machine Learning Engineer", "ML Engineer", "MLOps Engineer"),
        ("Registered Nurse", "RN", "Nurse Practitioner"),
        ("C++ Developer", "C++ Software Engineer", "C# Developer"),
        ("Accountant", "Accountant", "Finance Manager"),
    ],
)
def test_search_keeps_the_requested_role_and_only_equivalent_titles(
    settings, role, alternative, different_role
):
    class RoleModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is IntakeDraft:
                return IntakeDraft(
                    request=HiringRequest(role=role, location="London", country="gb", scope="local")
                )
            if schema is SearchDraft:
                return SearchDraft(
                    primary_title=different_role,
                    variants=[different_role, alternative, alternative.upper()],
                    location="London",
                    country="gb",
                    max_days=30,
                    target=30,
                )
            return super().structured(operation, schema, prompt, payload, validate)

    jobs = FixtureJobs()
    graph = compile_agent(settings, RoleModel(), jobs)
    state = start_and_approve(graph, {"request_text": f"{role} in London"}, thread())
    assert state["plan"].titles(0) == list(dict.fromkeys([role, alternative]))
    assert {call[2] for call in jobs.calls} == {role}
    assert state["report"].role == role
    assert state["report"].run_notes.analysed == 30


@pytest.mark.parametrize(
    ("user_text", "intake", "questions"),
    [
        (
            "Senior Designer in London",
            {"role": "Senior Designer", "location": "London", "country": "gb", "scope": "local"},
            ["Which role or specialty are you hiring for?"],
        ),
        (
            "Designer",
            {"role": "Designer", "location_question": "Where are you hiring?"},
            ["Which role or specialty are you hiring for?", "Where are you hiring?"],
        ),
        (
            "Backend",
            {"role": "Backend"},
            ["Which city, region or country should the search cover?"],
        ),
        (
            "Software Engineer",
            {
                "role": "Software Engineer",
                "role_question": "Which type of software engineer are you looking for?",
                "location_question": "Where would you like to search for candidates?",
            },
            ["Where would you like to search for candidates?"],
        ),
        (
            "Product Manager in Ontario",
            {"role": "Product Manager", "location": "Ontario", "country": "ca", "scope": "region"},
            ["Which city in Ontario should the search cover, or should it cover the whole region?"],
        ),
        (
            "Product Manager across Ontario",
            {
                "role": "Product Manager",
                "location": "Ontario",
                "country": "ca",
                "scope": "region",
                "location_question": "Which city or the whole province?",
            },
            [],
        ),
        (
            "Product Manager in Texas, not statewide",
            {"role": "Product Manager", "location": "Texas", "country": "us", "scope": "region"},
            ["Which city in Texas should the search cover, or should it cover the whole region?"],
        ),
        (
            "Senior back-end in London",
            {"role": "Senior back-end", "location": "London", "country": "gb", "scope": "local"},
            [],
        ),
        (
            "Data Analyst or Data Engineer in London",
            {
                "location": "London",
                "country": "gb",
                "scope": "local",
                "role_question": "Data Analyst or Data Engineer?",
            },
            ["Data Analyst or Data Engineer?"],
        ),
    ],
)
def test_intake_clarifies_each_unresolved_essential(settings, user_text, intake, questions):
    class IntakeModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            assert schema is IntakeDraft
            fields = dict(intake)
            return IntakeDraft(
                role_question=fields.pop("role_question", None),
                location_question=fields.pop("location_question", None),
                request=HiringRequest(**fields),
            )

    jobs = FixtureJobs()
    graph = compile_agent(settings, IntakeModel(), jobs)
    state = graph.invoke({"request_text": user_text}, thread(), interrupt_before=["plan"])
    assert state["intake"].questions == questions
    assert bool(state.get("__interrupt__")) == bool(questions)
    if user_text.startswith("Senior back-end"):
        assert state["intake"].request.role == "Backend Engineer"
        assert state["intake"].request.seniority == "senior"
    assert not jobs.calls


def test_optional_provider_steps_preserve_search_and_finish_the_report(settings):
    class UnavailableModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema in (SearchDraft, BriefDraft):
                raise ProviderFailure("Provider quota reached", "quota")
            return super().structured(operation, schema, prompt, payload, validate)

    graph = compile_agent(settings, UnavailableModel(), FixtureJobs())
    state = start_and_approve(graph, {"request_text": "Data Analyst, Bangalore"}, thread())
    assert state["plan"].titles(0) == ["Data Analyst"]
    brief = state["report"]
    assert brief.run_notes.analysed == 30
    assert brief.recommendations.title == "Data Analyst"
    assert brief.recommendations.priority_skills == ["Python"]
    assert any("Search planning was unavailable" in note for note in brief.run_notes.modifications)
    assert any(
        "Brief customization was unavailable" in warning for warning in brief.run_notes.warnings
    )


@pytest.mark.parametrize("available_turns", [0, 1])
def test_job_search_continues_when_model_tool_selection_fails(settings, available_turns):
    class ToolFailureModel(ScriptedModel):
        def tool_turn(self, provider, tool, messages, *, required):
            nonlocal available_turns
            if available_turns == 0:
                raise ProviderFailure("Rate limited", "quota")
            available_turns -= 1
            return super().tool_turn(provider, tool, messages, required=required)

    jobs = FixtureJobs(rows=7, size=2)
    graph = compile_agent(settings, ToolFailureModel(), jobs)
    state = start_and_approve(graph, {"request_text": "Data Analyst, Bangalore"}, thread())

    assert [call[2:] for call in jobs.calls] == [
        ("Data Analyst", 1),
        ("Analytics Analyst", 1),
        ("Data Analyst", 2),
    ]
    assert state["report"].run_notes.analysed == 4
    assert sum("Tool planning was unavailable" in note for note in state["notes"]) == 1


@pytest.mark.parametrize(
    "request_text",
    [
        "Hybrid SDE internship in Mumbai",
        "SDE intern in Mumbai, hybrid",
        "Mumbai Software Engineering Intern, hybrid",
    ],
)
def test_hybrid_report_distinguishes_unknown_work_arrangements(settings, request_text):
    class HybridModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is IntakeDraft:
                return IntakeDraft(
                    request=HiringRequest(
                        role="Software Development Engineer",
                        location="Mumbai",
                        country="in",
                        scope="local",
                        work_mode="hybrid",
                    )
                )
            return super().structured(operation, schema, prompt, payload, validate)

        def tool_turn(self, provider, tool, messages, *, required):
            raise ProviderFailure("Rate limited", "quota")

    class UnverifiedJobs(FixtureJobs):
        def search(self, plan, title, page, *, days=None):
            result = super().search(plan, title, page, days=days)
            result.postings[0].description = "Build hybrid cloud tools."
            result.postings[1].work_modes = ["on-site"]
            return result

    jobs = UnverifiedJobs(rows=2)
    graph = compile_agent(settings, HybridModel(), jobs)
    brief = start_and_approve(graph, {"request_text": request_text}, thread())["report"]

    assert "Software Engineering Intern" in [call[2] for call in jobs.calls]
    assert len(jobs.calls) == 6
    assert brief.run_notes.analysed == 0
    assert brief.role == "Software Development Engineer Intern"
    assert brief.run_notes.work_mode_unverified == 1
    assert brief.outlook.classification == "Competitive"
    assert brief.outlook.provisional
    assert "1 posting matched the other criteria" in brief.summary[1]


@pytest.mark.parametrize(
    ("answer", "city", "model_mode", "expected_ids", "areas"),
    [
        (
            "mumbai or remote will also work",
            "Mumbai",
            "remote",
            ["local", "hybrid", "remote"],
            {"market", "remote"},
        ),
        (
            "hyderabad or hybrid will also work",
            "Hyderabad",
            "hybrid",
            ["hybrid", "local"],
            {"market"},
        ),
        ("hyderabad, hybrid only", "Hyderabad", "hybrid", ["hybrid"], {"market"}),
    ],
)
def test_clarification_preserves_work_options(
    settings, answer, city, model_mode, expected_ids, areas
):
    class OptionsModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is IntakeDraft:
                confirmed = bool(payload["clarification"])
                return IntakeDraft(
                    request=HiringRequest(
                        role="SDE Intern",
                        location=city if confirmed else None,
                        country="in" if confirmed else None,
                        scope="local" if confirmed else None,
                        work_mode=model_mode if confirmed else None,
                    )
                )
            return super().structured(operation, schema, prompt, payload, validate)

    class OptionsJobs:
        def __init__(self):
            self.calls = []

        def search(self, plan, title, page, *, days=None):
            self.calls.append((plan.scope, plan.work_mode))
            if plan.scope == "country":
                postings = [
                    JobPosting(
                        id="remote",
                        title="Software Development Intern",
                        location="Pune",
                        description="This internship is a fully remote role.",
                    ),
                    JobPosting(
                        id="outside",
                        title="Software Development Intern",
                        location="Pune",
                        work_modes=["on-site"],
                    ),
                ]
            else:
                postings = [
                    JobPosting(id="local", title="Software Development Intern", location=city),
                    JobPosting(
                        id="hybrid", title="SWE Intern", location=city, work_modes=["hybrid"]
                    ),
                ]
            return JobPage(len(postings), len(postings), postings, False)

    jobs = OptionsJobs()
    config = thread()
    graph = compile_agent(settings.model_copy(update={"min_postings": 1}), OptionsModel(), jobs)
    graph.invoke({"request_text": "sde intern"}, config)
    state = graph.invoke(Command(resume=[answer]), config)
    state = approve(graph, config, state)
    report = state["report"]
    assert [source.id for source in report.sources] == expected_ids
    assert {event["area"] for event in report.run_notes.searches} == areas
    if "remote" in areas:
        assert report.remote_alternative_country == "IN"
        assert ("local", None) in jobs.calls and ("country", "remote") in jobs.calls
        assert report.sources[-1].work_modes == ["remote"]
    elif "only" not in answer:
        assert report.run_notes.preferred_work_mode == "hybrid"
        assert report.run_notes.preferred_work_mode_confirmed == 1
        assert jobs.calls == [("local", None)]
