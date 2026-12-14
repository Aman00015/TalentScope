import { Settings2 } from "lucide-react"
import { useEffect, useState } from "react"

import { api } from "../api"
import type { Employment, Preferences, WorkMode } from "../types"
import { Button } from "./ui/button"

const empty: Preferences = {
  currency: null, employment: null, work_mode: null, search_days: null, markets: [],
}

export function PreferencesPanel({ profile, enabled, onEnabled }: {
  profile: string; enabled: boolean; onEnabled: (enabled: boolean) => void
}) {
  const [values, setValues] = useState(empty)
  const [markets, setMarkets] = useState("")
  const [busy, setBusy] = useState(true)
  const [ready, setReady] = useState(false)
  const [error, setError] = useState("")
  const [status, setStatus] = useState("")

  useEffect(() => {
    const controller = new AbortController()
    api.preferences(profile, controller.signal).then((saved) => {
      setValues(saved)
      setMarkets(saved.markets.join("\n"))
      setReady(true)
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message)
    }).finally(() => {
      if (!controller.signal.aborted) setBusy(false)
    })
    return () => controller.abort()
  }, [profile])

  async function save(clear = false) {
    setBusy(true)
    setStatus("")
    setError("")
    try {
      let saved = empty
      if (clear) {
        await api.clearPreferences(profile)
      } else {
        saved = await api.savePreferences(profile, {
          ...values,
          markets: markets.split("\n").map((line) => line.trim()).filter(Boolean),
        })
        onEnabled(true)
      }
      setValues(saved)
      setMarkets(saved.markets.join("\n"))
      setStatus(clear ? "Saved preferences cleared." : "Preferences saved and enabled.")
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not update preferences.")
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel request-panel preferences-panel" aria-labelledby="preferences-title">
      <div className="panel-header">
        <span className="section-icon"><Settings2 size={20} /></span>
        <div><h2 id="preferences-title">Research preferences</h2>
          <p>Saved to this browser’s local profile. New requests can override any default.</p></div>
      </div>
      <form onSubmit={(event) => { event.preventDefault(); void save() }}>
        <label className="preferences-opt-in">
          <input type="checkbox" checked={enabled} onChange={(event) => onEnabled(event.target.checked)} />
          Use saved preferences in new runs
        </label>
        {busy && !ready && <p className="field-hint" role="status">Loading preferences…</p>}
        {ready && <fieldset disabled={busy}>
          <div className="plan-fields">
            <div className="answer-field"><label htmlFor="pref-currency">Preferred currency</label>
              <input id="pref-currency" placeholder="e.g. INR" maxLength={3} pattern="[A-Za-z]{3}" value={values.currency ?? ""}
                onChange={(event) => setValues({ ...values, currency: event.target.value.toUpperCase() || null })} /></div>
            <div className="answer-field"><label htmlFor="pref-days">Initial date window (days)</label>
              <input id="pref-days" type="number" min={7} max={90} value={values.search_days ?? ""}
                onChange={(event) => setValues({ ...values, search_days: event.target.value ? Number(event.target.value) : null })} /></div>
            <div className="answer-field"><label htmlFor="pref-employment">Preferred employment type</label>
              <select id="pref-employment" value={values.employment ?? ""}
                onChange={(event) => setValues({ ...values, employment: event.target.value as Employment || null })}>
                <option value="">No preference</option><option value="full_time">Full-time</option>
                <option value="part_time">Part-time</option><option value="permanent">Permanent</option><option value="contract">Contract</option>
              </select></div>
            <div className="answer-field"><label htmlFor="pref-mode">Preferred work arrangement</label>
              <select id="pref-mode" value={values.work_mode ?? ""}
                onChange={(event) => setValues({ ...values, work_mode: event.target.value as WorkMode || null })}>
                <option value="">No preference</option><option value="remote">Remote</option>
                <option value="hybrid">Hybrid</option><option value="on-site">On-site</option>
              </select></div>
          </div>
          <div className="answer-field"><label htmlFor="pref-markets">Preferred markets</label>
            <textarea id="pref-markets" rows={2} placeholder={"Bangalore\nLondon"} value={markets} aria-describedby="pref-market-hint"
              onChange={(event) => setMarkets(event.target.value)} />
            <p id="pref-market-hint" className="field-hint">Add up to five markets, one per line. The first fills a missing location.</p>
          </div>
        </fieldset>}
        {error && <p className="field-hint text-red-700" role="alert">{error}</p>}
        {status && <p className="field-hint" role="status">{status}</p>}
        <div className="form-actions">
          <Button type="button" variant="outline" disabled={busy} onClick={() => void save(true)}>Clear saved preferences</Button>
          <Button type="submit" disabled={busy || !ready}>Save and use preferences</Button>
        </div>
      </form>
    </section>
  )
}
