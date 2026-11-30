"""Optional build features for `make build`: a chooser, the uv extras and the PyInstaller hooks of each.

Fork feature (AGENTS.md "Fork features"). To add a feature, add one `Feature` to FEATURES.

    python pyinstaller/build_features.py select   # ask (or take FEATURES=a,b|all|none), save the choice
    python pyinstaller/build_features.py extras   # `--extra x` flags for `uv sync` from the saved choice
    python pyinstaller/build_features.py has <id> # exit 0 when the saved choice has the feature, else 1
    python pyinstaller/build_features.py list     # the features and whether the saved choice has them
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import sys

CHOICE_FILE = Path(__file__).resolve().parent.parent / ".build-features.json"


@dataclass(frozen=True)
class Feature:
    id: str
    title: str
    description: str
    # `[project.optional-dependencies]` extras `uv sync` installs for it.
    extras: tuple[str, ...] = ()
    # Packages PyInstaller collects whole (code, data, native libraries).
    collect_all: tuple[str, ...] = ()
    # Packages whose Python modules PyInstaller collects, without their data.
    collect_submodules: tuple[str, ...] = ()
    hidden_imports: tuple[str, ...] = ()
    # What the build host needs besides Python packages, shown with the choice.
    needs: str = ""
    default: bool = False
    extra_notes: tuple[str, ...] = field(default=())


FEATURES: tuple[Feature, ...] = (
    Feature(
        id="voice-agents",
        title="Conversation mode (WIP)",
        description="Hands-free voice talk with a Mistral voice agent (Ctrl+X t)",
        extras=("voice-agents",),
        collect_all=("livekit", "mistralai.extra.voice_agents"),
        hidden_imports=("pyaudio", "numpy"),
        needs="system PortAudio (Arch: portaudio, Debian: libportaudio2 portaudio19-dev)",
        default=False,
        extra_notes=(
            "WIP - heavily unreliable: dropped sessions, broken audio and crashes are expected",
            "not bundled by default; opt in explicitly",
        ),
    ),
    Feature(
        id="claude-agent",
        title="Claude Agent provider",
        description="Claude models through your own Claude Code login (claude_agent_enabled)",
        extras=("claude-agent",),
        # The SDK's code only: it runs the user's own `claude`, so the CLI the
        # SDK wheel bundles (~400 MB) stays out.
        collect_submodules=("claude_agent_sdk",),
        needs="Claude Code installed and signed in (`claude auth login`) where Vibe runs",
        default=False,
        extra_notes=(
            "check that your Claude plan's terms allow use through a third-party tool",
        ),
    ),
    Feature(
        id="acp",
        title="ACP agent for editors (vibes-acp)",
        description="This build as an ACP agent (slop.nvim, Zed, JetBrains, avante.nvim) with every model vibes has",
        # No extra: the Makefile builds vibe-acp.spec, which bundles the other
        # chosen features too, and installs it as ~/.local/bin/vibes-acp.
        default=False,
        extra_notes=(
            "installs ~/.local/bin/vibes-acp next to vibes; `vibes-acp --model <alias>` picks the model",
        ),
    ),
)


def _by_id() -> dict[str, Feature]:
    return {feature.id: feature for feature in FEATURES}


def saved() -> set[str] | None:
    """The saved choice, or None when nothing was chosen yet."""
    try:
        chosen = json.loads(CHOICE_FILE.read_text())
    except (OSError, ValueError):
        return None
    return {name for name in chosen if name in _by_id()}


def selected() -> list[Feature]:
    """The chosen features: the saved choice, else the defaults."""
    ids = saved()
    if ids is None:
        ids = {feature.id for feature in FEATURES if feature.default}
    return [feature for feature in FEATURES if feature.id in ids]


def parse(value: str) -> set[str]:
    """`all`, `none` or comma-separated ids; an unknown id is an error."""
    words = {word.strip() for word in value.split(",") if word.strip()}
    if words <= {"none"}:
        return set()
    if words == {"all"}:
        return set(_by_id())
    unknown = words - set(_by_id())
    if unknown:
        raise SystemExit(f"unknown build feature: {', '.join(sorted(unknown))}")
    return words


def _ask(current: set[str]) -> set[str]:
    chosen = set(current)
    while True:
        print("\nOptional features to build into this install:\n", file=sys.stderr)
        for number, feature in enumerate(FEATURES, 1):
            mark = "x" if feature.id in chosen else " "
            print(
                f"  {number}. [{mark}] {feature.title}: {feature.description}",
                file=sys.stderr,
            )
            if feature.needs:
                print(f"         needs {feature.needs}", file=sys.stderr)
            for note in feature.extra_notes:
                print(f"         {note}", file=sys.stderr)
        print(
            "\nNumber toggles, a all, n none, Enter builds: ",
            end="",
            file=sys.stderr,
            flush=True,
        )
        try:
            with open("/dev/tty") as tty:
                answer = tty.readline().strip().lower()
        except OSError:
            return chosen
        if not answer:
            return chosen
        if answer in ("a", "all"):
            chosen = set(_by_id())
        elif answer in ("n", "none"):
            chosen = set()
        else:
            for word in answer.replace(",", " ").split():
                if word.isdigit() and 1 <= int(word) <= len(FEATURES):
                    chosen ^= {FEATURES[int(word) - 1].id}


def select() -> None:
    """FEATURES=... decides without asking; else ask on a terminal; else keep the saved choice."""
    current = {feature.id for feature in selected()}
    preset = os.environ.get("FEATURES")
    if preset is not None:
        chosen = parse(preset)
    elif sys.stdin.isatty() or os.path.exists("/dev/tty"):
        chosen = _ask(current)
    else:
        chosen = current
    CHOICE_FILE.write_text(json.dumps(sorted(chosen)) + "\n")
    names = ", ".join(sorted(chosen)) or "none"
    print(f"Build features: {names}", file=sys.stderr)


def has(feature_id: str) -> bool:
    return any(feature.id == feature_id for feature in selected())


def extras_flags() -> str:
    return " ".join(
        f"--extra {extra}" for feature in selected() for extra in feature.extras
    )


def main(argv: list[str]) -> None:
    match argv[1:]:
        case ["select"]:
            select()
        case ["extras"]:
            print(extras_flags())
        case ["has", feature_id]:
            if feature_id not in _by_id():
                raise SystemExit(f"unknown build feature: {feature_id}")
            raise SystemExit(0 if has(feature_id) else 1)
        case ["list"]:
            have = {feature.id for feature in selected()}
            for feature in FEATURES:
                print(
                    f"{'x' if feature.id in have else ' '} {feature.id}: {feature.title}"
                )
                for note in feature.extra_notes:
                    print(f"    {note}")
        case _:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
