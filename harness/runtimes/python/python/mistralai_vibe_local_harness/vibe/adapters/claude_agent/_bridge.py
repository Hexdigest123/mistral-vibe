"""One Vibe session's Claude Code process, driven one Harness model step at a time.

Fork feature (AGENTS.md "Fork features"): the Claude Agent provider.

The Harness runs the agent loop: it asks for a completion, runs the tool calls
it returns, and asks again with their results. Claude Code runs a loop of its
own. The bridge fits one into the other the way OpenCode's provider does:
Claude Code sees Vibe's tools as MCP tools, and when it calls one the bridge
ends the step with that tool call and leaves the MCP call waiting. The next
completion carries the Harness's tool result, which answers the waiting call,
and Claude Code goes on. Vibe's own permissions, approvals and hooks therefore
apply to every call.

Tools run one at a time: a second call Claude Code makes while one waits stays
queued and becomes the next step.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
import json
import logging
import time
import uuid

from mistralai_vibe_local_harness.protocol import (
    RustMessage,
    RustToolMessage,
    RustUserMessage,
)
from mistralai_vibe_local_harness.vibe.adapters._provider_failure import (
    ProviderStreamError,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._messages import (
    assistant_fingerprint,
    checkpoint,
    fingerprint,
    interjection_note,
    spec_digest,
    tool_result,
    user_blocks,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._port import (
    ApiUsage,
    ClaudeClient,
    ClaudeEvent,
    ClientFactory,
    ProcessGone,
    SessionSpec,
    TextDelta,
    ThinkingDelta,
    ToolInvocation,
    ToolUseSeen,
    TurnEnd,
)

logger = logging.getLogger(__name__)

# How long a tool invocation waits for the assistant message naming its id.
TOOL_ID_WAIT_SECONDS = 2.0
# How long an interrupted turn may take to end before the process is dropped.
SETTLE_SECONDS = 10.0
INTERRUPTED_RESULT = {
    "content": [{"type": "text", "text": "The user interrupted this tool call."}],
    "is_error": True,
}

DeltaObserver = Callable[[str, str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class StepToolCall:
    id: str
    wire_name: str
    arguments_json: str


@dataclass(frozen=True, slots=True)
class Step:
    """One model step: what Claude wrote, and the tool call that ended it if any."""

    text: str
    thinking: str
    tool_call: StepToolCall | None
    usage: dict[str, object] | None
    stop_reason: str | None = None


class ClaudeAgentBridge:
    def __init__(
        self, factory: ClientFactory, *, id_wait: float = TOOL_ID_WAIT_SECONDS
    ) -> None:
        self._factory = factory
        self._id_wait = id_wait
        self._client: ClaudeClient | None = None
        self._digest: str | None = None
        self._claude_session: str | None = None
        # Fingerprints of the Harness history Claude's session reflects.
        self._known: list[str] = []
        # The invocation whose call the Harness holds, waiting for its result.
        self._handed: ToolInvocation | None = None
        self._seen: deque[ToolUseSeen] = deque()
        self._pushback: deque[ClaudeEvent] = deque()
        self._turn_open = False
        self._dirty = False
        # An interrupt ended the last turn: Claude kept the partial reply, which
        # the Harness may hold as an assistant message without tool calls.
        self._interrupted = False
        self._lock = asyncio.Lock()
        self.last_used = time.monotonic()

    @property
    def running(self) -> bool:
        return self._client is not None

    @property
    def waiting_on_tool(self) -> bool:
        return self._handed is not None

    @property
    def in_use(self) -> bool:
        return self._lock.locked()

    async def complete(
        self,
        history: Sequence[RustMessage],
        spec: SessionSpec,
        on_delta: DeltaObserver | None = None,
    ) -> Step:
        async with self._lock:
            self.last_used = time.monotonic()
            try:
                return await self._complete(history, spec, on_delta)
            except asyncio.CancelledError:
                # The step was abandoned mid-stream; the next one settles it.
                self._dirty = True
                raise
            finally:
                self.last_used = time.monotonic()

    async def close(self) -> None:
        async with self._lock:
            await self._shutdown()

    async def _complete(
        self,
        history: Sequence[RustMessage],
        spec: SessionSpec,
        on_delta: DeltaObserver | None,
    ) -> Step:
        if self._dirty:
            await self._settle()
        fingerprints = [fingerprint(message) for message in history]
        digest = spec_digest(
            spec.model, spec.system_prompt, spec.tools, spec.effort, spec.cwd
        )
        known = len(self._known)
        in_sync = (
            (self._client is not None or self._claude_session is not None)
            and len(fingerprints) >= known
            and fingerprints[:known] == self._known
        )
        tail = list(history[known:]) if in_sync else []
        if in_sync and self._client is not None and digest == self._digest:
            sent = await self._continue(tail)
        elif in_sync and self._can_resume(tail):
            # A stopped process, or new tools, prompt, model or effort, which
            # Claude Code takes only at start: restart it on its own transcript.
            sent = await self._resume(spec, digest, tail)
        else:
            sent = False
        if not sent:
            await self._rebuild(history, spec, digest)
        self._known = fingerprints
        step = await self._read_step(on_delta)
        self._known.append(
            assistant_fingerprint(step.tool_call.id if step.tool_call else None)
        )
        return step

    def _can_resume(self, tail: Sequence[RustMessage]) -> bool:
        return (
            self._claude_session is not None
            and self._handed is None
            and not self._turn_open
            and bool(tail)
            and all(isinstance(message, RustUserMessage) for message in tail)
        )

    async def _resume(
        self, spec: SessionSpec, digest: str, tail: Sequence[RustMessage]
    ) -> bool:
        try:
            await self._start(replace(spec, resume=self._claude_session), digest)
        except ProviderStreamError:
            logger.warning("Could not resume the Claude session; starting afresh")
            self._claude_session = None
            return False
        return await self._continue(tail)

    async def _continue(self, tail: Sequence[RustMessage]) -> bool:
        """Send Claude what it has not seen; False when the history went elsewhere."""
        client = self._client
        if client is None:
            return False
        if self._handed is not None:
            return self._answer(tail)
        if self._interrupted:
            tail = [m for m in tail if fingerprint(m) != assistant_fingerprint(None)]
        if self._turn_open or not tail:
            return False
        if not all(isinstance(message, RustUserMessage) for message in tail):
            return False
        await client.send(user_blocks(tail))
        self._turn_open = True
        self._interrupted = False
        return True

    def _answer(self, tail: Sequence[RustMessage]) -> bool:
        handed = self._handed
        assert handed is not None
        index = next(
            (
                i
                for i, message in enumerate(tail)
                if isinstance(message, RustToolMessage)
                and message.tool_call_id == handed.tool_use_id
            ),
            None,
        )
        if index is None:
            return False
        others = [*tail[:index], *tail[index + 1 :]]
        if not all(isinstance(message, RustUserMessage) for message in others):
            return False
        result = tail[index]
        assert isinstance(result, RustToolMessage)
        handed.resolve(tool_result(result, interjection_note(others)))
        self._handed = None
        return True

    async def _rebuild(
        self, history: Sequence[RustMessage], spec: SessionSpec, digest: str
    ) -> None:
        """Start a fresh Claude session from the whole history."""
        await self._start(replace(spec, resume=None), digest)
        assert self._client is not None
        start = len(history)
        while start > 0 and isinstance(history[start - 1], RustUserMessage):
            start -= 1
        earlier, prompt = history[:start], history[start:]
        content: list[dict[str, object]] = []
        if earlier:
            content.append({"type": "text", "text": checkpoint(earlier)})
        if prompt:
            content.extend(user_blocks(prompt))
        else:
            content.append({"type": "text", "text": "Continue from the checkpoint."})
        await self._client.send(content)
        self._turn_open = True

    async def _start(self, spec: SessionSpec, digest: str) -> None:
        await self._shutdown()
        client = self._factory(spec)
        await client.connect()
        self._client = client
        self._digest = digest

    async def _read_step(self, on_delta: DeltaObserver | None) -> Step:
        text: list[str] = []
        thinking: list[str] = []
        usage = _StepUsage()
        while True:
            event = await self._next_event()
            if isinstance(event, TextDelta):
                text.append(event.text)
                if on_delta is not None:
                    await on_delta(event.text, "")
            elif isinstance(event, ThinkingDelta):
                thinking.append(event.text)
                if on_delta is not None:
                    await on_delta("", event.text)
            elif isinstance(event, ApiUsage):
                usage.add(event)
            elif isinstance(event, ToolUseSeen):
                self._seen.append(event)
            elif isinstance(event, ToolInvocation):
                await self._attach_id(event, usage)
                self._handed = event
                call = StepToolCall(
                    id=event.tool_use_id or "",
                    wire_name=event.wire_name,
                    arguments_json=json.dumps(event.arguments, ensure_ascii=False),
                )
                return Step(
                    "".join(text), "".join(thinking), call, usage.total(), "tool_use"
                )
            elif isinstance(event, TurnEnd):
                self._turn_open = False
                self._seen.clear()
                self._claude_session = event.session_id or self._claude_session
                if event.is_error and not text:
                    raise ProviderStreamError(
                        event.error or "Claude Code ended the turn with an error.",
                        event.status,
                    )
                return Step(
                    "".join(text),
                    "".join(thinking),
                    None,
                    usage.total(),
                    event.stop_reason,
                )
            else:
                await self._shutdown()
                # Its transcript may be gone too: the next step starts afresh.
                self._claude_session = None
                raise ProviderStreamError(f"Claude Code stopped: {event.error}", None)

    async def _attach_id(self, invocation: ToolInvocation, usage: _StepUsage) -> None:
        """Give an invocation the id of the ``tool_use`` block it answers.

        Claude Code starts a tool as soon as its block is complete: the MCP call
        names no id and can arrive before the assistant message that does, and
        before the reply's final usage. A short wait reads ahead for both.
        """
        found = self._take_seen(invocation.wire_name)
        deadline = time.monotonic() + self._id_wait
        held: list[ClaudeEvent] = []
        while (found is None or not usage.settled) and (
            left := deadline - time.monotonic()
        ) > 0:
            try:
                event = await asyncio.wait_for(self._next_event(), left)
            except TimeoutError:
                break
            if isinstance(event, ToolUseSeen):
                self._seen.append(event)
                found = found or self._take_seen(invocation.wire_name)
            elif isinstance(event, ApiUsage):
                usage.add(event)
            else:
                held.append(event)
        self._pushback.extendleft(reversed(held))
        invocation.tool_use_id = (
            found.id if found is not None else f"toolu_vibe_{uuid.uuid4().hex[:24]}"
        )

    def _take_seen(self, wire_name: str) -> ToolUseSeen | None:
        for seen in self._seen:
            if seen.wire_name == wire_name:
                self._seen.remove(seen)
                return seen
        return None

    async def _next_event(self) -> ClaudeEvent:
        if self._pushback:
            return self._pushback.popleft()
        client = self._client
        if client is None:
            return ProcessGone("Claude Code is not running")
        return await client.events.get()

    async def _settle(self) -> None:
        """End the turn an abandoned step left running."""
        self._dirty = False
        client = self._client
        if client is None or not self._turn_open:
            return
        try:
            await client.interrupt()
            async with asyncio.timeout(SETTLE_SECONDS):
                while True:
                    event = await self._next_event()
                    if isinstance(event, ToolInvocation):
                        event.resolve(INTERRUPTED_RESULT)
                    elif isinstance(event, TurnEnd):
                        self._turn_open = False
                        self._interrupted = True
                        self._claude_session = event.session_id or self._claude_session
                        break
                    elif isinstance(event, ProcessGone):
                        await self._shutdown()
                        return
        except Exception:
            logger.warning(
                "Could not interrupt Claude Code; restarting it", exc_info=True
            )
            await self._shutdown()
            return
        self._seen.clear()
        self._pushback.clear()

    async def _shutdown(self) -> None:
        if self._handed is not None:
            self._handed.resolve(INTERRUPTED_RESULT)
            self._handed = None
        for event in self._pushback:
            if isinstance(event, ToolInvocation):
                event.resolve(INTERRUPTED_RESULT)
        self._pushback.clear()
        self._seen.clear()
        self._turn_open = False
        self._interrupted = False
        client, self._client = self._client, None
        self._digest = None
        if client is None:
            return
        while not client.events.empty():
            event = client.events.get_nowait()
            if isinstance(event, ToolInvocation):
                event.resolve(INTERRUPTED_RESULT)
        try:
            await client.close()
        except Exception:
            logger.warning("Could not close Claude Code cleanly", exc_info=True)


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


class _StepUsage:
    """The usage of the API replies one step streamed.

    Input counts come from the last reply; output counts add up, since a step
    can span replies (Claude Code answers a call to a tool it does not offer
    itself and asks again).
    """

    def __init__(self) -> None:
        self._current: dict[str, object] | None = None
        self._earlier_output = 0
        # Whether the current reply's closing usage (``message_delta``) arrived.
        self.settled = True

    def add(self, event: ApiUsage) -> None:
        if event.starts_reply:
            if self._current is not None:
                self._earlier_output += _int(self._current.get("output_tokens"))
            self._current = dict(event.usage)
            self.settled = False
        elif self._current is not None:
            self._current.update(event.usage)
            self.settled = True
        # Otherwise it closes a reply an earlier step already reported.

    def total(self) -> dict[str, object] | None:
        if self._current is None:
            return None
        output = _int(self._current.get("output_tokens")) + self._earlier_output
        return {**self._current, "output_tokens": output}


__all__ = ["ClaudeAgentBridge", "Step", "StepToolCall"]
