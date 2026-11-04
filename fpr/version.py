"""Resolve the version of the running package.

The version lives in ``pyproject.toml`` and, once installed, in the package
metadata. Reading it from one place keeps ``fps --version``, the build scripts,
and the extension manifest from drifting apart.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

FALLBACK = "0.0.0"
DISTRIBUTION = "fp-spoof"

_VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)


def _from_pyproject() -> Optional[str]:
    """Version declared by the source tree, when running from a checkout."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "pyproject.toml"
        if not candidate.is_file():
            continue
        match = _VERSION_RE.search(candidate.read_text(encoding="utf-8"))
        return match.group(1) if match else None
    return None


def version() -> str:
    """Installed version, falling back to the checkout's ``pyproject.toml``."""
    try:
        from importlib.metadata import PackageNotFoundError
        from importlib.metadata import version as distribution_version
    except ImportError:  # pragma: no cover - Python 3.7 and older only
        distribution_version = None
    if distribution_version is not None:
        try:
            return distribution_version(DISTRIBUTION)
        except PackageNotFoundError:
            pass
    return _from_pyproject() or FALLBACK
