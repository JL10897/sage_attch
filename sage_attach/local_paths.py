"""Machine-independent paths for text written into run records (D13).

Errors and tracebacks name files by absolute path. Before they are saved, a path inside the
repository becomes relative to its root, a path under the Python installation (standard library,
site-packages) starts with ``<python>/``, and any other path under the home directory starts with
``<home>/``. Records then carry no local directory layout or user name.
"""

from __future__ import annotations

import sys
import sysconfig
from pathlib import Path

from .scenes import ROOT


def _prefixes() -> list[tuple[str, str]]:
    # The unresolved form covers imports through a symlinked checkout.
    repo = {str(ROOT), str(Path(__file__).absolute().parents[1])}
    python = {sys.prefix, sys.base_prefix, sys.exec_prefix,
              *(sysconfig.get_paths()[key] for key in ("stdlib", "platstdlib", "purelib", "platlib"))}
    pairs = [(p.rstrip("/") + "/", "") for p in repo] + [(p.rstrip("/") + "/", "<python>/") for p in python]
    pairs.append((str(Path.home()).rstrip("/") + "/", "<home>/"))
    # Longest first, so the repository and Python prefixes win over the home directory.
    return sorted(set(pairs), key=lambda pair: -len(pair[0]))


PREFIXES = _prefixes()


def strip_local_paths(text: str) -> str:
    for prefix, replacement in PREFIXES:
        text = text.replace(prefix, replacement)
    return text
