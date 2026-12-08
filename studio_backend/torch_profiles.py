from __future__ import annotations

import sys

TorchBackendName = str


def supported_torch_backends() -> list[str]:
    if sys.platform == "win32":
        return ["cpu", "cu128"]
    return ["cpu", "cu128", "rocm", "xpu"]


def validate_torch_backend_profile(profile: str) -> str:
    normalized = str(profile or "").strip()
    allowed = supported_torch_backends()
    if normalized not in allowed:
        raise ValueError(
            f"未対応の torch backend: {normalized}。"
            f" この環境で利用可能: {', '.join(allowed)}"
        )
    return normalized
