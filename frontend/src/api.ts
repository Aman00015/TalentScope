import type { Brief, PlanEdits, Preferences, Run } from "./types"

const base = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "")

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(base + path, init)
  } catch (error) {
    if (init?.signal?.aborted) throw error
    throw new Error("Could not reach TalentScope. Check your connection and try again.")
  }
  if (!response.ok) {
    if (path === "/api/runs" && response.status === 404) {
      throw new Error("The TalentScope API route is unavailable. Check the frontend and backend routing.")
    }
    const error: { detail?: unknown } | null = await response.json().catch(() => null)
    const detail = error?.detail
    if (Array.isArray(detail)) {
      const issues = detail as { loc: (string | number)[]; msg: string }[]
      throw new Error(issues.map(({ loc, msg }) => `${loc.slice(1).join(" · ").replaceAll("_", " ")} · ${msg}`).join(" "))
    }
    throw new Error(typeof detail === "string" ? detail : `The request failed (HTTP ${response.status}).`)
  }
  return (response.status === 204 ? undefined : await response.json()) as T
}

function send<T>(path: string, body: object, method = "POST", profile?: string) {
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json", ...profileHeader(profile) },
    body: JSON.stringify(body),
  })
}

function profileHeader(profile?: string): Record<string, string> {
  return profile ? { "X-TalentScope-Profile": profile } : {}
}

export const api = {
  start: (text: string, profile?: string) => send<Run>("/api/runs", { request: text }, "POST", profile),
  status: (id: string, signal?: AbortSignal) => request<Run>(`/api/runs/${id}`, { signal }),
  resume: (id: string, round: number, answers: string[]) =>
    send<Run>(`/api/runs/${id}/resume`, { round, answers }),
  approve: (id: string, interruptId: string, edits: PlanEdits) =>
    send<Run>(`/api/runs/${id}/approve`, { interrupt_id: interruptId, edits }),
  preferences: (profile: string, signal?: AbortSignal) =>
    request<Preferences>("/api/preferences", { headers: profileHeader(profile), signal }),
  savePreferences: (profile: string, preferences: Preferences) =>
    send<Preferences>("/api/preferences", preferences, "PUT", profile),
  clearPreferences: (profile: string) =>
    request<void>("/api/preferences", { method: "DELETE", headers: profileHeader(profile) }),
  result: (id: string, signal?: AbortSignal) => request<Brief>(`/api/runs/${id}/result`, { signal }),
  exportUrl: (id: string, format: "json" | "md") => `${base}/api/runs/${id}/export/${format}`,
}
