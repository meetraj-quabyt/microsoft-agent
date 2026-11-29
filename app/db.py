"""Postgres connection pool and schema.

Start the database first:  docker compose up -d
Tables are created on startup if they don't exist, so there is no separate migration step.
"""
from psycopg_pool import AsyncConnectionPool

from app.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS messages (
    id               BIGSERIAL PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL,
    text             TEXT,              -- plain text, handy for reading in pgAdmin
    payload          JSONB NOT NULL,    -- full Message (tool calls, citations, ...) for reloading
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_conversation_idx ON messages (conversation_id, id);

CREATE TABLE IF NOT EXISTS user_interests (
    id          TEXT PRIMARY KEY,
    topic       TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


async def create_pool() -> AsyncConnectionPool:
    pool = AsyncConnectionPool(settings.DATABASE_URL, min_size=1, max_size=5, open=False)
    await pool.open()
    async with pool.connection() as conn:
        await conn.execute(SCHEMA)
    return pool
