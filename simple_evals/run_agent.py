"""Run ONE task against the real agent and return what happened (the `result` scorers read)."""
import re
import uuid

from psycopg_pool import AsyncConnectionPool

import app.agents.agent as agent_module
from app.config import settings
from app.db import SCHEMA
from app.memory.interests import InterestStore
from app.workflows.news_workflow import ApprovalRequest, TurnInput, build_news_workflow

TEST_SCHEMA = "simple_evals"


async def fresh_database() -> AsyncConnectionPool:
    """An empty database for every test, so one test can't affect the next."""
    pool = AsyncConnectionPool(
        settings.DATABASE_URL, min_size=1, max_size=2, open=False,
        kwargs={"options": f"-c search_path={TEST_SCHEMA}"},   # all SQL now goes to the test schema
    )
    await pool.open()
    async with pool.connection() as conn:
        await conn.execute(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE")
        await conn.execute(f"CREATE SCHEMA {TEST_SCHEMA}")
    async with pool.connection() as conn:
        await conn.execute(SCHEMA)                               # create the app's tables
    return pool


async def chat(workflow, message: str, reject: list[str]) -> tuple[str, list[str]]:
    """Send one message. When the agent asks for approval, answer like a user would."""
    reply, approvals = "", []
    stream = workflow.run(TurnInput(str(uuid.uuid4()), message), stream=True)
    for _ in range(5):                                          
        answers = {}
        async for event in stream:
            if event.type == "output" and isinstance(event.data, str):
                reply += event.data                            
            elif event.type == "request_info" and isinstance(event.data, ApprovalRequest):
                prompt = event.data.describe()                   # e.g. "Save interest 'F1'"
                approvals.append(prompt)
                answers[event.request_id] = not any(word in prompt.lower() for word in reject)
        if not answers:                                          # no approvals needed: done
            break
        stream = workflow.run(stream=True, responses=answers)    # continue with the answers
    return reply.strip(), approvals


async def run_task(task: dict, prompt: str) -> dict:
    agent_module.NEWS_AGENT_INSTRUCTIONS = prompt                # 1. use the prompt being tested
    pool = await fresh_database()                                # 2. empty database
    try:
        store = InterestStore(pool)
        for topic in task.get("saved", []):                      # 3. what the user already saved
            await store.save(re.sub(r"\W+", "-", topic.lower()), topic)
        workflow, _ = build_news_workflow(pool)                  # 4. the real agent
        reply, approvals = await chat(workflow, task["message"], task.get("reject", []))
        saved = [f"{i.id}: {i.topic}" for i in await store.list()]   # 5. memory afterwards
    finally:
        await pool.close()
    return {"reply": reply, "approvals": approvals, "saved": saved}
