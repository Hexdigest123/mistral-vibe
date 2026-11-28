"""Fork feature guard (AGENTS.md "Fork features"): the Claude Agent bridge runs
one Vibe session on one Claude Code process, one Harness model step at a time.
Never delete, skip or weaken these tests.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from mistralai_vibe_local_harness.protocol import (
    RustAssistantMessage,
    RustImageContentBlock,
    RustJsonToolArguments,
    RustMessage,
    RustModelToolCallPart,
    RustTextContentBlock,
    RustToolMessage,
    RustUserMessage,
)
from mistralai_vibe_local_harness.vibe.adapters._provider_failure import (
    ProviderStreamError,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._bridge import (
    ClaudeAgentBridge,
    Step,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._messages import ToolSpec
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._port import (
    ProcessGone,
    SessionSpec,
)
from tests.stubs.fake_claude_client import FakeClaude, FakeClaudeClient

READ = ToolSpec("read_file", "read_file", "Read a file", {"type": "object"})
SPEC = SessionSpec(model="claude-opus-5-5", system_prompt="Be Vibe.", tools=(READ,))


def user(text: str, image: str | None = None) -> RustUserMessage:
    content: list[Any] = [RustTextContentBlock(text=text)]
    if image is not None:
        content.append(RustImageContentBlock(data=image, mime_type="image/png"))
    return RustUserMessage(content=content)


def assistant(step: Step) -> RustAssistantMessage:
    parts: list[Any] = []
    if step.text:
        parts.append(RustTextContentBlock(text=step.text))
    if step.tool_call is not None:
        raw = step.tool_call.arguments_json
        parts.append(
            RustModelToolCallPart(
                id=step.tool_call.id,
                name=step.tool_call.wire_name,
                arguments=RustJsonToolArguments(raw=raw, value=json.loads(raw)),
            )
        )
    return RustAssistantMessage(content=parts or [RustTextContentBlock(text=" ")])


def tool(step: Step, text: str, *, failed: bool = False) -> RustToolMessage:
    assert step.tool_call is not None
    return RustToolMessage(
        tool_call_id=step.tool_call.id,
        name=step.tool_call.wire_name,
        outcome="failure" if failed else "success",
        content=[RustTextContentBlock(text=text)],
    )


def sent_text(client: FakeClaudeClient, index: int = -1) -> str:
    return "\n".join(
        block["text"] for block in client.sent[index] if block["type"] == "text"
    )


def answers(text: str):
    async def turn(client: FakeClaudeClient) -> None:
        await client.reply(text)
        await client.end(stop_reason="end_turn")

    return turn


def reads_then_answers(results: list[dict[str, Any]]):
    async def turn(client: FakeClaudeClient) -> None:
        await client.reply("Reading.")
        results.append(
            await client.call_tool("read_file", {"path": "a.py"}, "toolu_read")
        )
        await client.reply("It prints hi.")
        await client.end(stop_reason="end_turn")

    return turn


@pytest.mark.asyncio
async def test_a_text_turn_streams_and_ends_the_step() -> None:
    claude = FakeClaude(answers("Hello."))
    bridge = ClaudeAgentBridge(claude)
    deltas: list[tuple[str, str]] = []

    async def observe(text: str, reasoning: str) -> None:
        deltas.append((text, reasoning))

    step = await bridge.complete([user("hi")], SPEC, observe)
    assert (step.text, step.tool_call, step.stop_reason) == ("Hello.", None, "end_turn")
    assert step.usage == {"input_tokens": 100, "output_tokens": 5}
    assert deltas == [("Hello.", "")]
    assert sent_text(claude.client) == "hi"
    assert claude.client.spec.tools == (READ,)


@pytest.mark.asyncio
async def test_a_tool_call_ends_the_step_and_its_result_resumes_claude() -> None:
    results: list[dict[str, Any]] = []
    claude = FakeClaude(reads_then_answers(results))
    bridge = ClaudeAgentBridge(claude)
    history: list[RustMessage] = [user("what does a.py do?")]

    first = await bridge.complete(history, SPEC)
    assert first.text == "Reading."
    assert first.tool_call is not None
    # The id comes from Claude's tool_use block, which arrived after the call.
    assert first.tool_call.id == "toolu_read"
    assert json.loads(first.tool_call.arguments_json) == {"path": "a.py"}
    assert bridge.waiting_on_tool

    history += [assistant(first), tool(first, "print('hi')")]
    second = await bridge.complete(history, SPEC)
    assert (second.text, second.tool_call) == ("It prints hi.", None)
    assert results == [
        {"content": [{"type": "text", "text": "print('hi')"}], "is_error": False}
    ]
    # One process, one message sent: the result went back through the MCP call.
    assert len(claude.clients) == 1 and len(claude.client.sent) == 1


@pytest.mark.asyncio
async def test_a_failed_tool_reports_an_error_result() -> None:
    results: list[dict[str, Any]] = []
    bridge = ClaudeAgentBridge(FakeClaude(reads_then_answers(results)))
    history: list[RustMessage] = [user("read a.py")]
    first = await bridge.complete(history, SPEC)
    history += [assistant(first), tool(first, "denied by the user", failed=True)]
    await bridge.complete(history, SPEC)
    assert results[0]["is_error"] is True


@pytest.mark.asyncio
async def test_a_message_typed_during_a_tool_call_rides_on_its_result() -> None:
    results: list[dict[str, Any]] = []
    bridge = ClaudeAgentBridge(FakeClaude(reads_then_answers(results)))
    history: list[RustMessage] = [user("read a.py")]
    first = await bridge.complete(history, SPEC)
    history += [assistant(first), tool(first, "print('hi')"), user("also check b.py")]
    await bridge.complete(history, SPEC)
    text = results[0]["content"][0]["text"]
    assert text.startswith("print('hi')")
    assert "also check b.py" in text


@pytest.mark.asyncio
async def test_a_follow_up_turn_sends_only_the_new_message() -> None:
    claude = FakeClaude(answers("One."), answers("Two."))
    bridge = ClaudeAgentBridge(claude)
    history: list[RustMessage] = [user("first")]
    step = await bridge.complete(history, SPEC)
    history += [assistant(step), user("second")]
    step = await bridge.complete(history, SPEC)
    assert step.text == "Two."
    assert len(claude.clients) == 1
    assert sent_text(claude.client) == "second"


@pytest.mark.asyncio
async def test_history_claude_has_not_seen_goes_out_as_a_checkpoint() -> None:
    claude = FakeClaude(answers("Sure."))
    bridge = ClaudeAgentBridge(claude)
    history: list[RustMessage] = [
        user("earlier question"),
        RustAssistantMessage(content=[RustTextContentBlock(text="earlier answer")]),
        user("now this"),
    ]
    await bridge.complete(history, SPEC)
    sent = sent_text(claude.client)
    assert sent.startswith("<conversation-checkpoint>")
    assert "earlier question" in sent and "earlier answer" in sent
    assert sent.endswith("now this")


@pytest.mark.asyncio
async def test_an_edited_history_starts_a_fresh_claude_session() -> None:
    claude = FakeClaude(answers("One."), answers("Fresh."))
    bridge = ClaudeAgentBridge(claude)
    history: list[RustMessage] = [user("first")]
    await bridge.complete(history, SPEC)
    # A compaction replaced the history with its summary.
    compacted: list[RustMessage] = [
        user("summary of before"),
        RustAssistantMessage(content=[RustTextContentBlock(text="Noted.")]),
        user("go on"),
    ]
    await bridge.complete(compacted, SPEC)
    assert len(claude.clients) == 2
    assert claude.clients[0].closed
    assert claude.client.spec.resume is None
    assert "<conversation-checkpoint>" in sent_text(claude.client)


@pytest.mark.asyncio
async def test_new_tools_restart_claude_on_its_own_session() -> None:
    claude = FakeClaude(answers("One."), answers("Two."), session_id="claude-abc")
    bridge = ClaudeAgentBridge(claude)
    history: list[RustMessage] = [user("first")]
    step = await bridge.complete(history, SPEC)
    history += [assistant(step), user("second")]
    grep = ToolSpec("grep", "grep", "Search", {"type": "object"})
    await bridge.complete(
        history, SessionSpec(**{**_fields(SPEC), "tools": (READ, grep)})
    )
    assert len(claude.clients) == 2
    assert claude.client.spec.resume == "claude-abc"
    assert sent_text(claude.client) == "second"


@pytest.mark.asyncio
async def test_a_stopped_process_resumes_its_claude_session() -> None:
    claude = FakeClaude(answers("One."), answers("Two."), session_id="claude-abc")
    bridge = ClaudeAgentBridge(claude)
    history: list[RustMessage] = [user("first")]
    step = await bridge.complete(history, SPEC)
    await bridge.close()
    assert not bridge.running
    history += [assistant(step), user("second")]
    await bridge.complete(history, SPEC)
    assert claude.client.spec.resume == "claude-abc"
    assert sent_text(claude.client) == "second"


@pytest.mark.asyncio
async def test_images_go_with_the_prompt() -> None:
    claude = FakeClaude(answers("A cat."))
    await ClaudeAgentBridge(claude).complete([user("what is this?", "aGk=")], SPEC)
    image = next(b for b in claude.client.sent[0] if b["type"] == "image")
    assert image["source"] == {
        "type": "base64",
        "media_type": "image/png",
        "data": "aGk=",
    }


@pytest.mark.asyncio
async def test_an_error_result_fails_the_step() -> None:
    async def refused(client: FakeClaudeClient) -> None:
        await client.end(is_error=True, error="Not logged in · Please run /login")

    bridge = ClaudeAgentBridge(FakeClaude(refused))
    with pytest.raises(ProviderStreamError, match="Please run /login"):
        await bridge.complete([user("hi")], SPEC)


@pytest.mark.asyncio
async def test_a_dead_process_fails_the_step_and_the_next_starts_afresh() -> None:
    async def dies(client: FakeClaudeClient) -> None:
        await client.push(ProcessGone("exit code 1"))

    claude = FakeClaude(dies, answers("Back."))
    bridge = ClaudeAgentBridge(claude)
    with pytest.raises(ProviderStreamError, match="exit code 1"):
        await bridge.complete([user("hi")], SPEC)
    step = await bridge.complete([user("hi")], SPEC)
    assert step.text == "Back." and len(claude.clients) == 2
    assert claude.client.spec.resume is None


@pytest.mark.asyncio
async def test_an_abandoned_step_is_interrupted_before_the_next_one() -> None:
    started = asyncio.Event()

    async def slow(client: FakeClaudeClient) -> None:
        await client.reply("Partial")
        started.set()
        await asyncio.sleep(3600)

    claude = FakeClaude(slow, answers("Next."))
    bridge = ClaudeAgentBridge(claude)
    task = asyncio.create_task(bridge.complete([user("long job")], SPEC))
    await started.wait()
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    history: list[RustMessage] = [
        user("long job"),
        RustAssistantMessage(content=[RustTextContentBlock(text="Partial")]),
        user("never mind"),
    ]
    step = await bridge.complete(history, SPEC)
    assert claude.client.interrupts == 1
    # Claude kept the partial reply, so only the new message goes out.
    assert len(claude.clients) == 1
    assert sent_text(claude.client) == "never mind"
    assert step.text == "Next."


@pytest.mark.asyncio
async def test_two_calls_at_once_become_two_steps() -> None:
    results: list[dict[str, Any]] = []

    async def parallel(client: FakeClaudeClient) -> None:
        from mistralai_vibe_local_harness.vibe.adapters.claude_agent._port import (
            ToolInvocation,
            ToolUseSeen,
        )

        first = ToolInvocation("read_file", {"path": "a"})
        second = ToolInvocation("read_file", {"path": "b"})
        await client.push(
            ToolUseSeen("toolu_a", "read_file"),
            ToolUseSeen("toolu_b", "read_file"),
            first,
            second,
        )
        results.extend([await first.result, await second.result])
        await client.reply("Both read.")
        await client.end()

    bridge = ClaudeAgentBridge(FakeClaude(parallel), id_wait=0.05)
    history: list[RustMessage] = [user("read a and b")]
    one = await bridge.complete(history, SPEC)
    assert one.tool_call is not None and one.tool_call.id == "toolu_a"
    history += [assistant(one), tool(one, "A")]
    two = await bridge.complete(history, SPEC)
    assert two.tool_call is not None and two.tool_call.id == "toolu_b"
    history += [assistant(two), tool(two, "B")]
    end = await bridge.complete(history, SPEC)
    assert end.text == "Both read."
    assert [r["content"][0]["text"] for r in results] == ["A", "B"]


def _fields(spec: SessionSpec) -> dict[str, Any]:
    return {name: getattr(spec, name) for name in spec.__dataclass_fields__}
