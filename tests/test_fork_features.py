"""Fork features must survive every upstream merge (AGENTS.md "Fork features").

A failure here means a merge or an edit dropped or broke a fork feature:
restore it, or re-implement it on the code upstream replaced it with. Never
delete, skip or weaken these tests, and never shorten ``GUARD_TESTS``.
"""

from __future__ import annotations

import inspect
from pathlib import Path
import tempfile

import pytest

from vibe.app_server import _cached_layers
from vibe.app_server.config import ModelConfigView
from vibe.app_server.protocol import SERVER_METHODS
from vibe.core.config import ModelConfig, ProviderConfig, VibeConfigSchema
from vibe.core.models import cache

REPO = Path(__file__).resolve().parents[1]

# The behavior tests behind each fork feature; each must keep existing.
GUARD_TESTS = (
    "tests/core/models/test_catalog.py",
    "tests/core/models/test_cache.py",
    "tests/core/models/test_discovery.py",
    "tests/core/models/test_config_bridge.py",
    "tests/core/config/test_provider_models_layer.py",
    "tests/app_server/test_provider_model_discovery.py",
    "tests/app_server/test_image_read_hooks.py",
    "tests/app_server/test_vision.py",
    "vibe/cli-rust/tests/units/fork_features.rs",
    "vibe/cli-rust/tests/units/fzf_rank.rs",
    "vibe/cli-rust/tests/units/config_filter.rs",
    "vibe/cli-rust/tests/units/model_picker_search.rs",
    "vibe/cli-rust/tests/units/model_refresh.rs",
    "vibe/cli-rust/tests/units/paste_image.rs",
    "client-e2e/scenarios/model/model_search.py",
    "client-e2e/scenarios/model/model_fzf_terms.py",
    "client-e2e/scenarios/model/model_refresh.py",
    "client-e2e/scenarios/model/model_refresh_unconfigured.py",
    "client-e2e/scenarios/slash_command/resume_search.py",
    "client-e2e/scenarios/slash_command/config_edit_choice_search.py",
    "tests/core/config/test_telemetry_kill_switch.py",
    "vibe/cli-rust/tests/units/config_dangerous.rs",
    "client-e2e/scenarios/config/telemetry_kill_switch.py",
    "vibe/cli-rust/tests/units/session_tabs.rs",
    "client-e2e/scenarios/session_tabs/new_switch.py",
    "client-e2e/scenarios/session_tabs/disabled.py",
    "client-e2e/scenarios/session_tabs/chord_new_single_tab.py",
    "client-e2e/scenarios/session_tabs/gone_tab_removed.py",
    "vibe/cli-rust/tests/units/stream_pace.rs",
    "client-e2e/scenarios/footer/stream_pace.py",
    "client-e2e/scenarios/session_tabs/empty_tab_dropped.py",
    "client-e2e/scenarios/session_tabs/busy_switch.py",
    "client-e2e/scenarios/session_tabs/busy_switch_back.py",
    "client-e2e/scenarios/slash_command/compact_deferred.py",
    "client-e2e/scenarios/slash_command/compact_deferred_cancel.py",
    "client-e2e/scenarios/slash_command/model_while_busy.py",
    "vibe/cli-rust/tests/units/command_submission.rs",
    "vibe/cli-rust/tests/units/prompt_stash.rs",
    "vibe/cli-rust/tests/units/ctrl_x_chord.rs",
    "vibe/cli-rust/tests/units/conversation.rs",
    "tests/app_server/test_conversation.py",
    "client-e2e/scenarios/stash/chord_stash_pop.py",
    "client-e2e/scenarios/stash/stash_list.py",
    "client-e2e/scenarios/stash/pop_lifo.py",
    "client-e2e/scenarios/ctrl_x/chord_model.py",
    "client-e2e/scenarios/ctrl_x/chord_config.py",
    "client-e2e/scenarios/ctrl_x/chord_tabs_off.py",
    "client-e2e/scenarios/conversation_mode/start_stop.py",
    "client-e2e/scenarios/conversation_mode/setting_off.py",
    "client-e2e/scenarios/conversation_mode/refused.py",
    "client-e2e/scenarios/conversation_mode/task_roundtrip.py",
    "client-e2e/scenarios/conversation_mode/approval_answered.py",
    "tests/core/models/test_claude_agent.py",
    "tests/harness/claude_agent/test_bridge.py",
    "tests/harness/claude_agent/test_adapter.py",
    "vibe/cli-rust/tests/units/context_set.rs",
    "tests/app_server/test_context_set.py",
    "client-e2e/scenarios/context/context_set.py",
    "client-e2e/scenarios/context/context_set_invalid.py",
    "client-e2e/scenarios/context/context_set_busy.py",
    "tests/core/models/test_models_dev.py",
    "tests/app_server/test_models_dev_fallback.py",
    "tests/acp/test_custom_models.py",
)


def _dropped(feature: str) -> str:
    return f"Fork feature dropped or broken: {feature}. See AGENTS.md 'Fork features'."


@pytest.mark.parametrize("path", GUARD_TESTS)
def test_the_guard_tests_still_exist(path: str) -> None:
    assert (REPO / path).is_file(), _dropped(f"guard test {path} is gone")


def test_the_rust_guard_tests_are_registered() -> None:
    units = (REPO / "vibe/cli-rust/tests/units.rs").read_text(encoding="utf-8")
    for module in (
        "fork_features",
        "fzf_rank",
        "model_refresh",
        "paste_image",
        "config_dangerous",
        "stream_pace",
        "prompt_stash",
        "ctrl_x_chord",
        "conversation",
        "context_set",
    ):
        assert f"mod {module};" in units, _dropped(f"Rust units module {module}")


def test_providers_take_a_discover_flag() -> None:
    field = ProviderConfig.model_fields.get("discover")
    assert field is not None and field.default is False, _dropped(
        "[[providers]] discover = true"
    )


def test_discovered_models_cache_until_reboot_under_the_temp_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cache, "_CACHE_DIR", None)
    assert cache.cache_path().is_relative_to(Path(tempfile.gettempdir())), _dropped(
        "the discovery cache lives under the system temp dir"
    )
    assert "boot_id" in cache.DiscoveryCache.model_fields, _dropped(
        "the discovery cache is scoped to one boot"
    )


def test_every_config_build_applies_discovered_models() -> None:
    source = inspect.getsource(_cached_layers.apply_cached_layers)
    assert "_apply_discovered_models(orchestrator)" in source, _dropped(
        "config builds apply the discover providers' models"
    )


def test_the_model_refresh_method_and_provider_column_stay() -> None:
    assert "models/refresh" in SERVER_METHODS, _dropped("models/refresh")
    assert "provider" in ModelConfigView.model_fields, _dropped(
        "the /model provider column"
    )


def test_image_reads_are_described_for_blind_models() -> None:
    from vibe.app_server._image_read_hooks import image_describe_hook_handlers

    assert image_describe_hook_handlers().post_tool_call, _dropped(
        "the builtin:image_describe hook"
    )


def test_a_blind_model_on_any_provider_falls_back_to_the_vision_model() -> None:
    large = ModelConfig(
        name="mistral-large-4-0",
        provider="mistral",
        alias="mistral-large-4",
        supports_images=True,
    )
    blind = ModelConfig(name="text/only", provider="openrouter", alias="text/only")
    config = VibeConfigSchema.model_validate({
        "active_model": "text/only",
        "providers": [
            ProviderConfig(name="mistral", api_base="https://api.mistral.ai/v1"),
            ProviderConfig(
                name="openrouter",
                api_base="https://openrouter.ai/api/v1",
                discover=True,
            ),
        ],
        "models": [large, blind],
        "vision_model": large,
    })
    assert config.get_vision_fallback_model() == large, _dropped(
        "vision_model describes images for a blind active model"
    )


def test_make_build_installs_the_vibes_wrapper() -> None:
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert "$(LOCAL_BIN_DIR)/vibes" in makefile, _dropped("make build -> vibes")


def test_the_telemetry_kill_switch_stays() -> None:
    field = VibeConfigSchema.model_fields.get("disable_all_telemetry")
    assert field is not None and field.default is False, _dropped(
        "disable_all_telemetry (off by default)"
    )
    from vibe.core.config._telemetry_kill_switch import (
        DANGEROUS_SETTINGS,
        telemetry_active,
    )

    assert "disable_all_telemetry" in DANGEROUS_SETTINGS, _dropped(
        "the kill switch is flagged dangerous"
    )
    config = VibeConfigSchema.model_validate({
        "enable_telemetry": True,
        "disable_all_telemetry": True,
    })
    assert not telemetry_active(config), _dropped("the kill switch gates telemetry")


def test_conversation_mode_stays_off_by_default_and_lazy() -> None:
    field = VibeConfigSchema.model_fields.get("conversation_mode_enabled")
    assert field is not None and field.default is False, _dropped(
        "conversation_mode_enabled (off by default)"
    )
    for method in (
        "conversation/start",
        "conversation/stop",
        "conversation/taskResult",
    ):
        assert method in SERVER_METHODS, _dropped(method)
    source = (REPO / "vibe/app_server/_conversation_controller.py").read_text(
        encoding="utf-8"
    )
    head = source.split("async def _open_real_session", 1)[0]
    assert "mistralai.extra.voice_agents" not in head, _dropped(
        "the voice SDK is imported only when a conversation starts"
    )


def test_conversation_mode_forces_smart_approve_through_an_explicit_opt_in() -> None:
    from vibe.app_server.protocol import ApprovalPolicySwitchParams

    assert "opt_in" in ApprovalPolicySwitchParams.model_fields, _dropped(
        "the approval policy switch opt-in conversation mode relies on"
    )


def test_make_build_offers_the_optional_feature_chooser() -> None:
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert "pyinstaller/build_features.py" in makefile, _dropped(
        "make build asks which optional features to bundle"
    )
    build = makefile.split("\nbuild:", 1)[1].split("\ninstall:", 1)[0]
    assert "$(FEATURES_CLI) select" in build, _dropped("make build runs the chooser")
    spec = (REPO / "vibe-app-server.spec").read_text(encoding="utf-8")
    assert "selected_features" in spec, _dropped(
        "the PyInstaller spec bundles the chosen features"
    )
    import sys

    sys.path.insert(0, str(REPO / "pyinstaller"))
    try:
        import build_features
    finally:
        sys.path.remove(str(REPO / "pyinstaller"))
    assert "voice-agents" in {feature.id for feature in build_features.FEATURES}, (
        _dropped("the voice-agents build feature")
    )


def test_the_claude_agent_provider_stays_optional_and_off_by_default() -> None:
    field = VibeConfigSchema.model_fields.get("claude_agent_enabled")
    assert field is not None and field.default is False, _dropped(
        "claude_agent_enabled (off by default)"
    )
    from vibe.app_server._config_introspect import FORK_SETTINGS

    assert "claude_agent_enabled" in FORK_SETTINGS, _dropped(
        "claude_agent_enabled in /config's Fork features section"
    )
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert "claude-agent = [" in pyproject, _dropped("the claude-agent extra")
    import sys

    sys.path.insert(0, str(REPO / "pyinstaller"))
    try:
        import build_features  # pyright: ignore[reportMissingImports]
    finally:
        sys.path.remove(str(REPO / "pyinstaller"))
    feature = next((f for f in build_features.FEATURES if f.id == "claude-agent"), None)
    assert feature is not None and feature.default is False, _dropped(
        "the claude-agent build feature (off by default)"
    )
    assert "claude_agent_sdk" not in feature.collect_all, _dropped(
        "the claude-agent build bundles the SDK's code, not its bundled CLI"
    )


def test_the_harness_routes_the_claude_agent_api_style() -> None:
    runtime = REPO / "harness/runtimes/python/python/mistralai_vibe_local_harness/vibe"
    execute = (runtime / "adapters/generic/_execute.py").read_text(encoding="utf-8")
    assert 'config.api_style == "claude-agent"' in execute, _dropped(
        "generic completions of api_style claude-agent run on Claude Code"
    )
    actions = (runtime / "_local_actions.py").read_text(encoding="utf-8")
    assert "with claude_agent_session(" in actions, _dropped(
        "agent steps are marked with their session"
    )
    session = (runtime / "_session.py").read_text(encoding="utf-8")
    assert "await close_claude_agent_session(" in session, _dropped(
        "a closed session stops its Claude Code process"
    )
    sdk = (runtime / "adapters/claude_agent/_sdk.py").read_text(encoding="utf-8")
    head = sdk.split("def import_sdk", 1)[0]
    assert "import claude_agent_sdk" not in head, _dropped(
        "the Claude Agent SDK is imported only when a Claude Agent model runs"
    )


def test_the_models_dev_fallback_stays_on_by_default_and_hooked() -> None:
    field = VibeConfigSchema.model_fields.get("models_dev_fallback")
    assert field is not None and field.default is True, _dropped(
        "models_dev_fallback (on by default)"
    )
    from vibe.app_server._config_introspect import FORK_SETTINGS

    assert "models_dev_fallback" in FORK_SETTINGS, _dropped(
        "models_dev_fallback in /config's Fork features section"
    )
    from vibe.app_server import _completion_facts
    from vibe.core.models import claude_agent, config_bridge

    compile_source = inspect.getsource(_completion_facts._compile_profile)
    assert "_models_dev_window(" in compile_source, _dropped(
        "a guessed context window comes from models.dev"
    )
    assert "models_dev.context_window(" in inspect.getsource(
        claude_agent.context_window
    ), _dropped("Claude Agent windows fall back to models.dev before 1M")
    assert "models_dev.configure(" in inspect.getsource(
        config_bridge.apply_discovered_models
    ), _dropped("every config build sets the models.dev switch")


def _build_features_module():
    import sys

    sys.path.insert(0, str(REPO / "pyinstaller"))
    try:
        import build_features  # pyright: ignore[reportMissingImports]
    finally:
        sys.path.remove(str(REPO / "pyinstaller"))
    return build_features


def test_make_build_offers_the_vibes_acp_agent_off_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_features = _build_features_module()
    feature = next((f for f in build_features.FEATURES if f.id == "acp"), None)
    assert feature is not None and feature.default is False, _dropped(
        "the acp build feature (off by default)"
    )
    choice = tmp_path / ".build-features.json"
    choice.write_text('["acp"]\n', encoding="utf-8")
    monkeypatch.setattr(build_features, "CHOICE_FILE", choice)
    with pytest.raises(SystemExit) as chosen:
        build_features.main(["build_features.py", "has", "acp"])
    assert chosen.value.code == 0, _dropped("`build_features.py has acp`")

    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert "ACP_SPEC = vibe-acp.spec" in makefile, _dropped("make build -> vibe-acp")
    build = makefile.split("\nbuild:", 1)[1].split("\ninstall:", 1)[0]
    assert "has acp" in build and "$(ACP_SPEC)" in build, _dropped(
        "make build builds vibe-acp.spec when the acp feature is chosen"
    )
    assert "$(LOCAL_BIN_DIR)/vibes-acp" in makefile, _dropped(
        "make install installs ~/.local/bin/vibes-acp"
    )
    spec = (REPO / "vibe-acp.spec").read_text(encoding="utf-8")
    assert "selected_features" in spec, _dropped(
        "vibe-acp.spec bundles the chosen features"
    )


def test_vibe_acp_takes_a_launch_model_and_editor_picks_move_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vibe.acp import entrypoint
    from vibe.acp.agent import VibeAcpAgent
    from vibe.app_server._unified_harness_backend_adapter import (
        UnifiedHarnessBackendAdapter,
    )

    monkeypatch.setattr("sys.argv", ["vibe-acp", "--model", "my-model"])
    assert entrypoint.parse_arguments().model == "my-model", _dropped(
        "vibe-acp --model <alias>"
    )
    agent_params = inspect.signature(VibeAcpAgent.__init__).parameters
    assert "launch_model" in agent_params, _dropped("VibeAcpAgent(launch_model=...)")
    write_config = inspect.getsource(UnifiedHarnessBackendAdapter._write_config)
    assert "override_active_model(orchestrator)" in write_config, _dropped(
        "a pick after a session-only pick moves the session override"
    )
