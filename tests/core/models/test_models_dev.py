"""Fork feature guard (AGENTS.md "Fork features"): the models.dev fallback for
unknown context windows. Never delete, skip or weaken these tests.
"""

from __future__ import annotations

import asyncio
import json
import logging

import httpx
import httpx2
import pytest
import respx

from tests.stubs.fake_models_dev import FakeModelsDev, models_dev_catalogue
from vibe.core.config.vibe_schema import VibeConfigSchema
from vibe.core.models import cache, models_dev

CATALOGUE = models_dev_catalogue({
    "mistral": {"mistral-large-latest": 1_048_576, "devstral-2": 262_144},
    "edenai": {"mistral-large-latest": 1_048_576, "gpt-5": 400_000},
    "llmgateway": {"mistral-large-latest": 128_000},
    "anthropic": {"claude-opus-5-5": 1_000_000, "claude-quiet": None},
    "openrouter": {"anthropic/claude-opus-5-5": 1_000_000, "z-ai/glm-9": 202_752},
    "Some-Router": {"MiniMax-M9": 196_608},
    "tie-a": {"tied": 100_000},
    "tie-b": {"tied": 200_000},
})


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeModelsDev:
    served = FakeModelsDev(CATALOGUE)
    served.install(monkeypatch)
    return served


def test_the_switch_is_on_by_default_in_config() -> None:
    assert VibeConfigSchema.model_fields["models_dev_fallback"].default is True


def test_parse_keeps_a_compact_index_of_positive_windows() -> None:
    index = models_dev.parse_api({
        **CATALOGUE,
        "broken": "not a provider",
        "odd": {"id": "odd", "models": {"zero": {"limit": {"context": 0}}}},
    })
    assert index["mistral"] == {
        "mistral-large-latest": 1_048_576,
        "devstral-2": 262_144,
    }
    assert index["anthropic"] == {"claude-opus-5-5": 1_000_000}
    # Provider ids are matched case-insensitively.
    assert index["some-router"] == {"MiniMax-M9": 196_608}
    assert "broken" not in index and "odd" not in index


def test_parse_ignores_what_is_not_a_catalogue() -> None:
    assert models_dev.parse_api(["not", "a", "mapping"]) == {}


@pytest.mark.usefixtures("fake")
@pytest.mark.parametrize(
    ("model", "provider", "window"),
    [
        # The provider of the same name wins over the others.
        ("mistral-large-latest", "mistral", 1_048_576),
        ("mistral-large-latest", "LLMGateway", 128_000),
        # No provider of that name: the most common value.
        ("mistral-large-latest", "my-proxy", 1_048_576),
        ("mistral-large-latest", None, 1_048_576),
        # One value everywhere.
        ("gpt-5", "openai", 400_000),
        # An exact OpenRouter-style id.
        ("z-ai/glm-9", "openrouter", 202_752),
        ("anthropic/claude-opus-5-5", "my-gateway", 1_000_000),
        # Without the vendor prefix; when providers disagree, the vendor's own.
        ("mistral/devstral-2", None, 262_144),
        ("llmgateway/mistral-large-latest", None, 128_000),
        # Case-insensitively, after every exact try.
        ("minimax-m9", "llamacpp", 196_608),
        ("Mistral/DEVSTRAL-2", None, 262_144),
        # Providers disagreeing with equal votes: the larger.
        ("tied", None, 200_000),
        # Unknown, or listed without a window.
        ("no-such-model", "mistral", None),
        ("claude-quiet", "anthropic", None),
        ("", None, None),
    ],
)
def test_lookup_matches_provider_then_id_then_relaxed_ids(
    model: str, provider: str | None, window: int | None
) -> None:
    assert models_dev.context_window(model, provider, fetch=True) == window


def test_without_fetch_only_memory_is_read(fake: FakeModelsDev) -> None:
    assert models_dev.context_window("gpt-5", fetch=False) is None
    assert fake.calls == 0
    assert models_dev.context_window("gpt-5", fetch=True) == 400_000
    assert models_dev.context_window("gpt-5", fetch=False) == 400_000
    assert fake.calls == 1


def test_it_is_fetched_once_per_process(fake: FakeModelsDev) -> None:
    for _ in range(3):
        models_dev.context_window("gpt-5", fetch=True)
        models_dev.context_window("unknown", fetch=True)
    assert fake.calls == 1


def test_a_later_process_of_the_same_boot_reads_the_disk_cache(
    fake: FakeModelsDev,
) -> None:
    models_dev.context_window("gpt-5", fetch=True)
    saved = json.loads(cache.read_private_file(models_dev.CACHE_FILE_NAME) or b"{}")
    assert saved["boot_id"] == cache.boot_id()
    assert saved["providers"]["edenai"] == {
        "mistral-large-latest": 1_048_576,
        "gpt-5": 400_000,
    }
    models_dev.clear()  # a new process
    assert models_dev.context_window("gpt-5", fetch=True) == 400_000
    assert fake.calls == 1


def test_a_cache_from_another_boot_is_fetched_again(
    fake: FakeModelsDev, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_dev.context_window("gpt-5", fetch=True)
    models_dev.clear()
    monkeypatch.setattr(cache, "boot_id", lambda: "a-later-boot")
    assert models_dev.context_window("gpt-5", fetch=True) == 400_000
    assert fake.calls == 2


def test_a_failed_fetch_is_remembered_and_warned_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeModelsDev(error=httpx2.ConnectError("offline"))
    fake.install(monkeypatch)
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            assert models_dev.context_window("gpt-5", fetch=True) is None
    assert fake.calls == 1
    warnings = [r for r in caplog.records if "models.dev" in r.getMessage()]
    assert len(warnings) == 1 and "offline" in warnings[0].getMessage()
    assert cache.read_private_file(models_dev.CACHE_FILE_NAME) is None


def test_an_empty_answer_counts_as_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeModelsDev({})
    fake.install(monkeypatch)
    assert models_dev.context_window("gpt-5", fetch=True) is None
    assert models_dev.context_window("gpt-5", fetch=True) is None
    assert fake.calls == 1


def test_switched_off_it_never_asks_and_answers_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeModelsDev(CATALOGUE)
    fake.install(monkeypatch, enabled=False)
    assert models_dev.context_window("gpt-5", fetch=True) is None
    assert fake.calls == 0
    # What an earlier, switched-on read loaded is not used while off either.
    models_dev.configure(True)
    assert models_dev.context_window("gpt-5", fetch=True) == 400_000
    models_dev.configure(False)
    assert models_dev.context_window("gpt-5", fetch=True) is None


@pytest.mark.asyncio
async def test_on_the_event_loop_it_never_fetches(fake: FakeModelsDev) -> None:
    assert models_dev.context_window("gpt-5", fetch=True) is None
    assert fake.calls == 0
    # The async variant loads in a worker thread instead.
    assert await models_dev.acontext_window("gpt-5", "openai") == 400_000
    assert fake.calls == 1


@pytest.mark.asyncio
async def test_concurrent_loads_fetch_once(fake: FakeModelsDev) -> None:
    await asyncio.gather(*(models_dev.aload() for _ in range(5)))
    assert fake.calls == 1


@pytest.mark.asyncio
async def test_the_real_fetch_is_a_plain_get_with_a_generic_user_agent(
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.get(models_dev.API_URL).mock(
        return_value=httpx.Response(200, json=CATALOGUE)
    )
    assert await models_dev.fetch_api() == CATALOGUE
    request = route.calls.last.request
    assert request.method == "GET" and not request.url.query
    assert request.headers["user-agent"].startswith("Mistral-Vibe/")
    assert "authorization" not in request.headers
    assert "cookie" not in request.headers


@pytest.mark.asyncio
async def test_the_config_build_sets_the_switch() -> None:
    from vibe.core.config.default_orchestrator import build_default_orchestrator
    from vibe.core.config.harness_files import HarnessFilesManager
    from vibe.core.models import apply_discovered_models
    from vibe.core.paths import VIBE_HOME

    manager = HarnessFilesManager(sources=("user", "project"))
    orchestrator = await build_default_orchestrator(harness_files=manager)
    await apply_discovered_models(orchestrator)
    assert models_dev.enabled()
    (VIBE_HOME.path / "config.toml").write_text(
        "models_dev_fallback = false\n", encoding="utf-8"
    )
    await orchestrator.reload()
    await apply_discovered_models(orchestrator)
    assert not models_dev.enabled()
