"""Fork feature guard (AGENTS.md "Fork features"): the Claude Agent provider's
SDK options, message conversion, routing and process lifecycle. Never delete,
skip or weaken these tests.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import claude_agent_sdk as sdk
import pytest

from mistralai_vibe_local_harness.protocol import (
    RustSystemMessage,
    RustTextContentBlock,
    RustToolDefinition,
    RustUserMessage,
)
from mistralai_vibe_local_harness.vibe import _route_profile
from mistralai_vibe_local_harness.vibe._runtime_config import (
    LocalModelRoute,
    LocalRuntimeAdapterConfig,
    ProviderStreamDelta,
)
from mistralai_vibe_local_harness.vibe.adapters import claude_agent
from mistralai_vibe_local_harness.vibe.adapters._claude_agent_scope import (
    claude_agent_session,
    close_claude_agent_session,
    current_session,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent import _registry, _sdk
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._bridge import (
    Step,
    StepToolCall,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._messages import (
    MCP_TOOL_PREFIX,
    tool_specs,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._port import (
    ApiUsage,
    SessionSpec,
    TextDelta,
    ThinkingDelta,
    ToolUseSeen,
    TurnEnd,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._registry import (
    BridgeRegistry,
)
from mistralai_vibe_local_harness.vibe.adapters.generic import (
    execute_generic_completion,
)
from mistralai_vibe_local_harness.vibe.completion_profile import WireFormat
from tests.stubs.fake_claude_client import FakeClaude, FakeClaudeClient, FakeModelPicker

BASH = RustToolDefinition(
    name="bash",
    description="Run a command",
    parameters={"type": "object", "properties": {"command": {"type": "string"}}},
)


def _config(model: str = "claude-opus-5-5", thinking: str = "high") -> Any:
    return LocalRuntimeAdapterConfig(
        provider="claude-agent",
        backend="generic",
        api_style="claude-agent",
        base_url="claude-agent://local",
        active_model=LocalModelRoute(model=model, thinking=thinking),  # type: ignore[arg-type]
    )


def _options(spec: SessionSpec) -> Any:
    async def invoke(_name: str, _args: dict[str, Any]) -> dict[str, Any]:
        return {"content": []}

    return _sdk.build_options(sdk, spec, invoke, cli_path="/usr/bin/claude")


def test_claude_code_gets_only_vibes_tools_and_no_local_settings() -> None:
    spec = SessionSpec(
        model="claude-opus-5-5",
        system_prompt="Vibe rules.",
        tools=tool_specs([BASH]),
        effort="high",
        cwd="/work",
    )
    options = _options(spec)
    assert options.tools == []
    assert options.allowed_tools == [f"{MCP_TOOL_PREFIX}bash"]
    assert set(options.mcp_servers) == {"vibe"}
    assert options.strict_mcp_config is True
    assert options.permission_mode == "dontAsk"
    assert options.setting_sources == []
    assert options.system_prompt["preset"] == "claude_code"
    assert options.system_prompt["append"].endswith("Vibe rules.")
    assert options.model == "claude-opus-5-5"
    assert options.cli_path == "/usr/bin/claude"
    assert options.cwd == "/work"
    assert options.include_partial_messages is True
    assert options.verbatim_prompts is True
    assert options.effort == "high"
    assert options.thinking == {"type": "adaptive", "display": "summarized"}
    assert options.env["DISABLE_AUTO_COMPACT"] == "1"


def test_reasoning_off_disables_thinking() -> None:
    assert _sdk.thinking_options("off") == {"thinking": {"type": "disabled"}}
    assert "effort" not in _sdk.thinking_options(None)


def test_the_claude_program_comes_from_the_override_or_the_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    program = tmp_path / "claude"
    program.write_text("#!/bin/sh\n")
    monkeypatch.setenv(_sdk.CLI_PATH_ENV, str(program))
    assert _sdk.resolve_cli_path() == str(program)
    monkeypatch.setenv(_sdk.CLI_PATH_ENV, str(tmp_path / "missing"))
    with pytest.raises(Exception, match="does not exist"):
        _sdk.resolve_cli_path()
    monkeypatch.delenv(_sdk.CLI_PATH_ENV)
    monkeypatch.setattr(_sdk.shutil, "which", lambda _name: None)
    with pytest.raises(Exception, match="claude auth login"):
        _sdk.resolve_cli_path()


def test_long_tool_names_fit_the_api_and_map_back() -> None:
    long = RustToolDefinition(name="m" * 70, description="", parameters={})
    specs = tool_specs([BASH, long])
    assert specs[0].wire_name == "bash"
    assert len(MCP_TOOL_PREFIX + specs[1].wire_name) <= 64
    assert specs[1].name == "m" * 70
    assert specs[1].input_schema == {"type": "object"}


def test_sdk_messages_become_bridge_events() -> None:
    def stream(event: dict[str, Any], parent: str | None = None) -> Any:
        return sdk.StreamEvent(
            uuid="u", session_id="s", event=event, parent_tool_use_id=parent
        )

    text = stream({
        "type": "content_block_delta",
        "delta": {"type": "text_delta", "text": "Hi"},
    })
    thought = stream({
        "type": "content_block_delta",
        "delta": {"type": "thinking_delta", "thinking": "Hmm"},
    })
    start = stream({
        "type": "message_start",
        "message": {"usage": {"input_tokens": 10, "output_tokens": 1}},
    })
    tool_use = sdk.AssistantMessage(
        content=[
            sdk.ToolUseBlock(id="toolu_1", name=f"{MCP_TOOL_PREFIX}bash", input={})
        ],
        model="claude-opus-5-5",
    )
    result = sdk.ResultMessage(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id="claude-1",
        stop_reason="end_turn",
    )
    assert _sdk.message_events(sdk, text) == [TextDelta("Hi")]
    assert _sdk.message_events(sdk, thought) == [ThinkingDelta("Hmm")]
    assert _sdk.message_events(sdk, start) == [
        ApiUsage({"input_tokens": 10, "output_tokens": 1}, starts_reply=True)
    ]
    assert _sdk.message_events(sdk, tool_use) == [ToolUseSeen("toolu_1", "bash")]
    assert _sdk.message_events(sdk, result) == [
        TurnEnd(session_id="claude-1", stop_reason="end_turn")
    ]
    # A Claude Code subagent's stream is not this conversation's.
    nested = stream(
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "x"}},
        parent="toolu_9",
    )
    assert _sdk.message_events(sdk, nested) == []


def test_a_step_becomes_a_harness_result_under_the_harness_tool_name() -> None:
    step = Step(
        text="Running.",
        thinking="plan",
        tool_call=StepToolCall("toolu_1", "bash", '{"command": "ls"}'),
        usage={"input_tokens": 10, "output_tokens": 4},
    )
    result = claude_agent.step_result(step, {"bash": "bash"})
    assert result.finish_reason == "tool_call"
    assert [part.type for part in result.parts] == ["reasoning", "text", "tool_call"]
    assert result.usage.input_tokens == 10 and result.usage.output_tokens == 4
    cut = claude_agent.step_result(Step("long", "", None, None, "max_tokens"), {})
    assert cut.finish_reason == "length" and cut.usage.total_tokens == 0


def test_the_api_style_reads_anthropic_reasoning_settings() -> None:
    assert _route_profile.generic_wire("claude-agent") is WireFormat.ANTHROPIC


@pytest.mark.asyncio
async def test_generic_completions_of_the_api_style_go_to_claude_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, ...]] = []

    async def fake(messages: Any, tools: Any, config: Any, **kwargs: Any) -> str:
        calls.append((messages, tools, config.api_style, kwargs["route"].model))
        return "result"

    monkeypatch.setattr(claude_agent, "execute_claude_agent_completion", fake)
    from mistralai_vibe_local_harness.vibe._credentials import (
        ProviderCredentialSnapshot,
    )

    credential = ProviderCredentialSnapshot(token=None, headers={}, revision="r")
    result = await execute_generic_completion([], [BASH], _config(), credential)
    assert result == "result"
    assert calls == [([], [BASH], "claude-agent", "claude-opus-5-5")]


@pytest.mark.asyncio
async def test_agent_steps_share_the_session_process_and_others_run_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def turn(client: FakeClaudeClient) -> None:
        await client.reply("ok")
        await client.end()

    claude = FakeClaude(turn, turn, turn)
    monkeypatch.setattr(_registry, "REGISTRY", BridgeRegistry(claude))
    monkeypatch.setattr(claude_agent, "REGISTRY", _registry.REGISTRY)
    deltas: list[ProviderStreamDelta] = []

    async def observe(delta: ProviderStreamDelta) -> None:
        deltas.append(delta)

    messages = [
        RustSystemMessage(content=[RustTextContentBlock(text="Be Vibe.")]),
        RustUserMessage(content=[RustTextContentBlock(text="hi")]),
    ]
    with claude_agent_session("session-1", agent=True):
        assert current_session() == "session-1"
        result = await claude_agent.execute_claude_agent_completion(
            messages, [BASH], _config(), on_delta=observe
        )
    assert result.finish_reason == "stop"
    assert deltas == [ProviderStreamDelta(text="ok")]
    session_client = claude.clients[0]
    assert session_client.spec.system_prompt == "Be Vibe."
    assert session_client.spec.effort == "high"
    assert [t.name for t in session_client.spec.tools] == ["bash"]
    assert not session_client.closed

    # A title or compaction call: its own process, no tools, closed after.
    with claude_agent_session("session-1", agent=False):
        assert current_session() is None
        await claude_agent.execute_claude_agent_completion(messages, [BASH], _config())
    once = claude.clients[1]
    assert once.spec.tools == () and once.closed

    await close_claude_agent_session("session-1")
    assert session_client.closed


@pytest.mark.asyncio
async def test_idle_processes_stop_and_busy_ones_stay() -> None:
    async def turn(client: FakeClaudeClient) -> None:
        await client.reply("ok")
        await client.end()

    registry = BridgeRegistry(FakeClaude(turn, turn))
    idle = registry.bridge("idle")
    busy = registry.bridge("busy")
    for bridge in (idle, busy):
        await bridge.complete(
            [RustUserMessage(content=[RustTextContentBlock(text="hi")])],
            SessionSpec(model="m", system_prompt="", tools=()),
        )
    idle.last_used -= _registry.IDLE_SECONDS + 1
    await registry.reap()
    assert not idle.running and busy.running
    idle.last_used -= _registry.FORGET_SECONDS
    await registry.reap()
    assert registry.bridge("idle") is not idle
    await registry.close_all()
    assert not busy.running


LISTED: list[dict[str, Any]] = [
    {"value": "default", "resolvedModel": "claude-opus-5-5"},
    {"value": "opus", "resolvedModel": "claude-opus-5-5"},
    {"value": "claude-fable-5-2", "resolvedModel": "claude-fable-5-2"},
    {"value": "claude-opus-5-5[1m]", "resolvedModel": "claude-opus-5-5[1m]"},
    {"value": "claude-haiku-4-5-20251001"},
    {"value": "claude-gone-1", "resolvedModel": "claude-gone-1"},
]


def _windows(entries: list[dict[str, Any]]) -> dict[str, int | None]:
    return {
        entry.get("resolvedModel") or entry["value"]: entry.get("contextWindow")
        for entry in entries
        if entry["value"] != "default"
    }


@pytest.mark.asyncio
async def test_listing_reads_each_models_window_from_claude_code() -> None:
    picker = FakeModelPicker({
        "claude-opus-5-5": 1_000_000,
        "claude-fable-5-2": 1_000_000,
        "claude-haiku-4-5-20251001": 200_000,
    })
    deadline = asyncio.get_running_loop().time() + 30
    entries = await _sdk.probe_context_windows(picker, LISTED, deadline)
    assert _windows(entries) == {
        "claude-opus-5-5": 1_000_000,
        "claude-fable-5-2": 1_000_000,
        # A [1m] variant is never selected: selecting it asks the API.
        "claude-opus-5-5[1m]": None,
        "claude-haiku-4-5-20251001": 200_000,
        # A model Claude Code cannot select keeps no window.
        "claude-gone-1": None,
    }
    # One read per model, in Claude Code's order, the default entry skipped.
    assert picker.selected == [
        "claude-opus-5-5",
        "claude-fable-5-2",
        "claude-haiku-4-5-20251001",
        "claude-gone-1",
    ]


@pytest.mark.asyncio
async def test_a_slow_read_or_a_spent_budget_leaves_models_without_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_sdk, "PROBE_TIMEOUT", 0.05)
    picker = FakeModelPicker(
        {"claude-opus-5-5": 1_000_000, "claude-fable-5-2": 1_000_000},
        slow={"claude-opus-5-5"},
    )
    deadline = asyncio.get_running_loop().time() + 30
    windows = _windows(await _sdk.probe_context_windows(picker, LISTED, deadline))
    assert windows["claude-opus-5-5"] is None
    assert windows["claude-fable-5-2"] == 1_000_000

    spent = asyncio.get_running_loop().time()
    late = FakeModelPicker({"claude-opus-5-5": 1_000_000})
    assert await _sdk.probe_context_windows(late, LISTED, spent) == LISTED
    assert late.selected == []
