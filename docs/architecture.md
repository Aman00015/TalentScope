# TalentScope architecture

The command line and React client use the same compiled LangGraph graph. FastAPI translates graph task events into pollable stages and serves the production React build. The backend holds the provider credentials.

```mermaid
flowchart TD
    Start["CLI or React + FastAPI"] --> Interpret["Interpret hiring request"]
    Interpret -->|Required details unclear| Clarify["Clarification interrupt"]
    Clarify -->|Command resume with answers| Interpret
    Interpret -->|Still unclear after two rounds| Stop["End with unresolved questions"]
    Interpret -->|Requirements resolved| Plan["Build validated search plan"]
    Plan --> Approve["Plan approval interrupt"]
    Approve -->|Command resume with approval or edits| Decide["Model selects search_jobs"]
    Decide -->|Validated title and page| Tools["Execute LangChain tool"]
    Tools -->|ToolMessage and query ledger| Decide
    Tools --> Jobs["Adzuna / TheirStack"]
    Decide -->|Done or call budget reached| Filter["Deduplicate and filter evidence"]
    Filter -->|Thin sample, retry available| Broaden["Broaden window and title variants"]
    Broaden --> Decide
    Filter -->|Enough evidence or retries exhausted| Prepare["Prepare skill batches"]
    Prepare -->|Send per batch| B1["Analyse batch 1"]
    Prepare -->|Send per batch| B2["Analyse batch 2"]
    Prepare -->|Send per batch| BN["Analyse remaining batches"]
    Prepare -->|No usable snippets| Merge["Merge by posting ID in evidence order"]
    B1 --> Merge
    B2 --> Merge
    BN --> Merge
    Merge --> Aggregate["Deterministic aggregation"]
    Aggregate --> Brief["Generate validated market brief"]
    Brief --> Exports["JSON and Markdown"]

    Saver[("InMemorySaver · thread_id")] -. checkpoint .-> Clarify
    Saver -. checkpoint .-> Approve
    Store[("LangGraph SqliteStore · profile ID")] -. saved defaults .-> Interpret
    Start -. explicit preference updates .-> Store
    Models["Gemini → Groq fallback"] -. structured intake .-> Interpret
    Models -. structured draft .-> Plan
    Models -. bound tool selection .-> Decide
    Models -. structured skill extraction .-> B1
    Models -. structured skill extraction .-> B2
    Models -. structured skill extraction .-> BN
    Models -. structured editorial choices .-> Brief
```

`approve_plan` runs once, before any tool turn or jobs API call. The plan captures the original and approved titles, filters, initial posting age and target. Validation restricts edits to equivalent query titles and bounded search parameters. The existing sufficiency threshold controls up to two broadening passes.

`prepare_batches` supplies typed worker inputs with the batch index and each posting's ID and snippet. A state reducer collects isolated batch results during the parallel step. LangGraph schedules `merge_batches` after the workers complete. Merging deduplicates by posting ID and follows the original evidence order. Jobs without snippets still count toward market statistics. Provider cooldowns are shared safely by workers, and per-batch failures can use literal extraction.

The checkpointer stores execution state under a run ID. The SQLite-backed LangGraph Store holds only explicit hiring preferences under a separate profile namespace. Restarts clear active runs and preserve preferences when the SQLite file lives on persistent storage.
