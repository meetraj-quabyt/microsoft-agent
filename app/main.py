"""Start the API server. Start Postgres first (docker compose up -d postgres), then run:  uv run app.main

API docs: http://localhost:8000/docs   (terminal chat instead: uv run app.cli)
"""
import uvicorn

from app.config import settings


def run():
    # One worker on purpose: turns waiting for approval live in this process's memory.
    uvicorn.run("app.api.server:app", host=settings.HOST, port=settings.PORT, workers=1)


if __name__ == "__main__":
    run()
