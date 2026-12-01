"""Builds the Azure OpenAI client and the two agents used by the workflow."""
import ssl

import httpx
from agent_framework import Agent
from agent_framework.openai import OpenAIChatClient
from openai import AsyncAzureOpenAI

from app.config import settings
from app.prompts.instructions import NEWS_AGENT_INSTRUCTIONS, ROUTER_INSTRUCTIONS
from app.tools.web_search import get_web_search_tool


def _http_client() -> httpx.AsyncClient | None:
    """Optionally cap the TLS version (some networks drop TLS 1.3 handshakes)."""
    if settings.AZURE_OPENAI_TLS_MAX_VERSION == "1.2":
        ctx = ssl.create_default_context()
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        return httpx.AsyncClient(verify=ctx)
    return None


def create_chat_client() -> OpenAIChatClient:
    azure_client = AsyncAzureOpenAI(
        api_key=settings.AZURE_OPENAI_API_KEY,
        azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
        api_version=settings.AZURE_OPENAI_API_VERSION,
        http_client=_http_client(),
    )
    return OpenAIChatClient(model=settings.AZURE_OPENAI_DEPLOYMENT_NAME, async_client=azure_client)


def create_router_agent(client: OpenAIChatClient) -> Agent:
    """Small, tool-less agent that only classifies the next message."""
    return Agent(
        client,
        instructions=ROUTER_INSTRUCTIONS,
        name="Router",
        default_options={"store": False},
    )


def create_news_agent(client: OpenAIChatClient, interest_tools: list) -> Agent:
    """The agent that answers. It gets NO history or interests on its own; the workflow
    passes in only the context the router asked for."""
    return Agent(
        client,
        instructions=NEWS_AGENT_INSTRUCTIONS,
        name="TechNewsAgent",
        tools=[get_web_search_tool(), *interest_tools],
        default_options={"prompt_cache_key": "tech-news-agent", "store": False},
    )
