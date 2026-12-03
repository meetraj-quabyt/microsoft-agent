# The Harness, in short

## What is a harness?
A model alone only does **text in → text out**. It can't run tools, remember, or ask permission.

The **harness** is the code around the model that makes it an agent:

```
 you ──▶ [ HARNESS: tool loop · history · compaction · approvals · tracing ] ──▶ MODEL
                                     │
                                     └──▶ TOOLS (web_search, save_interest, delete_interest)
```

In Agent Framework:
- `Agent(...)` = basic agent (tool loop only)
- `create_harness_agent(...)` = the same `Agent` **plus** a standard set of extras

It is still a normal `Agent`, so the workflow code didn't change.

## Where it lives
`create_news_agent()` in `app/agents/agent.py`

```python
create_harness_agent(
    client,
    harness_instructions=NEWS_HARNESS_INSTRUCTIONS,  # HOW to work
    agent_instructions=NEWS_AGENT_INSTRUCTIONS,      # WHAT to do
    tools=[get_web_search_tool(), *interest_tools],
    disable_web_search=True,      # keep our own web search
    disable_todo=True,            # not needed for news chat
    disable_mode=True,            # not needed for news chat
    disable_file_memory=True,     # interests live in Postgres
    max_context_window_tokens=128_000,   # turns on compaction
    max_output_tokens=4_096,             # caps reply length
    auto_approval_rules=auto_approval_rules,
)
```

## What we use

| Feature | What it does | In our app |
|---|---|---|
| Tool loop | Model asks for a tool → harness runs it → sends the result back | web search, save/delete interest |
| Session history | Keeps every step of the turn | lets the agent **resume after your y/n** |
| Compaction | Shrinks old context if it gets too long (128k) | safety net |
| Approval middleware | Holds risky tool calls and asks a human | our HITL, **one prompt at a time** |
| Auto-approval rules | Your function decides "safe, don't ask" | re-saving an interest that's already saved → no prompt |
| Telemetry | Traces every call | goes to Opik / OTEL |
| Todos, modes, file memory | For long research or coding tasks | **off** (they cost tokens) |

## One message, step by step
**"I like F1"**

1. Workflow: SubQ router → context loader → `NewsAgentExecutor` → `news_agent.run(...)`
2. Harness builds the prompt: harness instructions + agent instructions + history + your message
3. Model replies: *call `save_interest(f1)`*
4. The tool needs approval → the harness checks the auto-approval rules
   - **already saved?** → approved and runs, no prompt
   - **new** → returns an approval request
5. Workflow pauses (`ctx.request_info`) → `main.py` asks **y/n**
6. Your answer → `on_approval()` → the harness continues → tool runs (or is skipped) → reply

If you say **n**, `on_approval()` also adds an `[app note]` saying what you declined, so the agent
replies "I won't save F1" instead of "I noted that…" or "want me to try again?".

## Full flow of one turn

```mermaid
flowchart TD
    start(["python -m app.main"]) --> boot["Startup<br/>create_pool + tables<br/>build_news_workflow<br/>resume last conversation"]
    boot --> chat["main.py chat loop<br/>You: prompt"]
    user(["You type a message"]) --> chat
    chat --> cmd{"command?"}
    cmd -->|"new / history / interests / quit"| local["handled in main.py<br/>no workflow, no LLM"]
    cmd -->|"normal message"| run1["workflow.run TurnInput<br/>RUN 1"]

    run1 --> router["RouterExecutor<br/>superstep 1"]
    router -->|"2 yes/no questions"| subq{{"SubQ API<br/>subq-snap-1.1"}}
    subq -->|"p interests, p history<br/>thresholds 0.5 / 0.4"| router
    router -->|"RouteDecision"| loader["ContextLoaderExecutor<br/>superstep 2"]
    loader -->|"if needs_interests"| interestsDB[("user_interests")]
    loader -->|"if needs_history<br/>last 10 messages"| messagesDB[("messages")]
    loader -->|"NewsRequest + context"| news["NewsAgentExecutor<br/>superstep 3<br/>new _Turn + AgentSession"]
    news -->|"news_agent.run<br/>with session"| approvalMW

    subgraph harness["Harness agent - create_harness_agent"]
        approvalMW["ToolApprovalMiddleware"] --> queued{"next approval<br/>queued in session?"}
        queued -->|"no"| answers{"approval answers<br/>to apply?"}
        answers -->|"yes"| runApproved["run approved calls<br/>skip rejected ones"]
        answers -->|"no, first run"| prompt["build prompt<br/>harness + agent instructions<br/>+ session history + messages"]
        runApproved --> prompt
        prompt --> compaction["compaction<br/>trims only near 128k tokens"]
        compaction --> model{{"Azure OpenAI<br/>gpt-4.1-mini<br/>max 4096 out"}}
        model -->|"tool call"| needsApproval{"needs approval?"}
        needsApproval -->|"web_search: no"| runTool["run tool"]
        runTool -->|"tool result"| prompt
        needsApproval -->|"save / delete interest"| autoRule{"auto-approval rule<br/>already saved?"}
        autoRule -->|"yes"| runTool
        autoRule -->|"no"| askReq["approval request<br/>one at a time<br/>others queued in session"]
        queued -->|"yes"| askReq
        model -->|"final text"| reply["reply streams out"]
    end

    runApproved -.->|"save_interest / delete_interest"| interestsDB
    runTool -.->|"save_interest"| interestsDB
    harness -.->|"traces"| otel{{"OpenTelemetry<br/>Opik"}}

    askReq --> pending["NewsAgentExecutor<br/>self._pending = turn<br/>ctx.request_info ApprovalRequest"]
    pending --> pause>"PAUSE<br/>run ends with a pending request"]
    pause --> ask["main.py asks<br/>Save interest X? y/n"]
    ask --> human(["You answer y or n"])
    human --> resume["workflow.run responses<br/>RESUME"]
    resume --> onApproval["on_approval - response_handler<br/>turn = self._pending<br/>add app note if rejected"]
    onApproval -->|"same session"| approvalMW

    reply --> finish["_finish<br/>self._pending = None"]
    finish -->|"save_turn"| messagesDB
    finish --> summary["TurnSummary<br/>route + tokens"]
    summary --> printed(["main.py prints reply + summary<br/>back to You: prompt"])
```

**How to read it:**
- **Rectangles** are our code, **cylinders** are Postgres tables, **hexagons** are outside services,
  **diamonds** are decisions, and the **flag** is the pause.
- **Supersteps 1 to 3** run once per turn: router, then context loader, then news agent.
- Everything inside **Harness agent** happens within `news_agent.run(...)`.
- **PAUSE**: the run *ends* with a pending request. Nothing waits inside the workflow.
- **RESUME**: a *new* `workflow.run(responses=...)` goes to `on_approval`, then back into the harness
  on the **same session**. `self._pending` carries the turn across.
- Several approvals come **one at a time**. The next queued one comes back without calling the model.
- **Compaction** runs before every model call, but only trims near 128k tokens.
- A turn with no approvals (like "latest Nvidia news") goes straight from the model to **reply**.

## Who does what

| Part | Job |
|---|---|
| **Workflow** (`news_workflow.py`) | The turn's steps: route, load context, run the agent, pause for a human, save |
| **Harness** (`create_harness_agent`) | How the agent runs: tools, history, approvals, compaction, tracing |
| **Model** (gpt-4.1-mini) | Thinks and chooses tools |
| **SubQ** | Decides which context to load |
| **main.py** | Prints replies, asks y/n |

**In one line:** the workflow runs the turn, and the harness runs the agent inside it.
