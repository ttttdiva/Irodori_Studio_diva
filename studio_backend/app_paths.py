from __future__ import annotations

import os
import sys
from pathlib import Path


def studio_app_data_root() -> Path:
    """User-writable application data outside the git checkout."""

    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "Irodori Studio"
    return Path.home() / ".irodori-studio"


def managed_backend_root() -> Path:
    return studio_app_data_root() / "backends" / "Irodori-TTS"
