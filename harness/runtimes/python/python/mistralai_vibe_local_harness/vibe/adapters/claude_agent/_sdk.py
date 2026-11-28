"""The Claude Code process over the Claude Agent SDK.

Fork feature (AGENTS.md "Fork features"): the Claude Agent provider.

Runs the user's own ``claude`` program (``VIBE_CLAUDE_PATH``, else ``claude``
on ``PATH``) with its login, as OpenCode's Claude Agent provider does. Claude
Code's built-in tools, filesystem settings, CLAUDE.md, hooks, skills and MCP
servers are all off: Vibe's tools are the only tools, served from this process
as the ``vibe`` MCP server, and anything else is denied without a prompt. The
SDK is an optional dependency (the ``claude-agent`` extra and build feature),
imported only when a Claude Agent model is used.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import contextlib
import logging
import os
from pathlib import Path
import shutil
from typing import Any

from mistralai_vibe_local_harness.vibe.adapters._provider_failure import (
    ProviderStreamError,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._messages import (
    MCP_SERVER_NAME,
    MCP_TOOL_PREFIX,
)
from mistralai_vibe_local_harness.vibe.adapters.claude_agent._port import (
    ApiUsage,
    ClaudeEvent,
    ProcessGone,
    SessionSpec,
    TextDelta,
    ThinkingDelta,
    ToolInvocation,
    ToolUseSeen,
    TurnEnd,
)

logger = logging.getLogger(__name__)

CLI_PATH_ENV = "VIBE_CLAUDE_PATH"
CLIENT_APP = "mistral-vibe"
# Tells Claude where it runs; Vibe's own system prompt follows.
SYSTEM_NOTE = (
    "You are running inside Mistral Vibe, a terminal coding agent, as its model. "
    "Claude Code's own tools are unavailable: use only the tools offered, "
    f"named {MCP_TOOL_PREFIX}<tool>, which Vibe runs under its own permissions. "
    "Vibe's instructions follow.\n\n"
)
# The environment Claude Code runs with, over the inherited one.
CLAUDE_ENV = {
    # Vibe compacts the conversation itself; a compacted history restarts Claude.
    "DISABLE_AUTO_COMPACT": "1",
    # A Vibe tool can wait for an approval for a long time.
    "MCP_TOOL_TIMEOUT": "100000000",
    # Drop earlier thinking blocks when a resumed session's prompt or tools moved.
    "CLAUDE_CODE_POLISHED_DEWDROP": "drop",
}

SDK_MISSING_MESSAGE = (
    "This Vibe build has no Claude Agent support. Rebuild with the claude-agent "
    "feature (`make build FEATURES=claude-agent`, or `uv sync --extra "
    "claude-agent` for a source checkout)."
)
CLI_MISSING_MESSAGE = (
    "Claude Code was not found. Install it (https://claude.com/claude-code), sign "
    f"in with `claude auth login`, or point {CLI_PATH_ENV} at the claude program."
)

Invoke = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


def import_sdk() -> Any:
    try:
        import claude_agent_sdk
    except ImportError as error:
        raise ProviderStreamError(SDK_MISSING_MESSAGE, None) from error
    return claude_agent_sdk


def resolve_cli_path() -> str:
    configured = os.environ.get(CLI_PATH_ENV, "").strip()
    if configured:
        path = Path(configured).expanduser()
        if not path.is_file():
            raise ProviderStreamError(
                f"{CLI_PATH_ENV} names {path}, which does not exist.", None
            )
        return str(path)
    found = shutil.which("claude")
    if found is None:
        raise ProviderStreamError(CLI_MISSING_MESSAGE, None)
    return found


def thinking_options(effort: str | None) -> dict[str, Any]:
    """The SDK's thinking and effort options for one of Vibe's reasoning levels."""
    if effort == "off":
        return {"thinking": {"type": "disabled"}}
    options: dict[str, Any] = {
        "thinking": {"type": "adaptive", "display": "summarized"}
    }
    if effort:
        options["effort"] = effort
    return options


def build_options(
    sdk: Any, spec: SessionSpec, invoke: Invoke, *, cli_path: str | None
) -> Any:
    """The SDK options of one Claude Code process for ``spec``."""
    tools = [
        sdk.SdkMcpTool(
            name=tool.wire_name,
            description=tool.description,
            input_schema=tool.input_schema,
            handler=_handler(invoke, tool.wire_name),
        )
        for tool in spec.tools
    ]
    servers: dict[str, Any] = {}
    if tools:
        servers[MCP_SERVER_NAME] = sdk.create_sdk_mcp_server(
            MCP_SERVER_NAME, tools=tools
        )
    return sdk.ClaudeAgentOptions(
        tools=[],
        allowed_tools=[MCP_TOOL_PREFIX + tool.wire_name for tool in spec.tools],
        mcp_servers=servers,
        strict_mcp_config=True,
        permission_mode="dontAsk",
        system_prompt={
            "type": "preset",
            "preset": "claude_code",
            "append": SYSTEM_NOTE + spec.system_prompt,
        },
        setting_sources=[],
        model=spec.model or None,
        resume=spec.resume,
        cwd=spec.cwd,
        cli_path=cli_path,
        include_partial_messages=True,
        verbatim_prompts=True,
        client_app=CLIENT_APP,
        env=dict(CLAUDE_ENV),
        stderr=_log_stderr,
        **thinking_options(spec.effort),
    )


def _handler(invoke: Invoke, wire_name: str) -> Callable[[Any], Awaitable[Any]]:
    async def handle(arguments: Any) -> dict[str, Any]:
        return await invoke(wire_name, dict(arguments or {}))

    return handle


def _log_stderr(line: str) -> None:
    logger.debug("claude: %s", line.rstrip())


def message_events(sdk: Any, message: Any) -> list[ClaudeEvent]:
    """The bridge events one SDK message carries; a subagent's are skipped."""
    if getattr(message, "parent_tool_use_id", None):
        return []
    if isinstance(message, sdk.StreamEvent):
        return _stream_events(message.event)
    if isinstance(message, sdk.AssistantMessage):
        return [
            ToolUseSeen(id=block.id, wire_name=block.name.removeprefix(MCP_TOOL_PREFIX))
            for block in message.content
            if isinstance(block, sdk.ToolUseBlock)
            and block.name.startswith(MCP_TOOL_PREFIX)
        ]
    if isinstance(message, sdk.ResultMessage):
        error = message.result or "; ".join(message.errors or []) or message.subtype
        return [
            TurnEnd(
                session_id=message.session_id,
                is_error=bool(message.is_error),
                error=error if message.is_error else "",
                status=message.api_error_status,
                terminal_reason=message.terminal_reason,
                stop_reason=message.stop_reason,
            )
        ]
    return []


def _stream_events(event: dict[str, Any]) -> list[ClaudeEvent]:
    kind = event.get("type")
    if kind == "content_block_delta":
        delta = event.get("delta") or {}
        if delta.get("type") == "text_delta" and delta.get("text"):
            return [TextDelta(delta["text"])]
        if delta.get("type") == "thinking_delta" and delta.get("thinking"):
            return [ThinkingDelta(delta["thinking"])]
        return []
    if kind == "message_start":
        usage = (event.get("message") or {}).get("usage")
        return [ApiUsage(dict(usage), starts_reply=True)] if usage else []
    if kind == "message_delta" and (usage := event.get("usage")):
        return [ApiUsage(dict(usage))]
    return []


async def list_models(timeout: float = 30.0) -> list[dict[str, Any]]:
    """The models the user's Claude Code offers, as its initialize answer lists them.

    Starts Claude Code without tools or settings and makes no model request.
    Each model also gets the ``contextWindow`` Claude Code reports for it
    (:func:`probe_context_windows`) when the time left allows.
    """
    sdk = import_sdk()
    options = sdk.ClaudeAgentOptions(
        tools=[],
        setting_sources=[],
        strict_mcp_config=True,
        cli_path=resolve_cli_path(),
        client_app=CLIENT_APP,
        stderr=_log_stderr,
    )
    client = sdk.ClaudeSDKClient(options)
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        async with asyncio.timeout(timeout):
            await client.connect()
            info = await client.get_server_info() or {}
        models = info.get("models")
        entries = (
            [entry for entry in models if isinstance(entry, dict)]
            if isinstance(models, list)
            else []
        )
        return await probe_context_windows(client, entries, deadline)
    except ProviderStreamError:
        raise
    except Exception as error:
        raise ProviderStreamError(
            f"Could not list Claude Code's models: {error}", None
        ) from error
    finally:
        with contextlib.suppress(Exception):
            await client.disconnect()


# Claude Code's own choice of model; the other entries name it again.
_DEFAULT_ENTRY = "default"
# One model's window read; Claude Code answers in about a second.
PROBE_TIMEOUT = 5.0


async def probe_context_windows(
    client: Any, entries: list[dict[str, Any]], deadline: float
) -> list[dict[str, Any]]:
    """``entries`` with the ``contextWindow`` Claude Code reports for each model.

    The initialize answer names no window; Claude Code's ``/context`` reading
    (``get_context_usage``, its ``rawMaxTokens``) does, for the session's
    model, so each model is selected in turn and read. Both are control
    requests: no model request is made. Best effort until ``deadline`` (event
    loop time): a model not read keeps no ``contextWindow``. Variant ids such
    as ``claude-opus-5-5[1m]`` are not selected, as selecting one checks the
    account's long-context access with the API.
    """
    loop = asyncio.get_running_loop()
    windows: dict[str, int] = {}
    for model_id in _probe_ids(entries):
        remaining = deadline - loop.time()
        if remaining <= 0:
            logger.debug("No time left to read Claude Code's context windows")
            break
        try:
            async with asyncio.timeout(min(remaining, PROBE_TIMEOUT)):
                await client.set_model(model_id)
                usage = await client.get_context_usage()
        except Exception as error:
            logger.debug("No context window for %s: %r", model_id, error)
            continue
        window = usage.get("rawMaxTokens") if isinstance(usage, dict) else None
        if (
            usage.get("model") == model_id
            and isinstance(window, int)
            and not isinstance(window, bool)
            and window > 0
        ):
            windows[model_id] = window
    return [
        {**entry, "contextWindow": windows[model_id]}
        if (model_id := _entry_id(entry)) in windows
        else entry
        for entry in entries
    ]


def _entry_id(entry: dict[str, Any]) -> str | None:
    model_id = entry.get("resolvedModel") or entry.get("value")
    return model_id if isinstance(model_id, str) and model_id else None


def _probe_ids(entries: list[dict[str, Any]]) -> list[str]:
    ids: dict[str, None] = {}
    for entry in entries:
        if entry.get("value") == _DEFAULT_ENTRY:
            continue
        if (model_id := _entry_id(entry)) is not None and "[" not in model_id:
            ids.setdefault(model_id)
    return list(ids)


class SdkClaudeClient:
    """One Claude Code process; its messages and tool calls land on ``events``."""

    def __init__(self, spec: SessionSpec) -> None:
        self.events: asyncio.Queue[ClaudeEvent] = asyncio.Queue()
        self._spec = spec
        self._sdk: Any = None
        self._client: Any = None
        self._pump: asyncio.Task[None] | None = None

    async def connect(self) -> None:
        self._sdk = import_sdk()
        options = build_options(
            self._sdk, self._spec, self._invoke, cli_path=resolve_cli_path()
        )
        client = self._sdk.ClaudeSDKClient(options)
        try:
            await client.connect()
        except Exception as error:
            raise ProviderStreamError(
                f"Could not start Claude Code: {error}", None
            ) from error
        self._client = client
        self._pump = asyncio.create_task(self._read(), name="claude-agent-pump")

    async def _invoke(
        self, wire_name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        invocation = ToolInvocation(wire_name, arguments)
        await self.events.put(invocation)
        return await invocation.result

    async def _read(self) -> None:
        try:
            async for message in self._client.receive_messages():
                for event in message_events(self._sdk, message):
                    await self.events.put(event)
            await self.events.put(ProcessGone("Claude Code exited"))
        except asyncio.CancelledError:
            raise
        except Exception as error:
            await self.events.put(ProcessGone(str(error) or type(error).__name__))

    async def send(self, content: list[dict[str, Any]]) -> None:
        async def one_message() -> Any:
            yield {
                "type": "user",
                "message": {"role": "user", "content": content},
                "parent_tool_use_id": None,
            }

        await self._client.query(one_message())

    async def interrupt(self) -> None:
        await self._client.interrupt()

    async def close(self) -> None:
        if self._pump is not None:
            self._pump.cancel()
        if self._client is not None:
            await self._client.disconnect()


__all__ = [
    "CLAUDE_ENV",
    "CLI_PATH_ENV",
    "SYSTEM_NOTE",
    "SdkClaudeClient",
    "build_options",
    "import_sdk",
    "list_models",
    "message_events",
    "probe_context_windows",
    "resolve_cli_path",
    "thinking_options",
]
