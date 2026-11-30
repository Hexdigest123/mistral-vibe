"""Fork feature (AGENTS.md "Fork features"): vibe-acp offers every model vibe has.

An editor's ACP agent (`vibes-acp`) lists custom `[[models]]`, `discover = true`
providers' models and their provider, and `--model <alias>` starts its sessions
on any of them without writing the user's config.toml.
"""

from __future__ import annotations

import io
from pathlib import Path
import tomllib
from typing import Any

import httpx
import pytest
import respx
import tomli_w

from tests.stubs.fake_client import FakeClient
from vibe.acp import entrypoint
from vibe.acp.agent import VibeAcpAgent
from vibe.acp.exceptions import ConfigurationError

MODELS_URL = "https://openrouter.ai/api/v1/models"
DISCOVERED = "z-ai/glm-5"
CUSTOM = "qwen-local"


def _connected_agent(launch_model: str | None = None) -> VibeAcpAgent:
    agent = VibeAcpAgent(launch_model=launch_model)
    client = FakeClient()
    agent.on_connect(client)
    client.on_connect(agent)
    return agent


def _config(config_dir: Path) -> dict[str, Any]:
    return tomllib.loads((config_dir / "config.toml").read_text(encoding="utf-8"))


def _add_custom_and_discovered_models(config_dir: Path) -> None:
    config = _config(config_dir)
    config["providers"] = [
        *config.get("providers", []),
        {
            "name": "openrouter",
            "api_base": "https://openrouter.ai/api/v1",
            "api_key_env_var": "OPENROUTER_API_KEY",
            "discover": True,
        },
        {
            "name": "llamacpp",
            "api_base": "http://127.0.0.1:8080/v1",
            "api_key_env_var": "",
        },
    ]
    config["models"].append({
        "name": "qwen3-coder",
        "provider": "llamacpp",
        "alias": CUSTOM,
    })
    (config_dir / "config.toml").write_text(tomli_w.dumps(config), encoding="utf-8")


@pytest.fixture
def openrouter(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> respx.Route:
    monkeypatch.setenv("OPENROUTER_API_KEY", "mock-openrouter-key")
    return respx_mock.get(MODELS_URL).mock(
        return_value=httpx.Response(
            200, json={"data": [{"id": "moonshotai/kimi-k3"}, {"id": DISCOVERED}]}
        )
    )


def _model_option(options: list[Any] | None) -> Any:
    return next(option for option in options or [] if option.id == "model")


def _active(agent: VibeAcpAgent, session_id: str) -> str:
    config = agent.sessions[session_id].app_server.resources.config.current
    return config.active_model.alias


@pytest.mark.asyncio
async def test_the_model_option_offers_custom_and_discovered_models_with_their_provider(
    config_dir: Path, tmp_path: Path, openrouter: respx.Route
) -> None:
    _add_custom_and_discovered_models(config_dir)
    agent = _connected_agent()
    try:
        response = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])
    finally:
        await agent.close()

    option = _model_option(response.config_options)
    offered = {choice.value: choice.description for choice in option.options}
    assert offered[CUSTOM] == "qwen3-coder (llamacpp)"
    assert offered[DISCOVERED] == f"{DISCOVERED} (openrouter)"
    assert "moonshotai/kimi-k3" in offered


@pytest.mark.asyncio
async def test_a_launch_model_starts_every_new_session_on_it_without_saving_it(
    config_dir: Path, tmp_path: Path, openrouter: respx.Route
) -> None:
    _add_custom_and_discovered_models(config_dir)
    saved_model = _config(config_dir)["active_model"]
    agent = _connected_agent(launch_model=DISCOVERED)
    try:
        first = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])
        started_on = _active(agent, first.session_id)
        saved_after_start = _config(config_dir)["active_model"]
        await agent.set_config_option(
            config_id="model", session_id=first.session_id, value=CUSTOM
        )
        switched_to = _active(agent, first.session_id)
        second = await agent.new_session(cwd=str(tmp_path), mcp_servers=[])
        next_started_on = _active(agent, second.session_id)
    finally:
        await agent.close()

    assert _model_option(first.config_options).current_value == DISCOVERED
    assert started_on == DISCOVERED
    assert saved_after_start == saved_model
    assert switched_to == CUSTOM
    assert next_started_on == DISCOVERED


@pytest.mark.asyncio
async def test_an_unknown_launch_model_fails_the_session_with_the_models_on_offer(
    tmp_path: Path,
) -> None:
    agent = _connected_agent(launch_model="no-such-model")
    try:
        with pytest.raises(ConfigurationError, match="no-such-model") as raised:
            await agent.new_session(cwd=str(tmp_path), mcp_servers=[])
        left_open = dict(agent.sessions)
    finally:
        await agent.close()

    assert "Available" in str(raised.value)
    assert left_open == {}


def test_a_blank_model_flag_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["vibe-acp", "--model", "  "])
    with pytest.raises(SystemExit):
        entrypoint.parse_arguments()


def test_the_model_flag_reaches_the_acp_server(monkeypatch: pytest.MonkeyPatch) -> None:
    served: list[dict[str, object]] = []

    async def no_config() -> object:
        raise RuntimeError("no config in this test")

    monkeypatch.setattr("sys.argv", ["vibe-acp", "--model", f" {DISCOVERED} "])
    # main() line-buffers the real standard streams of an editor's subprocess.
    for stream in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(f"sys.{stream}", io.TextIOWrapper(io.BytesIO()))
    monkeypatch.setattr(entrypoint, "bootstrap_vibe_home", lambda: None)
    monkeypatch.setattr(entrypoint, "init_harness_files_manager", lambda *_: None)
    monkeypatch.setattr(entrypoint, "init_file_logging", lambda _path: None)
    monkeypatch.setattr("vibe.core.config.load_dotenv_values", lambda: None)
    monkeypatch.setattr(entrypoint, "build_default_orchestrator", no_config)
    monkeypatch.setattr(entrypoint, "require_experimental_harness", lambda: None)
    monkeypatch.setattr("vibe.acp.agent.run_acp_server", lambda **kw: served.append(kw))

    entrypoint.main()

    assert [call["launch_model"] for call in served] == [DISCOVERED]
