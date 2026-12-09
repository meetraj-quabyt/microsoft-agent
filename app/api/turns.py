"""Runs chat turns for the API, including turns that pause for human approval.

How a turn works over HTTP:
    POST /conversations/{id}/messages  -> starts a turn. It either completes, or stops with
                                          status "awaiting_approval" (the workflow PAUSE).
    POST /conversations/{id}/approval  -> sends the answer. The same workflow resumes (the
                                          RESUME) and either completes or asks for the next one.

Each turn gets its own workflow, because a paused workflow holds that turn's state
(NewsAgentExecutor._pending). Paused workflows wait in memory, keyed by conversation_id, so
run ONE server process (uvicorn --workers 1): another process wouldn't find them.

A turn runs as a background task that writes events to a queue, and the HTTP response reads
the queue. So if the client disconnects mid-reply, the turn still finishes and is saved.
"""
import asyncio
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass

from agent_framework import Agent, Workflow
from psycopg_pool import AsyncConnectionPool

from app.workflows.news_workflow import ApprovalRequest, TurnInput, TurnSummary, build_news_workflow

logger = logging.getLogger(__name__)


class TurnBusyError(Exception):
    """A turn is already running for this conversation."""


class ApprovalPendingError(Exception):
    """The conversation is waiting for approvals; answer those before sending a new message."""

    def __init__(self, approvals: list[dict]):
        super().__init__("approvals pending")
        self.approvals = approvals


class NoPendingApprovalError(Exception):
    """There is nothing waiting for approval in this conversation."""


@dataclass
class _PausedTurn:
    workflow: Workflow
    approvals: dict[str, dict]   # request_id -> approval as sent to the client
    paused_at: float


class TurnManager:
    def __init__(self, pool: AsyncConnectionPool, news_agent: Agent, pending_ttl_seconds: int):
        self.pool = pool
        self.news_agent = news_agent            # shared: per-turn state lives in each turn's session
        self.pending_ttl = pending_ttl_seconds
        self._paused: dict[str, _PausedTurn] = {}
        self._running: set[str] = set()
        self._tasks: set[asyncio.Task] = set()  # keep references so tasks aren't garbage collected

    # ---- public API -------------------------------------------------------------------------

    def pending_approvals(self, conversation_id: str) -> list[dict]:
        paused = self._get_paused(conversation_id)
        return list(paused.approvals.values()) if paused else []

    def is_running(self, conversation_id: str) -> bool:
        return conversation_id in self._running

    def forget(self, conversation_id: str) -> None:
        """Drop a paused turn (used when its conversation is deleted)."""
        self._paused.pop(conversation_id, None)

    def start_turn(self, conversation_id: str, message: str) -> AsyncIterator[dict]:
        """Start a new turn. Returns the turn's events (see _drive for their shapes)."""
        self._check_not_running(conversation_id)
        if paused := self._get_paused(conversation_id):
            raise ApprovalPendingError(list(paused.approvals.values()))
        workflow, _ = build_news_workflow(self.pool, news_agent=self.news_agent)
        stream = workflow.run(TurnInput(conversation_id, message), stream=True)
        return self._launch(conversation_id, workflow, stream)

    def resume_turn(self, conversation_id: str, approve: bool) -> AsyncIterator[dict]:
        """Answer the pending approval and resume the paused workflow.

        The client doesn't send request ids: the server knows which request is pending
        (the harness asks one at a time), so the answer goes to it.
        """
        self._check_not_running(conversation_id)
        paused = self._get_paused(conversation_id)
        if paused is None:
            raise NoPendingApprovalError()
        answers = {request_id: approve for request_id in paused.approvals}
        del self._paused[conversation_id]
        stream = paused.workflow.run(stream=True, responses=answers)
        return self._launch(conversation_id, paused.workflow, stream)

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # ---- internals --------------------------------------------------------------------------

    def _check_not_running(self, conversation_id: str) -> None:
        if conversation_id in self._running:
            raise TurnBusyError()

    def _get_paused(self, conversation_id: str) -> _PausedTurn | None:
        paused = self._paused.get(conversation_id)
        if paused and time.monotonic() - paused.paused_at > self.pending_ttl:
            logger.info("Dropping expired pending approvals for conversation %s", conversation_id)
            del self._paused[conversation_id]
            return None
        return paused

    def _launch(self, conversation_id: str, workflow: Workflow, stream) -> AsyncIterator[dict]:
        self._running.add(conversation_id)  # set before any await, so a second request sees it
        queue: asyncio.Queue[dict | None] = asyncio.Queue()
        task = asyncio.create_task(self._drive(conversation_id, workflow, stream, queue))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return self._read(queue)

    @staticmethod
    async def _read(queue: asyncio.Queue) -> AsyncIterator[dict]:
        while (event := await queue.get()) is not None:
            yield event

    async def _drive(self, conversation_id: str, workflow: Workflow, stream, queue: asyncio.Queue) -> None:
        """Run the workflow and turn its events into API events:

        {"type": "text", "text": "..."}                       a chunk of the reply
        {"type": "approval_required", "approval": {...}}      the turn will pause for this
        {"type": "summary", "summary": {...}}                 route + tokens, once per turn
        {"type": "error", "detail": "..."}                    the turn failed
        {"type": "done", "status": "completed" | "awaiting_approval" | "failed"}
        """
        approvals: dict[str, dict] = {}
        status = "completed"
        try:
            async for event in stream:
                if event.type == "request_info" and isinstance(event.data, ApprovalRequest):
                    approval = {
                        "request_id": event.request_id,
                        "tool": event.data.tool,
                        "arguments": event.data.arguments,
                        "description": event.data.describe(),
                    }
                    approvals[event.request_id] = approval
                    await queue.put({"type": "approval_required", "approval": approval})
                elif event.type == "output" and isinstance(event.data, str):
                    await queue.put({"type": "text", "text": event.data})
                elif event.type == "output" and isinstance(event.data, TurnSummary):
                    await queue.put({"type": "summary", "summary": asdict(event.data)})
                elif event.type in ("failed", "executor_failed"):
                    details = getattr(event, "details", None)
                    logger.error("Turn failed in %s: %s", conversation_id, details)
                    status = "failed"
            if approvals and status != "failed":
                self._paused[conversation_id] = _PausedTurn(workflow, approvals, time.monotonic())
                status = "awaiting_approval"
        except Exception:
            logger.exception("Turn crashed for conversation %s", conversation_id)
            status = "failed"
        finally:
            self._running.discard(conversation_id)
            if status == "failed":
                await queue.put({"type": "error", "detail": "The agent failed to answer. Check the server logs."})
            await queue.put({"type": "done", "status": status})
            await queue.put(None)
