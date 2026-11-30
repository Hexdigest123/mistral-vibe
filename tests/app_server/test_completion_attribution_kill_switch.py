"""Fork feature (AGENTS.md "Fork features"): the kill switch reaches the
attribution a real session's provider requests carry.

Read back through the session's adapter config, the only path the Harness
runtime has to the request ``metadata``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from tests.app_server.test_unified_harness_backend_adapter import _harness_backend_host
from tests.conftest import build_test_vibe_config
from vibe.app_server.protocol import SessionOptions, SessionStartParams
from vibe.core.config import SessionLoggingConfig, VibeConfigSchema

_PURPOSES = ("agent", "compaction", "classify", "title")


def _config(tmp_path: Path, **overrides: Any) -> VibeConfigSchema:
    return build_test_vibe_config(
        session_logging=SessionLoggingConfig(
            enabled=True, save_dir=str(tmp_path / "sessions")
        ),
        **overrides,
    )


async def _request_metadata(config: VibeConfigSchema, cwd: Path) -> list[Any]:
    host = _harness_backend_host(config)
    try:
        started = await host.start(
            SessionStartParams(agent_config=SessionOptions(cwd=str(cwd)))
        )
        backend = cast(Any, started.backend)
        source = backend._adapter_config.completion_metadata
        assert source is not None
        return [backend.session_id, *(source(purpose, 0) for purpose in _PURPOSES)]
    finally:
        await host.shutdown()


@pytest.mark.asyncio
async def test_a_session_with_the_kill_switch_armed_sends_no_request_attribution(
    tmp_path: Path,
) -> None:
    _, *metadata = await _request_metadata(
        _config(tmp_path, enable_telemetry=True, disable_all_telemetry=True), tmp_path
    )

    assert metadata == [{}] * len(_PURPOSES)


@pytest.mark.asyncio
async def test_a_session_without_the_kill_switch_keeps_its_request_attribution(
    tmp_path: Path,
) -> None:
    session_id, *metadata = await _request_metadata(
        _config(tmp_path, enable_telemetry=False), tmp_path
    )

    assert [entry["session_id"] for entry in metadata] == [session_id] * len(_PURPOSES)
