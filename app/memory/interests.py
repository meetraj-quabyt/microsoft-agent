"""Long-term memory of the user's interests, stored in Postgres (table: user_interests).

Every saved interest is added to the agent's instructions on each turn, so the agent
always knows them. It gets two tools to change them: save_interest and delete_interest.
"""
from dataclasses import dataclass
from typing import Annotated

from agent_framework import ContextProvider, tool
from psycopg_pool import AsyncConnectionPool
from pydantic import Field


@dataclass
class UserInterest:
    id: str
    topic: str
    note: str = ""


MEMORY_INSTRUCTIONS = """
You have a long-term memory of the user's interests (listed below, if any).
- Whenever the user asks about themselves or their preferences, answer from these interests.
- When the user states an interest, preference or dislike (e.g. 'I care about AI and Apple'),
  call save_interest once per topic: id = short lowercase slug of the topic (e.g. 'apple'),
  topic = the topic, note = a short detail.
- When the user asks for news without naming a topic (e.g. "what's new?"), tailor the web
  search to their interests.
- If the user says they no longer care about a topic, call delete_interest for it.
""".strip()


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

    async def list(self) -> list[UserInterest]:
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute("SELECT id, topic, note FROM user_interests ORDER BY created_at")
            ).fetchall()
        return [UserInterest(*row) for row in rows]


class InterestMemoryProvider(ContextProvider):
    """Adds the remembered interests and the interest tools to every agent run."""

    def __init__(self, store: InterestStore, source_id: str = "user_interests"):
        super().__init__(source_id)
        self.store = store
        self.tools = self._make_tools()

    def _make_tools(self):
        store = self.store

        @tool(approval_mode="never_require")
        async def save_interest(
            id: Annotated[str, Field(description="Short lowercase slug of the topic, e.g. 'apple'.")],
            topic: Annotated[str, Field(description="The topic the user cares about.")],
            note: Annotated[str, Field(description="A short detail about the interest.")] = "",
        ) -> str:
            """Save (or update) one of the user's interests in long-term memory."""
            await store.save(id, topic, note)
            return f"Saved interest '{id}'."

        @tool(approval_mode="never_require")
        async def delete_interest(
            id: Annotated[str, Field(description="The id (slug) of the interest to forget.")],
        ) -> str:
            """Forget one of the user's interests."""
            return f"Deleted '{id}'." if await store.delete(id) else f"No interest with id '{id}'."

        return [save_interest, delete_interest]

    async def before_run(self, *, agent, session, context, state) -> None:
        context.extend_tools(self.source_id, self.tools)
        instructions = MEMORY_INSTRUCTIONS
        saved = await self.store.list()
        if saved:
            lines = "\n".join(f"- {r.id}: {r.topic}" + (f" ({r.note})" if r.note else "") for r in saved)
            instructions += f"\n\nWhat you already remember about the user:\n{lines}"
        context.extend_instructions(self.source_id, instructions)


def create_interest_memory(pool: AsyncConnectionPool) -> tuple[InterestMemoryProvider, InterestStore]:
    store = InterestStore(pool)
    return InterestMemoryProvider(store), store
