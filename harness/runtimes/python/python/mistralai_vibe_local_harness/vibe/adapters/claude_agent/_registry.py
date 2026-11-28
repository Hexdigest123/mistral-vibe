"""Which Claude Code process a completion belongs to, and when one stops.

Fork feature (AGENTS.md "Fork features"): the Claude Agent provider.

An agent step of a Vibe session runs on that session's long-lived process;
the Harness marks it with ``_scope.claude_agent_session`` around the call. Any
other completion (a title, a compaction summary, a utility call) runs on a
throwaway process without tools. A process idle for ``IDLE_SECONDS`` stops;
the next step resumes its Claude session. One whose tool call the Harness
still holds counts as busy for up to ``TOOL_IDLE_SECONDS``.
"""

from __future__ import annotations

import asyncio
import logging
import time

from mistralai_vibe_local_harness.vibe.adapters.claude_agent._bridge import (
    ClaudeAgentBridge,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._port import ClientFactory
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._sdk import SdkClaudeClient

logger = logging.getLogger(__name__)

IDLE_SECONDS = 5 * 60
TOOL_IDLE_SECONDS = 60 * 60
# A stopped session's bridge keeps what it needs to resume for this long.
FORGET_SECONDS = 24 * 60 * 60
REAP_INTERVAL_SECONDS = 60


class BridgeRegistry:
    def __init__(self, factory: ClientFactory = SdkClaudeClient) -> None:
        self.factory = factory
        self._bridges: dict[str, ClaudeAgentBridge] = {}
        self._reaper: asyncio.Task[None] | None = None

    def bridge(self, session_id: str) -> ClaudeAgentBridge:
        bridge = self._bridges.get(session_id)
        if bridge is None:
            bridge = self._bridges[session_id] = ClaudeAgentBridge(self.factory)
        self._ensure_reaper()
        return bridge

    def one_shot(self) -> ClaudeAgentBridge:
        return ClaudeAgentBridge(self.factory)

    async def reap(self, now: float | None = None) -> None:
        """Stop idle processes and forget long-stopped sessions."""
        now = time.monotonic() if now is None else now
        for session_id, bridge in list(self._bridges.items()):
            if bridge.in_use:
                continue
            idle = now - bridge.last_used
            if bridge.running:
                limit = TOOL_IDLE_SECONDS if bridge.waiting_on_tool else IDLE_SECONDS
                if idle > limit:
                    logger.info("Stopping idle Claude Code for session %s", session_id)
                    await bridge.close()
            elif idle > FORGET_SECONDS:
                del self._bridges[session_id]

    async def close(self, session_id: str) -> None:
        """Stop a session's process; its next step resumes the Claude session."""
        bridge = self._bridges.get(session_id)
        if bridge is not None:
            await bridge.close()

    async def close_all(self) -> None:
        bridges, self._bridges = list(self._bridges.values()), {}
        if self._reaper is not None:
            self._reaper.cancel()
            self._reaper = None
        for bridge in bridges:
            await bridge.close()

    def _ensure_reaper(self) -> None:
        loop = asyncio.get_running_loop()
        reaper = self._reaper
        if reaper is not None and not reaper.done() and reaper.get_loop() is loop:
            return
        self._reaper = loop.create_task(
            self._reap_forever(), name="claude-agent-reaper"
        )

    async def _reap_forever(self) -> None:
        while True:
            await asyncio.sleep(REAP_INTERVAL_SECONDS)
            try:
                await self.reap()
            except Exception:
                logger.warning(
                    "Could not stop idle Claude Code processes", exc_info=True
                )


REGISTRY = BridgeRegistry()


__all__ = ["REGISTRY", "BridgeRegistry"]
