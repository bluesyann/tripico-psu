"""Filesystem helpers that work both from source and from a frozen bundle.

When running from source, everything lives next to this module. When running
from a PyInstaller bundle, read-only data is extracted to ``sys._MEIPASS``
while the executable itself sits in the AppImage/onedir folder.

User-editable files (the global configuration) are looked up next to the
executable first so that a shipped default can be overridden without
rebuilding, then fall back to the bundled copy.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

#: Directory holding the sources (dev) — used as the fallback bundle root.
_SOURCE_DIR = Path(__file__).resolve().parent


def is_frozen() -> bool:
    """Return True when running from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Directory containing read-only data shipped with the application."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else _SOURCE_DIR


def app_dir() -> Path:
    """Directory holding the executable (frozen) or the sources (dev).

    For an AppImage this is the mount point's ``usr/bin`` equivalent, which is
    read-only, so it is only ever used for *lookups*, never for writes.
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return _SOURCE_DIR


def bundled(*parts: str) -> Path:
    """Path to a read-only resource shipped inside the bundle."""
    return bundle_dir().joinpath(*parts)


def config_search_paths(name: str) -> list[Path]:
    """Candidate locations for a user-editable configuration file, in order."""
    candidates: list[Path] = []

    env_override = os.environ.get("TRIPICO_PSU_CONFIG")
    if env_override:
        candidates.append(Path(env_override).expanduser())

    # Current working directory keeps the historical behaviour working.
    candidates.append(Path.cwd() / name)

    # Per-user configuration, the natural place to customise an AppImage.
    xdg = os.environ.get("XDG_CONFIG_HOME")
    config_home = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    candidates.append(config_home / "tripico-psu" / name)

    if is_frozen():
        # Next to the executable (onedir layout, or an AppImage's own folder).
        candidates.append(app_dir() / name)
        appimage = os.environ.get("APPIMAGE")
        if appimage:
            candidates.append(Path(appimage).resolve().parent / name)

    # Shipped default, always present.
    candidates.append(bundled(name))

    seen: set[Path] = set()
    ordered: list[Path] = []
    for candidate in candidates:
        resolved = candidate.expanduser()
        if resolved not in seen:
            seen.add(resolved)
            ordered.append(resolved)
    return ordered


def find_config(name: str) -> Path:
    """Locate a user-editable configuration file.

    Returns the first existing candidate, or the bundled path so that callers
    produce a sensible error message when nothing is found.
    """
    for candidate in config_search_paths(name):
        if candidate.is_file():
            return candidate
    return bundled(name)


def log_dir() -> Path:
    """Writable directory for log files.

    A bundle's own directory is read-only, so logs go to the user's state
    directory instead. From source, logs stay in the working directory to
    preserve the existing developer workflow.
    """
    if not is_frozen():
        return Path.cwd()

    xdg_state = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg_state).expanduser() if xdg_state else Path.home() / ".local" / "state"
    target = base / "tripico-psu"
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return Path.cwd()
    return target


def log_file(name: str) -> Path:
    """Full path of a log file in the writable log directory."""
    return log_dir() / name


def examples_dir() -> Path:
    """Directory holding the bundled YAML example recipes."""
    return bundled("examples")
