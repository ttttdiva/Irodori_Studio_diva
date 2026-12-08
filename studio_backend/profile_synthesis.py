from __future__ import annotations

import uuid
from typing import Any

from studio_backend.models import SynthesisPayload


def profile_engine(profile: dict[str, Any]) -> str:
    explicit = str(profile.get("engine") or "").strip().lower()
    if explicit:
        return "drama3" if explicit == "drama3" else "irodori"
    return "drama3" if profile.get("source_type") == "drama3" else "irodori"


def build_profile_synthesis_payload(
    profile: dict[str, Any],
    text: str,
    *,
    line_id: str | None = None,
    caption: str | None = None,
    voice_caption: str | None = None,
    style_caption: str | None = None,
    cfg_scale_tag: float | None = None,
    cfg_scale_style: float | None = None,
    synthesis_text: str | None = None,
    speed: float | None = None,
    num_steps: int | None = None,
    seed: int | None = None,
) -> SynthesisPayload:
    """Resolve one shared Voice Library profile into an engine request."""

    source_type = profile.get("source_type", "none")
    effective_caption = (
        (caption or "").strip()
        or str(profile.get("default_caption") or "").strip()
        or None
    )
    effective_speed = profile.get("speed", 1.0) if speed is None else speed
    effective_steps = profile.get("num_steps", 12) if num_steps is None else num_steps
    effective_seed = profile.get("seed") if seed is None else seed
    engine = profile_engine(profile)
    if engine == "drama3":
        stored_references = profile.get("drama_references") or []
        if stored_references:
            drama_references = [
                {
                    "path": str(item.get("path") or ""),
                    "transcript": str(item.get("transcript") or ""),
                }
                for item in stored_references
                if isinstance(item, dict)
            ]
        else:
            ref_wavs = [str(path) for path in (profile.get("ref_wavs") or [])]
            transcripts = [str(item) for item in (profile.get("reference_transcripts") or [])]
            drama_references = [
                {"path": path, "transcript": transcripts[index] if index < len(transcripts) else ""}
                for index, path in enumerate(ref_wavs)
            ]
        return SynthesisPayload.model_validate(
            {
                "engine": "drama3",
                "model": profile.get("drama_model") or "drama3-small",
                "drama_model": profile.get("drama_model") or "drama3-small",
                "drama_voice": profile.get("drama_voice") or "none",
                "drama_references": drama_references,
                "drama_tags": profile.get("drama_tags") or "",
                "line_id": line_id or f"profile-{uuid.uuid4().hex}",
                "text": text,
                "synthesis_text": synthesis_text,
                "caption": effective_caption,
                "seed": effective_seed,
                "top_k": profile.get("top_k"),
                "top_p": profile.get("top_p"),
                "temperature": profile.get("temperature") or profile.get("drama_temperature"),
            }
        )
    return SynthesisPayload.model_validate(
        {
            "line_id": line_id or f"profile-{uuid.uuid4().hex}",
            "text": text,
            "synthesis_text": synthesis_text,
            "caption": effective_caption,
            "voice_caption": voice_caption,
            "style_caption": style_caption,
            "cfg_scale_tag": cfg_scale_tag if cfg_scale_tag is not None else profile.get("cfg_scale_tag"),
            "cfg_scale_style": cfg_scale_style if cfg_scale_style is not None else profile.get("cfg_scale_style", 5.0),
            "ref_wavs": profile.get("ref_wavs", []) if source_type == "reference" else [],
            "ref_embed": profile.get("ref_embed") if source_type == "speaker" else None,
            "no_ref": source_type == "none",
            "lora_adapter": profile.get("lora_adapter") or None,
            "speed": max(0.5, min(float(effective_speed), 2.0)),
            "num_steps": effective_steps,
            "seed": effective_seed,
            "cfg_scale_text": profile.get("cfg_scale_text", 3.0),
            "cfg_scale_caption": profile.get("cfg_scale_caption", 3.0),
            "cfg_scale_speaker": profile.get("cfg_scale_speaker", 5.0),
            "trim_tail": True,
        }
    )
