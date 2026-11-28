"""A scripted Claude Code process for the Claude Agent bridge (fork feature).

Each ``send`` runs the next turn script, which pushes the events Claude Code
would stream. A script may call a tool: ``call_tool`` pushes the invocation
and returns it, so the script can await its result and go on, as Claude Code
does after an MCP call returns.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

from mistralai_vibe_local_harness.vibe.adapters.claude_agent._port import (
    ApiUsage,
    ClaudeEvent,
    SessionSpec,
    TextDelta,
    ToolInvocation,
    ToolUseSeen,
    TurnEnd,
)

TurnScript = Callable[["FakeClaudeClient"], Coroutine[Any, Any, None]]


class FakeClaudeClient:
    def __init__(self, spec: SessionSpec, factory: FakeClaude) -> None:
        self.spec = spec
        self.events: asyncio.Queue[ClaudeEvent] = asyncio.Queue()
        self.sent: list[list[dict[str, Any]]] = []
        self.interrupts = 0
        self.closed = False
        self._factory = factory
        self._tasks: list[asyncio.Task[None]] = []

    async def connect(self) -> None:
        if self._factory.fail_connect is not None:
            raise self._factory.fail_connect

    async def send(self, content: list[dict[str, Any]]) -> None:
        self.sent.append(content)
        script = self._factory.turns.pop(0)
        self._tasks.append(asyncio.create_task(script(self)))

    async def interrupt(self) -> None:
        self.interrupts += 1
        await self.events.put(
            TurnEnd(
                session_id=self._factory.session_id, terminal_reason="aborted_streaming"
            )
        )

    async def close(self) -> None:
        self.closed = True
        for task in self._tasks:
            task.cancel()

    async def push(self, *events: ClaudeEvent) -> None:
        for event in events:
            await self.events.put(event)

    async def reply(self, text: str, *, output_tokens: int = 5) -> None:
        await self.push(
            ApiUsage({"input_tokens": 100, "output_tokens": 1}, starts_reply=True),
            TextDelta(text),
            ApiUsage({"output_tokens": output_tokens}),
        )

    async def end(self, **fields: Any) -> None:
        await self.push(TurnEnd(session_id=self._factory.session_id, **fields))

    async def call_tool(
        self, wire_name: str, arguments: dict[str, Any], tool_use_id: str
    ) -> dict[str, Any]:
        """Call a tool as Claude Code does, the block id after the call, and wait."""
        invocation = ToolInvocation(wire_name, arguments)
        await self.push(invocation, ToolUseSeen(tool_use_id, wire_name))
        return await invocation.result


class FakeClaude:
    """The client factory: every client it made, and the turns still to run."""

    def __init__(self, *turns: TurnScript, session_id: str = "claude-1") -> None:
        self.turns = list(turns)
        self.session_id = session_id
        self.clients: list[FakeClaudeClient] = []
        self.fail_connect: Exception | None = None

    def __call__(self, spec: SessionSpec) -> FakeClaudeClient:
        client = FakeClaudeClient(spec, self)
        self.clients.append(client)
        return client

    @property
    def client(self) -> FakeClaudeClient:
        return self.clients[-1]


class FakeModelPicker:
    """The SDK client's model selection and ``/context`` reading, as model
    listing uses them: ``windows`` maps a model id to the window Claude Code
    reports for it; a model it lacks fails to select, as an unknown one does.
    """

    def __init__(self, windows: dict[str, int], *, slow: set[str] | None = None):
        self.windows = windows
        self.slow = slow or set()
        self.selected: list[str] = []
        self._model: str | None = None

    async def set_model(self, model: str) -> None:
        self.selected.append(model)
        if model in self.slow:
            await asyncio.sleep(3600)
        if model not in self.windows:
            raise RuntimeError(f"Model '{model}' not found")
        self._model = model

    async def get_context_usage(self) -> dict[str, Any]:
        window = self.windows[self._model] if self._model else 0
        return {"model": self._model, "rawMaxTokens": window, "maxTokens": window}
