"""Fork feature guard (AGENTS.md "Fork features"): the Claude Agent provider's
switch and model discovery. Never delete, skip or weaken these tests.
"""

from __future__ import annotations

from typing import Any

import pytest
import tomli_w

from tests.stubs.fake_models_dev import FakeModelsDev, models_dev_catalogue
from vibe.core.config.default_orchestrator import build_default_orchestrator
from vibe.core.config.harness_files import HarnessFilesManager
from vibe.core.config.models import Backend
from vibe.core.config.vibe_schema import VibeConfigSchema
from vibe.core.models import apply_discovered_models, claude_agent
from vibe.core.models.catalog import ModelCatalogResult
from vibe.core.paths import VIBE_HOME

INITIALIZE_MODELS: list[dict[str, Any]] = [
    {
        "value": "default",
        "resolvedModel": "claude-opus-5-5",
        "displayName": "Default (recommended)",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
    },
    {
        "value": "opus",
        "resolvedModel": "claude-opus-5-5",
        "displayName": "Opus 5.5",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
        "supportsThinkingOff": False,
    },
    {
        "value": "claude-sonnet-5",
        "resolvedModel": "claude-sonnet-5",
        "displayName": "Sonnet 5",
        "supportedEffortLevels": ["low", "medium", "high"],
        "supportsThinkingOff": True,
    },
    {
        "value": "claude-haiku-4-5-20251001",
        "displayName": "Haiku 4.5",
        "supportsThinkingOff": True,
    },
]


def test_the_switch_is_off_by_default() -> None:
    field = VibeConfigSchema.model_fields["claude_agent_enabled"]
    assert field.default is False


def test_parse_keeps_one_model_per_resolved_id_with_its_effort_levels() -> None:
    models = claude_agent.parse_models(INITIALIZE_MODELS)
    assert [m.id for m in models] == [
        "claude-opus-5-5",
        "claude-sonnet-5",
        "claude-haiku-4-5-20251001",
    ]
    opus, sonnet, haiku = models
    assert opus.display_name == "Opus 5.5"
    assert opus.thinking == "high"
    assert opus.thinking_levels == ["low", "medium", "high", "xhigh", "max"]
    assert sonnet.thinking_levels == ["off", "low", "medium", "high"]
    assert haiku.thinking is None and haiku.thinking_levels == ["off"]
    assert all(m.supports_images for m in models)


def test_every_model_gets_a_context_window() -> None:
    models = claude_agent.parse_models([
        # Read from Claude Code: wins over the table, which says 1M.
        {"value": "claude-sonnet-4-6", "contextWindow": 200_000},
        # Not read, newer than the known-model table: Claude's 1M default.
        {"value": "claude-fable-5-2", "resolvedModel": "claude-fable-5-2"},
        # Not read, in the table.
        {"value": "claude-haiku-4-5-20251001"},
        # Claude Code's 1M-context variant id.
        {"value": "claude-sonnet-4-6[1m]"},
        # A malformed report is ignored.
        {"value": "claude-opus-5-5", "contextWindow": True},
    ])
    assert {m.id: m.max_context_length for m in models} == {
        "claude-sonnet-4-6": 200_000,
        "claude-fable-5-2": claude_agent.DEFAULT_CONTEXT_WINDOW,
        "claude-haiku-4-5-20251001": 200_000,
        "claude-sonnet-4-6[1m]": 1_000_000,
        "claude-opus-5-5": 1_000_000,
    }
    assert claude_agent.DEFAULT_CONTEXT_WINDOW == 1_000_000


def test_the_window_reaches_the_compiled_profile() -> None:
    from vibe.app_server._completion_facts import _compile
    from vibe.core.config.models import ModelConfig

    provider = claude_agent.claude_agent_provider()
    (fable,) = claude_agent.parse_models([{"value": "claude-fable-5-2"}])
    model = ModelConfig(
        name=fable.id,
        provider=provider.name,
        alias=fable.id,
        max_context_length=fable.max_context_length,
    )
    compiled, warning = _compile(provider, model, threshold=None, catalogue=None)
    assert compiled.profile.facts.context_window == 1_000_000
    assert warning is None and not compiled.warnings


@pytest.mark.parametrize(
    ("window", "threshold"), [(1_000_000, 976_000), (200_000, 176_000)]
)
def test_an_unset_threshold_compacts_at_the_latest_the_window_allows(
    window: int, threshold: int
) -> None:
    # Not the profile's 256K cap, which the ctx gauge shows as the window.
    from vibe.app_server._completion_facts import (
        compile_agent_compaction_threshold,
        compile_session_model_facts,
    )
    from vibe.core.config.models import ModelConfig

    provider = claude_agent.claude_agent_provider()
    model = ModelConfig(
        name="claude-opus-5-5",
        provider=provider.name,
        alias="claude-opus-5-5",
        max_context_length=window,
    )
    assert compile_agent_compaction_threshold(provider, model) == threshold
    facts = compile_session_model_facts(provider, model, model)
    assert facts.agent.compaction_threshold == threshold
    assert not facts.warnings


def test_a_configured_threshold_still_wins() -> None:
    from vibe.app_server._completion_facts import compile_agent_compaction_threshold
    from vibe.core.config.models import ModelConfig

    provider = claude_agent.claude_agent_provider()
    model = ModelConfig(
        name="claude-opus-5-5",
        provider=provider.name,
        alias="claude-opus-5-5",
        max_context_length=1_000_000,
        auto_compact_threshold=500_000,
    )
    assert compile_agent_compaction_threshold(provider, model) == 500_000


def test_the_cache_key_names_the_listing_revision() -> None:
    # A listing cached before windows were read is listed again.
    assert claude_agent.models_endpoint().endswith("#2")


def test_the_builtin_provider_runs_claude_code() -> None:
    provider = claude_agent.claude_agent_provider()
    assert provider.name == "claude-agent"
    assert provider.api_style == "claude-agent"
    assert provider.backend == Backend.GENERIC
    assert provider.discover is True
    assert provider.api_key_env_var == ""


def test_the_switch_adds_the_provider_only_when_on_and_unconfigured() -> None:
    builtin = claude_agent.claude_agent_provider()
    assert claude_agent.builtin_providers(False, []) == []
    assert claude_agent.builtin_providers(True, []) == [builtin]
    assert claude_agent.builtin_providers(True, [builtin]) == []


@pytest.mark.asyncio
async def test_a_failed_listing_is_an_error_not_an_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail(_timeout: float) -> list[dict[str, Any]]:
        raise RuntimeError("Claude Code was not found")

    from mistralai_vibe_local_harness.vibe.adapters import claude_agent as adapter

    monkeypatch.setattr(adapter, "list_claude_agent_models", fail)
    result = await claude_agent.fetch_models(claude_agent.claude_agent_provider())
    assert not result.ok and "not found" in (result.error or "")


async def _orchestrator(config: dict[str, Any]):
    (VIBE_HOME.path / "config.toml").write_text(tomli_w.dumps(config), encoding="utf-8")
    manager = HarnessFilesManager(sources=("user", "project"))
    return await build_default_orchestrator(harness_files=manager)


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer Claude Agent discovery from ``INITIALIZE_MODELS``; record calls."""
    calls: list[str] = []

    async def fetch(provider: Any) -> ModelCatalogResult:
        calls.append(provider.name)
        return ModelCatalogResult(
            provider.name,
            "claude-agent://claude",
            models=claude_agent.parse_models(INITIALIZE_MODELS),
            fetched_at=1.0,
        )

    monkeypatch.setattr(claude_agent, "fetch_models", fetch)
    monkeypatch.setattr(
        claude_agent, "models_endpoint", lambda: "claude-agent://claude"
    )
    return calls


@pytest.mark.asyncio
async def test_with_the_switch_off_nothing_is_added_or_run(listed: list[str]) -> None:
    orchestrator = await _orchestrator({})
    report = await apply_discovered_models(orchestrator)
    assert not report.changed and listed == []
    assert all(p.name != "claude-agent" for p in orchestrator.config.providers)


@pytest.mark.asyncio
async def test_the_switch_adds_the_provider_and_its_models(listed: list[str]) -> None:
    orchestrator = await _orchestrator({"claude_agent_enabled": True})
    report = await apply_discovered_models(orchestrator)
    assert report.changed and listed == ["claude-agent"]
    await orchestrator.reload()
    config = orchestrator.config
    provider = next(p for p in config.providers if p.name == "claude-agent")
    assert provider.api_style == "claude-agent"
    # The default providers stay.
    assert {"mistral", "llamacpp"} <= {p.name for p in config.providers}
    opus = config.models["claude-opus-5-5"]
    assert (opus.provider, opus.display_name, opus.thinking) == (
        "claude-agent",
        "Opus 5.5",
        "high",
    )
    assert opus.thinking_levels == ["low", "medium", "high", "xhigh", "max"]
    assert opus.max_context_length == 1_000_000
    assert config.models["claude-haiku-4-5-20251001"].max_context_length == 200_000
    again = await apply_discovered_models(orchestrator)
    assert not again.changed


@pytest.mark.asyncio
async def test_switching_off_removes_the_provider_and_its_models(
    listed: list[str],
) -> None:
    orchestrator = await _orchestrator({"claude_agent_enabled": True})
    await apply_discovered_models(orchestrator)
    await orchestrator.reload()
    (VIBE_HOME.path / "config.toml").write_text(
        tomli_w.dumps({"claude_agent_enabled": False}), encoding="utf-8"
    )
    await orchestrator.reload()
    report = await apply_discovered_models(orchestrator)
    assert report.changed
    await orchestrator.reload()
    config = orchestrator.config
    assert all(p.name != "claude-agent" for p in config.providers)
    assert "claude-opus-5-5" not in config.models


@pytest.mark.asyncio
async def test_a_configured_claude_agent_provider_wins(listed: list[str]) -> None:
    orchestrator = await _orchestrator({
        "claude_agent_enabled": True,
        "providers": [
            {
                "name": "claude-agent",
                "api_base": "claude-agent://local",
                "api_style": "claude-agent",
                "discover": True,
                "extra_headers": {"x-team": "a"},
            }
        ],
    })
    await apply_discovered_models(orchestrator)
    await orchestrator.reload()
    provider = next(
        p for p in orchestrator.config.providers if p.name == "claude-agent"
    )
    assert provider.extra_headers == {"x-team": "a"}
    assert "claude-opus-5-5" in orchestrator.config.models


# The models.dev fallback (fork feature): between the known-model table and the
# 1M default. Values below are made up so each source is told apart.
_MODELS_DEV = models_dev_catalogue({
    "anthropic": {
        "claude-fable-5-2": 900_000,
        "claude-haiku-4-5-20251001": 123_456,
        "claude-sonnet-4-6": 654_321,
    }
})
_LISTING: list[dict[str, Any]] = [
    {"value": "claude-sonnet-4-6", "contextWindow": 200_000},
    {"value": "claude-fable-5-2", "resolvedModel": "claude-fable-5-2"},
    {"value": "claude-haiku-4-5-20251001"},
    {"value": "claude-sonnet-4-6[1m]"},
    {"value": "claude-next-6"},
]


def _list_from(monkeypatch: pytest.MonkeyPatch, entries: list[dict[str, Any]]) -> None:
    from mistralai_vibe_local_harness.vibe.adapters import claude_agent as adapter

    async def listing(_timeout: float) -> list[dict[str, Any]]:
        return entries

    monkeypatch.setattr(adapter, "list_claude_agent_models", listing)


@pytest.mark.asyncio
async def test_models_dev_comes_after_the_table_and_before_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeModelsDev(_MODELS_DEV)
    fake.install(monkeypatch)
    _list_from(monkeypatch, _LISTING)
    result = await claude_agent.fetch_models(claude_agent.claude_agent_provider())
    assert {m.id: m.max_context_length for m in result.models} == {
        # Claude Code's report, then the [1m] suffix, then the table win.
        "claude-sonnet-4-6": 200_000,
        "claude-sonnet-4-6[1m]": 1_000_000,
        "claude-haiku-4-5-20251001": 200_000,
        # Newer than the table: models.dev.
        "claude-fable-5-2": 900_000,
        # Nobody knows it: the 1M default.
        "claude-next-6": claude_agent.DEFAULT_CONTEXT_WINDOW,
    }
    assert fake.calls == 1


@pytest.mark.asyncio
async def test_a_listing_with_every_window_known_never_asks_models_dev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeModelsDev(_MODELS_DEV)
    fake.install(monkeypatch)
    _list_from(monkeypatch, _LISTING[:1] + _LISTING[2:4])
    await claude_agent.fetch_models(claude_agent.claude_agent_provider())
    assert fake.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_without_models_dev_the_default_stays_1m(
    monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    # Switched off, or switched on but unreachable.
    fake = FakeModelsDev(_MODELS_DEV, error=None if not enabled else OSError("down"))
    fake.install(monkeypatch, enabled=enabled)
    _list_from(monkeypatch, _LISTING[1:2])
    result = await claude_agent.fetch_models(claude_agent.claude_agent_provider())
    assert [m.max_context_length for m in result.models] == [1_000_000]
    assert fake.calls == (1 if enabled else 0)
