# Deployment

TalentScope runs as one Docker service. The image builds React with Node and installs the locked Python dependencies. FastAPI serves the compiled UI and API on the same origin. Railway injects `PORT`. The image starts one Uvicorn worker, and `railway.toml` checks `/health`. [Railway Dockerfiles](https://docs.railway.com/builds/dockerfiles) · [Railway health checks](https://docs.railway.com/deployments/healthchecks)

## Railway setup

1. Sign in to Railway and create a service from the TalentScope repository after publishing the revision that contains the Dockerfile.
2. Attach a volume at `/data`. Use `MEMORY_PATH=/data/preferences.sqlite3` and one replica. Confirm your workspace allows outbound requests to the model and jobs providers. The Free plan's compute and volume usage are subject to the workspace's limits. [Railway volumes](https://docs.railway.com/volumes) · [Railway Free plan](https://docs.railway.com/pricing/free-plan)
3. Set Gemini and/or Groq credentials as private service variables. Add either Adzuna's two credentials or a TheirStack key. Keep `VITE_API_BASE_URL` unset so the browser uses the deployment's own origin.
4. Generate a public HTTPS domain. Check that `GET /health` succeeds and lists the configured providers. Keep the service awake during the demo if the plan permits.

The prior Vercel Services configuration uses separate services and a gateway. Independent FastAPI function instances can lose a paused graph thread, and Vercel's writable scratch storage is ephemeral. [Vercel Functions runtimes](https://vercel.com/docs/functions/runtimes)

## Run and quota limits

A request body can be at most 16 KiB by default, including streamed writes. The backend admits 12 starts per peer per hour and 40 in total, with three active runs at a time. Pauses release capacity. Approval or clarification claims an active slot before starting a background task. Preference writes have a separate hourly limit. Provider timeouts, tool budgets and bounded extraction workers limit an individual run.

Uvicorn uses the connection peer unless forward headers arrive through trusted proxy addresses. Only configure `FORWARDED_ALLOW_IPS` for known trusted proxies. Callers behind a proxy can share a peer budget. The global limit applies in either case. Run IDs are opaque and should be shared only with the intended reviewer. Preferences use a local browser profile ID. [Uvicorn proxy settings](https://uvicorn.dev/settings/)

Inactive runs and completed exports expire after one hour by default. Restarts clear every run checkpoint and report. Preferences persist on the mounted volume and can be cleared from the browser. Clearing browser storage also removes access to that profile.

## Public verification checklist

- Load the homepage over HTTPS, confirm its assets render, and check `/health`.
- Start **Data Analyst, Bangalore**, edit and approve the plan, and verify the edit in Run notes. Download both report formats.
- Start **Engineer, Texas**, clarify software engineering and Austin, then approve the plan. Verify that the original thread completes with real postings and a rendered report.
- Save INR, start a new run and verify the preference notice. Try an explicit USD request, a separate browser profile and **Clear saved preferences**.
- Save a preference and restart the service. Verify the same profile still reads it and an old run ID returns 404.

The image and SQLite persistence across container replacement were verified on local Docker. Public verification requires a hosted service with access to the deployment revision.
