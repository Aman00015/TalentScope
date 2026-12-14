from datetime import UTC, datetime
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command

from app.agent.graph import compile_agent, thread_config
from app.config import Settings
from app.report import BriefDraft
from app.schemas import HiringRequest, IntakeDraft, JobPosting, SearchDraft, SkillBatch
from app.services.adzuna import JobPage


def thread():
    return thread_config(str(uuid4()))


def approve(graph, config, paused, edits=None):
    interruptions = paused["__interrupt__"]
    assert len(interruptions) == 1
    assert interruptions[0].value["kind"] == "plan_approval"
    return graph.invoke(Command(resume={interruptions[0].id: edits or {}}), config)


def start_and_approve(graph, payload, config):
    return approve(graph, config, graph.invoke(payload, config))


class ScriptedModel:
    providers = ("gemini",)

    def __init__(self):
        self.batch_sizes = []
        self.tool_results = []

    def structured(self, operation, schema, prompt, payload, validate=None):
        if schema is IntakeDraft:
            if payload["request"] == "Engineer, Texas":
                answers = " ".join(
                    answer for turn in payload["clarification"] for answer in turn["answers"]
                ).casefold()
                if "software" not in answers or "austin" not in answers:
                    return IntakeDraft(
                        request=HiringRequest(role="Engineer", location="Texas", country="us"),
                        role_question="Which engineering discipline?",
                        location_question="Which city or statewide?",
                    )
                return IntakeDraft(
                    request=HiringRequest(
                        role="Software Engineer",
                        location="Austin, Texas",
                        country="US",
                        scope="local",
                    )
                )
            if "Sweden" in payload["request"]:
                return IntakeDraft(
                    request=HiringRequest(
                        role="Data Analyst",
                        location="Sweden",
                        country="se",
                        scope="country",
                    )
                )
            return IntakeDraft(
                request=HiringRequest(
                    role="Data Analyst",
                    location="Bangalore",
                    country="IN",
                    scope="local",
                )
            )
        if schema is SearchDraft:
            request = payload["confirmed_request"]
            variants = {
                "Data Analyst": ["Analytics Analyst"],
                "Software Engineer": ["Software Developer"],
            }
            result = SearchDraft(
                primary_title=request["role"],
                variants=variants.get(request["role"], []),
                country=request["country"],
                location=request["location"],
                max_days=30,
                target=payload["max_target"],
            )
        elif schema is SkillBatch:
            self.batch_sizes.append(len(payload["postings"]))
            result = SkillBatch.model_validate(
                {
                    "postings": [
                        {
                            "posting_id": posting["id"],
                            "skills": [
                                {"name": "Python", "kind": "technical", "quote": "Python"},
                            ],
                        }
                        for posting in payload["postings"]
                    ]
                }
            )
        elif schema is BriefDraft:
            result = BriefDraft(
                summary_focus="demand",
                insight_order=list(payload["available_insights"]),
                suggested_title=payload["title_options"][0],
                priority_skills=list(payload["skill_options"])[:5],
            )
        else:
            raise AssertionError(f"Unexpected model operation: {operation}")
        if validate:
            validate(result)
        return result

    def tool_turn(self, provider, tool, messages, *, required):
        import json

        assert tool.name == "search_jobs"
        context = json.loads(messages[1].content)
        title = context["titles"][0]
        completed = context["completed_searches"]
        if required:
            if completed and len(context["titles"]) > 1:
                title = context["titles"][-1]
            page = 1
        else:
            tool_result = messages[-1]
            assert isinstance(tool_result, ToolMessage)
            assert tool_result.tool_call_id == messages[-2].tool_calls[0]["id"]
            self.tool_results.append(tool_result)
            result = json.loads(tool_result.content)
            if (
                not result.get("has_more")
                or result.get("relevant_candidates", 0) >= context["target"]
            ):
                return AIMessage(content="Done")
            title, page = result["title"], result["page"] + 1
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": tool.name,
                    "args": {"title": title, "page": page},
                    "id": f"call-{len(messages)}",
                }
            ],
        )


class FixtureJobs:
    def __init__(self, rows=30, size=25, *, irrelevant=False):
        self.rows = rows
        self.size = size
        self.irrelevant = irrelevant
        self.calls = []

    def search(self, plan, title, page, *, days=None):
        self.calls.append((plan.country, plan.location, title, page))
        start = (page - 1) * self.size
        end = min(page * self.size, self.rows)
        postings = [
            JobPosting(
                id=str(index),
                title="Accountant" if self.irrelevant else f"{plan.primary_title} {index}",
                company=f"Employer {index % 6}",
                location=plan.location,
                description="Candidates should know Python and data analysis.",
                published=datetime.now(UTC).date(),
                source_url=f"https://example.com/job/{index}",
            )
            for index in range(start, end)
        ]
        return JobPage(self.rows, len(postings), postings, end < self.rows)


@pytest.fixture
def settings():
    return Settings(
        adzuna_app_id="test-id", adzuna_app_key="test-key", min_postings=3, target_postings=30
    )


@pytest.fixture
def agent(settings):
    models = ScriptedModel()
    jobs = FixtureJobs()
    return compile_agent(settings, models, jobs), models, jobs
