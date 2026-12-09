"""HTTP API for the tech news agent.

Run locally:   uv run app.main
Docs:          http://localhost:8000/docs
Keep ONE worker: turns waiting for approval are held in memory (see app/api/turns.py).

A conversation is the session: create one, then send messages to it. Each message is one
turn; the agent gets the conversation's history and your interests when it needs them.

    POST   /conversations                          new conversation (server makes the id)
    GET    /conversations                          recent conversations
    GET    /conversations/{id}                     one conversation + what it is waiting on
    DELETE /conversations/{id}                     delete it and its messages
    GET    /conversations/{id}/messages            its messages
    POST   /conversations/{id}/messages            send a message (one turn)
    POST   /conversations/{id}/approval            approve / reject the pending save or delete
    GET    /interests                              what the agent remembers about you
"""
import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from agent_framework.observability import configure_otel_providers
from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from app.api.schemas import (
    ApprovalDecision,
    ConversationOut,
    InterestOut,
    MessageIn,
    MessageOut,
    TurnResponse,
)
from app.api.turns import ApprovalPendingError, NoPendingApprovalError, TurnBusyError, TurnManager
from app.config import settings
from app.db import create_pool
from app.memory.conversations import (
    conversation_messages,
    create_conversation,
    delete_conversation,
    get_conversation,
    list_conversation_details,
)
from app.memory.interests import InterestStore
from app.workflows.news_workflow import build_news_agent

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        configure_otel_providers(service_name="tech-news-agent", enable_sensitive_data=True)
    pool = await create_pool()
    app.state.pool = pool
    app.state.interests = InterestStore(pool)
    app.state.turns = TurnManager(pool, build_news_agent(pool), settings.PENDING_APPROVAL_TTL_SECONDS)
    try:
        yield
    finally:
        await app.state.turns.shutdown()
        await pool.close()


app = FastAPI(title="Tech News Agent", version="0.2.0", lifespan=lifespan)


@app.get("/health", tags=["health"])
async def health(request: Request):
    """Liveness + database check (for load balancers)."""
    try:
        async with request.app.state.pool.connection() as conn:
            await conn.execute("SELECT 1")
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"status": "ok"}


# ---- conversations ------------------------------------------------------------------------

@app.post("/conversations", response_model=ConversationOut, status_code=status.HTTP_201_CREATED, tags=["conversations"])
async def new_conversation(request: Request):
    """Start a conversation. Use the returned `id` in the other /conversations/{id} calls."""
    return _with_status(request, await create_conversation(request.app.state.pool))


@app.get("/conversations", response_model=list[ConversationOut], tags=["conversations"])
async def conversations(request: Request, limit: int = Query(default=20, ge=1, le=100)):
    rows = await list_conversation_details(request.app.state.pool, limit)
    return [_with_status(request, row) for row in rows]


@app.get("/conversations/{conversation_id}", response_model=ConversationOut, tags=["conversations"])
async def conversation(conversation_id: str, request: Request):
    """One conversation, including `status` and any approval it is waiting on."""
    return _with_status(request, await _get_or_404(request, conversation_id))


@app.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["conversations"])
async def remove_conversation(conversation_id: str, request: Request):
    """Delete a conversation and its messages. Saved interests are kept."""
    turns: TurnManager = request.app.state.turns
    if turns.is_running(conversation_id):
        raise HTTPException(status_code=409, detail="A turn is running in this conversation; try again when it ends.")
    if not await delete_conversation(request.app.state.pool, conversation_id):
        raise HTTPException(status_code=404, detail="Conversation not found.")
    turns.forget(conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut], tags=["conversations"])
async def messages(conversation_id: str, request: Request, limit: int = Query(default=100, ge=1, le=500)):
    await _get_or_404(request, conversation_id)
    return await conversation_messages(request.app.state.pool, conversation_id, limit)


# ---- chat turns ---------------------------------------------------------------------------

@app.post("/conversations/{conversation_id}/messages", response_model=TurnResponse, tags=["chat"])
async def send_message(conversation_id: str, body: MessageIn, request: Request):
    """Send a message: one turn. If the agent wants to save or delete an interest, the
    response has status "awaiting_approval": answer with POST /conversations/{id}/approval."""
    await _get_or_404(request, conversation_id)
    turns: TurnManager = request.app.state.turns
    try:
        events = turns.start_turn(conversation_id, body.message)
    except TurnBusyError:
        raise HTTPException(status_code=409, detail="A turn is already running in this conversation.")
    except ApprovalPendingError as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": "Answer the pending approval first (POST .../approval).", "approvals": exc.approvals},
        )
    return await _respond(conversation_id, events, body.stream)


@app.post("/conversations/{conversation_id}/approval", response_model=TurnResponse, tags=["chat"])
async def answer_approval(conversation_id: str, body: ApprovalDecision, request: Request):
    """Approve (true) or reject (false) the pending request; the paused turn then resumes."""
    turns: TurnManager = request.app.state.turns
    try:
        events = turns.resume_turn(conversation_id, body.approve)
    except TurnBusyError:
        raise HTTPException(status_code=409, detail="A turn is already running in this conversation.")
    except NoPendingApprovalError:
        raise HTTPException(status_code=404, detail="Nothing is waiting for approval here (or it expired).")
    return await _respond(conversation_id, events, body.stream)


# ---- memory -------------------------------------------------------------------------------

@app.get("/interests", response_model=list[InterestOut], tags=["memory"])
async def interests(request: Request):
    """Interests the agent remembers (shared by all conversations)."""
    return [InterestOut(id=i.id, topic=i.topic, note=i.note) for i in await request.app.state.interests.list()]


# ---- helpers ------------------------------------------------------------------------------

async def _get_or_404(request: Request, conversation_id: str) -> dict:
    row = await get_conversation(request.app.state.pool, conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found. Create one with POST /conversations.")
    return row


def _with_status(request: Request, row: dict) -> ConversationOut:
    turns: TurnManager = request.app.state.turns
    pending = turns.pending_approvals(row["id"])
    state = "running" if turns.is_running(row["id"]) else "awaiting_approval" if pending else "idle"
    return ConversationOut(**row, status=state, pending_approvals=pending)


async def _respond(conversation_id: str, events: AsyncIterator[dict], stream: bool):
    if stream:
        return StreamingResponse(
            _sse(conversation_id, events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    reply, approvals, summary, state = "", [], None, "completed"
    async for event in events:
        if event["type"] == "text":
            reply += event["text"]
        elif event["type"] == "approval_required":
            approvals.append(event["approval"])
        elif event["type"] == "summary":
            summary = event["summary"]
        elif event["type"] == "done":
            state = event["status"]
    if state == "failed":
        raise HTTPException(status_code=502, detail="The agent failed to answer. Check the server logs.")
    return TurnResponse(conversation_id=conversation_id, status=state, reply=reply, approvals=approvals, summary=summary)


async def _sse(conversation_id: str, events: AsyncIterator[dict]) -> AsyncIterator[str]:
    """Server-Sent Events: `event: <type>` + `data: <json>` per event."""
    yield f"event: start\ndata: {json.dumps({'conversation_id': conversation_id})}\n\n"
    async for event in events:
        kind = event.pop("type")
        yield f"event: {kind}\ndata: {json.dumps(event, default=str)}\n\n"
