# TalentScope implementation guide

## Start with the entry points

`main.py` runs the CLI. `app/main.py` exposes the FastAPI app. Both call `AgentRuntime.advance()` in `app/runtime.py`. The runtime starts the graph with the request or resumes the original UUID using `Command(resume=...)`. Clarification sends ordered answers, while approval maps the current LangGraph interrupt ID to the edit object. The runtime reads task events for stages and the checkpoint for the next pause or report.

The initial request and clarification use `Intake`, `HiringRequest` and `Clarification` in `app/schemas.py`. The final object is `MarketBrief` in `app/report.py`. Learn the graph from `compile_agent()` in `app/agent/graph.py` and the [architecture diagram](architecture.md).

## Graph nodes and routing

| Node | Reads and decisions | Writes |
| --- | --- | --- |
| `interpret` | Interprets the current request and clarification answers, then applies opt-in saved defaults to unspecified fields. Checks the required role and market. | `intake`, `as_of`, `remembered_preferences`, `preferred_employment` |
| `clarify` | Calls `interrupt()` with 1–3 questions and the round, then validates the supplied answer list. | Appends an exchange to `clarification` |
| `stop` | Runs when the request is still ambiguous after two answer rounds. | Raises an actionable error with the remaining questions |
| `plan` | Requests a structured draft and uses the confirmed role, location, country, scope and filters. Bounds the initial search window and posting target. | `plan`, `retry`, `notes` |
| `approve_plan` | Interrupts before tool calls. Validates the allowed edits and initializes the provider conversation with the approved settings. | `plan`, `plan_approval`, `notes`, tool-pass state |
| `decide_tools` | Binds the search tool for this pass. The model chooses title and page. After receiving a tool result it can continue or stop. | `messages`, `provider_index`, optional `notes` |
| `execute_tools` | Validates arguments, enforces pagination and the tool budget, and calls Adzuna or TheirStack. Each `ToolMessage` carries the original call ID. | `messages`, `searches`, `postings`, `calls`, `search_stopped` |
| `filter_postings` | Deduplicates normalized jobs and applies title, location, recency and visible preference checks. | `unique`, `relevant` |
| `broaden` | Adds approved variants and 30 more days of publication history for each retry. | `retry`, `notes`, resets pass messages and counters |
| `prepare_batches` | Validates that a jobs query succeeded and prepares groups of posting IDs and snippets. The conditional edge dispatches one `Send` per group or goes directly to merge if empty. | `skill_batches` |
| `analyse_batch` | Extracts one batch, validates ID coverage, and falls back locally after provider or worker failure. | Appends to `batch_results` using the reducer |
| `merge_batches` | Runs after the fan-out step. Deduplicates extracted posting IDs and restores evidence order. | `skills`, `skill_extraction`, `skills_fallback`, `notes` |
| `aggregate` | Computes reproducible statistics and annualized salary values. | `statistics`, `annual_salaries` |
| `write_brief` | Validates editorial choices over available titles, insights and skills. Builds summary, insights, recommendations, outlook, notes and links. | `report` |

`route_intake()` skips clarification for clear requests, pauses requests with unresolved questions, and stops after the second failed clarification round. `route_tools()` dispatches model tool calls until the conversation finishes or its budget ends. `route_evidence()` advances to analysis when the relevant sample reaches the configured minimum, an access or rate limit stops search, or two broadening retries have been used. Otherwise it goes through `broaden` and back to tool selection. A successful zero-result search can produce a low-confidence brief. If every search fails, the run reports the provider error.

## State and checkpointing

`AgentState` is a `TypedDict`. Most fields have one writer per step and use replacement. The `batch_results` field uses `Annotated[list[SkillBatchResult], add]` so worker writes can combine safely in one graph step. `SkillBatchState` contains only a batch index and its posting IDs and descriptions.

| Field | Purpose |
| --- | --- |
| `request_text` | Original request, used by re-interpretation and exported verbatim. |
| `profile_id`, `remembered_preferences`, `preferred_employment` | Optional browser profile key, explanations for applied defaults and a soft evidence ordering preference. |
| `as_of` | UTC date frozen at intake for reproducible recency. |
| `intake` | Normalized requirements, open questions and model assumptions. |
| `clarification` | Chronological question-and-answer pairs for follow-up interpretation and notes. |
| `plan` | Validated title, variants, confirmed market, base window, employment and sample target. |
| `plan_approval` | Original plan, approved plan and field changes. |
| `retry` | Broadening counter used when unlocking variants and computing the analysis window. |
| `messages` | Current provider's tool conversation with bounded feedback and exact tool IDs. |
| `provider_index` | Model chosen for the current conversation. |
| `direct_search`, `job_provider`, `search_area`, `blocked_job_providers` | Tool planning fallback, current jobs provider and search scope, and providers unavailable for this run. |
| `calls` | Individual tool calls consumed in this pass, including invalid or cached attempts. |
| `searches` | Completed and failed query events, provider counts, pagination and errors. |
| `postings` | Normalized postings accumulated across successful calls. |
| `unique` | Retrieved postings after deduplication, used for counts and relevance checks. |
| `relevant` | In-scope evidence used in analysis, citations and report statistics. |
| `search_stopped` | Provider signal that further queries should stop. |
| `notes` | Search modifications and recoverable provider limitations. |
| `skill_batches`, `batch_results` | Prepared inputs and reduced worker results. |
| `skills`, `skills_fallback`, `skill_extraction` | Ordered extractions, fallback count and batch coverage audit. |
| `statistics` | Calculated demand, compensation and skill distributions. |
| `annual_salaries` | The normalized salary midpoint by source ID for auditability. |
| `report` | The completed Pydantic object for API retrieval and exports. |

The `InMemorySaver` holds checkpoints keyed by `thread_id`. Its serializer allows the TalentScope Pydantic objects used by the graph. LangGraph re-enters an interrupted node when it receives `Command(resume=...)`. The API checks the round or interrupt ID, validates the submission and claims capacity atomically. Rejected edits leave the same interrupt available. Search broadening loops to tool selection after approval has already run.

The graph gets a `SqliteStore` from the FastAPI lifespan. `SearchNodes.interpret()` reads the `("profiles", profile_id)` namespace after extracting the current request. Saving and clearing use the preferences API, and a run cannot write preferences. The browser sends its profile ID only when preference use is enabled. Saved currency, market and date fill unspecified fields. Work arrangement and employment preferences influence evidence order. Clearing the store affects subsequent runs. See [the deployment guide](deployment.md) for disk and restart behavior.

## Tool calls and model reliability

`SearchNodes._tool()` declares `search_jobs` with `@tool`, a Pydantic argument schema, and distinct message content and artifacts. `Models.tool_turn()` calls `bind_tools()` and requires the first search call on a provider. The model chooses the title and page. Only approved titles can be used, and page N requires a successful page N−1 with more results. The Adzuna tool gets geography and employment from the validated plan. Retries use the same provider query candidates with a wider local publication date window. On subsequent model turns the application returns counts, pagination hints and relevant candidate counts. It retains full normalized records in the checkpoint.

`Models.structured()` makes separate native schema requests for intake, planning, skills and brief assembly. It validates outputs against Pydantic and applies additional checks where a model could point to nonexistent evidence. Retryable failures and invalid outputs get bounded attempts with exponential backoff. Groq is tried if Gemini cannot complete an operation. If the tool model changes, a new conversation includes the query ledger to avoid mixing provider-specific messages or refetching successful pages. Both integrations use server-side credentials, configured timeouts and sanitized failure logs. Adzuna retries timeouts and transient failures, and respects short `Retry-After` intervals.

## Evidence and statistics

- `normalize()` in `app/services/adzuna.py` maps provider records to `JobPosting`. It cleans title and description, parses dates, records salary provenance and removes account credentials that can appear in redirect URL tracking parameters. `unique_postings()` uses Adzuna ID first, then a secondary fingerprint with company, title, location and snippet prefix. `relevant_postings()` checks planned titles, the requested market and visible criteria. The filter favors precision and can miss legitimate variants, especially for metro geography. `where` is fixed throughout a run.
- Each model input includes up to `BATCH_SIZE` snippets truncated to 700 characters. `BATCH_WORKERS` controls LangGraph concurrency, and a shared semaphore bounds model extraction across runs. The model cooldown lock protects the check and update of provider retry times when workers overlap. A malformed response can split once. Unavailable extraction uses a disclosed literal vocabulary. Skill frequency requires a matching quote, counts a normalized skill once per posting and uses all relevant postings as the denominator.
- Demand uses the number of unique relevant postings, monthly date buckets, last-14-day recency and employer frequencies. The largest single Adzuna result count is reported separately and can overlap other queries. Employer names are grouped after simple punctuation and case normalization.
- Employer-disclosed salary bounds are represented by their midpoint. Monthly salaries are multiplied by 12 and compatible hourly salaries by 2,080. The app uses one currency per run, excludes unknown periods and incompatible values, and counts estimates separately. Disclosure is numeric non-predicted pay divided by relevant postings. It can exceed the share of usable salaries. Percentiles use inclusive linear interpolation. One observation supports a sample median only. Five compatible observations are required for a recommended middle-50% band.
- Confidence is **High** with at least 20 supporting postings, at least 60% relevant coverage and the applicable consistency check. **Medium** needs at least five and 25% coverage. Smaller or less complete evidence is **Low**. The compensation insight requires Q3 at most twice Q1 for High confidence. A tied top-employer claim cannot be High. Skill coverage is the share of relevant snippets processed.
- The outlook uses **Hard to fill** as a high demand signal when at least 30 ads are recent, they make up at least half the dated ads, and at least five employers have multiple sampled ads. Below that threshold, at least 15 recent ads and three repeat advertisers support **Competitive**. At least 20 dated ads, at most 25% recent, and employer coverage of at least half the dated count support **Favourable**. Inconclusive samples use **Competitive** as a provisional planning baseline. These thresholds use employer-side activity, with candidate supply unknown.
- `MarketNodes.write_brief()` lets the model choose summary emphasis, insight order and job-description recommendations from known options. Python inserts all computed figures and evidence IDs. JSON and `render_markdown()` both use that validated report. A reference page can change or expire independently of the saved report.

## API and frontend

`Runs` in `app/api.py` stores status views and final reports in one process. A lock serializes competing resume and approval claims. FastAPI background tasks return HTTP 202 before advancing the graph. React polls stage and status, renders the two distinct forms and requests the two server-generated downloads. Provider credentials stay on the backend.

The production image serves the frontend and API from one worker. Idle run state expires, and restarts clear the checkpoint registry. A mounted SQLite volume preserves saved preferences. Posting relevance and skill extraction depend on available metadata and snippets. Candidate-side evidence is unavailable.

## Interview questions

**Where does each pause occur?** In `SearchNodes.clarify()` and `SearchNodes.approve_plan()`. Explain how `Runs.claim_resume()`, `Runs.claim_approval()` and `AgentRuntime.advance()` validate and resume the original checkpoint.

**How does parallel analysis preserve evidence order?** `MarketNodes.dispatch_batches()` emits a `Send` for each typed batch. The reducer accepts workers' independent outputs. `merge_batches()` indexes by posting ID and rebuilds the sequence from the original relevant postings before any statistics are calculated.

**What persists after restart?** The Store record belongs to a profile ID, while a graph checkpoint belongs to a thread ID. SQLite keeps approved preferences across process restarts on the same volume. Active pauses and reports live in memory.

**How can you prove the model controls the search?** The tool arguments come from the assistant's `AIMessage.tool_calls`. LangChain executes the tool only after validation, then sends a `ToolMessage` with that call's ID. The model can ask for a different title or page on its next turn.

**Why is the API's result count higher than the sample size?** It describes a query against Adzuna's index. We fetch bounded pages, deduplicate and filter titles and geography. Overlapping query counts cannot be summed.

**Why are percentiles sometimes blank?** A single compatible salary supports a median only. Missing or incompatible periods and currencies are excluded, and a recommendation needs five observations.

**What happens if a provider fails after a successful tool call?** The result remains in state. A fallback tool conversation starts with a ledger of completed searches, so successful requests are reused.

**What would you measure first with more time?** Precision and recall for role/location matching and quote-backed skill extraction against a labeled set, along with disclosure coverage and agreement with independent benchmarks.
