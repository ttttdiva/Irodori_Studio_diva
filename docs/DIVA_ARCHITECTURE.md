# DIVA Architecture

## Repository

| Remote | URL |
| --- | --- |
| `origin` | https://github.com/ttttdiva/Irodori_Studio_diva.git |
| `upstream` | https://github.com/TK-design336/irodori-studio.git |
| `godmt-fork` | https://github.com/godmt/irodori-studio.git (reference) |

**Upstream base in history:** `87fc9d09acc0af5c736c776dc9b94aa6363a798a` (TK-design336/main at import time)

**Current HEAD:** `117a450` (Phase 2 P1 closure final; godmt v0.4.0 lineage)

## Stack (actual)

- **Frontend:** React 19 + Vite SPA (`src/`)
- **Server:** FastAPI `server.py` serving `dist/client`
- **Runtime:** External or managed **Irodori-TTS** (not vendored in Studio repo)
- **Not used:** Tauri, `src-tauri/`, `GenerateView.tsx` (legacy planning artifact)

## Character / voice model

Voice profiles (`workspace/voices/profiles.json`):

- `source_type`: `speaker` | `reference` | `none` (identity)
- `ref_embed`, `ref_wavs`, `lora_adapter`
- `default_caption` (independent of identity)

Synthesis payload combines line caption override with voice default caption.

## Managed backend layout

```
%LOCALAPPDATA%\Irodori Studio\backends\Irodori-TTS\
```

Configured via `.studio/config.json`:

```json
{
  "backendMode": "managed" | "external",
  "torchBackend": "cu128",
  "modelSelection": {
    "source": "huggingface",
    "repoId": "Aratako/Irodori-TTS-v4.1-Small"
  }
}
```

Hugging Face models use the **official HF cache** via `download_hf_checkpoint`, not `workspace/models` duplication. A machine-local `huggingFaceHomePath` may select `HF_HOME` and its `hub/` cache for the Studio process; it is not part of the managed/external backend lifecycle.

## Upstream merge (developers)

```powershell
git fetch upstream
git log HEAD..upstream/main --oneline
git merge upstream/main
```

Prefer isolating DIVA-specific features in new modules (`studio_backend/backend_manager.py`, `src/components/BackendManager.jsx`, etc.) to reduce merge pain.

## Attribution

Based on [TK-design336/irodori-studio](https://github.com/TK-design336/irodori-studio). Upstream: https://github.com/TK-design336/irodori-studio

Do not add MIT license or remove upstream attribution without explicit upstream license clarity.
