"""Where runtime files live.

Dev / Terminal run: APP_HOME is unset, so paths stay relative to the current
folder (exactly the old behaviour: ``data/...``).
Standalone Mac app: app_main.py sets APP_HOME to
``~/Library/Application Support/Prime Scanner``.
"""
from __future__ import annotations

import os
from pathlib import Path


def app_home() -> Path:
    value = os.getenv("APP_HOME")
    return Path(value).expanduser() if value else Path(".")


def data_path(name: str) -> Path:
    """Path of a runtime file inside ``<APP_HOME>/data``."""
    return app_home() / "data" / name
