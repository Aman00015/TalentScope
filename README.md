# TalentScope

TalentScope turns a natural-language hiring request into a talent market brief backed by real job postings from Adzuna or TheirStack. It asks for clarification when the role or market is ambiguous, then reports sampled hiring activity, compensation, requested skills and a qualified hiring outlook. Every insight identifies the supporting postings and carries a confidence tag.

## Quick start

You need Python 3.12, [uv](https://docs.astral.sh/uv/getting-started/installation/), Node.js 20.19+ and npm. Run these commands from the directory containing this README.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv sync --locked
uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Set your own credentials in `.env` before starting a run. On macOS or Linux use `test -f .env || cp .env.example .env`. If `.env` already exists, edit it in place.

In a second terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open [http://localhost:5173](http://localhost:5173). Try **Data Analyst, Bangalore** for a clear request or **Engineer, Texas** for clarification. For the latter, answer with an engineering discipline and a Texas city or confirm statewide scope. The brief includes JSON and Markdown download links.

If asked to choose between a specific city and statewide coverage, an answer such as `only in Texas` confirms the statewide search.

For a role combining React and Node.js, TalentScope searches common full-stack titles and checks the requested stack against each posting's available title and description.

The CLI uses the same graph. An interrupted CLI run prompts for answers in the terminal.

```sh
uv run python main.py "Data Analyst, Bangalore" --out local-brief
uv run python main.py "Engineer, Texas"
```

## Configuration

| Variables | Purpose |
| --- | --- |
| `GOOGLE_API_KEY`, `GEMINI_MODEL` | Primary Gemini provider. The example uses the free-tier Gemini 3.1 Flash-Lite model. |
| `GROQ_API_KEY`, `GROQ_MODEL` | Fallback Groq provider. The example uses GPT-OSS 20B with local tools and native structured output. Configure at least one model provider for model-assisted analysis. |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Both are required to enable Adzuna. |
| `THEIRSTACK_API_KEY` | Enables the TheirStack Jobs API and structured workplace filters. |
| `LLM_TIMEOUT`, `LLM_ATTEMPTS`, `JOBS_TIMEOUT`, `JOBS_ATTEMPTS` | Per-request limits and bounded retries. |
| `MIN_POSTINGS`, `TARGET_POSTINGS`, `JOBS_PAGE_SIZE`, `TOOL_CALL_LIMIT`, `BATCH_SIZE` | Default minimum 20 and target 40. The default page size is 25, the per-pass call cap is six, and skill batches hold up to 16 snippets. |
| `CORS_ORIGINS` | Comma-separated origins for a browser served from a different origin. |

Provider availability and quota vary by account. The example models were verified against the live model APIs and through this application's actual requests. [Gemini models and pricing](https://ai.google.dev/gemini-api/docs/pricing) · [Groq GPT-OSS 20B](https://console.groq.com/docs/model/openai/gpt-oss-20b) · [Adzuna Search API](https://developer.adzuna.com/activedocs/)

Configure at least one jobs provider. To enable TheirStack, create an API key in your TheirStack account, set `THEIRSTACK_API_KEY` in the backend `.env`, and restart the backend. If both providers are configured, a request with a work arrangement starts with TheirStack. Other requests start with Adzuna. If the first search pass returns too few matches or cannot continue, the next pass can use the other provider. These passes share the existing tool-call and broadening limits. TheirStack consumes credits for returned records. [TheirStack API quickstart](https://theirstack.com/en/docs/api-reference/quickstart) · [Credits and metering](https://theirstack.com/en/docs/api-reference/credits-and-metering)

Vite proxies API requests to port 8765 in development and local preview. If you run the API on a different port, set `TALENTSCOPE_API_TARGET` in the frontend environment to its full origin, then restart Vite. For a separately served production build, serve the SPA and API on the same origin or set `VITE_API_BASE_URL` at build time and configure CORS on the API.

## Vercel Services

In Vercel, use the repository root as the Root Directory and select **Services** as the framework preset. Set your model and jobs provider credentials in the Vercel project's environment variables. The browser uses same-origin API URLs. The gateway receives `TALENTSCOPE_API_URL` from Vercel at runtime through its binding to FastAPI.

Run `vercel dev --local` from the repository root to start all services with local settings, or use `vercel dev` with a linked project. The Vite localhost proxy is disabled in this mode so `/api/runs` requests go through the gateway.

The backend stores run status, reports, and clarification checkpoints in process memory. A deployed run can disappear if Vercel restarts its instance or sends a follow-up request to another instance. Reliable production runs require shared, durable storage.

## API

| Endpoint | Behavior |
| --- | --- |
| `GET /health` | Server liveness and configured integrations. |
| `POST /api/runs` | Accepts `{"request":"Engineer, Texas"}`. Returns a run ID and HTTP 202. |
| `GET /api/runs/{thread_id}` | Actual graph stage and status. A paused run includes its current clarification questions and round. |
| `POST /api/runs/{thread_id}/resume` | Accepts `{"round":1,"answers":["Software engineering","Austin"]}` in question order. Accepts optional blanks when at least one answer is present. |
| `GET /api/runs/{thread_id}/result` | Returns a completed brief. Incomplete runs return HTTP 409. |
| `GET /api/runs/{thread_id}/export/{json|md}` | Downloads the completed brief. |

Run states are `running`, `awaiting_clarification`, `completed` and `failed`. Unknown UUIDs return 404, malformed inputs return 422, and out-of-sequence resumes return 409. The interactive OpenAPI page is at [http://127.0.0.1:8765/docs](http://127.0.0.1:8765/docs).

## Architecture and deliverables

- `app/agent/` holds the explicit StateGraph, typed state, HITL, tool loop and market nodes.
- `app/services/` handles job provider requests, normalization, relevance and deterministic statistics. `app/llm.py` configures model providers and retries.
- `app/api.py` runs the graph within FastAPI and exposes its status and reports. `frontend/` uses React, TypeScript, Vite, Tailwind, the shadcn/ui button primitive and Recharts.
- [Architecture](docs/architecture.md) · [Implementation guide](docs/implementation-guide.md) · [One-page technical write-up](docs/technical-write-up.md) · [Demo walkthrough script](docs/demo-walkthrough.md)
- [Live sample runs](samples/README.md) contain the two assessment briefs in both formats.

## Verification

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
cd frontend
npm run check
npm run lint
npm run build
```

Pytest uses deterministic provider and HTTP fixtures. It covers checkpoint isolation, vague replies, pagination and retry bounds, more than 200 postings, missing or incompatible salaries, tool evidence, provider fallback and API downloads. The live samples and browser walkthrough exercise real provider integrations separately.

## Known limitations

- Run views and checkpoints are process-local. Run one worker for this evaluation app. Restarting the backend drops active runs and exports. There is no login or persistent report store.
- Search counts may overlap across providers and are reported separately from normalized and relevant postings. Provider ranking, location metadata and truncated descriptions limit representativeness. Searches can miss equivalent titles or job details.
- During a model outage, the agent handles explicit role-and-market requests, asks about details it cannot resolve and searches with approved titles and pages. It matches a limited skill vocabulary to literal posting text and records that fallback in the run notes.
- Salary statistics use comparable employer-disclosed ranges. Undetermined periods, conflicting currency, one-sided ranges, invalid bounds and hourly part-time figures are excluded. Estimates are counted separately. A recommended band requires at least five usable records.
- Hiring outlook reflects employer posting activity. Sparse or inconclusive evidence uses a provisional Competitive baseline. Candidate supply, applicant competition and time-to-hire are outside the data.
- Use the Adzuna API under its evaluation and attribution terms. [Adzuna API terms](https://developer.adzuna.com/docs/terms_of_service)
