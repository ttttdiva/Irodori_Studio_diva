"""Small, local-only HTTP adapter for the Drama 3 speech.cpp worker."""

from .service import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    MODEL_IDS,
    Drama3Service,
    RuntimeManifest,
    ServiceConfig,
    canonical_model_id,
)

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "MODEL_IDS",
    "Drama3Service",
    "RuntimeManifest",
    "ServiceConfig",
    "canonical_model_id",
]
