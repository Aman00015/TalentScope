# Demo walkthrough

Aim for 2 minutes 40 seconds. Keep the clarification, plan approval and completed brief from the same run. Cut waiting time between approval and the report if a provider is slow.

| Time | Screen | Narration |
| --- | --- | --- |
| 0:00–0:20 | Open TalentScope and start **Engineer, Texas**. | TalentScope turns a hiring request into a market brief backed by job postings. This request leaves both the engineering discipline and the geographic scope open. |
| 0:20–0:45 | Enter **Software engineering** and **Austin, Texas** in the clarification card. | This is the first LangGraph interrupt. Continue sends the answers to the original thread. The graph stores that exchange and interprets the request again. |
| 0:45–1:08 | Show the plan approval card. Edit the date window, then approve. | This is the second pause. No jobs API call has happened. The search accepts equivalent titles, a bounded date window and a posting target. Here I will change the window and approve. |
| 1:08–1:33 | Show `compile_agent`, `SearchNodes._tool` and the evidence routing. | The model chooses a title and page through a bound tool. The backend validates both and keeps a ledger. Thin evidence can widen the search twice. |
| 1:33–1:55 | Show `dispatch_batches`, the reducer and `merge_batches`. | LangGraph uses Send to assign batches to workers. Two workers can run at once. The merge restores posting order, and the report identifies any batches that used literal skill extraction. |
| 1:55–2:20 | Show the report, supporting postings, both exports and Plan approval in Run notes. | Python calculates the figures from the verified sample. Both exports use the same Pydantic report and retain the original plan, the approved plan and the clarification exchange. |
| 2:20–2:40 | Save INR under **Preferences** and start **Data Analyst, Bangalore**. | The clear request goes directly to approval. The new run recalls the currency from a SQLite-backed LangGraph Store under the browser profile. An explicit USD request overrides the saved default. |

A new live run may produce different counts, provider fallbacks or wording. The two saved examples include the actual plans, questions, answers and exports. [Live sample briefs](../samples/README.md)
