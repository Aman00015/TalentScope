import { ArrowUpRight, Building2, ChartNoAxesColumnIncreasing, CircleDollarSign, FileDown, FileText, ListChecks, MapPin, Target } from "lucide-react"
import { lazy, Suspense, useRef, useState, type ReactNode } from "react"

import { api } from "../api"
import type { Brief, JobProvider, SalaryBand } from "../types"
import { Button } from "./ui/button"

const FrequencyChart = lazy(() => import("./FrequencyChart"))
const jobProviders: Record<JobProvider, { name: string; url: string }> = {
  adzuna: { name: "The Adzuna API", url: "https://www.adzuna.co.uk/" },
  theirstack: { name: "TheirStack", url: "https://theirstack.com/" },
}
const money = (value: number, currency: string) => new Intl.NumberFormat(undefined, {
  style: "currency", currency, currencyDisplay: "narrowSymbol", maximumFractionDigits: 0,
}).format(value)

function middleRange(band: SalaryBand | null) {
  if (!band || band.p25 === null || band.p75 === null) return "Middle 50% unavailable"
  return `${money(band.p25, band.currency)}–${money(band.p75, band.currency)}`
}

function Metric({ icon, label, value, detail }: {
  icon: ReactNode; label: string; value: ReactNode; detail: string
}) {
  return <div className="panel metric"><span>{icon} {label}</span><strong>{value}</strong><p>{detail}</p></div>
}

export function BriefView({ brief, thread }: { brief: Brief; thread: string }) {
  const { run_notes: notes, statistics: stats, recommendations } = brief
  const pay = stats.compensation
  const remoteCountry = brief.remote_alternative_country
    ? new Intl.DisplayNames(["en"], { type: "region" }).of(brief.remote_alternative_country)
    : null
  const [selected, setSelected] = useState<string[] | null>(null)
  const [limit, setLimit] = useState(10)
  const [skillsKind, setSkillsKind] = useState<"technical" | "nontechnical">("technical")
  const evidence = useRef<HTMLElement>(null)
  const sources = selected ? brief.sources.filter((source) => selected.includes(source.id)) : brief.sources
  const attributions = brief.data_providers?.length
    ? brief.data_providers.map((provider) => jobProviders[provider])
    : [{ name: brief.attribution, url: brief.attribution_url }]
  const skillRows = stats.skills.filter((skill) => skill.kind === skillsKind)

  return (
    <div className="brief" id="market-brief">
      <section className="panel brief-header" aria-labelledby="brief-title">
        <div className="brief-heading">
          <div>
            <div className="brief-location"><MapPin size={15} /> {brief.location}{remoteCountry ? ` or remote within ${remoteCountry}` : ""} <span>·</span> {brief.as_of}</div>
            <h1 id="brief-title">{brief.role}</h1>
          </div>
          <div className="flex flex-wrap gap-2" aria-label="Download brief">
            <Button asChild variant="outline" size="small"><a href={api.exportUrl(thread, "json")}><FileDown /> JSON</a></Button>
            <Button asChild variant="outline" size="small"><a href={api.exportUrl(thread, "md")}><FileDown /> Markdown</a></Button>
          </div>
        </div>
        <p>{brief.summary.join(" ")}</p>
        <div className="outlook">
          <Target size={20} />
          <div><strong>{brief.outlook.classification}{brief.outlook.provisional ? " (provisional)" : ""}</strong><p>{brief.outlook.reason}</p></div>
        </div>
      </section>

      <section className="metric-grid" aria-label="Key market statistics">
        <Metric icon={<ChartNoAxesColumnIncreasing size={17} />} label="Relevant postings"
          value={notes.analysed.toLocaleString()} detail={`From ${notes.unique_retrieved.toLocaleString()} unique postings retrieved`} />
        <Metric icon={<CircleDollarSign size={17} />} label="Annual salary median"
          value={pay.band ? money(pay.band.median, pay.band.currency) : "Unavailable"}
          detail={pay.band ? `${middleRange(pay.band)} · ${pay.band.currency}` : "No comparable disclosed salaries"} />
        <Metric icon={<FileText size={17} />} label="Salary disclosure"
          value={pay.disclosure_percent === null ? "Unavailable" : `${pay.disclosure_percent}%`}
          detail={`${pay.disclosed} disclosed · ${pay.usable} usable`} />
      </section>

      <div className="brief-grid">
        <section className="panel content-panel" aria-labelledby="employers-title">
          <h2 id="employers-title"><Building2 size={18} /> Top hiring employers</h2>
          <p className="section-note">
            {stats.demand.dated ? `${stats.demand.recent} of ${stats.demand.dated} dated ads appeared in the last 14 days.` : "Posting dates are unavailable."}
          </p>
          {stats.demand.employers.length > 0
            ? <Suspense fallback={<p className="empty-note">Loading employer chart…</p>}><FrequencyChart rows={stats.demand.employers} color="#3668bd" /></Suspense>
            : <p className="empty-note">No named employers in the relevant postings.</p>}
        </section>

        <section className="panel content-panel" aria-labelledby="skills-title">
          <h2 id="skills-title"><ListChecks size={18} /> Most-requested skills</h2>
          <p className="section-note">Snippets analysed for {stats.skills_coverage} of {notes.analysed} relevant postings.</p>
          <div className="skill-switch" aria-label="Skill type">
            <Button size="small" variant={skillsKind === "technical" ? "outline" : "ghost"}
              aria-pressed={skillsKind === "technical"} onClick={() => setSkillsKind("technical")}>Technical</Button>
            <Button size="small" variant={skillsKind === "nontechnical" ? "outline" : "ghost"}
              aria-pressed={skillsKind === "nontechnical"} onClick={() => setSkillsKind("nontechnical")}>Nontechnical</Button>
          </div>
          {skillRows.length > 0
            ? <Suspense fallback={<p className="empty-note">Loading skill chart…</p>}><FrequencyChart rows={skillRows} color="#287d79" /></Suspense>
            : <p className="empty-note">No {skillsKind} skills were verified in the sampled snippets.</p>}
        </section>
      </div>

      <section className="panel content-panel" aria-labelledby="insights-title">
        <h2 id="insights-title">Market insights</h2>
        <div className="insight-list">
          {brief.insights.map((insight) => (
            <article key={insight.category}>
              <div><h3>{insight.title}</h3><span className={`confidence ${insight.confidence.toLowerCase()}`}>{insight.confidence} confidence</span></div>
              <p>{insight.description}</p>
              <button type="button" className="evidence-link" disabled={!insight.supporting_count} onClick={() => {
                setSelected(insight.posting_ids)
                setLimit(10)
                evidence.current?.scrollIntoView({ block: "start" })
                evidence.current?.focus({ preventScroll: true })
              }}>{insight.supporting_count} supporting postings {insight.supporting_count > 0 && <ArrowUpRight size={14} />}</button>
            </article>
          ))}
        </div>
      </section>

      <section className="panel content-panel recommendations" aria-labelledby="recommendations-title">
        <h2 id="recommendations-title">Hiring recommendations</h2>
        <dl>
          <div><dt>Suggested job title</dt><dd>{recommendations.title}</dd></div>
          <div><dt>Annual salary band</dt><dd>
            {recommendations.salary ? `${middleRange(recommendations.salary)} · ${recommendations.salary.currency}` : "Insufficient comparable disclosures"}
          </dd></div>
          <div><dt>Priority skills</dt><dd>
            {recommendations.priority_skills.length > 0
              ? recommendations.priority_skills.map((skill) => <span className="skill-chip" key={skill}>{skill}</span>)
              : "No verified skill recommendations"}
          </dd></div>
        </dl>
      </section>

      <section className="panel content-panel" id="evidence" ref={evidence} tabIndex={-1} aria-labelledby="evidence-title">
        <div className="evidence-heading">
          <div><h2 id="evidence-title">Supporting postings</h2><p className="section-note">
            {sources.length} {selected ? "supporting" : "relevant"} postings
            {attributions.map(({ name, url }) => <span key={url}> · <a href={url} target="_blank" rel="noreferrer">{name}</a></span>)}
          </p></div>
          {selected && <Button size="small" variant="outline" onClick={() => { setSelected(null); setLimit(10) }}>Show all postings</Button>}
        </div>
        {sources.length > 0 ? (
          <ul className="source-list">
            {sources.slice(0, limit).map((source) => (
              <li key={source.id}>
                <div>
                  {source.source_url ? <a href={source.source_url} target="_blank" rel="noreferrer">{source.title} <ArrowUpRight size={14} /></a> : <strong>{source.title}</strong>}
                  <p>{[source.company, source.location, source.published, source.work_modes?.join(", "),
                    attributions.length > 1 ? jobProviders[source.provider ?? "adzuna"].name : null,
                  ].filter(Boolean).join(" · ") || "Listing details unavailable"}</p>
                </div>
                <span className="source-id">#{source.id}</span>
              </li>
            ))}
          </ul>
        ) : <p className="empty-note">No postings matched the confirmed criteria.</p>}
        {sources.length > limit && <Button variant="outline" size="small" className="mt-4" onClick={() => setLimit(limit + 10)}>Show more postings</Button>}
      </section>

      <section className="panel content-panel" id="run-notes" aria-labelledby="notes-title">
        <h2 id="notes-title">Run notes</h2>
        <dl className="run-counts">
          <div><dt>Largest provider query count</dt><dd>{notes.api_reported_max?.toLocaleString() ?? "Unavailable"}</dd></div>
          <div><dt>Unique retrieved</dt><dd>{notes.unique_retrieved}</dd></div>
          <div><dt>Relevant analysed</dt><dd>{notes.analysed}</dd></div>
          <div><dt>Broadening retries</dt><dd>{notes.broadening_retries}</dd></div>
        </dl>
        <details open><summary>Assumptions and limitations</summary><ul>{[...notes.warnings, ...notes.assumptions].map((note) => <li key={note}>{note}</li>)}</ul></details>
        {!!notes.remembered_preferences?.length && <details open><summary>Saved preferences applied</summary>
          <ul>{notes.remembered_preferences.map((note) => <li key={note}>{note}</li>)}</ul>
        </details>}
        <details><summary>Clarifications</summary>
          <blockquote className="quoted-request">{brief.request}</blockquote>
          {notes.clarification.length ? <dl className="exchanges">
            {notes.clarification.flatMap(({ questions, answers }, round) => questions.map((question, index) => (
              <div key={`${round}-${index}`}><dt>{question}</dt><dd>{answers[index] || "Skipped"}</dd></div>
            )))}
          </dl> : <p>No clarification was needed.</p>}
        </details>
        {notes.plan_approval && <details><summary>Plan approval</summary><dl className="exchanges">
          {([["Original plan", notes.plan_approval.original], ["Approved plan", notes.plan_approval.approved]] as const)
            .map(([label, plan]) => <div key={label}><dt>{label}</dt>
              <dd>{plan.primary_title} · {plan.location} ({plan.country.toUpperCase()}) · {plan.max_days} days · {plan.target} target postings</dd>
              <dd>Alternative titles: {plan.variants.join(", ") || "None"}</dd>
              <dd>{plan.employment?.replaceAll("_", " ") ?? "Any employment type"} · {plan.work_mode ?? "Any work arrangement"}</dd>
            </div>)}
        </dl></details>}
        {notes.skill_extraction && <details><summary>Skill extraction</summary>
          <p>{notes.skill_extraction.processed_postings} of {notes.analysed} relevant postings processed
            in {notes.skill_extraction.batches} batches. Literal fallback covered {notes.skill_extraction.fallback_postings} postings.</p>
          {notes.skill_extraction.failed_batches.length > 0 &&
            <p>Batches using fallback: {notes.skill_extraction.failed_batches.join(", ")}.</p>}
          {notes.skill_extraction.unexpected_failures.length > 0 &&
            <p>Unexpected worker failures: {notes.skill_extraction.unexpected_failures.join(", ")}.</p>}
        </details>}
        <details><summary>Search activity</summary><ul>
          {notes.modifications.map((note) => <li key={note}>{note}</li>)}
          {notes.searches.map((search, index) => <li key={index}>
            {jobProviders[search.provider ?? "adzuna"].name}{search.area === "remote" ? " · nationwide remote" : ""} · {search.title}, page {search.page} · {search.error ?? `${search.returned} retrieved; API reported ${search.reported_count ?? "unavailable"}`}
          </li>)}
        </ul></details>
      </section>
    </div>
  )
}
