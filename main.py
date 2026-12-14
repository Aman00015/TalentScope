"""Run a hiring request in the terminal, optionally saving its brief."""

import argparse
import sys
from pathlib import Path
from uuid import uuid4

import httpx

from app.agent.search import AgentFailure, validate_plan_edits
from app.config import Settings
from app.llm import ProviderFailure
from app.report import render_markdown
from app.runtime import AgentRuntime, configure_logging
from app.schemas import PlanEdits, SearchPlan
from app.services.adzuna import JobsFailure
from app.services.preferences import open_store


def prompt_for_approval(pending: dict) -> dict:
    plan = SearchPlan.model_validate(pending["plan"])
    print("\nReview the search plan")
    print(f"Market: {plan.location} ({plan.country.upper()}, {plan.scope})")
    print(f"Employment: {plan.employment or 'Any'}")
    print(f"Work arrangement: {plan.work_mode or pending['preferred_work_mode'] or 'Any'}")
    if plan.remote_alternative:
        print("Includes nationwide remote alternatives.")
    while True:
        print(f"Primary title: {plan.primary_title}")
        print(f"Alternatives: {', '.join(plan.variants) or 'None'}")
        print(f"Initial date window: {plan.max_days} days. Posting target: {plan.target}.")
        action = input("Approve and continue [a], edit [e], or cancel [q]? ").strip().lower()
        if action == "a":
            return {}
        if action == "q":
            raise AgentFailure("Search plan approval cancelled.")
        if action != "e":
            continue
        title = input("Primary title (blank to keep): ").strip()
        variants = input("Alternative titles, separated by | (blank to keep, - to clear): ").strip()
        days = input("Initial date window in days (blank to keep): ").strip()
        target = input("Posting target (blank to keep): ").strip()
        try:
            edits = PlanEdits(
                primary_title=title or None,
                variants=([] if variants == "-" else variants.split("|")) if variants else None,
                max_days=days or None,
                target=target or None,
            )
            revised = validate_plan_edits(
                plan,
                edits,
                pending["min_target"],
                pending["max_target"],
                pending["confirmed_seniority"],
            )
        except ValueError as error:
            print(error, file=sys.stderr)
            continue
        print(revised.model_dump_json(indent=2))
        if input("Approve the revised plan [y/N]? ").strip().lower() == "y":
            return edits.model_dump(exclude_none=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", help="Natural-language hiring request")
    parser.add_argument("--out", type=Path, help="Directory for brief.json and brief.md")
    args = parser.parse_args()
    if not 3 <= len(args.request.strip()) <= 2000:
        parser.error("Hiring requests must be between 3 and 2,000 characters.")
    configure_logging()
    thread_id = str(uuid4())
    settings = Settings.load()
    try:
        with httpx.Client() as client, open_store(settings.memory_path) as store:
            runtime = AgentRuntime(settings, client, store)
            state, pending = runtime.advance(thread_id, request=args.request.strip())
            while pending:
                if pending.get("kind") == "plan_approval":
                    state, pending = runtime.advance(
                        thread_id, approval=prompt_for_approval(pending)
                    )
                    continue
                print(f"Clarification round {pending['round']}")
                answers = [input(f"{question}\n> ").strip() for question in pending["questions"]]
                state, pending = runtime.advance(thread_id, answers=answers)
        brief = state["report"]
    except (AgentFailure, ProviderFailure, JobsFailure, EOFError) as error:
        print(f"Run could not complete. {error}", file=sys.stderr)
        return 1
    markdown = render_markdown(brief)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "brief.json").write_text(
            brief.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        (args.out / "brief.md").write_text(markdown, encoding="utf-8")
    else:
        print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
