"""Loads settings from the .env file."""
import os
from dotenv import load_dotenv

load_dotenv()

AZURE_OPENAI_API_KEY = os.getenv("AZURE_OPENAI_API_KEY", "")
AZURE_OPENAI_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT", "")
AZURE_OPENAI_DEPLOYMENT_NAME = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-4.1-mini")
AZURE_OPENAI_API_VERSION = os.getenv("AZURE_OPENAI_API_VERSION", "2025-03-01-preview")
AZURE_OPENAI_TLS_MAX_VERSION = os.getenv("AZURE_OPENAI_TLS_MAX_VERSION", "")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://agent:agent@localhost:5434/news_agent")
SUBQ_API_KEY = os.getenv("SUBQ_API_KEY", "")
SUBQ_URL = os.getenv("SUBQ_URL", "https://api.subq.ai/v1/systemone")
SUBQ_MODEL = os.getenv("SUBQ_MODEL", "subq-snap-1.1")
NEWS_AGENT_CONTEXT_TOKENS = int(os.getenv("NEWS_AGENT_CONTEXT_TOKENS", "128000"))
NEWS_AGENT_MAX_OUTPUT_TOKENS = int(os.getenv("NEWS_AGENT_MAX_OUTPUT_TOKENS", "4096"))
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))
PENDING_APPROVAL_TTL_SECONDS = int(os.getenv("PENDING_APPROVAL_TTL_SECONDS", "900"))
