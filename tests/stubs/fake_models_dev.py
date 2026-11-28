"""A stand-in for models.dev's ``api.json`` for the context-window fallback."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import pytest

from vibe.core.models import models_dev


def models_dev_catalogue(
    providers: Mapping[str, Mapping[str, int | None]],
) -> dict[str, object]:
    """``api.json``'s shape for ``{provider: {model: context}}`` (``None``: no limit)."""
    return {
        provider: {
            "id": provider,
            "name": provider.title(),
            "models": {
                model: {"id": model, "name": model}
                | ({} if context is None else {"limit": {"context": context}})
                for model, context in models.items()
            },
        }
        for provider, models in providers.items()
    }


@dataclass
class FakeModelsDev:
    """Answers each fetch with ``catalogue``, or raises ``error``; counts calls."""

    catalogue: object = field(default_factory=dict)
    error: Exception | None = None
    calls: int = 0

    async def __call__(self) -> object:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.catalogue

    def install(self, monkeypatch: pytest.MonkeyPatch, *, enabled: bool = True) -> None:
        """Serve models.dev from this fake, with the switch set to ``enabled``."""
        monkeypatch.setattr(models_dev, "api_fetcher", self)
        models_dev.configure(enabled)
