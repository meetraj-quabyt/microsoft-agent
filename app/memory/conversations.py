"""Conversation history stored in Postgres (tables: conversations, messages).

Every turn is always saved. Loading it back is up to the workflow: history is only
sent to the LLM when the router decides the message needs it.
"""
import uuid
from collections.abc import Sequence

from agent_framework import Message
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool


async def save_turn(pool: AsyncConnectionPool, conversation_id: str, messages: Sequence[Message]) -> None:
    """Append this turn's messages (user input, tool calls, reply) to the conversation."""
    if not messages:
        return
    first_user_text = next((m.text for m in messages if m.role == "user" and m.text), None)
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(
            """
            INSERT INTO conversations (id, title) VALUES (%s, %s)
            ON CONFLICT (id) DO UPDATE
                SET updated_at = now(), title = COALESCE(conversations.title, EXCLUDED.title)
            """,
            (conversation_id, (first_user_text or "")[:100] or None),
        )
        async with conn.cursor() as cur:
            await cur.executemany(
                "INSERT INTO messages (conversation_id, role, text, payload) VALUES (%s, %s, %s, %s)",
                [(conversation_id, str(m.role), m.text or None, Jsonb(m.to_dict())) for m in messages],
            )


async def recent_messages(pool: AsyncConnectionPool, conversation_id: str, limit: int = 10) -> list[Message]:
    """The last `limit` user/assistant text messages, oldest first.

    Tool calls and tool results are skipped: they are bulky and the model doesn't need them
    to understand a follow-up like "summarize that".
    """
    async with pool.connection() as conn:
        rows = await (
            await conn.execute(
                """
                SELECT role, text FROM (
                    SELECT id, role, text FROM messages
                    WHERE conversation_id = %s AND role IN ('user', 'assistant') AND text IS NOT NULL
                    ORDER BY id DESC LIMIT %s
                ) recent ORDER BY id
                """,
                (conversation_id, limit),
            )
        ).fetchall()
    return [Message(role, [text]) for role, text in rows]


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


# ---- used by the HTTP API -----------------------------------------------------------------

_CONVERSATION_SELECT = """
    SELECT c.id, c.title, c.created_at, c.updated_at,
           count(m.id) FILTER (WHERE m.role IN ('user', 'assistant') AND m.text IS NOT NULL)
    FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id
"""


def _conversation_row(row) -> dict:
    cid, title, created_at, updated_at, count = row
    return {"id": cid, "title": title, "created_at": created_at, "updated_at": updated_at, "message_count": count}


async def create_conversation(pool: AsyncConnectionPool) -> dict:
    """A new, empty conversation. Its title is set from the first message."""
    conversation_id = str(uuid.uuid4())
    async with pool.connection() as conn:
        await conn.execute("INSERT INTO conversations (id) VALUES (%s)", (conversation_id,))
    return await get_conversation(pool, conversation_id)


async def get_conversation(pool: AsyncConnectionPool, conversation_id: str) -> dict | None:
    async with pool.connection() as conn:
        row = await (
            await conn.execute(_CONVERSATION_SELECT + " WHERE c.id = %s GROUP BY c.id", (conversation_id,))
        ).fetchone()
    return _conversation_row(row) if row else None


async def list_conversation_details(pool: AsyncConnectionPool, limit: int = 20) -> list[dict]:
    async with pool.connection() as conn:
        rows = await (
            await conn.execute(_CONVERSATION_SELECT + " GROUP BY c.id ORDER BY c.updated_at DESC LIMIT %s", (limit,))
        ).fetchall()
    return [_conversation_row(r) for r in rows]


async def delete_conversation(pool: AsyncConnectionPool, conversation_id: str) -> bool:
    """Delete a conversation and its messages. Returns False if it didn't exist."""
    async with pool.connection() as conn:
        cur = await conn.execute("DELETE FROM conversations WHERE id = %s", (conversation_id,))
    return cur.rowcount > 0


async def conversation_messages(pool: AsyncConnectionPool, conversation_id: str, limit: int = 100) -> list[dict]:
    """User/assistant text messages of one conversation, oldest first."""
    async with pool.connection() as conn:
        rows = await (
            await conn.execute(
                """
                SELECT role, text, created_at FROM (
                    SELECT id, role, text, created_at FROM messages
                    WHERE conversation_id = %s AND role IN ('user', 'assistant') AND text IS NOT NULL
                    ORDER BY id DESC LIMIT %s
                ) recent ORDER BY id
                """,
                (conversation_id, limit),
            )
        ).fetchall()
    return [{"role": role, "text": text, "created_at": created_at} for role, text, created_at in rows]
