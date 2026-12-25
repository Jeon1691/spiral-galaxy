# SPDX-License-Identifier: GPL-2.0-only
"""Shared CLI path-traversal and argument-injection guard for SpiralGalaxy host tools."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_REPO_ROOT = os.path.realpath(str(Path(__file__).resolve().parents[1]))


def allowed_cli_roots() -> tuple[str, ...]:
    """Return canonicalized safe root directories for CLI file operations."""
    candidates: list[str] = [
        os.getcwd(),
        _REPO_ROOT,
        tempfile.gettempdir(),
    ]
    if os.path.isdir("/tmp"):
        candidates.append("/tmp")
    home = os.path.expanduser("~")
    if home and home != os.sep:
        candidates.append(home)
    extra = os.environ.get("SPIRAL_ALLOWED_ROOTS", "")
    for item in extra.split(os.pathsep):
        if item.strip():
            candidates.append(item.strip())

    roots: list[str] = []
    for cand in candidates:
        real = os.path.realpath(cand)
        if real and real != os.sep and real not in roots:
            roots.append(real)
    return tuple(roots)


def sanitize_cli_path(path: Path | str, *, must_exist: bool = False) -> Path:
    """Resolve and validate a CLI-supplied path against traversal and option injection."""
    raw = os.fspath(path)
    if not raw or "\x00" in raw:
        raise ValueError("Path must be non-empty and must not contain NUL bytes")

    resolved = os.path.realpath(raw)
    if resolved.startswith("-"):
        raise ValueError(f"Refusing path beginning with '-': {resolved!r}")

    roots = allowed_cli_roots()
    if not any(
        resolved == root or resolved.startswith(root + os.sep)
        for root in roots
    ):
        raise ValueError(
            f"Refusing path outside allowed workspace/temp/home roots: {resolved!r}"
        )

    out = Path(resolved)
    if must_exist and not out.exists():
        raise FileNotFoundError(f"Path does not exist: {out}")
    return out


def ensure_child_path(base_dir: Path, *parts: str) -> Path:
    """Join relative path components onto `base_dir` and enforce strict containment."""
    base_real = os.path.realpath(os.fspath(base_dir))
    candidate = os.path.realpath(os.path.join(base_real, *parts))
    if candidate != base_real and not candidate.startswith(base_real + os.sep):
        raise ValueError(f"Path traversal escaped base directory {base_real!r}: {candidate!r}")
    return Path(candidate)
