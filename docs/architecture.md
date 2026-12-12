# Architecture

The existing Python app is the backend. The CLI and FastAPI use the same compiled LangGraph graph. React polls a single FastAPI worker. Only the backend sees provider credentials.

```mermaid
flowchart TD
    Start --> interpret
    interpret -->|Role or market unclear| clarify
    clarify -->|Same thread with answers| interpret
    interpret -->|Clear| plan
    interpret -->|Still unclear after two rounds| stop
    plan --> decide_tools
    decide_tools -->|Tool calls within budget| execute_tools
    execute_tools --> decide_tools
    decide_tools -->|Finished or budget reached| filter_postings
    filter_postings -->|Insufficient, retries available| broaden
    broaden --> decide_tools
    filter_postings -->|Sufficient or retries exhausted| analyse
    analyse --> aggregate
    aggregate --> write_brief
    write_brief --> End
```

Intake stores the request, normalized requirements, current questions and clarification history. The interrupt node records one answer set only after resumption. Search keeps one validated plan, current tool messages and call count, a per-run query ledger, and a retry count. Filtering materializes unique and relevant postings. Analysis stores bounded batch extractions, aggregation stores computed statistics, and the final node stores the validated report. State fields have one writer per step and are replaced explicitly. The graph runs sequentially, so it needs no parallel reducers.

Search uses the same confirmed location, country and required filters across attempts. The sufficiency threshold is a configurable minimum sample size. Broader passes widen posting age and add role-equivalent titles. A separate per-pass cap bounds tool requests. Gemini or Groq can perform independent structured operations. A tool conversation stays on its starting provider, and fallback restarts the conversation while retaining the query ledger.

The report derives all counts, confidence labels, salary bands and evidence IDs from normalized postings. Structured model output makes editorial choices over that verified evidence. JSON and Markdown both use the final report object. The worker and checkpointer keep run data in process memory.
