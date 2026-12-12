import { Activity, ArrowUpRight, CircleAlert, FileText, Plus, Radar } from "lucide-react"
import { useEffect, useState } from "react"

import { api } from "./api"
import { BriefView } from "./components/BriefView"
import { ClarificationForm, RequestForm, RunningPanel, StageList } from "./components/RunFlow"
import { Button } from "./components/ui/button"
import type { Brief, Run } from "./types"

function message(error: unknown) {
  return error instanceof Error ? error.message : "An unexpected error occurred."
}

export function App() {
  const [run, setRun] = useState<Run | null>(null)
  const [brief, setBrief] = useState<Brief | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState(0)
  const thread = run?.thread_id
  const status = run?.status

  useEffect(() => {
    if (!thread || status !== "running") return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function poll() {
      try {
        const next = await api.status(thread!, controller.signal)
        if (controller.signal.aborted) return
        setRun(next)
        if (next.status === "running") timer = setTimeout(poll, 1_250)
      } catch (failure) {
        if (!controller.signal.aborted) setError(message(failure))
      }
    }
    timer = setTimeout(poll, 350)
    return () => { controller.abort(); clearTimeout(timer) }
  }, [thread, status, retry])

  useEffect(() => {
    if (!thread || status !== "completed") return
    const controller = new AbortController()
    api.result(thread, controller.signal).then(setBrief).catch((failure: unknown) => {
      if (!controller.signal.aborted) setError(message(failure))
    })
    return () => controller.abort()
  }, [thread, status, retry])

  async function submit(action: () => Promise<Run>) {
    setBusy(true)
    setError(null)
    try {
      setRun(await action())
    } catch (failure) {
      setError(message(failure))
    } finally {
      setBusy(false)
    }
  }

  function reset() {
    setRun(null)
    setError(null)
    setBrief(null)
    window.scrollTo({ top: 0 })
  }

  const currentError = error ?? run?.error
  return (
    <div className="app-shell">
      <a href="#main" className="skip-link">Skip to content</a>
      <aside className="sidebar">
        <div className="brand"><span className="brand-icon"><Radar size={23} /></span><div>TalentScope<small>Market research</small></div></div>
        <nav aria-label="Workspace">
          <button className={!brief ? "nav-active" : ""} type="button" onClick={reset}
            disabled={busy || status === "running" || status === "awaiting_clarification"}><Activity size={17} /> Research workspace</button>
          {brief && <a href="#market-brief" className="nav-active"><FileText size={17} /> Market brief</a>}
        </nav>
        <a className="sidebar-source" href="https://www.adzuna.co.uk/" target="_blank" rel="noreferrer">
          Data from the Adzuna API <ArrowUpRight size={14} />
        </a>
      </aside>

      <div className="workspace">
        <header className="topbar">
          <span>{brief ? "Markets / Brief" : "Markets / Research"}</span>
          {(status === "completed" || status === "failed") &&
            <Button size="small" variant="outline" onClick={reset}><Plus /> New analysis</Button>}
        </header>
        <main id="main" className="main-content">
          {!brief && <header className="page-heading">
            <h1>Talent market research</h1>
            <p>Turn a hiring request into a market brief backed by real job postings.</p>
          </header>}

          {currentError && <div className="error-banner" role="alert">
            <CircleAlert size={19} /><p>{currentError}</p>
            {error && (status === "running" || status === "completed") &&
              <Button size="small" variant="outline" onClick={() => { setError(null); setRetry(retry + 1) }}>Retry</Button>}
          </div>}

          {brief && thread ? <BriefView brief={brief} thread={thread} /> :
            <div className="workspace-grid">
              <div>
                {(!run || status === "failed") && <RequestForm key={run?.thread_id ?? "new"} initial={run?.request} busy={busy}
                  onStart={(text) => void submit(() => api.start(text))} />}
                {run && status === "running" && <RunningPanel run={run} />}
                {run?.clarification && status === "awaiting_clarification" && <ClarificationForm
                  key={`${run.thread_id}-${run.clarification.round}`} run={run} busy={busy}
                  onResume={(answers) => void submit(() => api.resume(run.thread_id, run.clarification!.round, answers))} />}
                {run && status === "completed" && !error && <p className="panel running-panel" role="status">Loading market brief…</p>}
              </div>
              <StageList run={run} />
            </div>}
        </main>
      </div>
    </div>
  )
}
