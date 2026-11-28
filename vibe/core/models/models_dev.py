"""Context windows from models.dev, the last line of defence for unknown models.

Fork feature (AGENTS.md "Fork features"). When neither the config, the
provider's catalogue nor the known-model table knows a model's context window,
the window models.dev lists for it replaces the generic guess
(``models_dev_fallback``, on by default; off sends no request at all).

``https://models.dev/api.json`` is asked at most once per boot: a plain GET
with Vibe's generic user agent, nothing about the user. Only a compact index
``{provider: {model: context}}`` is kept, in memory and in
``models-dev.json`` next to the discovery cache (same private directory, same
boot id), so later processes of this boot read it instead. A failed fetch is
remembered for the process and logged once; nothing retries it.

A lookup with ``fetch=False`` reads only memory, so it is safe on the event
loop; ``fetch=True`` may read the disk cache and the network, so only a worker
thread may ask it (on the event loop it degrades to ``fetch=False``).
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
import json
import threading
from typing import Any

import httpx2

from vibe.core.models import cache
from vibe.observability.logging import logger
from vibe.utils.http import VibeAsyncHTTPClient, build_ssl_context, with_user_agent

API_URL = "https://models.dev/api.json"
CACHE_FILE_NAME = "models-dev.json"
LOCK_FILE_NAME = ".models-dev.lock"
CACHE_VERSION = 1
# Per connect/read; the whole download is capped at twice that.
FETCH_TIMEOUT = 5.0

type ApiFetcher = Callable[[], Awaitable[object]]
type ContextIndex = dict[str, dict[str, int]]


async def fetch_api() -> object:
    """GET models.dev's catalogue: the decoded JSON, or raise."""
    async with asyncio.timeout(2 * FETCH_TIMEOUT):
        async with VibeAsyncHTTPClient(verify=build_ssl_context()) as client:
            response = await client.get(
                API_URL,
                headers=with_user_agent({}, None),
                timeout=httpx2.Timeout(FETCH_TIMEOUT),
            )
            response.raise_for_status()
            return response.json()


# ``None`` never asks models.dev; tests set it so no test reaches the network.
api_fetcher: ApiFetcher | None = fetch_api


@dataclass(slots=True)
class _State:
    # Off until a config says otherwise (``configure``), so a process that never
    # read a config never asks.
    enabled: bool = False
    index: _Index | None = None
    failed: bool = False


@dataclass(frozen=True, slots=True)
class _Index:
    providers: ContextIndex
    # model id -> provider id -> context, exact and case-folded.
    by_model: dict[str, dict[str, int]] = field(default_factory=dict)
    by_folded: dict[str, dict[str, int]] = field(default_factory=dict)

    @classmethod
    def of(cls, providers: ContextIndex) -> _Index:
        by_model: dict[str, dict[str, int]] = {}
        by_folded: dict[str, dict[str, int]] = {}
        for provider, models in providers.items():
            for model, context in models.items():
                by_model.setdefault(model, {})[provider] = context
                folded = by_folded.setdefault(model.lower(), {})
                folded[provider] = max(context, folded.get(provider, 0))
        return cls(providers, by_model, by_folded)


_state = _State()
_lock = threading.Lock()


def configure(enabled: bool) -> None:
    """Set the switch from ``models_dev_fallback``; off forgets nothing fetched."""
    _state.enabled = enabled is True


def enabled() -> bool:
    return _state.enabled


def clear() -> None:
    """Forget the index and a remembered failure (tests)."""
    with _lock:
        _state.index = None
        _state.failed = False


def parse_api(data: object) -> ContextIndex:
    """The ``{provider: {model: context}}`` index of models.dev's JSON.

    Provider ids are lower-cased; a model without a positive ``limit.context``
    is left out.
    """
    index: ContextIndex = {}
    if not isinstance(data, Mapping):
        return index
    for key, entry in data.items():
        if not isinstance(entry, Mapping):
            continue
        provider = entry.get("id")
        provider = provider if isinstance(provider, str) and provider else key
        models = entry.get("models")
        if not isinstance(provider, str) or not isinstance(models, Mapping):
            continue
        found: dict[str, int] = {}
        for model_key, model in models.items():
            if not isinstance(model, Mapping):
                continue
            context = _positive(_mapping(model.get("limit")).get("context"))
            model_id = model.get("id")
            model_id = model_id if isinstance(model_id, str) and model_id else model_key
            if context is not None and isinstance(model_id, str):
                found[model_id] = context
        if found:
            index.setdefault(provider.lower(), {}).update(found)
    return index


def context_window(
    model_id: str, provider_name: str | None = None, *, fetch: bool
) -> int | None:
    """The window models.dev lists for ``model_id``, or ``None``.

    Tried in order: the exact id, then without a ``vendor/`` prefix, then both
    case-insensitively. Under each, the provider named ``provider_name`` wins;
    otherwise the providers' common value, the ``vendor/`` prefix's provider
    when they disagree, else the most common value (ties to the larger).
    """
    index = _load(fetch=fetch)
    if index is None or not model_id:
        return None
    provider = provider_name.lower() if provider_name else None
    vendor, slash, rest = model_id.partition("/")
    vendor = vendor.lower() if slash else None
    candidates = [model_id, rest] if slash and rest else [model_id]
    for table, fold in ((index.by_model, False), (index.by_folded, True)):
        for candidate in candidates:
            found = _pick(
                table.get(candidate.lower() if fold else candidate), provider, vendor
            )
            if found is not None:
                return found
    return None


async def acontext_window(
    model_id: str, provider_name: str | None = None
) -> int | None:
    """``context_window`` with ``fetch=True``, its loading off the event loop."""
    await aload()
    return context_window(model_id, provider_name, fetch=False)


async def aload() -> None:
    """Load the index in a worker thread, unless it is loaded, failed or off."""
    if _state.enabled and _state.index is None and not _state.failed:
        await asyncio.to_thread(_load, fetch=True)


def _pick(
    by_provider: dict[str, int] | None, provider: str | None, vendor: str | None
) -> int | None:
    if not by_provider:
        return None
    if provider is not None and provider in by_provider:
        return by_provider[provider]
    values = set(by_provider.values())
    if len(values) == 1:
        return values.pop()
    if vendor is not None and vendor in by_provider:
        return by_provider[vendor]
    counts = Counter(by_provider.values())
    return max(counts.items(), key=lambda item: (item[1], item[0]))[0]


def _load(*, fetch: bool) -> _Index | None:
    if not _state.enabled:
        return None
    if _state.index is not None or _state.failed or not fetch or _on_event_loop():
        return _state.index
    fetcher = api_fetcher
    if fetcher is None:
        return None
    with _lock:
        if _state.index is None and not _state.failed:
            _state.index = _read_or_fetch(fetcher)
            _state.failed = _state.index is None
    return _state.index


def _read_or_fetch(fetcher: ApiFetcher) -> _Index | None:
    # Processes racing on an empty cache fetch once: the later one waits on
    # the lock, then reads what the first saved.
    with cache.file_lock(LOCK_FILE_NAME):
        boot = cache.boot_id()
        saved = _read_disk(boot)
        if saved is not None:
            return _Index.of(saved)
        try:
            providers = parse_api(asyncio.run(_call(fetcher)))
        except Exception as exc:
            logger.warning(
                "models.dev unreachable; unknown context windows stay guessed "
                "for this process: %s",
                str(exc) or type(exc).__name__,
            )
            return None
        if not providers:
            logger.warning("models.dev listed no context windows; not used")
            return None
        cache.write_private_file(
            CACHE_FILE_NAME,
            json.dumps({
                "version": CACHE_VERSION,
                "boot_id": boot,
                "providers": providers,
            }),
        )
        return _Index.of(providers)


async def _call(fetcher: ApiFetcher) -> object:
    return await fetcher()


def _read_disk(boot: str) -> ContextIndex | None:
    raw = cache.read_private_file(CACHE_FILE_NAME)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if (
        not isinstance(data, dict)
        or data.get("version") != CACHE_VERSION
        or data.get("boot_id") != boot
    ):
        return None
    providers = _mapping(data.get("providers"))
    index: ContextIndex = {}
    for provider, models in providers.items():
        if not isinstance(provider, str) or not isinstance(models, Mapping):
            return None
        found = {
            model: context
            for model, value in models.items()
            if isinstance(model, str) and (context := _positive(value)) is not None
        }
        if found:
            index[provider] = found
    return index or None


def _positive(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _mapping(value: object) -> Mapping[Any, Any]:
    return value if isinstance(value, Mapping) else {}


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


__all__ = [
    "API_URL",
    "CACHE_FILE_NAME",
    "FETCH_TIMEOUT",
    "ApiFetcher",
    "ContextIndex",
    "acontext_window",
    "aload",
    "api_fetcher",
    "clear",
    "configure",
    "context_window",
    "enabled",
    "fetch_api",
    "parse_api",
]
