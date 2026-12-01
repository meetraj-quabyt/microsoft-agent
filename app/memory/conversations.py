"""Conversation history stored in Postgres (tables: conversations, messages).

Every turn is always saved. Loading it back is up to the workflow: history is only
sent to the LLM when the router decides the message needs it.
"""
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
            ON CONFLICT (id) DO UPDATE SET updated_at = now()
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
