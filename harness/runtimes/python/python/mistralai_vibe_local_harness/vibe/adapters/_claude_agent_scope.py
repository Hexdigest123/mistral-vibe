"""Marks the completions that are a session's agent steps.

Fork feature (AGENTS.md "Fork features"): the Claude Agent provider. Kept free
of imports so the Harness's action executor can mark every step cheaply.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
import sys

_SESSION: ContextVar[str | None] = ContextVar("claude_agent_session", default=None)


@contextmanager
def claude_agent_session(session_id: str | None, *, agent: bool) -> Iterator[None]:
    """Mark the completions run inside as the agent steps of ``session_id``."""
    token = _SESSION.set(session_id if agent and session_id else None)
    try:
        yield
    finally:
        _SESSION.reset(token)


def current_session() -> str | None:
    return _SESSION.get()


async def close_claude_agent_session(session_id: str) -> None:
    """Stop a session's Claude Code process; nothing to do if none ever ran."""
    registry = sys.modules.get(_REGISTRY_MODULE)
    if registry is not None:
        await registry.REGISTRY.close(session_id)


_REGISTRY_MODULE = "mistralai_vibe_local_harness.vibe.adapters.claude_agent._registry"


__all__ = ["claude_agent_session", "close_claude_agent_session", "current_session"]
