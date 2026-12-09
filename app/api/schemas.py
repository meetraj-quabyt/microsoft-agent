"""Request and response bodies of the HTTP API."""
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


# ---- requests -----------------------------------------------------------------------------

class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    stream: bool = Field(default=False, description="true: Server-Sent Events. false: one JSON response.")

    model_config = {"json_schema_extra": {"examples": [{"message": "Latest AI news", "stream": False}]}}


class ApprovalDecision(BaseModel):
    approve: bool = Field(description="true = approve, false = reject. Applies to the pending request.")
    stream: bool = False

    model_config = {"json_schema_extra": {"examples": [{"approve": False, "stream": False}]}}


# ---- responses ----------------------------------------------------------------------------

class PendingApproval(BaseModel):
    request_id: str
    tool: str
    arguments: dict[str, Any]
    description: str


class TurnSummaryOut(BaseModel):
    needs_interests: bool
    needs_history: bool
    reason: str
    history_messages: int
    router_tokens: int
    input_tokens: int | None
    cached_tokens: int | None
    output_tokens: int | None


class TurnResponse(BaseModel):
    conversation_id: str
    status: Literal["completed", "awaiting_approval"]
    reply: str
    approvals: list[PendingApproval] = []
    summary: TurnSummaryOut | None = None


class ConversationOut(BaseModel):
    id: str
    title: str | None
    created_at: datetime
    updated_at: datetime
    message_count: int
    status: Literal["idle", "running", "awaiting_approval"] = "idle"
    pending_approvals: list[PendingApproval] = []


class MessageOut(BaseModel):
    role: str
    text: str
    created_at: datetime


class InterestOut(BaseModel):
    id: str
    topic: str
    note: str
