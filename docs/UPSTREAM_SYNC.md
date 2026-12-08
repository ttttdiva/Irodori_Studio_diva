# Upstream sync record (DIVA fork)

## Canonical upstream

- Repository: [godmt/irodori-studio](https://github.com/godmt/irodori-studio)
- Merge-base with DIVA: `af5c8b21622ce2565d70623e2c59657f4281dd90`
- Last semantically reviewed upstream SHA: `d9a6c1daec69f7845047834f5b96909586b529ce`
- Next sync review cursor: `d9a6c1d` (use this SHA, not `HEAD`, when listing new upstream commits)

Semantic ports do not make upstream commits ancestors of DIVA `HEAD`. Always diff from the recorded review cursor:

```powershell
git remote add --fetch sync-upstream https://github.com/godmt/irodori-studio.git
git log d9a6c1d..sync-upstream/main --oneline
# After the next sync, replace d9a6c1d with the updated "Last semantically reviewed upstream SHA".
git remote remove sync-upstream
```

## Sync sources and remotes

This checkout intentionally keeps only `origin` configured. Canonical upstream and historical TK references are added as temporary remotes only for the duration of a review, then removed again.

| Remote | Repository | Role |
| --- | --- | --- |
| `origin` | `ttttdiva/Irodori_Studio_diva` | DIVA fork (this repo) |
| temporary `sync-upstream` | `godmt/irodori-studio` | Canonical upstream for semantic ports |
| temporary `sync-tk` | `TK-design336/irodori-studio` | Historical reference only |

```powershell
git remote add --fetch sync-upstream https://github.com/godmt/irodori-studio.git
git log d9a6c1d..sync-upstream/main --oneline
# Replace d9a6c1d with the cursor in docs/UPSTREAM_SYNC.md after each sync.
git remote remove sync-upstream
```

Do not use `git log HEAD..sync-upstream/main` for semantic-port forks; upstream commits are not DIVA ancestors.

Do not blind-merge `sync-upstream/main`. Port changes semantically and preserve DIVA architecture (backend manager, managed/external modes, HF standard cache policy, `studio_config`).

## Integrated commits

### `1ae3065` — live synthesis pipeline

**Ported**

- `studio_backend/profile_synthesis.py` — shared profile → `SynthesisPayload` builder
- `server.py` — `POST /api/synthesis/plan`, `POST /api/voice-profiles/{id}/synthesis`
- `src/features/live/live-synthesis.js` — parallel produce/consume pipeline
- `src/App.jsx` — live queue segmentation, cancellation token, multi-segment replay
- `src/api.js` — `synthesisPlan`, `synthesizeVoiceProfile`
- `studio_backend/voicevox_api.py` — uses `build_profile_synthesis_payload`

**DIVA adaptations**

- Live synthesis integrated without removing Settings `ModelManagerPanel` or backend manager UI
- VOICEVOX adapter still passes `AudioQuery.speedScale` into profile synthesis

### `d9a6c1d` — model catalog and inference persistence

**Ported**

- `studio_backend/model_catalog.py` — official models, quantization metadata, compatibility checks
- `server.py` — `GET /api/models`, bootstrap `model_catalog`, autoload fallback to `standard_checkpoint`, model runtime notice
- `studio_backend/engine.py` — `source`, `checkpoint_size_bytes`, `quantization` in model status
- `src/components/ModelManagerPanel.jsx` — catalog radio list with quantization labels and recommended badges
- `src/styles.css` — catalog styles

**Skipped / adapted**

| Upstream | DIVA decision |
| --- | --- |
| `model_installs.py` | **Skipped** — DIVA uses Hugging Face standard cache; no copy-to-`models/` install flow |
| `inference_settings.py` | **Skipped** — device/precision/checkpoint persisted in `studio_config.modelSelection` instead |
| Version bumps (`0.4.1` / `0.5.0`) | **Skipped** — keep DIVA versioning (`0.4.0` API label) |
| `POST /api/models/install` | **Skipped** — no install-to-models buttons in UI |

**DIVA adaptations**

- `modelSelection` extended with nullable `modelDevice`, `modelPrecision`, `codecDevice`, `codecPrecision`
- `_autoload_default_model()` reads saved selection; falls back to `standard_checkpoint(IRODORI_ROOT)` with user-visible notice
- Successful `load_model` persists inference fields via `save_config`

### DIVA local Hugging Face cache policy

The upstream model catalog and runtime remain on the official Hugging Face cache
contract. DIVA adds only a machine-local `huggingFaceHomePath` setting: when set,
the Studio process uses that value as `HF_HOME` and its `hub/` child as
`HF_HUB_CACHE` before importing the external Irodori-TTS runtime. The setting is
not a managed/external backend path, is not committed with an absolute value, and
does not move or own `workspace/models/` training artifacts. The catalog reports
official checkpoints already present in that standard cache without adding a
Studio-specific download or duplication API.

## Semantic port checklist (this sync)

- [x] Profile synthesis API and VOICEVOX shared builder
- [x] Live segment pipeline (plan → parallel generate/play)
- [x] Model catalog API and bootstrap field
- [x] Inference persistence via `studio_config.modelSelection`
- [x] Model manager catalog UI (HF cache policy preserved)
- [x] Tests: `test_profile_synthesis.py`, `test_model_catalog.py`, `live-synthesis.test.mjs`, `test_inference_settings.py` (studio_config variant)

## Verification

```powershell
python -m pytest tests/ -q --tb=short
npm test
npm run build
```

## TK reference review (historical, never a merge source)

- Repository: [TK-design336/irodori-studio](https://github.com/TK-design336/irodori-studio)
- Reviewed cursor: `829542c02a68d10bb7e9f9c854aa2ff5e438ce20` (`v0.3.1`)
- Review range: `140f2dc`, `d3cae80`, `2cb4013`, `603326e`, `c7023c6`, `829542c`
- `8eb76ab` (README video) was not reviewed as a feature source.

This cursor is independent from the canonical `godmt` cursor above. TK commits were
read feature-by-feature and were **not** merged or cherry-picked. Decisions for this
port are:

| TK feature | DIVA decision |
| --- | --- |
| Reader extension and side-panel/offscreen continuity (`603326e`, `c7023c6`) | **Ported/adapted** as a static MV3 extension. It calls only the bearer-authenticated `/reader-api/v1` surface and delegates one job per line to DIVA's resident `StudioEngine`; WAV is the only external format. |
| Reading annotations and v0.3.1 numeric/heteronym candidates (`d3cae80`, `829542c`) | **Ported/adapted**. Original text stays persisted/displayed; validated Unicode code-point spans produce `synthesis_text` only. Detection lives in `studio_backend/reading_annotations.py` with a small authored seed and no TK NDL/UniDic data import. |
| Multiple candidates / speaker tools | **Adapted**: Script can fill the existing four-take cap sequentially with varied seeds and reference-aware cleanup. TK `variants` is not persisted; speaker metadata/rename/delete and embedding blend are **deferred** to avoid stable Voice Profile and external-backend conflicts. |
| TXT/Markdown import | **Ported/adapted** with dependency-free preview-before-commit parsing in the existing Script bulk-add flow. |
| DOCX/PDF import | **Deferred** pending lazy dependency, bundle-size and license review (`mammoth`, `pdfjs-dist`, encoding support). The UI does not claim these formats are available. |
| MP3/Opus/FFmpeg export | **Deferred**. Current WAV/ZIP exporter and release packaging are preserved; TK FFmpeg binaries are not copied. |
| Vocal separation, slice/QC, Whisper CER | **Deferred**; these cross the immutable RAW/canonical dataset and long-job boundaries. |
| `140f2dc` training latent workaround and TK training pipeline | **Already covered/adapt only if reproduced** by DIVA's soundfile compatibility runner and snapshot/hash checks; no TK trainer replacement. |

The TK cursor remains a historical reference. New canonical sync reviews must continue
from `d9a6c1d` and must not move the canonical cursor backwards to TK.


## 2026-10-02 Large compatibility review

This targeted runtime review does not advance the godmt Studio semantic-port cursor.
Irodori-TTS source inspected at `89f9d8fbd4d51ea019867ee1197725ede1df13c5`:

- [Runtime protocol, selective checkpoint/tokenizer download, and cache lifecycle](https://github.com/Aratako/Irodori-TTS/blob/89f9d8fbd4d51ea019867ee1197725ede1df13c5/irodori_tts/inference_runtime.py)
- [T5Gemma 2 model construction](https://github.com/Aratako/Irodori-TTS/blob/89f9d8fbd4d51ea019867ee1197725ede1df13c5/irodori_tts/model.py) and [dependencies](https://github.com/Aratako/Irodori-TTS/blob/89f9d8fbd4d51ea019867ee1197725ede1df13c5/pyproject.toml) (`transformers>=5.12.1,<6`)
- [Official training configurations](https://github.com/Aratako/Irodori-TTS/tree/89f9d8fbd4d51ea019867ee1197725ede1df13c5/configs): Large pretraining/duration configs exist, but no Large guided LoRA/Speaker Inversion template. Keep Small templates scoped to Small.
- [Large model card](https://huggingface.co/Aratako/Irodori-TTS-v4-Large): official name v4-Large; no invented v4.1-Large alias.
- [Large quantized model card](https://huggingface.co/Aratako/Irodori-TTS-v4-Large-Quantized) and [manifest](https://huggingface.co/Aratako/Irodori-TTS-v4-Large-Quantized/tree/main): five published subfolders, shared tokenizer, BF16 inference and CUDA hardware constraints.

DIVA adaptations retain the standard HF cache and Managed/External ownership
boundary. No weights, runtime source, external checkout changes, or training data
are added to Studio. Full-precision Large remains selectable; five quantized Large
variants are discoverable with explicit protocol types. Memory-safe model
replacement, early training compatibility errors, virtualenv-preserving worker
launch, and saved-adapter architecture checks have CPU-only regression coverage.
Real Large inference/quality/VRAM and native Windows verification remain required
on an appropriately equipped machine; catalog/build success is not that evidence.


Compatibility follow-up preserves the existing
[Anime full-precision Small fine-tune](https://huggingface.co/phasefield-audio/Irodori-TTS-v4.1-Anime)
and custom Small checkpoints verifiable from existing HF-cache headers. The
preflight does not download weights or rewrite saved job source IDs. Unverifiable
`.pt` resume requests preserve both job metadata and generated artifacts.

## 2026-11-25 Drama 3 / speech.cpp compatibility review

This is a targeted external-runtime review. It does **not** advance the canonical
`godmt/irodori-studio` semantic-port cursor and does not make `speech.cpp` or Drama 3
an Irodori-TTS dependency.

### Reviewed primary sources

- [`nyosegawa/speech.cpp` v0.11.2](https://github.com/nyosegawa/speech.cpp/releases/tag/v0.11.2),
  release commit `cc16a71`, including [worker protocol 4](https://raw.githubusercontent.com/nyosegawa/speech.cpp/v0.11.2/docs/worker.md)
  and [Drama 3 options/device rules](https://raw.githubusercontent.com/nyosegawa/speech.cpp/v0.11.2/docs/models/drama3.md).
- [`StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf`](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/tree/cca4c0d8cfab67a2bccbb634d52e544199ac5108),
  revision `cca4c0d8cfab67a2bccbb634d52e544199ac5108`, with the three speech.cpp GGUFs,
  sidecars, patches, `LICENSE`, `LICENSE-SPEECH-CPP`, `NOTICE`, checksums and tag list.
- [`Aratako/Drama-3-Japanese`](https://huggingface.co/Aratako/Drama-3-Japanese),
  revision `e3762febfc794eaa1d08ee9931215365f92968a8`, the Japanese fine-tune and tag source.
- [Fish Audio Community License 1.0](https://huggingface.co/fishaudio/drama-3/blob/main/LICENSE)
  and the pinned distribution's [NOTICE](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/blob/cca4c0d8cfab67a2bccbb634d52e544199ac5108/NOTICE).

### DIVA integration decisions

- Keep Drama 3 outside the Irodori-TTS Managed/External checkout. Studio uses one
  separate resident service at `127.0.0.1:18767`, with no CORS, shared by Common app
  `41_AoiTalk` and Studio `75`. The service is separate from the VOICEVOX/Reader HTTP
  surfaces, while shared profile synthesis may route a Drama 3 profile through it.
- Accept only `drama3-small`, `drama3-q4_k`, and `drama3-q5_k`. The small variant uses
  the pinned speech.cpp patch and CUDA `experts_on_cpu=false`; full Q4_K/Q5_K use official
  speech.cpp on Vulkan or CPU. Vulkan receives `GGML_VK_DISABLE_F16=1`,
  `GGML_VK_DISABLE_COOPMAT=1`, and `GGML_VK_DISABLE_COOPMAT2=1`. The audio.cpp GGUF is
  explicitly outside this integration.
- Require a local runtime-supplied manifest v1 (`runtime.json`) with exactly `version: 1`.
  Each model entry has executable-prefix-only `argv`, `CUDA0`/`Vulkan0`/`CPU` `device`,
  `windows`/`wsl` `path_style`, and string `env`; model paths are resolved by model ID and
  model root, not placed in `argv`. Fail closed on missing/invalid entries. Store
  runtime/service paths only in ignored local config or `IRODORI_DRAMA3_*` environment
  variables; never commit a machine path. Do not vendor GGUFs, voice cache, private
  recordings, or patches into this repository.
- Keep the upstream worker protocol boundaries: stdout is JSONL-only, `ready` reports
  protocol 4, `synthesize` terminates exactly once with `end`/`error`/`cancelled`, and
  chunk PCM is base64 signed 16-bit little-endian mono. The Studio adapter returns a
  real 44,100 Hz mono PCM16 RIFF/WAVE and validates its header before persistence.
- Require exact transcripts for Drama 3 reference WAVs. Existing managed `.voice.gguf`
  files already carry their voice data and need no external transcript. Cache the managed
  voice file by reference bytes, transcript, speaker and codec hashes; never pass a bare
  WAV to `add_voice`, mutate an External checkout, or delete source/RAW/training data.
- Preserve Irodori learning, Voice Profile stable IDs, Reader sessions and VOICEVOX
  speaker/style contracts. A published Drama 3 profile may be resolved by Reader/VOICEVOX
  through the shared profile synthesis builder. Drama-incompatible Irodori controls remain
  disabled with a reason while their saved values remain intact; switching engines releases
  the old resident model before loading the new one.

### Verification status

The model-card timing/RTFx/VRAM values remain **upstream measurements**, not DIVA local
results. A fresh 2026-11-25 Windows receipt passed real small-IQ3_XXS CPU HTTP synthesis:
44.1 kHz mono PCM16 non-silent WAV, exact-transcript voice-cache reuse, PCM response,
same-worker reuse and unload cleanup; it explicitly makes no listening-quality claim.
Q4_K/Q5_K real inference and small-CUDA HTTP remain unmeasured. Browser checks separately
passed model/voice persistence, compatible controls, Script generation and cancellation with
synthetic audio; the native file picker and real WSL were not exercised. One earlier retry saw a transient GGML memory-allocation assertion;
the fresh direct/HTTP run passed. Any future performance result must record its exact
model/runtime/device provenance and must be labeled local.

The subsequent Q4_K download was detected by the shared service. Its CPU HTTP probe
failed with `out_of_memory` for a 22,349,303,840-byte weights buffer; worker cleanup
passed. This is a failed runtime probe, not Q4 synthesis acceptance. Q4 Vulkan and
Q5 remain unverified. The native launcher was published locally without restarting
the existing Studio server.

The full contract and license notes are maintained in [`docs/DRAMA3.md`](DRAMA3.md) and
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
