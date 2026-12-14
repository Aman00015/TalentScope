"""The explicit graph shared by the command line and web API."""

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

from app.agent.market import MarketNodes
from app.agent.search import SearchNodes
from app.agent.state import AgentState, SkillBatchState
from app.config import Settings
from app.llm import Models
from app.services.jobs import JobSource


def compile_agent(
    settings: Settings,
    models: Models,
    jobs: JobSource | None,
    theirstack: JobSource | None = None,
    *,
    store: BaseStore | None = None,
):
    nodes = SearchNodes(settings, models, jobs, theirstack)
    market = MarketNodes(settings, models)
    graph = StateGraph(AgentState)
    graph.add_node("interpret", nodes.interpret)
    graph.add_node("clarify", nodes.clarify)
    graph.add_node("stop", nodes.stop)
    graph.add_node("plan", nodes.plan)
    graph.add_node("approve_plan", nodes.approve_plan)
    graph.add_node("decide_tools", nodes.decide_tools)
    graph.add_node("execute_tools", nodes.execute_tools)
    graph.add_node("filter_postings", nodes.filter_postings)
    graph.add_node("broaden", nodes.broaden)
    graph.add_node("prepare_batches", market.prepare_batches)
    graph.add_node("analyse_batch", market.analyse_batch, input_schema=SkillBatchState)
    graph.add_node("merge_batches", market.merge_batches)
    graph.add_node("aggregate", market.aggregate)
    graph.add_node("write_brief", market.write_brief)
    graph.add_edge(START, "interpret")
    graph.add_conditional_edges("interpret", nodes.route_intake)
    graph.add_edge("clarify", "interpret")
    graph.add_edge("stop", END)
    graph.add_edge("plan", "approve_plan")
    graph.add_edge("approve_plan", "decide_tools")
    graph.add_conditional_edges("decide_tools", nodes.route_tools)
    graph.add_edge("execute_tools", "decide_tools")
    graph.add_conditional_edges("filter_postings", nodes.route_evidence)
    graph.add_edge("broaden", "decide_tools")
    graph.add_conditional_edges(
        "prepare_batches", market.dispatch_batches, ["analyse_batch", "merge_batches"]
    )
    graph.add_edge("analyse_batch", "merge_batches")
    graph.add_edge("merge_batches", "aggregate")
    graph.add_edge("aggregate", "write_brief")
    graph.add_edge("write_brief", END)
    serializer = JsonPlusSerializer(
        allowed_msgpack_modules=[
            ("app.schemas", name)
            for name in (
                "Intake",
                "Clarification",
                "SearchPlan",
                "PlanApproval",
                "JobPosting",
                "PostingSkills",
                "SkillSnippet",
            )
        ]
        + [
            ("app.report", name)
            for name in ("MarketStatistics", "MarketBrief", "SkillExtractionNotes")
        ]
    )
    return graph.compile(
        checkpointer=InMemorySaver(serde=serializer),
        store=store if store is not None else InMemoryStore(),
    ).with_config({"max_concurrency": settings.batch_workers})


def thread_config(thread_id: str) -> dict:
    # 3 passes × up to 15 individual tool executions, plus intake and reporting.
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": 160}
