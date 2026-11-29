"""Multi-turn chat loop. Start Postgres first (docker compose up -d), then run:  python -m app.main"""
import asyncio
import os

from agent_framework.observability import configure_otel_providers

from app.agents.agent import create_news_agent
from app.db import create_pool
from app.memory.conversations import latest_conversation_id, list_conversations


async def main():
    if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        configure_otel_providers(service_name="tech-news-agent", enable_sensitive_data=True)

    pool = await create_pool()
    try:
        await chat(pool)
    finally:
        await pool.close()


async def chat(pool):
    agent, interests = await create_news_agent(pool)
    last_id = await latest_conversation_id(pool)
    session = agent.create_session(session_id=last_id) if last_id else agent.create_session()

    saved = await interests.list()
    print(
        "Tech News Agent. Type 'new' for a fresh conversation, 'history' to list past conversations, "
        "'interests' to see what I remember, 'quit' to exit."
    )
    print(f"(remembered interests: {', '.join(i.topic for i in saved) or 'none yet'})")
    print(f"({'continuing' if last_id else 'starting'} conversation {session.session_id})\n")
    while True:
        user_input = (await asyncio.to_thread(input, "You: ")).strip()
        if not user_input:
            continue
        command = user_input.lower()
        if command in ("quit", "exit"):
            break
        if command == "new":
            session = agent.create_session()
            print(f"(started conversation {session.session_id}; interests are kept)\n")
            continue
        if command == "history":
            for cid, title, updated, count in await list_conversations(pool):
                marker = "*" if cid == session.session_id else " "
                print(f" {marker} {updated:%Y-%m-%d %H:%M}  {count:3} msgs  {title or '(untitled)'}  [{cid}]")
            print()
            continue
        if command == "interests":
            for i in await interests.list():
                print(f"  - {i.topic}" + (f": {i.note}" if i.note else ""))
            print()
            continue

        print("Agent: ", end="", flush=True)
        reply = ""
        stream = agent.run(user_input, session=session, stream=True)
        async for update in stream:
            if update.text and update.text != reply:
                reply += update.text
                print(update.text, end="", flush=True)
        usage = (await stream.get_final_response()).usage_details or {}
        print(
            f"\n[tokens in={usage.get('input_token_count')} "
            f"cached={usage.get('openai.cached_input_tokens')} "
            f"out={usage.get('output_token_count')}]\n"
        )


def run():
    asyncio.run(main())


if __name__ == "__main__":
    run()
