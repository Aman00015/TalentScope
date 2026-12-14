# TalentScope

TalentScope turns a hiring request into an evidence-backed market brief using live Adzuna or TheirStack postings. It clarifies ambiguous requests, asks the user to approve the search plan, and reports sampled demand, compensation, skills and hiring outlook. Every insight links to its supporting postings.

## Quick start

Use Python 3.12, [uv](https://docs.astral.sh/uv/getting-started/installation/), Node.js 20.19+ and npm. From the repository root, copy `.env.example` to `.env` if needed and add backend credentials.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv sync --locked
uv run uvicorn app.main:app --host 127.0.0.1 --port 8765 --workers 1
```

In a second terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open [http://localhost:5173](http://localhost:5173). **Data Analyst, Bangalore** goes directly to plan approval. **Engineer, Texas** asks for a discipline and city or statewide scope before showing the plan. For a statewide search, answer `only in Texas` when asked about the geographic scope.

Review the confirmed market and filters. You can edit the equivalent search titles, initial date window and target before choosing **Approve and continue**. Start a fresh request to revise the confirmed role, seniority, market, required employment or required work arrangement. The search can broaden its initial date window and unlock more approved titles twice. The completed brief has JSON and Markdown downloads.

The CLI runs the same graph and prompts for clarification and plan approval.

```sh
uv run python main.py "Data Analyst, Bangalore" --out local-brief
uv run python main.py "Engineer, Texas"
```

## Preferences

In **Preferences**, enter any defaults you want to keep and select **Save and use preferences**. Currency and date window fill unspecified values. The first saved market can fill a missing location, while employment and work arrangement preferences rank known matches. Explicit requests and clarification answers take precedence. Each run shows the saved defaults it used.

The browser keeps an opaque local profile ID. Uncheck **Use saved preferences in new runs** to opt out, or select **Clear saved preferences** to delete that profile's saved values. Settings persist in SQLite across server restarts when the database file persists. Use another browser profile for a separate set of defaults. Access depends on possession of the browser's profile ID. TalentScope has no account login or cross-device identity.

## Configuration

| Variables | Purpose |
| --- | --- |
| `GOOGLE_API_KEY`, `GEMINI_MODEL` | Gemini primary model. |
| `GROQ_API_KEY`, `GROQ_MODEL` | Groq fallback for model operations. |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Both enable Adzuna. |
| `THEIRSTACK_API_KEY` | Enables TheirStack and its structured workplace filters. |
| `LLM_TIMEOUT`, `LLM_ATTEMPTS`, `JOBS_TIMEOUT`, `JOBS_ATTEMPTS` | Provider timeouts and retry limits. |
| `MIN_POSTINGS`, `TARGET_POSTINGS`, `JOBS_PAGE_SIZE`, `TOOL_CALL_LIMIT` | Default minimum 20, target 40, page size 25 and six tool calls per search pass. |
| `BATCH_SIZE`, `BATCH_WORKERS` | Up to 16 snippets per batch and two workers by default. Set one worker for sequential execution. |
| `MEMORY_PATH` | SQLite preference file. The default is `.talentscope/preferences.sqlite3`. |
| `FRONTEND_DIST`, `CORS_ORIGINS` | Built frontend directory and comma-separated browser origins. An empty origins value is suitable for same-origin deployment. |
| `MAX_REQUEST_BYTES`, `RUN_STARTS_PER_IP_HOUR`, `RUN_STARTS_PER_HOUR`, `MAX_ACTIVE_RUNS`, `RUN_TTL_SECONDS` | Request, quota and run retention limits. |

Configure at least one jobs provider. When both are available, a required work arrangement starts with TheirStack. Other requests start with Adzuna. A subsequent search pass can switch providers if the sample is thin or the first provider cannot continue. TheirStack charges credits for returned records. [Adzuna API](https://developer.adzuna.com/activedocs/) · [TheirStack API](https://theirstack.com/en/docs/api-reference/quickstart)

Vite proxies API requests to port 8765 in development. Set `TALENTSCOPE_API_TARGET` if you change the backend port. The Docker build serves both the compiled UI and API from the same origin. Keep provider secrets in the backend environment.

## Deployment

Build and run the production image locally:

```sh
docker build -t talentscope .
docker volume create talentscope-data
docker run --rm -p 127.0.0.1:8080:8080 --env-file .env -e MEMORY_PATH=/data/preferences.sqlite3 -v talentscope-data:/data talentscope
```

Open [http://localhost:8080](http://localhost:8080). For Railway, connect the repository, use one replica, attach a volume at `/data`, add provider secrets, and generate a public domain. The [deployment steps and smoke checklist](docs/deployment.md) cover health checks, limits and restart behavior. The legacy Vercel Services setup can lose a run between requests because its FastAPI process and writable filesystem are ephemeral. [Vercel Functions runtimes](https://vercel.com/docs/functions/runtimes)

## API

| Endpoint | Behavior |
| --- | --- |
| `GET /health` | Liveness and configured integrations. |
| `POST /api/runs` | Starts a run with `{"request":"Engineer, Texas"}` and returns HTTP 202. |
| `GET /api/runs/{thread_id}` | Current stage, pending clarification or approval, and any applied preferences. |
| `POST /api/runs/{thread_id}/resume` | Resumes the specified clarification round with `{"round":1,"answers":["Software engineering","Austin"]}`. |
| `POST /api/runs/{thread_id}/approve` | Accepts the current `interrupt_id` and optional `edits` with `primary_title`, `variants`, `max_days` or `target`. |
| `GET /api/runs/{thread_id}/result` | Returns the completed brief. |
| `GET /api/runs/{thread_id}/export/{json\|md}` | Downloads the completed report. |
| `GET /api/preferences` | Reads saved defaults for `X-TalentScope-Profile`, a locally generated UUIDv4. |
| `PUT /api/preferences` | Explicitly saves the supplied defaults for that profile. |
| `DELETE /api/preferences` | Clears the profile’s saved defaults. |

Send the profile header when starting a run to opt in. Run statuses are `running`, `awaiting_clarification`, `awaiting_plan_approval`, `completed` and `failed`. The API returns 404 for unknown or expired runs, 409 for stale resumes or unavailable results, 413 for oversized bodies, 422 for invalid inputs and 429 when capacity or rate limits are reached. See the local [OpenAPI page](http://127.0.0.1:8765/docs).

## Verification and deliverables

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pytest -q -s tests/test_batches.py -k overlap
cd frontend
npm run check
npm run lint
npm run build
```

- [Architecture](docs/architecture.md) · [Implementation and interview guide](docs/implementation-guide.md) · [Technical write-up](docs/technical-write-up.md)
- [Live sample briefs](samples/README.md) · [Demo walkthrough](docs/demo-walkthrough.md) · [Assessment checklist and verification](docs/assessment-checklist.md)

## Known limitations

- One backend worker owns in-memory checkpoints, run status and exports. Restarts and deployments end those runs. Idle pauses and completed runs expire after an hour by default. Profile preferences are stored separately.
- Search results represent the sampled ads returned and verified by the application. Provider ranking, overlapping searches, truncated descriptions and sparse metadata can limit coverage.
- Salary figures use comparable employer-disclosed ranges. Unknown pay periods, incompatible currencies and unreliable bounds are excluded. The app cannot convert currencies. A recommended band needs five usable records.
- The outlook describes employer posting activity. Candidate supply and time-to-hire are unavailable. Sparse samples use a provisional Competitive baseline.
- Provider quota or malformed output can trigger literal skill extraction. The report identifies affected batches and coverage. [Adzuna API terms](https://developer.adzuna.com/docs/terms_of_service)
