import type { Brief, Run } from "./types"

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
      throw new Error("The configured server does not expose the TalentScope API. Check that the backend is running and the frontend points to its port.")
    }
    const error: { detail?: unknown } | null = await response.json().catch(() => null)
    const detail = error?.detail
    throw new Error(typeof detail === "string" ? detail : `The request failed (HTTP ${response.status}).`)
  }
  return await response.json() as T
}

function post<T>(path: string, body: object) {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
}

export const api = {
  start: (text: string) => post<Run>("/api/runs", { request: text }),
  status: (id: string, signal?: AbortSignal) => request<Run>(`/api/runs/${id}`, { signal }),
  resume: (id: string, round: number, answers: string[]) =>
    post<Run>(`/api/runs/${id}/resume`, { round, answers }),
  result: (id: string, signal?: AbortSignal) => request<Brief>(`/api/runs/${id}/result`, { signal }),
  exportUrl: (id: string, format: "json" | "md") => `${base}/api/runs/${id}/export/${format}`,
}
