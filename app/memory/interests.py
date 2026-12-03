"""Long-term memory of the user's interests, stored in Postgres (table: user_interests).

The interest *tools* (save / delete) are always available to the news agent, but each call
needs a human's approval first (human-in-the-loop, see app/workflows/news_workflow.py).
The *list* of saved interests is only sent to the LLM when the workflow's router
decides the message needs it (see app/workflows/news_workflow.py).
"""
from dataclasses import dataclass
from typing import Annotated

from agent_framework import Content, tool
from psycopg_pool import AsyncConnectionPool
from pydantic import Field


@dataclass
class UserInterest:
    id: str
    topic: str
    note: str = ""


class InterestStore:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def save(self, id: str, topic: str, note: str = "") -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO user_interests (id, topic, note) VALUES (%s, %s, %s)
                ON CONFLICT (id) DO UPDATE
                SET topic = EXCLUDED.topic, note = EXCLUDED.note, updated_at = now()
                """,
                (id, topic, note),
            )

    async def delete(self, id: str) -> bool:
        async with self.pool.connection() as conn:
            cur = await conn.execute("DELETE FROM user_interests WHERE id = %s", (id,))
            return cur.rowcount > 0

    async def get(self, id: str) -> UserInterest | None:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute("SELECT id, topic, note FROM user_interests WHERE id = %s", (id,))
            ).fetchone()
        return UserInterest(*row) if row else None

    async def list(self) -> list[UserInterest]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute("SELECT id, topic, note FROM user_interests ORDER BY created_at")
            ).fetchall()
        return [UserInterest(*row) for row in rows]


def format_interests(interests: list[UserInterest]) -> str:
    if not interests:
        return "You don't know any of the user's interests yet."
    lines = "\n".join(f"- {i.id}: {i.topic}" + (f" ({i.note})" if i.note else "") for i in interests)
    return f"What you remember about the user's interests:\n{lines}"


def make_interest_tools(store: InterestStore) -> list:
    @tool(approval_mode="always_require")
    async def save_interest(
        id: Annotated[str, Field(description="Short lowercase slug of the topic, e.g. 'apple'.")],
        topic: Annotated[str, Field(description="The topic the user cares about.")],
        note: Annotated[str, Field(description="A short detail about the interest.")] = "",
    ) -> str:
        """Save (or update) one of the user's interests in long-term memory."""
        await store.save(id, topic, note)
        return f"Saved interest '{id}'."

    @tool(approval_mode="always_require")
    async def delete_interest(
        id: Annotated[str, Field(description="The id (slug) of the interest to forget.")],
    ) -> str:
        """Forget one of the user's interests."""
        return f"Deleted '{id}'." if await store.delete(id) else f"No interest with id '{id}'."

    return [save_interest, delete_interest]


def make_auto_approval_rules(store: InterestStore) -> list:
    """Harness auto-approval rules: tool calls these approve skip the human prompt.

    Re-saving an interest that is already stored (same id and topic) changes nothing, so it
    is approved without asking. Everything else (new interests, deletes) still asks.
    """

    async def resave_existing_interest(function_call: Content) -> bool:
        if function_call.name != "save_interest":
            return False
        args = function_call.parse_arguments() or {}
        existing = await store.get(str(args.get("id", "")))
        return existing is not None and existing.topic.strip().lower() == str(args.get("topic", "")).strip().lower()

    return [resave_existing_interest]
