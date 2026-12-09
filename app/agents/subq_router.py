"""Routing with SubQ's decision model (subq-snap-1.1) instead of an LLM agent.

SubQ doesn't write text: it answers yes/no questions with a probability.
We ask it two questions about the user's message and turn the probabilities into flags.
"""
from dataclasses import dataclass

import httpx

from app.config import settings

INTERESTS_THRESHOLD = 0.5
HISTORY_THRESHOLD = 0.4

QUESTIONS = {
    "needs_interests": {
        "type": "noul",
        "instructions": (
            "Does a tech news assistant need the user's saved interests to answer this message?"
        ),
        "criteria": {
            "true": (
                "News requests without a specific topic ('what's new?', 'any news for me?', "
                "'today's headlines'), or ANY question about the user's own likes, preferences or "
                "choices, even when topics are named ('what do you know about me?', 'what are my "
                "interests?', 'what do I prefer, k8s or ECS?', 'which one do I like?', 'do I like "
                "Apple?', 'which should I pick based on what I like?')."
            ),
            "false": (
                "A general question or news request about a named topic that does not ask about the "
                "user ('latest Nvidia news', 'Kubernetes vs ECS differences'), or the user is only "
                "stating or removing an interest ('I like F1', 'I prefer X over Y', "
                "'I don't care about crypto anymore')."
            ),
        },
    },
    "needs_history": {
        "type": "noul",
        "instructions": "Does this message refer to the earlier conversation?",
        "criteria": {
            "true": (
                "Uses 'that', 'it', 'those', 'the second one', 'more about this', 'summarize that', "
                "'you said', 'earlier', or is a short follow-up that doesn't make sense alone "
                "('and Apple?', 'why?', 'more')."
            ),
            "false": (
                "Stands on its own ('latest AI news', 'what do you know about me?'), or states or "
                "removes an interest, even with 'also' or 'too' ('I'm also into quantum computing')."
            ),
        },
    },
}


@dataclass
class RouteFlags:
    needs_interests: bool
    needs_history: bool
    reason: str


async def decide_route(text: str) -> tuple[RouteFlags, int]:
    """Ask SubQ which context the message needs. Returns (flags, tokens used)."""
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(
            settings.SUBQ_URL,
            headers={"Authorization": f"Bearer {settings.SUBQ_API_KEY}"},
            json={"model": settings.SUBQ_MODEL, "state": text, "questions": QUESTIONS},
        )
        response.raise_for_status()
    data = response.json()
    answers = data["answers"]
    p_interests = float(answers["needs_interests"]["noul"])
    p_history = float(answers["needs_history"]["noul"])
    flags = RouteFlags(
        needs_interests=p_interests >= INTERESTS_THRESHOLD,
        needs_history=p_history >= HISTORY_THRESHOLD,
        reason=f"subq p(interests)={p_interests:.2f} p(history)={p_history:.2f}",
    )
    usage = data.get("usage") or {}
    return flags, (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)
