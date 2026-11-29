"""Long-term memory of the user's interests, stored in a vector collection.

The agent gets tools (upsert / get / delete / search) from VectorCollectionContextProvider,
so it can save "I care about AI and Apple" and later find it by meaning ("chips" -> "Apple silicon").

InMemoryStore lives only in process memory, so we snapshot the collection to a JSON file
after each turn and load it back on startup. Swap InMemoryStore for a real connector
(e.g. Azure AI Search) later and the snapshot code can go away.
"""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from agent_framework import (
    InMemoryStore,
    VectorCollectionContextProvider,
    VectorStoreField,
    vectorstoremodel,
)
from agent_framework.openai import OpenAIEmbeddingClient

from app.config import settings

DATA_FILE = Path(__file__).resolve().parents[2] / "data" / "user_interests.json"


def _encode(record: "UserInterest") -> dict[str, Any]:
    embedding = record.embedding or f"{record.topic}. {record.note}".strip(". ")
    return {"id": record.id, "topic": record.topic, "note": record.note, "embedding": embedding}


@vectorstoremodel(collection_name="user_interests", encoder=_encode)
@dataclass
class UserInterest:
    id: Annotated[str, VectorStoreField("key")]
    topic: Annotated[str, VectorStoreField("data")]
    note: Annotated[str, VectorStoreField("data")] = ""
    embedding: Annotated[
        list[float] | str | None,
        VectorStoreField("vector", dimensions=settings.AZURE_OPENAI_EMBEDDING_DIMENSIONS),
    ] = None


class InterestMemoryProvider(VectorCollectionContextProvider):
    async def before_run(self, *, agent, session, context, state) -> None:
        await super().before_run(agent=agent, session=session, context=context, state=state)
        saved = await self.collection.get(top=100)
        if saved:
            lines = "\n".join(f"- {r.topic}" + (f": {r.note}" if r.note else "") for r in saved)
            context.extend_instructions(
                self.source_id,
                f"What you already remember about the user (use this to answer questions about them):\n{lines}",
            )


MEMORY_INSTRUCTIONS = [
    "You have a long-term memory of the user's interests in the user_interests collection.",
    "Whenever the user asks about themselves or their preferences, answer from the remembered "
    "interests listed below or use the search tool; never claim you don't know without checking.",
    "When the user states an interest, preference or dislike (e.g. 'I care about AI and Apple'), "
    "save it with upsert: one record per topic, id = short lowercase slug of the topic (e.g. 'apple'), "
    "topic = the topic, note = a short detail. Leave 'embedding' null; it is generated for you.",
    "When the user asks for news without naming a topic (e.g. 'what's new?'), search their interests "
    "first and tailor the web search to them.",
    "If the user says they no longer care about a topic, delete that record.",
]


def _embedding_client(async_client) -> OpenAIEmbeddingClient:
    return OpenAIEmbeddingClient(
        model=settings.AZURE_OPENAI_EMBEDDING_DEPLOYMENT_NAME,
        async_client=async_client,
    )


async def create_interest_memory(async_client):
    """Return (context_provider, collection). Loads saved interests from disk."""
    store = InMemoryStore(embedding_generator=_embedding_client(async_client))
    collection = store.get_collection(UserInterest)
    await collection.ensure_collection_exists()

    if DATA_FILE.exists():
        saved = [UserInterest(**row) for row in json.loads(DATA_FILE.read_text())]
        if saved:
            await collection.upsert(saved, generate_vectors=False)

    provider = InterestMemoryProvider(
        collection,
        source_id="user_interests",
        scope_filter=None, 
        instructions=MEMORY_INSTRUCTIONS,
        approval_mode="never_require",
    )
    return provider, collection


async def save_interests(collection) -> None:
    """Write the whole collection (including vectors) to the JSON snapshot."""
    records = await collection.get(top=1000, include_vectors=True)
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(
        json.dumps(
            [{"id": r.id, "topic": r.topic, "note": r.note, "embedding": list(r.embedding)} for r in records],
            indent=2,
        )
    )


async def list_interests(collection) -> list[UserInterest]:
    return list(await collection.get(top=1000))
