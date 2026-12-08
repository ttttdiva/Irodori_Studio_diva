# DIVA Implementation Plan

Based on [TK-design336/irodori-studio](https://github.com/TK-design336/irodori-studio) (upstream) and continued in `ttttdiva/Irodori_Studio_diva`.

**Note:** The working codebase is godmt/irodori-studio v0.4.0 (FastAPI SPA), not the older Tauri/TypeScript tree described in early planning notes. Phases below map to the actual architecture.

## Phase 0 — Git normalization & baseline

- [x] Inspect outer/inner git remotes and history
- [x] Normalize to single repo at workspace root (preserve inner history)
- [x] Configure `origin` → `ttttdiva/Irodori_Studio_diva`, `upstream` → `TK-design336/irodori-studio`
- [x] `npm install` + `npm run build` (success)
- [x] Push baseline to `origin`
- [x] Create `docs/DIVA_IMPLEMENTATION_PLAN.md` and `docs/DIVA_ARCHITECTURE.md`

**Remaining:** None for Phase 0 code gate

## Phase 1 — v4.1 foundation

- [x] Identity vs caption separation (`source_type`: speaker / reference / none + `default_caption`)
- [x] Multiple `ref_wavs` in API and UI
- [x] Worker uses `ref_wavs` + caption via `studio_backend/engine.py` + Irodori runtime
- [x] Legacy profile migration via voice library / project hydration

**Remaining:** Explicit v4.1 GPU conditioning matrix on real hardware

## Phase 2 — self-contained setup

- [x] HF repo default `Aratako/Irodori-TTS-v4.1-Small` in `studio_config`
- [x] `download_hf_checkpoint` via official runtime (no Studio-owned HF cache)
- [x] Model Manager UI (`src/components/ModelManagerPanel.jsx`)
- [x] Backend Manager managed install (`studio_backend/backend_manager.py`)
- [x] Diagnostics API + UI (`studio_backend/diagnostics.py`, `BackendDiagnostics.jsx`)
- [x] Capability flags from loaded model runtime metadata
- [x] Pending backend operations with failure-safe launcher integration
- [x] Managed/external mode guards and recovery paths
- [x] External path draft + Validate/Apply, Windows torch backend matrix

**Tests:** `tests/test_studio_config.py`, `tests/test_backend_manager.py`, `tests/test_backend_mode_guards.py`, `tests/test_backend_update.py`

**Remaining:** Real-device verification gate (fresh ZIP, managed install, update/rollback/recovery matrix)

## Phase 3 — generation quality (not started)

- [ ] `num_candidates` > 1 in engine (currently hardcoded `1`)
- [ ] Take selector already exists in UI; wire multi-candidate save
- [ ] Sampling presets, advanced sampling panel expansion

## Phase 4 — reading assistance (not started)

- [ ] yomi-linter from 68_IrodoriTTS-Inference
- [ ] Gemini reading suggestions

## Phase 5 — polish (not started)

- [ ] LoRA manager polish, emoji enhancement, speaker inversion ASR dataset improvement
