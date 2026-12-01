"""Fork feature (AGENTS.md "Fork features"): the `config/write` behind `/context set <tokens>`."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from tests.app_server._runtime_hosts import LOCAL_RUNTIME
from tests.app_server.test_unified_harness_backend_adapter import _RecordingSession
from vibe.app_server._process_services import ProcessServices
from vibe.app_server._session_hosts import NO_SESSION_HOSTS
from vibe.app_server.protocol import SessionOptions

_WINDOW = 1_000_000
# What the TUI's `compaction_threshold(1_000_000)` writes: the latest point the window allows.
_THRESHOLD = 976_000


def _client_threshold(window: int) -> int:
    """The Rust client's copy of the threshold ceiling (`commands/context_set.rs`)."""
    return max(window - min(24_000, -(-window // 4)), 1)


async def _adapter(tmp_path: Path, process_services: ProcessServices) -> Any:
    from vibe.app_server._runtime import HarnessProcess
    from vibe.app_server._unified_harness_backend_adapter import (
        UnifiedHarnessBackendAdapter,
        UnifiedSessionSettings,
    )

    process = HarnessProcess(services=process_services)
    context = await process.build_unified_session_context(
        SessionOptions(cwd=str(tmp_path))
    )
    session = _RecordingSession()
    adapter = UnifiedHarnessBackendAdapter(
        cast(Any, session),
        context,
        context.derive(UnifiedSessionSettings()),
        runtime_host=LOCAL_RUNTIME,
        session_hosts=NO_SESSION_HOSTS,
    )
    return adapter, context, session


def _context_set_params(alias: str) -> Any:
    """The params the TUI sends: the window saved to config and to this session."""
    from vibe.app_server.protocol import ConfigWriteOpWire, ConfigWriteParams
    from vibe.core.config.layers.overrides import OverridesLayer
    from vibe.core.config.patch import escape_json_pointer_token

    model = f"/models/{escape_json_pointer_token(alias)}"
    writes = (
        (f"{model}/max_context_length", _WINDOW),
        (f"{model}/auto_compact_threshold", _THRESHOLD),
    )
    return ConfigWriteParams(
        session_id=_RecordingSession.session_id,
        ops=[
            ConfigWriteOpWire(op="set", path=path, value=value, target_layer=layer)
            for path, value in writes
            for layer in (None, OverridesLayer.NAME)
        ],
        reason="context window",
        reload_runtime=False,
    )


@pytest.mark.parametrize(
    "window", [13_334, 20_000, 96_000, 256_000, _WINDOW, 2_000_000]
)
def test_the_client_threshold_is_the_harness_ceiling(window: int) -> None:
    """The TUI mirrors `threshold_bounds(window).maximum`; a Harness change must update it."""
    pytest.importorskip("mistralai_vibe_local_harness.vibe")
    from mistralai_vibe_local_harness.vibe.completion_profile.bounds import (
        threshold_bounds,
    )

    assert _client_threshold(window) == threshold_bounds(window).maximum
    assert _client_threshold(_WINDOW) == _THRESHOLD


@pytest.mark.asyncio
async def test_context_set_saves_the_window_and_the_runtime_compacts_against_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process_services: ProcessServices
) -> None:
    """*Prepare*: A live Unified adapter on the default active model.
    *Do*: Send `/context set 1m`'s write.
    *Assert*: The window and its latest compaction point are live and saved
    outside the session layer; the runtime's `contextWindow` (the ctx gauge) is
    that compaction point.
    """
    # Prepare
    pytest.importorskip("mistralai_vibe_local_harness.vibe")
    from vibe.app_server._unified_harness_backend_adapter import UnifiedSessionSettings
    from vibe.core.config.layers.overrides import OverridesLayer

    monkeypatch.setenv("MISTRAL_API_KEY", "test-key")
    adapter, context, _ = await _adapter(tmp_path, process_services)
    orchestrator = context.config_orchestrator
    alias = orchestrator.config.get_active_model().alias

    # Do
    result = await adapter.write_config(_context_set_params(alias))

    # Assert
    assert not result.response.rejected
    assert result.response.failures == []
    assert result.response.runtime.context_window == _THRESHOLD
    active = orchestrator.config.get_active_model()
    assert (active.max_context_length, active.auto_compact_threshold) == (
        _WINDOW,
        _THRESHOLD,
    )
    saved = (
        await orchestrator.preview_patch([], without=(OverridesLayer.NAME,))
    ).get_active_model()
    assert (saved.max_context_length, saved.auto_compact_threshold) == (
        _WINDOW,
        _THRESHOLD,
    )
    derivation = context.derive(UnifiedSessionSettings())
    facts = derivation.core_config.settings.context.model_facts
    assert (facts.context_window, facts.compaction_threshold) == (_WINDOW, _THRESHOLD)
    assert derivation.profile_warnings == ()


@pytest.mark.asyncio
async def test_context_set_is_refused_mid_turn_so_the_client_waits_for_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, process_services: ProcessServices
) -> None:
    """*Prepare*: A live Unified adapter whose session runs a turn.
    *Do*: Send `/context set 1m`'s write.
    *Assert*: It is refused as a conflict and nothing changes, which is why the
    TUI schedules the command for idle instead of sending it.
    """
    # Prepare
    pytest.importorskip("mistralai_vibe_local_harness.vibe")
    from vibe.app_server._session_backend_port import SessionBackendError
    from vibe.app_server.protocol import ProtocolErrorCode

    monkeypatch.setenv("MISTRAL_API_KEY", "test-key")
    adapter, context, session = await _adapter(tmp_path, process_services)
    active = context.config_orchestrator.config.get_active_model()
    session.active_turn_id = "turn-1"

    # Do
    with pytest.raises(SessionBackendError) as refused:
        await adapter.write_config(_context_set_params(active.alias))

    # Assert
    assert refused.value.code is ProtocolErrorCode.CONFLICT
    assert (
        context.config_orchestrator.config.get_active_model().max_context_length
        == active.max_context_length
    )
