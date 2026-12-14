import { ArrowRight, Check, CircleHelp, ClipboardList, FileText, ListFilter, LoaderCircle, Search, TextSearch } from "lucide-react"
import { useState, type FormEvent } from "react"

import type { ApprovalPrompt, PlanEdits, Run, Stage } from "../types"
import { Button } from "./ui/button"

const examples = ["Data Analyst, Bangalore", "Senior Backend Engineer, London", "Engineer, Texas"]

const stages = [
  { id: "intake", label: "Understand request", icon: TextSearch },
  { id: "planning", label: "Plan search", icon: ClipboardList },
  { id: "collecting", label: "Collect postings", icon: Search },
  { id: "analysis", label: "Analyse evidence", icon: ListFilter },
  { id: "report", label: "Generate brief", icon: FileText },
] satisfies { id: Stage; label: string; icon: typeof Search }[]

export function StageList({ run }: { run: Run | null }) {
  const current = run ? stages.findIndex(({ id }) => id === run.stage) : -1
  return (
    <section className="panel workflow" aria-labelledby="workflow-title">
      <h2 id="workflow-title">Research workflow</h2>
      <ol>
        {stages.map(({ id, label, icon: Icon }, index) => {
          const done = run?.status === "completed" || index < current
          const active = index === current && !done
          return (
            <li key={id} className={active ? "active-stage" : ""} aria-current={active ? "step" : undefined}>
              <span className={`stage-icon ${done ? "stage-done" : ""}`}>
                {done ? <Check size={17} /> : <Icon size={17} />}
              </span>
              <span>{label}</span>
              {active && run?.status === "running" && <LoaderCircle size={15} className="ml-auto animate-spin" aria-label="Running" />}
              {active && run?.status === "awaiting_clarification" && <span className="ml-auto text-xs">Paused</span>}
              {active && run?.status === "awaiting_plan_approval" && <span className="ml-auto text-xs">Approval needed</span>}
              {active && run?.status === "failed" && <span className="ml-auto text-xs text-red-700">Failed</span>}
            </li>
          )
        })}
      </ol>
    </section>
  )
}

export function RequestForm({ onStart, busy, initial = "" }: {
  onStart: (request: string) => void; busy: boolean; initial?: string
}) {
  const [request, setRequest] = useState(initial)
  function submit(event: FormEvent) {
    event.preventDefault()
    if (request.trim().length >= 3) onStart(request.trim())
  }
  return (
    <section className="panel request-panel" aria-labelledby="request-title">
      <div className="panel-header">
        <span className="section-icon"><ClipboardList size={20} /></span>
        <div><h2 id="request-title">Hiring request</h2><p>Start with the role and where you want to hire.</p></div>
      </div>
      <form onSubmit={submit}>
        <label htmlFor="hiring-request">What role are you hiring for?</label>
        <textarea
          id="hiring-request"
          placeholder="e.g. Senior Backend Engineer in London. Hybrid, full-time, with Python experience."
          value={request}
          onChange={(event) => setRequest(event.target.value)}
          minLength={3}
          maxLength={2000}
          required
          aria-describedby="request-hint"
        />
        <p id="request-hint" className="field-hint">Add seniority, work arrangement or must-have skills if you know them.</p>
        <div className="examples">
          <p>Try an example</p>
          <div className="flex flex-wrap gap-2">
            {examples.map((example) => (
              <button key={example} type="button" onClick={() => setRequest(example)} className="example-chip">
                {example}
              </button>
            ))}
          </div>
        </div>
        <div className="form-actions">
          <Button type="submit" disabled={request.trim().length < 3 || busy}>
            {busy && <LoaderCircle className="animate-spin" />}
            {busy ? "Starting run…" : "Analyse market"}
            {!busy && <ArrowRight />}
          </Button>
        </div>
      </form>
    </section>
  )
}

export function ClarificationForm({ run, busy, onResume }: {
  run: Run; busy: boolean; onResume: (answers: string[]) => void
}) {
  const questions = run.clarification?.questions ?? []
  const [answers, setAnswers] = useState(() => questions.map(() => ""))
  return (
    <section className="panel request-panel" aria-labelledby="clarify-title">
      <div className="panel-header">
        <span className="section-icon"><CircleHelp size={20} /></span>
        <div><h2 id="clarify-title">Clarify your request</h2><p>Answer the questions you can to continue this run.</p></div>
      </div>
      <form onSubmit={(event) => {
        event.preventDefault()
        if (answers.some((answer) => answer.trim())) onResume(answers)
      }}>
        <blockquote className="quoted-request">{run.request}</blockquote>
        {run.clarification_history.map(({ questions, answers }, index) => (
          <details className="previous-answers" key={index}>
            <summary>Round {index + 1} answers</summary>
            <dl>
              {questions.map((question, questionIndex) => (
                <div key={question}><dt>{question}</dt><dd>{answers[questionIndex] || "Skipped"}</dd></div>
              ))}
            </dl>
          </details>
        ))}
        {questions.map((question, index) => (
          <div className="answer-field" key={question}>
            <label htmlFor={`answer-${index}`}>{question}</label>
            <textarea
              id={`answer-${index}`}
              rows={2}
              maxLength={700}
              value={answers[index]}
              onChange={(event) => setAnswers(answers.map((answer, i) => i === index ? event.target.value : answer))}
            />
          </div>
        ))}
        <div className="form-actions">
          <Button type="submit" disabled={busy || !answers.some((answer) => answer.trim())}>
            {busy ? <LoaderCircle className="animate-spin" /> : <ArrowRight />}
            {busy ? "Resuming…" : "Continue analysis"}
          </Button>
        </div>
      </form>
    </section>
  )
}

export function RunningPanel({ run }: { run: Run }) {
  const stage = stages.find(({ id }) => id === run.stage)
  return (
    <section className="panel running-panel" role="status">
      <span className="section-icon"><LoaderCircle size={22} className="animate-spin" /></span>
      <h2>{stage?.label ?? "Analyse request"}</h2>
      <p>{run.request}</p>
    </section>
  )
}

export function ApprovalForm({ approval, busy, error, onApprove }: {
  approval: ApprovalPrompt; busy: boolean; error: string | null; onApprove: (edits: PlanEdits) => void
}) {
  const { plan, min_target: minTarget, max_target: maxTarget, preferred_work_mode: preferred } = approval
  const [title, setTitle] = useState(plan.primary_title)
  const [variants, setVariants] = useState(plan.variants.join("\n"))
  const [days, setDays] = useState(String(plan.max_days))
  const [target, setTarget] = useState(String(plan.target))

  return (
    <section className="panel request-panel" aria-labelledby="approval-title">
      <div className="panel-header">
        <span className="section-icon"><ClipboardList size={20} /></span>
        <div><h2 id="approval-title">Review the search plan</h2><p>Approve the plan to start collecting postings.</p></div>
      </div>
      <form onSubmit={(event) => {
        event.preventDefault()
        onApprove({
          primary_title: title.trim(),
          variants: variants.split("\n").map((line) => line.trim()).filter(Boolean),
          max_days: Number(days),
          target: Number(target),
        })
      }}>
        <dl className="plan-constraints">
          <div><dt>Confirmed role</dt><dd>{plan.primary_title}</dd></div>
          <div><dt>Confirmed market</dt><dd>{plan.location} ({plan.country.toUpperCase()}, {plan.scope})</dd></div>
          <div><dt>Employment type</dt><dd>{plan.employment?.replaceAll("_", " ") ?? "Any"}</dd></div>
          <div><dt>Work arrangement</dt><dd>{plan.work_mode ?? (preferred ? `${preferred} preferred` : "Any")}</dd></div>
        </dl>
        {plan.remote_alternative && <p className="field-hint">Includes nationwide remote alternatives.</p>}
        <div className="answer-field">
          <label htmlFor="primary-title">Primary search title</label>
          <input id="primary-title" value={title} required maxLength={140} onChange={(event) => setTitle(event.target.value)} />
        </div>
        <div className="answer-field">
          <label htmlFor="alternative-titles">Alternative titles</label>
          <textarea id="alternative-titles" rows={3} value={variants} aria-describedby="title-hint"
            onChange={(event) => setVariants(event.target.value)} />
          <p className="field-hint" id="title-hint">Add up to six titles for the same role, one per line.</p>
        </div>
        <div className="plan-fields">
          <div className="answer-field"><label htmlFor="plan-days">Initial date window (days)</label>
            <input id="plan-days" type="number" min={7} max={90} required value={days}
              onChange={(event) => setDays(event.target.value)} /></div>
          <div className="answer-field"><label htmlFor="plan-target">Target postings</label>
            <input id="plan-target" type="number" min={minTarget} max={maxTarget} required value={target}
              onChange={(event) => setTarget(event.target.value)} /></div>
        </div>
        <p className="field-hint">If too few postings match, the agent can widen the date window and use more approved titles.</p>
        {error && <p className="field-hint text-red-700" role="alert">{error}</p>}
        <div className="form-actions">
          <Button type="submit" disabled={busy}>
            {busy ? <LoaderCircle className="animate-spin" /> : <ArrowRight />}
            Approve and continue
          </Button>
        </div>
      </form>
    </section>
  )
}
