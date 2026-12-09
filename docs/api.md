# HTTP API (FastAPI)

The agent served over HTTP by `app/api/server.py`. (Terminal chat without a server: `uv run app.cli`.)

## Run

**Locally** (Postgres in Docker, API on your machine):
```bash
docker compose up -d postgres
uv run app.main
```

**Everything in Docker** (deployable):
```bash
docker compose up -d --build        # postgres + api
curl localhost:8000/health
```

Interactive docs: **http://localhost:8000/docs**

## Endpoints

A **conversation is the session**. Create one, then send it messages. Each message is one turn.

| Method | Path | What it does |
|---|---|---|
| GET | `/health` | Liveness + DB check |
| POST | `/conversations` | New conversation; the server makes the `id` |
| GET | `/conversations` | Recent conversations (`?limit=20`) |
| GET | `/conversations/{id}` | One conversation: `status` (idle / running / awaiting_approval) + `pending_approvals` |
| DELETE | `/conversations/{id}` | Delete it and its messages (interests are kept) |
| GET | `/conversations/{id}/messages` | Its messages, oldest first |
| POST | `/conversations/{id}/messages` | **Send a message** (one turn). Reply, or `awaiting_approval` |
| POST | `/conversations/{id}/approval` | `{"approve": true/false}`: answer the pending save/delete; the turn resumes |
| GET | `/interests` | What the agent remembers (shared by all conversations) |

## A multi-turn conversation

```bash
B=localhost:8000; J="Content-Type: application/json"

# 1. Start a conversation
curl -s -X POST $B/conversations
# {"id": "a63b…", "title": null, "message_count": 0, "status": "idle", "pending_approvals": []}

# 2. Turn 1: the agent wants to save an interest, so the turn pauses
curl -s $B/conversations/a63b…/messages -H "$J" -d '{"message": "I prefer Kotlin over Java"}'
# {"status": "awaiting_approval", "reply": "",
#  "approvals": [{"request_id": "…", "tool": "save_interest", "description": "Save interest 'Kotlin' …"}]}

# 3. Answer it (true = save, false = don't). No request_id needed: the server knows what is pending.
curl -s $B/conversations/a63b…/approval -H "$J" -d '{"approve": true}'
# {"status": "completed", "reply": "Got it, I saved your preference for Kotlin over Java. …"}

# 4. Turn 2: a follow-up. SubQ sees it needs history, so the last messages are loaded
curl -s $B/conversations/a63b…/messages -H "$J" -d '{"message": "What language did I just say I prefer?"}'
# {"status": "completed", "reply": "You said you prefer Kotlin over Java.",
#  "summary": {"reason": "subq p(interests)=0.73 p(history)=0.98", "history_messages": 2, …}}

# 5. Read it back
curl -s $B/conversations/a63b…/messages
```

Errors: unknown conversation → **404**. New message while an approval is pending (or a turn is
running) → **409**. Approval when nothing is pending (or it expired) → **404**.

## Streaming

Add `"stream": true` to either POST (`…/messages` or `…/approval`). The response is Server-Sent Events:

```
event: start              data: {"conversation_id": "…"}
event: text               data: {"text": "Saved "}          (many)
event: approval_required  data: {"approval": {…}}
event: summary            data: {"summary": {…}}
event: error              data: {"detail": "…"}             (only if it failed)
event: done               data: {"status": "completed" | "awaiting_approval" | "failed"}
```

## How it works

- One **agent** (harness + Azure client) is built at startup and shared.
- **Conversation = session.** Every turn is saved to Postgres (`conversations`, `messages`).
  On the next turn the SubQ router decides whether to load the recent history and/or your
  interests, so follow-ups work without resending everything.
- Each **turn** gets its own workflow and `AgentSession`. If it pauses, that workflow is kept in
  memory under the conversation id until `…/approval` resumes it (`app/api/turns.py`).
- A turn runs as a **background task**, so it finishes and is saved even if the client disconnects.
- Unanswered approvals are dropped after `PENDING_APPROVAL_TTL_SECONDS` (default 15 min).

## Deploying: know these limits

| Limit | Why | To lift it |
|---|---|---|
| **1 worker / 1 instance** | Paused turns live in process memory | Workflow checkpoints in Postgres |
| **Single user** | `user_interests` has no user column, so everyone shares interests | Add `user_id` to tables + auth |
| **Restart drops paused turns** | Same as above | Checkpoints |
| **No authentication** | Kept simple: anyone who can reach it can use it | API key / OAuth in front |

There's no login, so don't expose it publicly as-is: keep it on a private network or put an
authenticating proxy (and HTTPS) in front.
