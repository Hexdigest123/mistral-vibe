"""The Claude Agent provider: Claude models through the user's Claude Code.

Fork feature (AGENTS.md "Fork features"). With ``claude_agent_enabled`` on,
the provider-models layer adds a ``claude-agent`` provider
(``api_style = "claude-agent"``) unless the config names one already, and
discovery lists its models from the user's ``claude`` program: its initialize
answer names every model with its effort levels, without a model request. The
completions run in the Harness adapter of the same name.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import time
from typing import Any

from vibe.core.config.models import Backend, ProviderConfig
from vibe.core.models import models_dev
from vibe.core.models.catalog import DiscoveredModel, ModelCatalogResult

CLAUDE_AGENT_API_STYLE = "claude-agent"
CLAUDE_AGENT_PROVIDER_NAME = "claude-agent"
# Claude Code's choice of model; the others name it again.
_DEFAULT_ENTRY = "default"
# Starting Claude Code and reading its answer and each model's window; longer
# than an HTTP list.
LIST_TIMEOUT = 30.0
# The window of a model Claude Code reported none for and neither the
# known-model table nor models.dev lists: Claude's current models take a
# million tokens.
DEFAULT_CONTEXT_WINDOW = 1_000_000
# Claude Code's suffix for a model's 1M-context variant (`claude-opus-5-5[1m]`).
_ONE_MILLION_SUFFIX = "[1m]"
_ONE_MILLION = 1_000_000
# models.dev's provider for Claude models (the claude-agent provider is ours).
_MODELS_DEV_PROVIDER = "anthropic"
# Bumped when the listing gains a field, so the boot cache lists again.
_LISTING_REVISION = 2


def claude_agent_provider() -> ProviderConfig:
    """The provider ``claude_agent_enabled`` adds."""
    return ProviderConfig(
        name=CLAUDE_AGENT_PROVIDER_NAME,
        api_base="claude-agent://local",
        api_style=CLAUDE_AGENT_API_STYLE,
        backend=Backend.GENERIC,
        discover=True,
    )


def is_claude_agent(provider: ProviderConfig) -> bool:
    return (
        provider.backend == Backend.GENERIC
        and provider.api_style == CLAUDE_AGENT_API_STYLE
    )


def builtin_providers(
    enabled: object, configured: Sequence[ProviderConfig]
) -> list[ProviderConfig]:
    """The providers the switch adds: none when off or one is configured."""
    if enabled is not True:
        return []
    if any(is_claude_agent(provider) for provider in configured):
        return []
    return [claude_agent_provider()]


def models_endpoint() -> str:
    """The discovery cache's key for the provider: the ``claude`` it runs."""
    try:
        from mistralai_vibe_local_harness.vibe.adapters.claude_agent import (
            resolve_claude_cli_path,
        )

        path = resolve_claude_cli_path()
    except Exception:
        path = ""
    return f"claude-agent://{path}#{_LISTING_REVISION}"


async def fetch_models(provider: ProviderConfig) -> ModelCatalogResult:
    """The models the user's Claude Code offers; a failure is in ``error``."""
    endpoint = models_endpoint()
    try:
        from mistralai_vibe_local_harness.vibe.adapters.claude_agent import (
            list_claude_agent_models,
        )

        entries = await list_claude_agent_models(LIST_TIMEOUT)
    except Exception as exc:
        return ModelCatalogResult(provider.name, endpoint, error=str(exc))
    # Fork feature (AGENTS.md "Fork features"): load models.dev in a worker
    # thread when a model needs it, so `context_window` reads it from memory.
    if any(_needs_models_dev(entry) for entry in entries):
        await models_dev.aload()
    models = parse_models(entries)
    if not models:
        return ModelCatalogResult(
            provider.name, endpoint, error="Claude Code listed no models"
        )
    return ModelCatalogResult(
        provider.name, endpoint, models=models, fetched_at=time.time()
    )


def parse_models(entries: Sequence[Mapping[str, Any]]) -> list[DiscoveredModel]:
    """One model per resolved id, in Claude Code's order, with its effort levels
    and its context window (:func:`context_window`).
    """
    models: dict[str, DiscoveredModel] = {}
    for entry in entries:
        value = entry.get("value")
        if value == _DEFAULT_ENTRY:
            continue
        model_id = entry.get("resolvedModel") or value
        if not isinstance(model_id, str) or not model_id or model_id in models:
            continue
        name = entry.get("displayName")
        levels = [
            level
            for level in entry.get("supportedEffortLevels") or []
            if isinstance(level, str)
        ]
        thinking_levels = (
            ["off", *levels] if entry.get("supportsThinkingOff") else levels
        )
        models[model_id] = DiscoveredModel(
            id=model_id,
            display_name=name if isinstance(name, str) and name else None,
            supports_images=True,
            max_context_length=context_window(model_id, entry.get("contextWindow")),
            thinking=_default_thinking(levels),
            thinking_levels=thinking_levels or None,
        )
    return list(models.values())


def context_window(model_id: str, reported: object = None) -> int:
    """A Claude model's window: what Claude Code reported for it, else its
    ``[1m]`` suffix, else the known-model table, else models.dev (what it
    already answered: ``fetch_models`` loads it), else ``DEFAULT_CONTEXT_WINDOW``.

    Never unknown: the profile's generic guess (256K) is wrong for Claude.
    """
    window = _reported_window(reported)
    if window is not None:
        return window
    if model_id.lower().endswith(_ONE_MILLION_SUFFIX):
        return _ONE_MILLION
    return (
        _known_window(model_id)
        or models_dev.context_window(model_id, _MODELS_DEV_PROVIDER, fetch=False)
        or DEFAULT_CONTEXT_WINDOW
    )


def _reported_window(reported: object) -> int | None:
    if isinstance(reported, int) and not isinstance(reported, bool) and reported > 0:
        return reported
    return None


def _needs_models_dev(entry: Mapping[str, Any]) -> bool:
    """Whether only models.dev or the default can give this entry's window."""
    value = entry.get("value")
    model_id = entry.get("resolvedModel") or value
    if value == _DEFAULT_ENTRY or not isinstance(model_id, str) or not model_id:
        return False
    if _reported_window(entry.get("contextWindow")) is not None:
        return False
    if model_id.lower().endswith(_ONE_MILLION_SUFFIX):
        return False
    return _known_window(model_id) is None


def _known_window(model_id: str) -> int | None:
    try:
        from mistralai_vibe_local_harness.vibe.completion_profile import (
            find_known_model,
        )
    except ImportError:
        return None
    known = find_known_model(model_id)
    return known.context_window if known is not None else None


def _default_thinking(levels: Sequence[str]) -> str | None:
    if "high" in levels:
        return "high"
    return levels[-1] if levels else None


__all__ = [
    "CLAUDE_AGENT_API_STYLE",
    "CLAUDE_AGENT_PROVIDER_NAME",
    "DEFAULT_CONTEXT_WINDOW",
    "builtin_providers",
    "claude_agent_provider",
    "context_window",
    "fetch_models",
    "is_claude_agent",
    "models_endpoint",
    "parse_models",
]
