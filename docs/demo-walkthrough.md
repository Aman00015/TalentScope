# Demo walkthrough

Target length is about two minutes and twenty seconds. The live run can be cut between tool execution and the completed brief. Preserve the actual clarification questions and the result from the same thread.

| Time | Screen | Narration |
| --- | --- | --- |
| 0:00–0:18 | Research workspace. Choose **Engineer, Texas**, then start. | TalentScope creates a recruiting market brief using real job postings from Adzuna. I'll enter Engineer, Texas. This request leaves the engineering discipline and the geographic scope open. The workflow panel shows which stage the backend is running. |
| 0:18–0:40 | Clarification. Enter software engineering and Austin, Texas, then continue. | The agent pauses with questions generated from the request. I'll specify software engineering and Austin, Texas. Continue sends those answers to the original thread. LangGraph restores the checkpoint, re-enters the clarification node and adds the answers before interpreting the request again. |
| 0:40–1:06 | Graph definition and clarification code. | The agent uses an explicit StateGraph. One conditional edge decides whether the request needs clarification. A second decides whether the relevant sample is large enough. When the sample is thin, the graph can broaden its search twice. The confirmed market stays fixed. |
| 1:06–1:26 | Tool declaration and tool-message handling. | The model chooses a planned title and page using a bound LangChain tool. The application validates those arguments and sends compact statistics back with the original tool call ID. Normalized postings stay in state. A query ledger lets fallback restart the conversation without refetching completed pages. |
| 1:26–1:57 | Completed report and market insights. | The brief separates the provider's largest reported query count, unique ads collected and relevant ads analysed. The model extracts skills in batches, and Python calculates counts, salary statistics and confidence tags. The salary benchmark depends on comparable employer disclosures. The outlook describes observed advertising pressure, with candidate supply unknown. |
| 1:57–2:20 | Open a supporting posting group, then show export controls. | Each insight shows how many postings support it. Open the evidence group to inspect those listings and their source links. The run notes preserve the clarification, search changes and assumptions. JSON and Markdown download from the same validated report, so both formats carry the same figures. |

Use [the sample briefs](../samples/README.md) to review the expected outputs. The sample and demo runs are separate live executions, so counts can differ.
