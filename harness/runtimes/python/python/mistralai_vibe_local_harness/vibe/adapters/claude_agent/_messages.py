"""Harness messages as the Claude Agent provider sends and recognizes them.

Fork feature (AGENTS.md "Fork features"): the Claude Agent provider.

Claude Code keeps its own transcript, so the bridge never resends history it
already holds: a lenient fingerprint per message says which part of the
Harness history Claude has seen, and only the rest is sent. History Claude has
not seen (another model's turns, a compaction summary, an edit) goes out as
one ``<conversation-checkpoint>`` user message, as OpenCode's provider does.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any, cast

from mistralai_vibe_local_harness.protocol import (
    RustAssistantMessage,
    RustEmbeddedResourceContentBlock,
    RustImageContentBlock,
    RustMessage,
    RustModelToolCallPart,
    RustReasoningPart,
    RustResourceLinkContentBlock,
    RustSystemMessage,
    RustTextContentBlock,
    RustTextResourceContents,
    RustToolDefinition,
    RustToolMessage,
    RustUserMessage,
    tool_call_wire_arguments,
)

# The MCP server name Claude sees Vibe's tools under: `mcp__vibe__<tool>`.
MCP_SERVER_NAME = "vibe"
MCP_TOOL_PREFIX = f"mcp__{MCP_SERVER_NAME}__"
# The API caps a tool name at 64 characters, the prefix included.
_MAX_WIRE_NAME = 64 - len(MCP_TOOL_PREFIX)
_WIRE_NAME_CHARS = re.compile(r"[^a-zA-Z0-9_-]")


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One Harness tool as Claude sees it: under its wire name, in the MCP server."""

    wire_name: str
    name: str
    description: str
    input_schema: dict[str, Any]


def tool_specs(tools: Sequence[RustToolDefinition]) -> tuple[ToolSpec, ...]:
    """The tools under names the API takes, each unique and mapped back."""
    specs: list[ToolSpec] = []
    used: set[str] = set()
    for tool in tools:
        wire = _wire_name(tool.name, used)
        used.add(wire)
        parameters = tool.parameters
        schema: dict[str, Any] = (
            dict(cast(dict[str, Any], parameters))
            if isinstance(parameters, dict)
            else {}
        )
        schema.setdefault("type", "object")
        specs.append(
            ToolSpec(
                wire_name=wire,
                name=tool.name,
                description=tool.description or tool.name,
                input_schema=schema,
            )
        )
    return tuple(specs)


def _wire_name(name: str, used: set[str]) -> str:
    wire = _WIRE_NAME_CHARS.sub("_", name)
    if len(wire) <= _MAX_WIRE_NAME and wire not in used:
        return wire
    digest = hashlib.sha1(name.encode()).hexdigest()[:8]
    return f"{wire[: _MAX_WIRE_NAME - 9]}_{digest}"


def split_system(messages: Sequence[RustMessage]) -> tuple[str, list[RustMessage]]:
    """The system prompt and the conversation after it."""
    system: list[str] = []
    history: list[RustMessage] = []
    for message in messages:
        if isinstance(message, RustSystemMessage):
            system.append(block_text(message.content))
        else:
            history.append(message)
    return "\n\n".join(part for part in system if part), history


def fingerprint(message: RustMessage) -> str:
    """What identifies a message well enough to tell whether Claude has seen it.

    Tool calls and results are known by id; a user message by its text. An
    assistant message's text is not compared: the Harness may store it trimmed.
    """
    if isinstance(message, RustToolMessage):
        return f"t:{message.tool_call_id}"
    if isinstance(message, RustAssistantMessage):
        ids = [p.id for p in message.content if isinstance(p, RustModelToolCallPart)]
        return "a:" + ",".join(ids)
    if isinstance(message, RustUserMessage):
        digest = hashlib.sha1(block_text(message.content).encode()).hexdigest()[:16]
        return f"u:{digest}"
    return "s:"


def assistant_fingerprint(tool_call_id: str | None) -> str:
    """The fingerprint of the assistant message a step returns."""
    return "a:" + (tool_call_id or "")


def block_text(content: Sequence[Any]) -> str:
    parts: list[str] = []
    for block in content:
        if isinstance(block, RustTextContentBlock):
            parts.append(block.text)
        elif isinstance(block, RustEmbeddedResourceContentBlock):
            resource = block.resource
            if isinstance(resource, RustTextResourceContents):
                parts.append(f"Resource: {resource.uri}\n```\n{resource.text}\n```")
            else:
                parts.append(f"[resource: {resource.uri}]")
        elif isinstance(block, RustResourceLinkContentBlock):
            parts.append(f"[resource: {block.uri}]")
    return "\n\n".join(parts)


def user_blocks(messages: Sequence[RustMessage]) -> list[dict[str, Any]]:
    """Claude content blocks for the user messages given, images included."""
    blocks: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, RustUserMessage):
            continue
        if text := block_text(message.content):
            blocks.append({"type": "text", "text": text})
        blocks.extend(_image_blocks(message.content))
    return blocks or [{"type": "text", "text": "Continue."}]


def _image_blocks(content: Sequence[Any]) -> list[dict[str, Any]]:
    return [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": block.mime_type,
                "data": block.data,
            },
        }
        for block in content
        if isinstance(block, RustImageContentBlock)
    ]


def tool_result(message: RustToolMessage, note: str = "") -> dict[str, Any]:
    """The MCP tool result for a Harness tool message, images included."""
    content: list[dict[str, Any]] = []
    text = block_text(message.content)
    if note:
        text = f"{text}\n\n{note}" if text else note
    content.append({"type": "text", "text": text or "(no output)"})
    content.extend(
        {"type": "image", "data": block.data, "mimeType": block.mime_type}
        for block in message.content
        if isinstance(block, RustImageContentBlock)
    )
    return {"content": content, "is_error": message.outcome == "failure"}


def interjection_note(messages: Sequence[RustMessage]) -> str:
    """User messages that arrived while a tool ran, to read with its result.

    Claude Code takes no user message in the middle of a turn, so they ride on
    the result of the tool call the turn is waiting for.
    """
    texts = [
        text
        for message in messages
        if isinstance(message, RustUserMessage)
        and (text := block_text(message.content))
    ]
    if not texts:
        return ""
    joined = "\n\n".join(texts)
    return (
        f"<user-message-during-tool-call>\n{joined}\n</user-message-during-tool-call>"
    )


def checkpoint(messages: Sequence[RustMessage]) -> str:
    """The conversation so far as one transcript, for a Claude session without it."""
    lines: list[str] = []
    for message in messages:
        if isinstance(message, RustUserMessage):
            lines.append(f"<user>\n{block_text(message.content)}\n</user>")
        elif isinstance(message, RustAssistantMessage):
            lines.append(_assistant_transcript(message))
        elif isinstance(message, RustToolMessage):
            status = "error" if message.outcome == "failure" else "ok"
            lines.append(
                f'<tool-result id="{message.tool_call_id}" name="{message.name}" '
                f'status="{status}">\n{block_text(message.content)}\n</tool-result>'
            )
    body = "\n\n".join(lines)
    return (
        "<conversation-checkpoint>\n"
        "The conversation so far, which you are continuing. Tool calls in it "
        "already ran; do not repeat them.\n\n"
        f"{body}\n</conversation-checkpoint>"
    )


def _assistant_transcript(message: RustAssistantMessage) -> str:
    parts: list[str] = []
    for part in message.content:
        if isinstance(part, RustTextContentBlock) and part.text.strip():
            parts.append(part.text)
        elif isinstance(part, RustModelToolCallPart):
            arguments = tool_call_wire_arguments(part.arguments)
            parts.append(
                f'<tool-call id="{part.id}" name="{part.name}">{arguments}</tool-call>'
            )
        elif isinstance(part, RustReasoningPart):
            continue
    return "<assistant>\n" + "\n".join(parts) + "\n</assistant>"


def spec_digest(*values: object) -> str:
    """A stable digest of what a Claude process was started with."""
    encoded = json.dumps(values, sort_keys=True, default=repr).encode()
    return hashlib.sha1(encoded).hexdigest()


__all__ = [
    "MCP_SERVER_NAME",
    "MCP_TOOL_PREFIX",
    "ToolSpec",
    "assistant_fingerprint",
    "block_text",
    "checkpoint",
    "fingerprint",
    "interjection_note",
    "spec_digest",
    "split_system",
    "tool_result",
    "tool_specs",
    "user_blocks",
]
