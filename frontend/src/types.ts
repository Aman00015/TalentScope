export type Stage = "intake" | "planning" | "collecting" | "analysis" | "report"

export interface Exchange {
  questions: string[]
  answers: string[]
}

export interface Run {
  thread_id: string
  request: string
  status: "running" | "awaiting_clarification" | "completed" | "failed"
  stage: Stage
  clarification: { round: number; questions: string[] } | null
  clarification_history: Exchange[]
  error: string | null
}

export interface Frequency {
  name: string
  count: number
  percent: number
  posting_ids: string[]
  kind: "technical" | "nontechnical" | null
}

export interface SalaryBand {
  currency: string
  period: "annual"
  median: number
  p25: number | null
  p75: number | null
}

export type JobProvider = "adzuna" | "theirstack"

interface Search {
  provider?: JobProvider
  area?: "market" | "remote"
  title: string
  page: number
  days: number
  reported_count: number | null
  returned: number
  normalized: number
  has_more: boolean
  error: string | null
}

export interface Brief {
  request: string
  role: string
  location: string
  remote_alternative_country?: string | null
  as_of: string
  attribution: string
  attribution_url: string
  data_providers?: JobProvider[]
  summary: [string, string]
  insights: {
    category: string
    title: string
    description: string
    confidence: "High" | "Medium" | "Low"
    supporting_count: number
    posting_ids: string[]
  }[]
  outlook: { classification: "Favourable" | "Competitive" | "Hard to fill"; reason: string; provisional?: boolean }
  recommendations: { title: string; salary: SalaryBand | null; priority_skills: string[] }
  statistics: {
    demand: {
      dated: number
      recent: number
      date_distribution: Record<string, number>
      employers: Frequency[]
      known_employer: number
    }
    compensation: {
      disclosed: number
      disclosure_percent: number | null
      provider_estimated: number
      unknown_provenance: number
      usable: number
      excluded_disclosed: number
      band: SalaryBand | null
      posting_ids: string[]
    }
    skills: Frequency[]
    skills_coverage: number
  }
  run_notes: {
    clarification: Exchange[]
    searches: Search[]
    modifications: string[]
    assumptions: string[]
    warnings: string[]
    unique_retrieved: number
    analysed: number
    work_mode_unverified?: number | null
    preferred_work_mode?: "remote" | "hybrid" | "on-site" | null
    preferred_work_mode_confirmed?: number | null
    api_reported_max: number | null
    broadening_retries: number
  }
  sources: {
    id: string
    provider?: JobProvider
    title: string
    company: string | null
    location: string | null
    published: string | null
    source_url: string | null
    annual_disclosed_salary: number | null
    work_modes?: string[]
  }[]
}
