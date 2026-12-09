
import json
from dataclasses import dataclass, field

from agent_framework import (
    Agent,
    AgentSession,
    Content,
    Executor,
    Message,
    WorkflowBuilder,
    WorkflowContext,
    handler,
    response_handler,
)
from psycopg_pool import AsyncConnectionPool
from typing_extensions import Never

from app.agents.agent import create_chat_client, create_news_agent
from app.agents.subq_router import RouteFlags, decide_route
from app.memory.conversations import recent_messages, save_turn
from app.memory.interests import InterestStore, format_interests, make_auto_approval_rules, make_interest_tools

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


@dataclass
class ApprovalRequest:
    """Sent out of the workflow when the agent wants to change long-term memory."""
    tool: str             
    arguments: dict
    request: Content      

    def describe(self) -> str:
        if self.tool == "save_interest":
            note = f" ({self.arguments['note']})" if self.arguments.get("note") else ""
            return f"Save interest '{self.arguments.get('topic', self.arguments.get('id'))}'{note}"
        if self.tool == "delete_interest":
            return f"Forget interest '{self.arguments.get('id')}'"
        return f"Run {self.tool}({self.arguments})"


@dataclass
class _Turn:
    """One user turn in progress. Kept on the executor while it waits for approvals."""
    request: NewsRequest
    session: AgentSession
    messages: list[Message]                
    usage: dict = field(default_factory=dict)
    waiting_for: int = 0
    answers: list[Content] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)  # what the user said no to this turn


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

    def __init__(self, pool: AsyncConnectionPool, news_agent: Agent):
        super().__init__(id="news_agent")
        self.pool = pool
        self.news_agent = news_agent
        self._pending: _Turn | None = None

    @handler
    async def answer(self, request: NewsRequest, ctx: WorkflowContext[Never, str | TurnSummary]) -> None:
        user_message = Message("user", [request.decision.turn.text])
        turn = _Turn(request, self.news_agent.create_session(), [user_message])
        await self._run_agent(turn, [*request.context, user_message], ctx)

    @response_handler
    async def on_approval(
        self,
        original_request: ApprovalRequest,
        approved: bool,
        ctx: WorkflowContext[Never, str | TurnSummary],
    ) -> None:
        turn = self._pending
        if turn is None:
            return
        turn.answers.append(original_request.request.to_function_approval_response(approved=approved))
        if not approved:
            turn.rejected.append(original_request.describe())
        if len(turn.answers) < turn.waiting_for:
            return
        contents = list(turn.answers)
        if turn.rejected:
            contents.append(Content.from_text(
                "[app note] The user declined: " + "; ".join(turn.rejected) + ". "
                "That was their choice, not an error. It is NOT saved and NOT noted: don't say you noted, "
                "remembered or will track it, and don't offer to save it again."
            ))
        answers = Message("user", contents)
        turn.messages.append(answers)
        await self._run_agent(turn, [answers], ctx)

    async def _run_agent(self, turn: _Turn, messages: list[Message], ctx: WorkflowContext[Never, str | TurnSummary]) -> None:
        stream = self.news_agent.run(messages, session=turn.session, stream=True)
        # The stream sends each message's text as chunks, then repeats the whole text once more
        # when that message is done. Track text per message so the repeat is skipped, even when
        # the reply has several messages (text, tool call, more text).
        streamed: dict[str | None, str] = {}
        async for update in stream:
            if not update.text:
                continue
            so_far = streamed.get(update.message_id, "")
            if so_far and update.text == so_far:
                continue
            text = update.text
            if not so_far and any(streamed.values()):
                text = "\n\n" + text  # a new message after earlier text: keep them apart
            streamed[update.message_id] = so_far + update.text
            await ctx.yield_output(text)
        response = await stream.get_final_response()
        turn.messages.extend(response.messages)
        for key, value in (response.usage_details or {}).items():
            if isinstance(value, int):
                turn.usage[key] = turn.usage.get(key, 0) + value

        approvals = [c for c in response.user_input_requests if c.type == "function_approval_request"]
        if approvals:
            turn.waiting_for, turn.answers = len(approvals), []
            self._pending = turn
            for content in approvals:
                call = content.function_call
                args = call.arguments if isinstance(call.arguments, dict) else json.loads(call.arguments or "{}")
                await ctx.request_info(request_data=ApprovalRequest(call.name, args, content), response_type=bool)
            return

        self._pending = None
        await self._finish(turn, ctx)

    async def _finish(self, turn: _Turn, ctx: WorkflowContext[Never, str | TurnSummary]) -> None:
        decision = turn.request.decision
        await save_turn(self.pool, decision.turn.conversation_id, turn.messages)
        history_count = sum(1 for m in turn.request.context if m.role != "system")
        await ctx.yield_output(
            TurnSummary(
                needs_interests=decision.flags.needs_interests,
                needs_history=decision.flags.needs_history,
                reason=decision.flags.reason,
                history_messages=history_count,
                router_tokens=decision.router_tokens,
                input_tokens=turn.usage.get("input_token_count"),
                cached_tokens=turn.usage.get("openai.cached_input_tokens"),
                output_tokens=turn.usage.get("output_token_count"),
            )
        )


def build_news_agent(pool: AsyncConnectionPool) -> Agent:
    """The harness news agent and its Azure OpenAI client. Safe to share across workflows:
    all per-turn state lives in the AgentSession each turn creates."""
    interests = InterestStore(pool)
    return create_news_agent(
        create_chat_client(), make_interest_tools(interests), make_auto_approval_rules(interests)
    )


def build_news_workflow(pool: AsyncConnectionPool, news_agent: Agent | None = None):
    """Return (workflow, interest_store).

    A workflow holds one turn's state while it waits for approvals, so the API builds one per
    turn and passes the shared `news_agent` in. The CLI builds one and reuses it.
    """
    interests = InterestStore(pool)

    router = RouterExecutor()
    context_loader = ContextLoaderExecutor(pool, interests)
    news_agent_executor = NewsAgentExecutor(pool, news_agent or build_news_agent(pool))

    workflow = (
        WorkflowBuilder(start_executor=router)
        .add_edge(router, context_loader)
        .add_edge(context_loader, news_agent_executor)
        .build()
    )
    return workflow, interests
