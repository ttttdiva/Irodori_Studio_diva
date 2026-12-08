from __future__ import annotations

import os
from collections.abc import MutableMapping
from pathlib import Path

from studio_backend.studio_config import load_config

HF_HOME_CONFIG_KEY = "huggingFaceHomePath"
IRODORI_HF_HOME_ENV = "IRODORI_TTS_HF_HOME"


def configured_hugging_face_home(
    studio_root: Path,
    environ: MutableMapping[str, str] | None = None,
) -> Path | None:
    """Return the optional local-only Hugging Face home configured for Studio.

    The persisted value is intentionally separate from ``irodoriTtsPath``:
    the latter identifies the external runtime checkout, while this value only
    controls where Hugging Face stores model assets.  An explicit Studio value
    wins over the opt-in environment variable.  When neither is set, callers
    retain Hugging Face's normal process/environment defaults.
    """

    environment = os.environ if environ is None else environ
    config = load_config(studio_root)
    raw = str(config.get(HF_HOME_CONFIG_KEY) or "").strip()
    if not raw:
        raw = str(environment.get(IRODORI_HF_HOME_ENV) or "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    if path.exists() and not path.is_dir():
        # A hand-edited ignored config must not make the whole local server
        # unavailable. API writes reject this value; startup simply keeps the
        # process/Hugging Face defaults until the setting is corrected.
        return None
    return path.resolve()


def apply_hugging_face_environment(
    studio_root: Path,
    environ: MutableMapping[str, str] | None = None,
) -> dict[str, str] | None:
    """Apply the configured HF home before importing the external runtime.

    This does not implement a second cache.  It only selects the official
    Hugging Face cache locations for the current Studio process.  The returned
    paths are useful to diagnostics and tests; no directory is created here.
    """

    environment = os.environ if environ is None else environ
    home = configured_hugging_face_home(studio_root, environment)
    if home is None:
        return None
    hub = home / "hub"
    environment["HF_HOME"] = str(home)
    environment["HF_HUB_CACHE"] = str(hub)
    # Keep older Hugging Face integrations on the same official cache root.
    environment["HUGGINGFACE_HUB_CACHE"] = str(hub)
    return {"home": str(home), "hub": str(hub)}


__all__ = [
    "HF_HOME_CONFIG_KEY",
    "IRODORI_HF_HOME_ENV",
    "apply_hugging_face_environment",
    "configured_hugging_face_home",
]
