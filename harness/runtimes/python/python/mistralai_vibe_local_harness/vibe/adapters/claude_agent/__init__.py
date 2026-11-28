"""The Claude Agent provider: Claude models through the user's own Claude Code.

Fork feature (AGENTS.md "Fork features"): a generic provider with
``api_style = "claude-agent"`` runs its completions on the user's installed
``claude`` program and login through the Claude Agent SDK, as OpenCode's
Claude Agent provider does, instead of calling an HTTP API. Vibe keeps its
tools, permissions, hooks, history and compaction; Claude Code only answers.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace

from mistralai_vibe_local_harness.protocol import (
    RustCompletionResult,
    RustCompletionResultPart,
    RustCompletionResultToolCallPart,
    RustMessage,
    RustReasoningPart,
    RustReasoningTextContent,
    RustTextContentBlock,
    RustTokenUsage,
    RustToolDefinition,
)
from mistralai_vibe_local_harness.vibe._runtime_config import (
    LocalModelRoute,
    LocalRuntimeAdapterConfig,
    ProviderStreamDelta,
)
from mistralai_vibe_local_harness.vibe.adapters._claude_agent_scope import (
    claude_agent_session,
    close_claude_agent_session,
    current_session,
)
from mistralai_vibe_local_harness.vibe.adapters._reply_usage import (
    has_reply_usage,
    reply_token_usage,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._bridge import (
    DeltaObserver,
    Step,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._messages import (
    split_system,
    tool_specs,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._port import SessionSpec
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._registry import REGISTRY
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._sdk import (
    CLI_PATH_ENV,
    list_models as list_claude_agent_models,
    resolve_cli_path as resolve_claude_cli_path,
)
from mistralai_vibe_local_harness.vibe.completion_profile import WireFormat

CLAUDE_AGENT_API_STYLE = "claude-agent"


async def execute_claude_agent_completion(
    messages: Sequence[RustMessage],
    tools: Sequence[RustToolDefinition],
    config: LocalRuntimeAdapterConfig,
    route: LocalModelRoute | None = None,
    on_delta: Callable[[ProviderStreamDelta], Awaitable[None]] | None = None,
) -> RustCompletionResult:
    """Run one completion on Claude Code.

    An agent step of a session marked by :func:`claude_agent_session` runs on
    the session's process with the tools offered; anything else runs once,
    without tools.
    """
    route = route or config.active_model
    system, history = split_system(messages)
    specs = tool_specs(tools)
    workspace = config.workspace
    spec = SessionSpec(
        model=route.model,
        system_prompt=system,
        tools=specs,
        effort=route.reasoning_setting(WireFormat.ANTHROPIC),
        cwd=str(workspace.cwd) if workspace.path_space == "host" else None,
    )
    observer = _observer(on_delta)
    session_id = current_session()
    if session_id is not None:
        step = await REGISTRY.bridge(session_id).complete(history, spec, observer)
    else:
        bridge = REGISTRY.one_shot()
        try:
            step = await bridge.complete(history, replace(spec, tools=()), observer)
        finally:
            await bridge.close()
    return step_result(step, {spec.wire_name: spec.name for spec in specs})


def step_result(step: Step, names: dict[str, str]) -> RustCompletionResult:
    parts: list[RustCompletionResultPart] = []
    if step.thinking:
        parts.append(
            RustReasoningPart(content=[RustReasoningTextContent(text=step.thinking)])
        )
    if step.text:
        parts.append(RustTextContentBlock(text=step.text))
    if (call := step.tool_call) is not None:
        parts.append(
            RustCompletionResultToolCallPart(
                id=call.id,
                name=names.get(call.wire_name, call.wire_name),
                arguments_json=call.arguments_json,
            )
        )
    if not parts:
        parts.append(RustTextContentBlock(text=" "))
    if step.tool_call is not None:
        finish = "tool_call"
    elif step.stop_reason == "max_tokens":
        finish = "length"
    else:
        finish = "stop"
    return RustCompletionResult(parts=parts, finish_reason=finish, usage=_usage(step))


def _usage(step: Step) -> RustTokenUsage:
    if has_reply_usage(WireFormat.ANTHROPIC, step.usage):
        return reply_token_usage(WireFormat.ANTHROPIC, step.usage)
    # A queued second tool call made no API call of its own.
    return RustTokenUsage(input_tokens=0, output_tokens=0, total_tokens=0)


def _observer(
    on_delta: Callable[[ProviderStreamDelta], Awaitable[None]] | None,
) -> DeltaObserver | None:
    if on_delta is None:
        return None

    async def observe(text: str, reasoning: str) -> None:
        await on_delta(ProviderStreamDelta(text=text, reasoning=reasoning))

    return observe


__all__ = [
    "CLAUDE_AGENT_API_STYLE",
    "CLI_PATH_ENV",
    "claude_agent_session",
    "close_claude_agent_session",
    "execute_claude_agent_completion",
    "list_claude_agent_models",
    "resolve_claude_cli_path",
    "step_result",
]
