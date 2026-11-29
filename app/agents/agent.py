"""Builds the news agent."""
import ssl

import httpx
from agent_framework import Agent
from agent_framework.openai import OpenAIChatClient
from openai import AsyncAzureOpenAI
from psycopg_pool import AsyncConnectionPool

from app.prompts.instructions import NEWS_AGENT_INSTRUCTIONS
from app.config import settings
from app.memory.conversations import PostgresHistoryProvider
from app.memory.interests import create_interest_memory
from app.tools.web_search import get_web_search_tool

def _http_client() -> httpx.AsyncClient | None:
    """Optionally cap the TLS version (some networks drop TLS 1.3 handshakes)."""
    if settings.AZURE_OPENAI_TLS_MAX_VERSION == "1.2":
        ctx = ssl.create_default_context()
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        return httpx.AsyncClient(verify=ctx)
    return None


async def create_news_agent(pool: AsyncConnectionPool):
    azure_client = AsyncAzureOpenAI(
        api_key=settings.AZURE_OPENAI_API_KEY,
        azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
        api_version=settings.AZURE_OPENAI_API_VERSION,
        http_client=_http_client(),
    )
    client = OpenAIChatClient(
        model=settings.AZURE_OPENAI_DEPLOYMENT_NAME, async_client=azure_client
    )
    interest_memory, interests = create_interest_memory(pool)
    agent = Agent(
        client,
        instructions=NEWS_AGENT_INSTRUCTIONS,
        name="TechNewsAgent",
        tools=[get_web_search_tool()],
        context_providers=[PostgresHistoryProvider(pool), interest_memory],
        default_options={"prompt_cache_key": "tech-news-agent", "store": False},
    )
    return agent, interests
