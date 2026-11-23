"""Optional dependencies (open3d, torch, transformers): whether they import here."""

from __future__ import annotations

import importlib


def modules_available(*names: str) -> bool:
    """True when every named module imports; stops at the first that does not."""
    for name in names:
        try:
            importlib.import_module(name)
        except ImportError:
            return False
    return True
