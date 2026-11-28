"""Fork feature guard (AGENTS.md "Fork features"): a session's compiled model
facts take models.dev's context window when nothing else knows it. Never
delete, skip or weaken these tests.
"""

from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("mistralai_vibe_local_harness.vibe")

from mistralai_vibe_local_harness.vibe.completion_profile import (
    CatalogueEntry,
    CatalogueLookup,
    WarningCode,
    threshold_bounds,
)
from tests.stubs.fake_models_dev import FakeModelsDev, models_dev_catalogue
from vibe.app_server._completion_facts import (
    _compile,
    compile_agent_route_facts,
    compile_session_model_facts,
)
from vibe.core.config import ModelConfig, ProviderConfig
from vibe.core.types import Backend

UNKNOWN = "acme-coder-9"
CATALOGUE = models_dev_catalogue({
    "acme": {UNKNOWN: 1_000_000},
    "edenai": {UNKNOWN: 1_000_000},
    # Listed bigger than the known-model table says: the table wins.
    "mistral": {"mistral-medium-3.5": 999_999},
})


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeModelsDev:
    served = FakeModelsDev(CATALOGUE)
    served.install(monkeypatch)
    return served


def _provider(name: str = "acme") -> ProviderConfig:
    return ProviderConfig(
        name=name, api_base="https://acme.example/v1", backend=Backend.GENERIC
    )


def _model(name: str = UNKNOWN, **fields: object) -> ModelConfig:
    return ModelConfig.model_validate({
        "name": name,
        "provider": "acme",
        "alias": name,
        **fields,
    })


def test_an_unknown_model_takes_the_models_dev_window_unwarned(
    fake: FakeModelsDev,
) -> None:
    facts = compile_session_model_facts(_provider(), _model(), _model())
    assert facts.agent.context_window == 1_000_000
    assert facts.compaction.context_window == 1_000_000
    assert facts.agent.compaction_threshold == threshold_bounds(1_000_000).default
    assert WarningCode.WINDOW_GUESSED not in [w.code for w in facts.warnings]
    assert fake.calls == 1


def test_a_provider_models_dev_does_not_name_still_finds_the_model(
    fake: FakeModelsDev,
) -> None:
    facts = compile_session_model_facts(_provider("my-proxy"), _model(), _model())
    assert facts.agent.context_window == 1_000_000


@pytest.mark.usefixtures("fake")
def test_a_threshold_that_fits_only_the_models_dev_window_is_kept() -> None:
    model = _model(auto_compact_threshold=600_000)
    facts = compile_session_model_facts(_provider(), model, model)
    assert facts.agent.compaction_threshold == 600_000
    assert facts.warnings == ()


@pytest.mark.usefixtures("fake")
def test_a_threshold_too_high_for_the_models_dev_window_is_fitted() -> None:
    compile_session_model_facts(_provider(), _model(), _model())  # loads models.dev
    compiled, warning = _compile(
        _provider(), _model(), threshold=2_000_000, catalogue=None
    )
    assert compiled.profile.facts.compaction_threshold == (
        threshold_bounds(1_000_000).maximum
    )
    assert warning is not None and "1000000-token context window" in warning


def test_an_explicit_window_wins_and_asks_nothing(fake: FakeModelsDev) -> None:
    model = _model(max_context_length=128_000)
    facts = compile_session_model_facts(_provider(), model, model)
    assert facts.agent.context_window == 128_000
    assert fake.calls == 0


def test_the_known_model_table_wins_and_asks_nothing(fake: FakeModelsDev) -> None:
    model = _model("mistral-medium-3.5")
    facts = compile_session_model_facts(_provider("mistral"), model, model)
    assert facts.agent.context_window == 262_144
    assert facts.warnings == ()
    assert fake.calls == 0


def test_the_catalogue_wins_and_asks_nothing(fake: FakeModelsDev) -> None:
    lookup = CatalogueLookup(
        "https://acme.example/v1/models",
        UNKNOWN,
        CatalogueEntry(context_window=500_000),
    )
    compiled, _ = _compile(
        _provider(), _model(), threshold=None, catalogue=lookup, fetch=True
    )
    assert compiled.profile.facts.context_window == 500_000
    assert fake.calls == 0


def test_a_model_models_dev_does_not_list_is_still_guessed(fake: FakeModelsDev) -> None:
    model = _model("nobody-knows-me")
    facts = compile_session_model_facts(_provider(), model, model)
    assert facts.agent.context_window == 262_144
    assert [w.code for w in facts.warnings] == [WarningCode.WINDOW_GUESSED]
    assert fake.calls == 1


def test_switched_off_the_window_is_guessed_and_nothing_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeModelsDev(CATALOGUE)
    fake.install(monkeypatch, enabled=False)
    facts = compile_session_model_facts(_provider(), _model(), _model())
    assert facts.agent.context_window == 262_144
    assert [w.code for w in facts.warnings] == [WarningCode.WINDOW_GUESSED]
    assert fake.calls == 0


def test_on_the_event_loop_it_never_fetches(fake: FakeModelsDev) -> None:
    async def on_loop() -> tuple[int, int]:
        facts = compile_session_model_facts(_provider(), _model(), _model())
        route = compile_agent_route_facts(_provider(), _model())
        return facts.agent.context_window, route.compaction_threshold

    window, threshold = asyncio.run(on_loop())
    assert (window, threshold) == (262_144, threshold_bounds(262_144).default)
    assert fake.calls == 0


def test_the_agent_route_reads_only_what_models_dev_already_answered(
    fake: FakeModelsDev,
) -> None:
    # Off the loop too, the route facts never ask: only a session open does.
    before = compile_agent_route_facts(_provider(), _model())
    assert before.compaction_threshold == threshold_bounds(262_144).default
    assert fake.calls == 0
    compile_session_model_facts(_provider(), _model(), _model())

    async def on_loop() -> int:
        return compile_agent_route_facts(_provider(), _model()).compaction_threshold

    assert asyncio.run(on_loop()) == threshold_bounds(1_000_000).default
    assert fake.calls == 1
