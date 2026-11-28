"""The Claude Code process as the bridge sees it: a port and the events it emits.

Fork feature (AGENTS.md "Fork features"): the Claude Agent provider.

``_sdk.py`` implements the port over the Claude Agent SDK; tests drive the
bridge with a fake. Every event lands on one queue in the order Claude Code
produced it, tool invocations included, so the bridge reads a single stream.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from mistralai_vibe_local_harness.vibe.adapters.claude_agent._messages import ToolSpec


@dataclass(frozen=True, slots=True)
class SessionSpec:
    """What a Claude Code process is started with; a change restarts it."""

    model: str
    system_prompt: str
    tools: tuple[ToolSpec, ...]
    effort: str | None = None
    cwd: str | None = None
    # A Claude session id to resume: its transcript is loaded at start.
    resume: str | None = None


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class ThinkingDelta:
    text: str


@dataclass(frozen=True, slots=True)
class ApiUsage:
    """One usage report of the API call Claude Code is streaming."""

    usage: dict[str, Any]
    # True at a call's start (``message_start``), which opens a new reply.
    starts_reply: bool = False


@dataclass(frozen=True, slots=True)
class ToolUseSeen:
    """A top-level ``tool_use`` block of one of the offered tools."""

    id: str
    wire_name: str


@dataclass(slots=True)
class ToolInvocation:
    """Claude Code calling one of the offered tools; it waits on ``result``."""

    wire_name: str
    arguments: dict[str, Any]
    result: asyncio.Future[dict[str, Any]] = field(
        default_factory=lambda: asyncio.get_running_loop().create_future()
    )
    tool_use_id: str | None = None

    def resolve(self, result: dict[str, Any]) -> None:
        if not self.result.done():
            self.result.set_result(result)


@dataclass(frozen=True, slots=True)
class TurnEnd:
    """Claude Code's result message: the turn it was running is over."""

    session_id: str | None
    is_error: bool = False
    error: str = ""
    status: int | None = None
    # ``aborted_streaming`` / ``aborted_tools`` after an interrupt.
    terminal_reason: str | None = None
    # The API's stop reason of the last reply (``end_turn``, ``max_tokens``).
    stop_reason: str | None = None


@dataclass(frozen=True, slots=True)
class ProcessGone:
    """The process exited or its stream failed."""

    error: str


ClaudeEvent = (
    TextDelta
    | ThinkingDelta
    | ApiUsage
    | ToolUseSeen
    | ToolInvocation
    | TurnEnd
    | ProcessGone
)


class ClaudeClient(Protocol):
    """One running Claude Code process."""

    events: asyncio.Queue[ClaudeEvent]

    async def connect(self) -> None: ...

    async def send(self, content: list[dict[str, Any]]) -> None: ...

    async def interrupt(self) -> None: ...

    async def close(self) -> None: ...


ClientFactory = Callable[[SessionSpec], ClaudeClient]


__all__ = [
    "ApiUsage",
    "ClaudeClient",
    "ClaudeEvent",
    "ClientFactory",
    "ProcessGone",
    "SessionSpec",
    "TextDelta",
    "ThinkingDelta",
    "ToolInvocation",
    "ToolUseSeen",
    "TurnEnd",
]
