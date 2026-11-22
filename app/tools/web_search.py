"""Pre-built web search tool, hosted by OpenAI. We don't write any search code ourselves."""
from agent_framework.openai import OpenAIChatClient


def get_web_search_tool():
    return OpenAIChatClient.get_web_search_tool(search_context_size="medium")
