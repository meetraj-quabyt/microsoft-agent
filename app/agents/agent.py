"""Builds the Azure OpenAI client and the news agent (a harness agent). Routing uses SubQ: see subq_router.py."""
import ssl

import httpx
from agent_framework import Agent, create_harness_agent
from agent_framework.openai import OpenAIChatClient
from openai import AsyncAzureOpenAI

from app.config import settings
from app.prompts.instructions import NEWS_AGENT_INSTRUCTIONS, NEWS_HARNESS_INSTRUCTIONS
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


def create_news_agent(client: OpenAIChatClient, interest_tools: list, auto_approval_rules: list) -> Agent:

    return create_harness_agent(
        client,
        name="TechNewsAgent",
        harness_instructions=NEWS_HARNESS_INSTRUCTIONS,
        agent_instructions=NEWS_AGENT_INSTRUCTIONS,
        tools=[get_web_search_tool(), *interest_tools],
        disable_web_search=True,     
        disable_todo=True,            
        disable_mode=True,            
        disable_file_memory=True,     
        max_context_window_tokens=settings.NEWS_AGENT_CONTEXT_TOKENS, 
        max_output_tokens=settings.NEWS_AGENT_MAX_OUTPUT_TOKENS,
        auto_approval_rules=auto_approval_rules,
        default_options={"prompt_cache_key": "tech-news-agent", "store": False},
    )
