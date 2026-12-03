# Context & token strategy for the Tech News Agent

## The problem
The agent used to send the **whole session + all interests** to the LLM on every turn,
so input tokens grew with every message, even when the question didn't need any of it.

## The solution: a router workflow
Built with Agent Framework's `WorkflowBuilder` in `app/workflows/news_workflow.py`.

```
TurnInput ─▶ [router] ─RouteDecision─▶ [context_loader] ─NewsRequest─▶ [news_agent] ─▶ output
             SubQ decision model:      loads from Postgres ONLY       answers + web search,
             needs_interests?          what the router asked for      streams text, saves turn
             needs_history?
```

| Executor | What it does |
|---|---|
| `RouterExecutor` | One call to SubQ's decision model (`subq-snap-1.1`) on **only the new message**. It asks two yes/no questions and gets a probability for each; `needs_interests` is set at p ≥ 0.5, `needs_history` at p ≥ 0.4. If the call fails, it falls back to sending both. |
| `ContextLoaderExecutor` | Loads the interests and/or the last 10 user/assistant messages (tool calls skipped) from Postgres. |
| `NewsAgentExecutor` | Runs the news agent on *context + message*, streams the reply as `str` outputs, saves the turn, then emits a `TurnSummary` (route + tokens). |

Postgres always **stores** every turn. Only **loading** is conditional.
The save/delete interest tools are always available, so new interests are always recorded.

## How messages route (tested with the real model)

| Message | interests | history |
|---|---|---|
| "latest Nvidia news" | no | no |
| "summarize that" / "why is that important?" / "and the second one?" | no | yes |
| "what's new for me today?" | yes | no |
| "what do you know about me?" | yes | no |
| "I'm also into robotics" / "I no longer care about cricket" | no | no |

Tune the routing in `QUESTIONS` and the thresholds in `app/agents/subq_router.py`.
The `[route: ...]` line printed after each reply shows what was decided.

## Cost
- Router: one SubQ call per turn (the two questions + your message, ~290 input tokens, no output tokens). No Azure OpenAI tokens.
- Agent: only what's needed. A follow-up costs ~800 input tokens with the last few messages
  instead of the whole session; a standalone question carries no history at all.
- Web search turns stay large (~5–7k), because the search results themselves are counted as input.

## Human-in-the-loop: approving memory changes
`save_interest` and `delete_interest` use `approval_mode="always_require"`. When the agent calls one:
1. `NewsAgentExecutor` sees a `function_approval_request` in the agent's response and calls
   `ctx.request_info(ApprovalRequest(...), bool)` for each one. The workflow pauses.
2. `main.py` gets a `request_info` event, asks `[approval] Save interest 'Apple'? (y/n)`, and resumes with
   `workflow.run(responses={request_id: True/False}, stream=True)`.
3. `NewsAgentExecutor.on_approval` (`@response_handler`) turns each answer into a
   `function_approval_response` and resumes the agent on the same `AgentSession`. Only approved calls run.

## The news agent is a harness agent
`create_news_agent()` (`app/agents/agent.py`) uses `create_harness_agent(...)` instead of `Agent(...)`.
It is still a normal `Agent`, so the workflow code is unchanged.

| Harness feature | Setting | Why |
|---|---|---|
| Tool-calling loop, per-call history in the session | on (always) | same behaviour as before |
| Tool-approval middleware | on, with `make_auto_approval_rules()` | re-saving an interest that is already stored is approved without asking |
| Compaction | on: `NEWS_AGENT_CONTEXT_TOKENS` (128k) | trims the context if a turn ever gets too long |
| Max output | `NEWS_AGENT_MAX_OUTPUT_TOKENS` (4096) | caps each reply |
| OpenTelemetry | on | traces go to the same OTEL endpoint |
| Harness instructions | replaced by `NEWS_HARNESS_INSTRUCTIONS` | the default asks the agent to narrate every tool call |
| Web search | harness one off, ours kept | keeps `search_context_size="medium"` |
| Todos, plan/execute modes, file memory | off | for long multi-step tasks; interests already live in Postgres |

With the approval middleware, approval requests come **one at a time**: approve one, then the next appears.

## Possible next steps
- **Compaction** (`SlidingWindowStrategy`, `ToolResultCompactionStrategy`, ...) is not needed yet,
  since history is capped at 10 text messages. Revisit it if follow-ups need longer context.
- **Old conversations**: a `search_past_conversations` tool (SQL `ILIKE` on `messages`) for
  "what did we talk about last week?".
- **Freshness**: put today's date in the news agent prompt so "today's news" means today.
