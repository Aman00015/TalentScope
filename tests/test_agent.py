from uuid import uuid4

import pytest
from conftest import FixtureJobs, ScriptedModel
from langgraph.types import Command

from app.agent.graph import compile_agent, thread_config
from app.agent.search import AgentFailure
from app.report import MarketBrief, render_markdown
from app.schemas import HiringRequest, Intake


def thread():
    return thread_config(str(uuid4()))


def test_clear_request_calls_tool_twice_and_builds_report(agent):
    graph, models, jobs = agent
    state = graph.invoke({"request_text": "Data Analyst, Bangalore"}, thread())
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


def test_same_thread_pause_resume_and_isolation(agent):
    graph, _, jobs = agent
    first, second = thread(), thread()
    paused = graph.invoke({"request_text": "Engineer, Texas"}, first)
    assert len(paused["__interrupt__"][0].value["questions"]) == 2
    assert not jobs.calls
    unrelated = graph.invoke({"request_text": "Data Analyst, Bangalore"}, second)
    assert unrelated["report"].location == "Bangalore"
    complete = graph.invoke(Command(resume=["Software engineer", "Austin"]), first)
    assert complete["report"].location == "Austin, Texas"
    assert complete["report"].run_notes.clarification[0].answers == ["Software engineer", "Austin"]
    assert graph.get_state(second).values["request_text"] == "Data Analyst, Bangalore"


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
    ],
)
def test_regional_clarification_resolves_the_repeated_scope_question(
    settings, location_answer, scope_question
):
    role_question = "Which role or specialty are you hiring for?"

    class RegionModel(ScriptedModel):
        def structured(self, operation, schema, prompt, payload, validate=None):
            if schema is not Intake:
                return super().structured(operation, schema, prompt, payload, validate)
            history = payload["clarification"]
            if len(history) == 2:
                assert payload["confirmed_region"] == "Texas"
                assert payload["previous_requirements"]["role"] == "Full Stack Engineer"
            return Intake(
                request=HiringRequest(
                    role="Fullstack" if history else "Engineer",
                    location="Texas",
                    country="us",
                ),
                questions=[scope_question] if history else [role_question],
            )

    jobs = FixtureJobs()
    graph = compile_agent(settings, RegionModel(), jobs)
    config = thread()
    state = graph.invoke({"request_text": "Engineer, Texas"}, config)
    assert state["__interrupt__"][0].value["questions"] == [role_question]
    state = graph.invoke(Command(resume=["fullstack\\"]), config)
    assert state["__interrupt__"][0].value["questions"] == [scope_question]
    state = graph.invoke(Command(resume=[location_answer]), config)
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
    state = graph.invoke({"request_text": "Data Analyst, Bangalore"}, thread())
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
    state = graph.invoke({"request_text": "Data Analyst, Bangalore"}, thread())
    assert sum(llm.batch_sizes) == 225
    assert max(llm.batch_sizes) <= settings.batch_size
    assert state["report"].run_notes.analysed == 225
    assert state["report"].statistics.skills[0].count == 225


def test_separate_tool_budget(settings):
    settings = settings.model_copy(update={"tool_call_limit": 1})
    models, jobs = ScriptedModel(), FixtureJobs(200)
    graph = compile_agent(settings, models, jobs)
    state = graph.invoke({"request_text": "Data Analyst, Bangalore"}, thread())
    assert state["calls"] == 1
    assert len(jobs.calls) == 1
