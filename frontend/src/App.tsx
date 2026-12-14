import { Activity, CircleAlert, FileText, Plus, Radar, Settings2 } from "lucide-react"
import { useEffect, useState } from "react"

import { api } from "./api"
import { BriefView } from "./components/BriefView"
import { PreferencesPanel } from "./components/PreferencesPanel"
import { ApprovalForm, ClarificationForm, RequestForm, RunningPanel, StageList } from "./components/RunFlow"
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
  const [profile, setProfile] = useState(() => localStorage.getItem("talentscope.profile"))
  const [preferencesEnabled, setPreferencesEnabled] = useState(() => localStorage.getItem("talentscope.preferences") === "on")
  const [showPreferences, setShowPreferences] = useState(false)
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

  function togglePreferences() {
    if (!profile) {
      const id = crypto.randomUUID()
      localStorage.setItem("talentscope.profile", id)
      setProfile(id)
    }
    setShowPreferences(!showPreferences)
  }

  function setPreferenceUse(enabled: boolean) {
    localStorage.setItem("talentscope.preferences", enabled ? "on" : "off")
    setPreferencesEnabled(enabled)
  }

  const currentError = error ?? run?.error
  const approvalError = status === "awaiting_plan_approval" ? error : null
  return (
    <div className="app-shell">
      <a href="#main" className="skip-link">Skip to content</a>
      <aside className="sidebar">
        <div className="brand"><span className="brand-icon"><Radar size={23} /></span><div>TalentScope<small>Market research</small></div></div>
        <nav aria-label="Workspace">
          <button className={!brief ? "nav-active" : ""} type="button" onClick={reset}
            disabled={busy || status === "running" || status === "awaiting_clarification" || status === "awaiting_plan_approval"}><Activity size={17} /> Research workspace</button>
          {brief && <a href="#market-brief" className="nav-active"><FileText size={17} /> Market brief</a>}
        </nav>
      </aside>

      <div className="workspace">
        <header className="topbar">
          <span>{brief ? "Markets / Brief" : "Markets / Research"}</span>
          <div className="topbar-actions">
            <Button size="small" variant="outline" aria-expanded={showPreferences} onClick={togglePreferences}><Settings2 /> Preferences</Button>
            {status && status !== "running" &&
              <Button size="small" variant="outline" disabled={busy} onClick={reset}><Plus /> New analysis</Button>}
          </div>
        </header>
        <main id="main" className="main-content">
          {!brief && <header className="page-heading">
            <h1>Talent market research</h1>
            <p>Turn a hiring request into a market brief backed by real job postings.</p>
          </header>}

          {currentError && !approvalError && <div className="error-banner" role="alert">
            <CircleAlert size={19} /><p>{currentError}</p>
            {error && (status === "running" || status === "completed") &&
              <Button size="small" variant="outline" onClick={() => { setError(null); setRetry(retry + 1) }}>Retry</Button>}
          </div>}

          {showPreferences && profile && <PreferencesPanel profile={profile} enabled={preferencesEnabled} onEnabled={setPreferenceUse} />}

          {brief && thread ? <BriefView brief={brief} thread={thread} /> :
            <div className="workspace-grid">
              <div>
                {!!run?.remembered_preferences?.length && <aside className="panel remembered-preferences" aria-label="Saved preferences applied">
                  <strong>Saved preferences applied</strong>
                  <ul>{run.remembered_preferences.map((note) => <li key={note}>{note}</li>)}</ul>
                </aside>}
                {(!run || status === "failed") && <RequestForm key={run?.thread_id ?? "new"} initial={run?.request} busy={busy}
                  onStart={(text) => void submit(() => api.start(text, preferencesEnabled ? profile ?? undefined : undefined))} />}
                {run && status === "running" && <RunningPanel run={run} />}
                {run?.clarification && status === "awaiting_clarification" && <ClarificationForm
                  key={`${run.thread_id}-${run.clarification.round}`} run={run} busy={busy}
                  onResume={(answers) => void submit(() => api.resume(run.thread_id, run.clarification!.round, answers))} />}
                {run?.approval && status === "awaiting_plan_approval" && <ApprovalForm
                  key={run.approval.interrupt_id} approval={run.approval} busy={busy} error={approvalError}
                  onApprove={(edits) => void submit(() => api.approve(run.thread_id, run.approval!.interrupt_id, edits))} />}
                {run && status === "completed" && !error && <p className="panel running-panel" role="status">Loading market brief…</p>}
              </div>
              <StageList run={run} />
            </div>}
        </main>
      </div>
    </div>
  )
}
