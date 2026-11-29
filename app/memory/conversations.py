"""Conversation history stored in Postgres (tables: conversations, messages).

The agent framework calls get_messages() before each turn and save_messages() after it,
so every user message and agent reply lands in the messages table.
"""
from collections.abc import Sequence
from typing import Any

from agent_framework import HistoryProvider, Message
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool


class PostgresHistoryProvider(HistoryProvider):
    def __init__(self, pool: AsyncConnectionPool, source_id: str = "postgres_history"):
        super().__init__(source_id)
        self.pool = pool

    async def get_messages(self, session_id: str | None, *, state=None, **kwargs: Any) -> list[Message]:
        if not session_id:
            return []
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT payload FROM messages WHERE conversation_id = %s ORDER BY id", (session_id,)
                )
            ).fetchall()
        return [Message.from_dict(row[0]) for row in rows]

    async def save_messages(
        self, session_id: str | None, messages: Sequence[Message], *, state=None, **kwargs: Any
    ) -> None:
        if not session_id or not messages:
            return
        first_user_text = next((m.text for m in messages if m.role == "user" and m.text), None)
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute(
                """
                INSERT INTO conversations (id, title) VALUES (%s, %s)
                ON CONFLICT (id) DO UPDATE SET updated_at = now()
                """,
                (session_id, (first_user_text or "")[:100] or None),
            )
            async with conn.cursor() as cur:
                await cur.executemany(
                    "INSERT INTO messages (conversation_id, role, text, payload) VALUES (%s, %s, %s, %s)",
                    [(session_id, str(m.role), m.text or None, Jsonb(m.to_dict())) for m in messages],
                )

async def latest_conversation_id(pool: AsyncConnectionPool) -> str | None:
    async with pool.connection() as conn:
        row = await (
            await conn.execute("SELECT id FROM conversations ORDER BY updated_at DESC LIMIT 1")
        ).fetchone()
    return row[0] if row else None

async def list_conversations(pool: AsyncConnectionPool, limit: int = 10) -> list[tuple]:
    async with pool.connection() as conn:
        return await (
            await conn.execute(
                """
                SELECT c.id, c.title, c.updated_at, count(m.id)
                FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id
                GROUP BY c.id ORDER BY c.updated_at DESC LIMIT %s
                """,
                (limit,),
            )
        ).fetchall()
