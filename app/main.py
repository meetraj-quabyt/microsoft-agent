"""Multi-turn chat loop. Run with:  python -m app.main"""
import asyncio
import os

from agent_framework.observability import configure_otel_providers

from app.agents.agent import create_news_agent  
from app.memory.interests import list_interests, save_interests


async def main():
    if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        configure_otel_providers(service_name="tech-news-agent", enable_sensitive_data=True)

    agent, interests = await create_news_agent()
    session = agent.create_session()

    saved = await list_interests(interests)
    print("Tech News Agent. Type 'new' for a fresh conversation, 'interests' to see what I remember, 'quit' to exit.")
    print(f"(remembered interests: {', '.join(i.topic for i in saved) or 'none yet'})\n")
    while True:
        user_input = input("You: ").strip()
        if not user_input:
            continue
        if user_input.lower() in ("quit", "exit"):
            break
        if user_input.lower() == "new":
            session = agent.create_session()  
            print("(started a new conversation; interests are kept)\n")
            continue
        if user_input.lower() == "interests":
            for i in await list_interests(interests):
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
        await save_interests(interests) 
        print(
            f"\n[tokens in={usage.get('input_token_count')} "
            f"cached={usage.get('openai.cached_input_tokens')} "
            f"out={usage.get('output_token_count')}]\n"
        )


def run():
    asyncio.run(main())


if __name__ == "__main__":
    run()
