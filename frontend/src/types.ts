export type Stage = "intake" | "planning" | "collecting" | "analysis" | "report"

export interface Exchange {
  questions: string[]
  answers: string[]
}

export type Employment = "full_time" | "part_time" | "permanent" | "contract"
export type WorkMode = "remote" | "hybrid" | "on-site"

export interface Preferences {
  currency: string | null
  employment: Employment | null
  work_mode: WorkMode | null
  markets: string[]
  search_days: number | null
}

export interface PlanEdits {
  primary_title: string
  variants: string[]
  max_days: number
  target: number
}

export interface SearchPlan extends PlanEdits {
  location: string
  country: string
  scope: "local" | "region" | "country"
  employment: Employment | null
  work_mode: WorkMode | null
  remote_alternative: boolean
}

export interface ApprovalPrompt {
  interrupt_id: string
  plan: SearchPlan
  min_target: number
  max_target: number
  preferred_work_mode: WorkMode | null
}

export interface Run {
  thread_id: string
  request: string
  status: "running" | "awaiting_clarification" | "awaiting_plan_approval" | "completed" | "failed"
  stage: Stage
  clarification: { round: number; questions: string[] } | null
  approval: ApprovalPrompt | null
  clarification_history: Exchange[]
  remembered_preferences: string[]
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
    remembered_preferences?: string[]
    plan_approval?: { original: SearchPlan; approved: SearchPlan; modifications: string[] } | null
    skill_extraction?: {
      batches: number
      failed_batches: number[]
      unexpected_failures: number[]
      fallback_postings: number
      processed_postings: number
    } | null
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
