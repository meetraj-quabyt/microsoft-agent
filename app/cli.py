"""Terminal chat with the agent (no server). Start Postgres first (docker compose up -d postgres), then run:  uv run app.cli"""
import asyncio
import os
import uuid

from agent_framework.observability import configure_otel_providers

from app.db import create_pool
from app.memory.conversations import latest_conversation_id, list_conversations
from app.workflows.news_workflow import ApprovalRequest, TurnInput, TurnSummary, build_news_workflow


async def main():
    if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        configure_otel_providers(service_name="tech-news-agent", enable_sensitive_data=True)

    pool = await create_pool()
    try:
        await chat(pool)
    finally:
        await pool.close()


async def chat(pool):
    workflow, interests = build_news_workflow(pool)
    conversation_id = await latest_conversation_id(pool)
    resumed = conversation_id is not None
    conversation_id = conversation_id or str(uuid.uuid4())

    saved = await interests.list()
    print(
        "Tech News Agent. Type 'new' for a fresh conversation, 'history' to list past conversations, "
        "'interests' to see what I remember, 'quit' to exit."
    )
    print(f"(remembered interests: {', '.join(i.topic for i in saved) or 'none yet'})")
    print(f"({'continuing' if resumed else 'starting'} conversation {conversation_id})\n")
    while True:
        user_input = (await asyncio.to_thread(input, "You: ")).strip()
        if not user_input:
            continue
        command = user_input.lower()
        if command in ("quit", "exit"):
            break
        if command == "new":
            conversation_id = str(uuid.uuid4())
            print(f"(started conversation {conversation_id}; interests are kept)\n")
            continue
        if command == "history":
            for cid, title, updated, count in await list_conversations(pool):
                marker = "*" if cid == conversation_id else " "
                print(f" {marker} {updated:%Y-%m-%d %H:%M}  {count:3} msgs  {title or '(untitled)'}  [{cid}]")
            print()
            continue
        if command == "interests":
            for i in await interests.list():
                print(f"  - {i.topic}" + (f": {i.note}" if i.note else ""))
            print()
            continue

        print("Agent: ", end="", flush=True)
        stream = workflow.run(TurnInput(conversation_id, user_input), stream=True)
        while True:
            requests = await print_events(stream)
            if not requests:
                break

            responses = {}
            for request_id, request in requests:
                answer = await asyncio.to_thread(input, f"\n  [approval] {request.describe()}? (y/n): ")
                responses[request_id] = answer.strip().lower() in ("y", "yes")
            print("Agent: ", end="", flush=True)
            stream = workflow.run(stream=True, responses=responses)


async def print_events(stream) -> list[tuple[str, ApprovalRequest]]:
    """Print the reply as it streams; return any approval requests the workflow is waiting on."""
    requests = []
    async for event in stream:
        if event.type == "request_info" and isinstance(event.data, ApprovalRequest):
            requests.append((event.request_id, event.data))
        elif event.type != "output":
            continue
        elif isinstance(event.data, str):
            print(event.data, end="", flush=True)
        elif isinstance(event.data, TurnSummary):
            s = event.data
            print(
                f"\n[route: interests={'yes' if s.needs_interests else 'no'} "
                f"history={'yes' if s.needs_history else 'no'} ({s.history_messages} msgs) "
                f"- {s.reason}]"
                f"\n[tokens router={s.router_tokens} | agent in={s.input_tokens} "
                f"cached={s.cached_tokens} out={s.output_tokens}]\n"
            )
    return requests


def run():
    asyncio.run(main())


if __name__ == "__main__":
    run()
