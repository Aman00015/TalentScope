# Assessment checklist

Automated tests use deterministic model providers and jobs fixtures. Browser verification exercised the production React build against those fixtures. Live verification used configured provider credentials through the local app on 14 December 2026. Public hosting verification is pending.

## Mandatory requirements

| Requirement | Implemented | Automated verification | Live verification |
| --- | --- | --- | --- |
| Explicit LangGraph StateGraph with typed state | Yes | Routing, state, task events and worker inputs | Both live samples completed through the graph. |
| Clarification with `interrupt()` and `Command(resume=...)` | Yes | Ambiguity, answer validation and repeat-round limits | Austin sample paused and resumed with the saved answers. |
| Same-thread checkpointing | Yes | Thread isolation, stale and competing submissions, expiry and restart behavior | The Austin thread resumed both pauses. The Bangalore thread resumed approval. |
| Conditional clarification and evidence routing | Yes | Clear and vague requests, empty and sparse search, two-retry cap | Both intake branches ran. Sparse and provider-error routing are covered deterministically. |
| Model-directed LangChain tool against real jobs APIs | Yes | Bound tool choices, pagination, ledger and provider switches | Groq directed Adzuna calls in the Bangalore run. A separate TheirStack query normalized two hybrid postings. |
| Pydantic structured brief | Yes | Evidence validation, legacy report compatibility, JSON and Markdown agreement | Both live reports validated and produced matching exports. |

## Optional and stretch requirements

| Requirement | Implemented | Automated verification | Live verification |
| --- | --- | --- | --- |
| Web UI for pauses | Yes | Browser test covered both pauses, invalid edits with form state preserved, report rendering and downloads. | Live-provider runs used the same FastAPI endpoints. Browser end-to-end verification used fixtures. |
| Openable public deployment | Docker and Railway configuration ready | Built and ran the Docker image locally. Verified same-origin assets and API, rejected oversized bodies, and retained preferences across container replacement. | Public host and domain are pending. |
| Editable search plan approval | Yes | Tested both intake routes, zero pre-approval jobs calls, invalid and duplicate submissions, applied edits and CLI input. | Bangalore used an edited 28-day window. Austin approved the original plan. |
| Parallel batch analysis with `Send` | Yes | Tested 0, 1, 40, 200, 201 and 250 ads. Two workers overlapped. Posting IDs and final statistics matched single-worker processing. | Live runs dispatched two and three batches. Both used literal fallback. Large live datasets were outside the verification run. |
| Bounded retry and fallback for invalid model output | Yes | Tested invalid schemas, malformed ID coverage, bounded splitting, provider cooldown and partial failure. | Gemini quota errors triggered Groq fallback. Both samples produced reports after model response and quota errors. A separate one-posting probe returned two structured skill mentions. |
| Cross-run memory using LangGraph Store | Yes | Verified INR recall, USD override, distinct profiles, opt-out, clear and SQLite restart persistence. | Docker volume persistence and the browser preference workflow were verified locally. Public-host persistence is pending. |

## Batch benchmark

The deterministic fixture ran the same 250 postings through 16 Send batches. One worker took **0.890 s**, and two workers took **0.532 s**, a **1.67× speedup**. Three repeat measurements ranged from 1.66× to 1.69×. The test forces overlap in the first two batches, verifies the completion order differs from posting order and compares complete merged skills and report statistics. Expected fixture response times are 40 ms per batch and 100 ms for the first batch. These measurements represent the local test workload. Live latency depends on provider requests, retries and quota.

```sh
uv run pytest -q -s tests/test_batches.py -k overlap
```

The full suite passed **141 pytest tests**, Ruff lint and formatting checks, TypeScript checking, ESLint and the production build. A browser smoke test verified both pauses, inline validation, preferences, both report renders and both downloads. A local Docker smoke test verified the same-origin entry point and persisted preferences across container replacement. Both legacy JSON samples still parse, and the refreshed JSON and Markdown pairs match their validated report.

The live examples analysed 22 and 39 postings, with original and approved plans and the recorded clarification exchange. The repository includes the updated demo script. Recording and publishing the revised walkthrough and connecting the Docker service to a public host remain submission steps. [Live sample briefs](../samples/README.md) · [Deployment verification](deployment.md) · [Demo walkthrough](demo-walkthrough.md)

## Changed files

| Area | Modified | Added |
| --- | --- | --- |
| Graph | `app/agent/graph.py`, `app/agent/market.py`, `app/agent/search.py`, `app/agent/state.py` | |
| API, runtime and CLI | `app/api.py`, `app/config.py`, `app/runtime.py`, `main.py` | `app/limits.py` |
| Schemas, prompts and services | `app/prompts.py`, `app/report.py`, `app/schemas.py`, `app/services/analysis.py`, `app/services/intake.py`, `app/services/postings.py` | `app/services/preferences.py` |
| Frontend | `frontend/src/App.tsx`, `frontend/src/api.ts`, `frontend/src/components/BriefView.tsx`, `frontend/src/components/RunFlow.tsx`, `frontend/src/styles.css`, `frontend/src/types.ts` | `frontend/src/components/PreferencesPanel.tsx` |
| Setup and deployment | `.env.example`, `.gitignore`, `pyproject.toml`, `uv.lock` | `.dockerignore`, `Dockerfile`, `railway.toml` |
| Documentation | `README.md`, `docs/architecture.md`, `docs/demo-walkthrough.md`, `docs/implementation-guide.md`, `docs/technical-write-up.md` | `docs/assessment-checklist.md`, `docs/deployment.md` |
| Sample runs | `samples/README.md`, `samples/ambiguous/brief.json`, `samples/ambiguous/brief.md`, `samples/clear/brief.json`, `samples/clear/brief.md` | |
| Tests | `tests/conftest.py`, `tests/test_agent.py`, `tests/test_api.py`, `tests/test_theirstack.py` | `tests/test_batches.py`, `tests/test_deployment.py`, `tests/test_preferences.py` |

## Interview entry points

- `compile_agent()` and `AgentState` show graph wiring, the two routing decisions, the batch reducer, and how the checkpointer differs from the Store.
- `SearchNodes.approve_plan()`, `validate_plan_edits()`, `Runs.claim_approval()` and `AgentRuntime.advance()` cover end-to-end approval and resume validation.
- `SearchNodes._tool()` and `route_evidence()` show how model-directed pagination stays inside the approved scope and search budget.
- `MarketNodes.dispatch_batches()`, `analyse_batch()` and `merge_batches()` show `Send`, worker isolation, fallback and deterministic evidence order.
- `read_preferences()`, `apply_preferences()` and `open_store()` show optional profile memory and explicit request precedence.
- `aggregate()` and `MarketNodes.write_brief()` explain how validated skill quotes, salary provenance and evidence counts become a Pydantic report.
