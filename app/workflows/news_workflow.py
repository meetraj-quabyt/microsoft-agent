
from dataclasses import dataclass, field

from agent_framework import Agent, Executor, Message, WorkflowBuilder, WorkflowContext, handler
from psycopg_pool import AsyncConnectionPool
from typing_extensions import Never

from app.agents.agent import create_chat_client, create_news_agent
from app.agents.subq_router import RouteFlags, decide_route
from app.memory.conversations import recent_messages, save_turn
from app.memory.interests import InterestStore, format_interests, make_interest_tools

HISTORY_LIMIT = 10


@dataclass
class TurnInput:
    conversation_id: str
    text: str


@dataclass
class RouteDecision:
    turn: TurnInput
    flags: RouteFlags
    router_tokens: int


@dataclass
class NewsRequest:
    decision: RouteDecision
    context: list[Message] = field(default_factory=list)


@dataclass
class TurnSummary:
    needs_interests: bool
    needs_history: bool
    reason: str
    history_messages: int
    router_tokens: int
    input_tokens: int | None
    cached_tokens: int | None
    output_tokens: int | None


class RouterExecutor(Executor):

    def __init__(self):
        super().__init__(id="router")

    @handler
    async def route(self, turn: TurnInput, ctx: WorkflowContext[RouteDecision]) -> None:
        try:
            flags, tokens = await decide_route(turn.text)
        except Exception as exc: 
            flags = RouteFlags(needs_interests=True, needs_history=True, reason=f"router fallback ({exc.__class__.__name__})")
            tokens = 0
        await ctx.send_message(RouteDecision(turn, flags, tokens))


class ContextLoaderExecutor(Executor):
    """Loads only the context the router asked for from Postgres."""

    def __init__(self, pool: AsyncConnectionPool, interests: InterestStore):
        super().__init__(id="context_loader")
        self.pool = pool
        self.interests = interests

    @handler
    async def load(self, decision: RouteDecision, ctx: WorkflowContext[NewsRequest]) -> None:
        context: list[Message] = []
        if decision.flags.needs_interests:
            context.append(Message("system", [format_interests(await self.interests.list())]))
        if decision.flags.needs_history:
            context.extend(await recent_messages(self.pool, decision.turn.conversation_id, HISTORY_LIMIT))
        await ctx.send_message(NewsRequest(decision, context))


class NewsAgentExecutor(Executor):
    """Runs the news agent on (context + new message), streams the reply, saves the turn."""

    def __init__(self, pool: AsyncConnectionPool, news_agent: Agent):
        super().__init__(id="news_agent")
        self.pool = pool
        self.news_agent = news_agent

    @handler
    async def answer(self, request: NewsRequest, ctx: WorkflowContext[Never, str | TurnSummary]) -> None:
        decision = request.decision
        user_message = Message("user", [decision.turn.text])

        stream = self.news_agent.run([*request.context, user_message], stream=True)
        reply = ""
        async for update in stream:
            if update.text and update.text != reply:
                reply += update.text
                await ctx.yield_output(update.text)
        response = await stream.get_final_response()
        await save_turn(self.pool, decision.turn.conversation_id, [user_message, *response.messages])

        usage = response.usage_details or {}
        history_count = sum(1 for m in request.context if m.role != "system")
        await ctx.yield_output(
            TurnSummary(
                needs_interests=decision.flags.needs_interests,
                needs_history=decision.flags.needs_history,
                reason=decision.flags.reason,
                history_messages=history_count,
                router_tokens=decision.router_tokens,
                input_tokens=usage.get("input_token_count"),
                cached_tokens=usage.get("openai.cached_input_tokens"),
                output_tokens=usage.get("output_token_count"),
            )
        )


def build_news_workflow(pool: AsyncConnectionPool):
    """Return (workflow, interest_store)."""
    client = create_chat_client()
    interests = InterestStore(pool)

    router = RouterExecutor()
    context_loader = ContextLoaderExecutor(pool, interests)
    news_agent = NewsAgentExecutor(pool, create_news_agent(client, make_interest_tools(interests)))

    workflow = (
        WorkflowBuilder(start_executor=router)
        .add_edge(router, context_loader)
        .add_edge(context_loader, news_agent)
        .build()
    )
    return workflow, interests
