"""Run a hiring request in the terminal, optionally saving its brief."""

import argparse
import sys
from pathlib import Path
from uuid import uuid4

import httpx

from app.agent.search import AgentFailure
from app.config import Settings
from app.llm import ProviderFailure
from app.report import render_markdown
from app.runtime import AgentRuntime, configure_logging
from app.services.adzuna import JobsFailure


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", help="Natural-language hiring request")
    parser.add_argument("--out", type=Path, help="Directory for brief.json and brief.md")
    args = parser.parse_args()
    if not 3 <= len(args.request.strip()) <= 2000:
        parser.error("Hiring requests must be between 3 and 2,000 characters.")
    configure_logging()
    thread_id = str(uuid4())
    try:
        with httpx.Client() as client:
            runtime = AgentRuntime(Settings.load(), client)
            state, pending = runtime.advance(thread_id, request=args.request.strip())
            while pending:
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
