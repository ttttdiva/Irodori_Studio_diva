# Development guide

## Repository responsibilities

Irodori Studio owns the product experience and local orchestration. Irodori-TTS remains the inference and training engine.

| Repository | Responsibility |
| --- | --- |
| `irodori-studio` | React SPA, local FastAPI host, synthesis queue, project data, recording, training orchestration, exports and VOICEVOX compatibility |
| `Irodori-TTS` | model architecture, inference runtime, codec, Speaker Inversion, LoRA and training implementation |

Do not copy `irodori_tts/`, checkpoints, training outputs, private recordings, or user-specific absolute paths into this repository.

## Runtime boundaries

- `start-studio.ps1` executes the server with the active backend's Python. External mode always uses the selected external checkout's `.venv`. Managed mode uses its existing checkout `.venv` while the app-owned candidate activation marker is absent; an active marker selects a separately validated app-owned runtime and fails closed on any identity, graph, profile, revision, path, CA or TLS mismatch.
- The repo-owned Python under `.runtime/` is reserved for bootstrap-only startup and development commands. It does not replace or provision the active Irodori-TTS backend runtime.
- Managed Python migration and acceptance are documented in [`docs/MANAGED_PYTHON_MIGRATION.md`](MANAGED_PYTHON_MIGRATION.md). The app-owned CPython 3.11.17/PBS 20261021 candidate passed identity/graph/CA validation and a marker roundtrip, then was rolled back; the marker is absent and current Managed operation remains on the existing Python 3.10.11 environment. External checkout ownership is unchanged.
- An optional local-only `huggingFaceHomePath` in `.studio/config.json` selects the official Hugging Face locations for the Studio process before the external runtime is imported: `HF_HOME=<root>` and `HF_HUB_CACHE=<root>/hub`. An empty value preserves the process and Hugging Face defaults; Studio never implements a second model cache or gives this path backend lifecycle ownership.
- Source checkouts persist dependency fingerprints under ignored `.studio/`. A changed `package-lock.json`, changed Studio Python requirement list, missing dependency directory, or explicit `-ForceSync` triggers the corresponding deterministic synchronization before the SPA build. Packaged releases have no frontend source and continue to use the bundled client without Node.js.
- `server.py` inserts that root into `sys.path` before importing `irodori_tts`.
- `StudioEngine` owns one resident `IrodoriInferenceRuntime` and one FIFO generation worker.
- Studio HTTP and VOICEVOX compatibility HTTP share the same `StudioEngine`.
- Unless an explicit duration is requested, `StudioEngine` splits long synthesis text at Japanese sentence or punctuation boundaries with a 64-character segment bound, generates segments sequentially through the resident runtime, inserts 160 ms joins and persists one combined WAV plus aggregate and per-segment metadata. Cancellation is checked between segments. Explicit-duration synthesis remains one segment because independently fixing each segment duration would change the request contract.
- The frontend communicates only with the local Studio HTTP API.
- Script and Live prime browser media playback from the initiating user gesture before asynchronous synthesis. A failed non-default output is retried once on the system output; autoplay denial remains a visible, retryable playback failure and does not discard the completed generation.
- Recorder microphone capture happens in the browser, then accepted and review recordings are saved through the local Studio HTTP API under ignored `workspace/recordings/`.
- Long-audio imports run in a dedicated child process over bounded overlapping windows. Studio owns persistent job/cancellation state, VAD/ASR/QC reports and the atomic commit into a named recording dataset; selected source media is copied into dataset-owned immutable `raw/` storage and is never expanded into a whole master WAV.
- Training runs only model-specific Irodori-TTS preparation and training in child processes. Studio owns job state, cancellation and output discovery but never copies the trainer source or reapplies dataset-level audio transforms.
- Generated files, server-saved projects, named recording datasets, training state, learned models and the shared voice library live under ignored `workspace/`.
- Voice thumbnail images are imported from selected local PNG/JPEG/WebP files into `workspace/voices/assets/<profile-id>/thumbnail-<digest>.<ext>`; the source file remains untouched, and profiles store the managed asset path. The local `/api/voice-profiles/<profile-id>/thumbnail` endpoint serves only the owning profile's managed file; updates and deletion clean up only the previous owned thumbnail. Normal profile autosave preserves thumbnail metadata.

### Optional Drama 3 service boundary

Drama 3 is a separate local runtime. `studio_backend/drama3_service.py` is a standard-library HTTP client and lifecycle manager; it must not import `irodori_tts`. `StudioEngine` owns the shared queue and releases the resident Irodori runtime before loading Drama 3, then releases the Drama 3 model before returning to Irodori.

- The shared service endpoint is `http://127.0.0.1:18767`. It binds loopback only and has no CORS. The service owns one resident `speech.cpp` worker/model and is shared by Common app `41_AoiTalk` and Studio `75`; a second app must not launch a duplicate worker when the endpoint is healthy.
- Studio resolves `drama3RuntimePath`, `drama3ServicePath`, `drama3ServiceUrl`, and `drama3Autostart` from ignored local config or the `IRODORI_DRAMA3_*` environment variables. No absolute machine path may enter a committed config, documentation example, test fixture, or release artifact.
- The configured runtime root supplies `runtime.json` version `1`. The manager fails closed when the manifest is absent, has a version other than `1`, lacks a `models` object, or has a model entry without an executable-prefix-only `argv` array, `CUDA0`/`Vulkan0`/`CPU` device, `windows`/`wsl` path style, and string `env` object. The manifest is supplied by the local runtime package; Studio does not synthesize a path-specific fallback or put a model path into `argv`.
- The supported catalog is exactly `drama3-small`, `drama3-q4_k`, and `drama3-q5_k`. Small uses the speech.cpp Drama 3 patch and CUDA `experts_on_cpu=false`; full Q4_K/Q5_K use official speech.cpp Vulkan or CPU and the three `GGML_VK_DISABLE_F16`, `GGML_VK_DISABLE_COOPMAT`, and `GGML_VK_DISABLE_COOPMAT2` flags for Vulkan. The audio.cpp GGUF is not a supported Studio variant.
- The adapter exposes health/model discovery and WAV synthesis over the resident service. It keeps request IDs, closes blocked HTTP connections before cancel, translates cancellation to the worker, and validates the returned RIFF/WAVE as mono PCM16 at exactly 44,100 Hz before persisting it.
- Drama 3 reference WAV creation requires an exact transcript and uses a managed hash cache. An existing managed `.voice.gguf` already carries its required voice data and needs no external transcript. A bare WAV is not passed to Drama 3 `add_voice`; import sources, External Irodori-TTS checkouts, RAW audio and learning snapshots remain untouched.
- Drama 3 is integrated through the shared profile synthesis builder. Reader and VOICEVOX retain their bearer/speaker/style contracts and may resolve a published Drama 3 profile through `StudioEngine`; Irodori learning and stable profile IDs remain intact. Drama-incompatible Irodori controls stay disabled with their saved values preserved.
- Process startup uses hidden/no-window child-process settings and assigns TEMP/TMP/TMPDIR to a repository-owned runtime directory when Studio launches the service. Model unload releases the resident model; explicit service shutdown must release the complete process tree and its resources.

The upstream worker contract, model revisions, license boundaries and verification matrix are recorded in [`DRAMA3.md`](DRAMA3.md). A 2026-11-25 fresh Windows receipt covers real small-IQ3_XXS CPU HTTP synthesis, 44.1 kHz mono PCM16, exact-transcript voice-cache reuse, PCM response, worker reuse and unload cleanup. Browser verification separately covers model/voice persistence, compatible controls, Script generation and cancellation using synthetic audio. It makes no listening-quality claim. Q4_K/Q5_K real inference, small-CUDA HTTP, real WSL and the native file picker remain unmeasured; model-card benchmark numbers are not local evidence.

After the Q4_K download completed, its official v0.11.2 CPU HTTP probe failed to allocate a 22,349,303,840-byte weights buffer; no successful Q4 audio is claimed and the test worker tree was cleaned up. Q4 Vulkan and Q5 inference remain unverified. The native launcher was also published and installed locally; the running Studio server was left undisturbed.

### Native Windows shell and process ownership

The normal desktop entry point is the native `IrodoriStudio.exe` shell. It owns the
backend process it starts and renders the existing SPA; it is not a browser launcher.

```text
IrodoriStudio.exe (WinExe, Windows Forms + WebView2)
  ├─ start-studio.ps1 -NoOpen
  │    ├─ FastAPI / server.py
  │    ├─ Irodori-TTS runtime (Managed or External checkout)
  │    └─ VOICEVOX-compatible FastAPI service
  └─ WebView2
       └─ http://127.0.0.1:<port>/
```

The shell forwards the supported `start-studio.ps1` options and adds `-NoOpen` for
EXE startup without duplicating a user-supplied value. By default, port 8765 is
preferred; when another service owns it, the native launcher selects the first
available loopback port in 18765–18864 (or an OS-assigned port if that range
is exhausted) and forwards the actual `-Port` to PowerShell, backend readiness,
and WebView2 together. Explicit `-Port` values are never overridden: if occupied,
the launcher reports the conflict before starting Python. This fallback applies
only to the native launcher, not direct `start-studio.ps1` invocations. VOICEVOX
compatibility remains on its separately configured port (default 50021).
External local clients (including the Chrome Reader extension) must use the
selected Studio port instead of assuming 8765 when fallback occurs. Startup
waits while the child process
is alive and until `GET /api/health` on the exact loopback port returns HTTP 200 with
`{"ok": true, "service": "irodori-studio", "ready": true}`; a raw TCP listener or an unrelated
loopback service is not considered Studio readiness. Setup, dependency
synchronization and first-run model work may take several minutes. A child that
exits before the health identity is returned is an error, reported with the exit
code and session log path. Launcher session logs are created under the working
checkout's ignored `logs/` directory, never under `%LOCALAPPDATA%`.
`-SetupOnly` completes without creating a WebView2 page.

When the window closes, stop the full PowerShell/Python/VOICEVOX child process tree,
wait for it to exit, then dispose WebView2. Do not leave an orphaned backend. The
WebView2 user-data folder is `%LOCALAPPDATA%\Irodori Studio\WebView2`; Studio
loopback navigation stays in the control, while external URLs may be delegated to
the system browser. Microphone permission requests, file pickers and downloads used
by Recorder must continue to work inside WebView2. The native shell depends on the
Microsoft Edge WebView2 Runtime; the SDK/package reference and legal attribution are
recorded in [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).

Direct `start-studio.ps1` execution remains a browser-based development and
diagnostic path. Its existing browser-open behavior is intentionally preserved when
`-NoOpen` is omitted; do not globally disable server browser opening to implement the
EXE contract.

### Reader external-client boundary

The Chrome Reader is a repository asset, not a second Studio runtime. Its only
external surface is the path-scoped `/reader-api/v1` router in
`studio_backend/reader_api.py`. Every request requires a Bearer token stored as
an on-disk hash in ignored `workspace/reader-api.json`; `/api/bootstrap` exposes
only redacted status. The first token is generated through a loopback,
same-origin Studio UI endpoint (the external Reader router never provisions a
secret),
and rotation invalidates the previous token immediately. The server remains
loopback-only and Reader CORS accepts only exact origins configured by
`IRODORI_READER_EXTENSION_ORIGINS` (when the variable is present it is the
authoritative allowlist, including an explicit empty value; the allowlist is not
written into the token file) or the in-memory startup config; it never
widens the existing SPA `/api` CORS policy.

Reader sessions retain their state after a client or side panel disconnects.
`ReaderJobManager` submits one validated line at a time to the resident
`StudioEngine` FIFO and resolves stable Voice Profile IDs without exposing
embedding/reference paths. Per-line PCM WAV and WAV-only concatenation are
available; MP3/Opus are intentionally not enabled until release packaging and
license decisions are complete. Extension page access is optional and requested
only from a user gesture; the local API host permission is separate.

### Reading and document import boundaries

`studio_backend/reading_annotations.py` is the shared offline detector for
numeric, counter, date, time, fraction and small authored heteronym candidates.
Offsets are Unicode code points. `text` is the immutable/display source; valid
readings are applied backwards into `synthesis_text` immediately before
inference, and stale/overlapping spans are dropped. The Script UI, Live payload
builder and Reader request schema use the same source/synthesis distinction.
Automatic English candidates and TK's NDL/UniDic datasets are not bundled.

Script bulk import uses the dependency-free `src/document-import.js` parser for
TXT and Markdown. It is side-effect-free until the preview is confirmed, then
feeds the existing line/take persistence. DOCX/PDF parsers remain deferred
pending lazy dependency, bundle-size and license review; MP3/Opus export and TK
speaker/separation/QC/CER/training pipelines are likewise not copied.

## Source map

```text
src/
  App.jsx                 Main application and current Script/Live workspaces
  api.js                  Local Studio HTTP API client
  audio-output.js         Browser output-device discovery and preference helpers
  playback.js             Playback priming, output fallback decisions and user-facing error messages
  components/             Shared dialogs, controls and sortable-list interaction
  defaults.js            Persistent project schema and migration defaults
  project-state.js       Pure line, take and ordering operations
  reading-annotations.js Shared source/synthesis reading-span contract
  reading-candidates.js  Dependency-free numeric/date/time candidate helper
  document-import.js     TXT/Markdown preview parser (DOCX/PDF deferred)
  emoji-data.js          Official Irodori performance emoji metadata
  voice-library.js       Server profile/project voice reconciliation and payload mapping
  features/recorder/     Corpus UI, microphone capture, WAV conversion and named dataset management
  features/training/     Guided Speaker Inversion/LoRA setup, progress and model history
  features/voices/       Primary Voice workspace and trained-model-to-voice actions
studio_backend/
  audio_import.py        Windowed decode, VAD, ASR, QC and lossless clip creation
  audio_import_jobs.py   Persistent long-audio worker process and atomic dataset handoff
  audio_import_worker.py Isolated faster-whisper entry point
  audio_utils.py         Shared mono loading and deterministic linear resampling
  dataset_preprocessing.py Versioned method-independent dataset audio pipeline
  engine.py              Resident runtime and FIFO synthesis queue
  reader_api.py          Bearer-authenticated Reader session adapter
  reading_annotations.py Shared backend reading detector and span transform
  text_segmentation.py   Sentence-aware bounded synthesis segmentation
  models.py              HTTP request schemas
  exporter.py            WAV/subtitle/timeline production ZIP
  path_utils.py          Shared safe local filename generation
  project_store.py       Atomic local project persistence
  recording_datasets.py Named recording datasets and training-ready manifests
  time_utils.py          Shared persistent UTC timestamps
  training_jobs.py      External Irodori-TTS preprocessing/training process manager
  managed_runtime.py    Managed runtime selection, candidate validation and staging policy
  managed_runtime_artifacts.json Exact 160-distribution CPython 3.11/Windows artifact graph
  voice_profiles.py      Shared Voice Library and stable VOICEVOX speaker/style persistence
  voicevox_api.py        Compatibility endpoints
  runtime_paths.py       Irodori-TTS managed/external checkout discovery and validation
  hf_cache.py            Local-only Hugging Face cache selection
  drama3_service.py      Optional resident speech.cpp client/manifest lifecycle
  server.py                Local API, static SPA host and process orchestration
build-release.ps1        Allow-listed Windows runtime package and SHA-256 builder
update-studio.ps1        Source-checkout fast-forward update and dependency synchronization
tools/windows-launcher/   Native WinForms/WebView2 shell and backend lifecycle ownership
scripts/check.ps1       Local frontend and launcher verification
scripts/release-local.ps1  Local release-tag packaging and optional upload
```

`server.py` and `studio_backend/models.py` are the source of truth for the Studio HTTP
API. While Studio is running, `/docs` provides the generated interactive reference and
`/openapi.json` provides the machine-readable contract. Do not maintain a second,
hand-written endpoint schema. The API owns startup state and assets, model lifecycle,
synthesis jobs, generated audio, projects, the shared Voice Library, recording datasets,
long-audio import jobs, training jobs, learned models, production export and native file selection.

The VOICEVOX-compatible service is the separate FastAPI application in
`studio_backend/voicevox_api.py`. It shares the resident engine and Voice Library store,
but does not use the Studio `/api` prefix. Its supported surface is recorded in
`docs/VOICEVOX_API_COMPATIBILITY.md`.

## Local development

Install frontend and lightweight Python test dependencies:

```powershell
npm ci
.\scripts\python-runtime.ps1 -Action Setup
```

The helper pins development and bootstrap work to the repo-owned CPython 3.13.17 runtime and checks the locked dependency graph on every setup. First-time runtime provisioning requires the verified official Python archive in a local mirror, passed with `-MirrorRoot`; the helper does not fetch or extract Python archives itself. Full-engine startup remains separate: External uses its own checkout `.venv`; Managed currently uses the existing managed `.venv` until a validated app-owned candidate is explicitly activated.

Start the backend without loading a model for browser/API diagnostics:

```powershell
.\start-studio.ps1 -NoOpen -NoAutoloadModel
```

For a CPU-only health check that must not probe CUDA or start the model or
VOICEVOX API, pass both startup-disable switches and `--cpu-health-only`:

```powershell
$env:CUDA_VISIBLE_DEVICES = ''
.\start-studio.ps1 -NoOpen -NoAutoloadModel -NoVoicevoxApi -Port 18765 -ServerArgs '--cpu-health-only'
```

`--cpu-health-only` exits with an argument error unless model autoload and the
VOICEVOX API are disabled. In this mode `/api/health` reports `cuda: null` without
calling `torch.cuda`.

In a second terminal, start Vite:

```powershell
npm run dev
```

Vite proxies `/api` to `http://127.0.0.1:8765`. The production build is served by FastAPI from `dist/client`.

For the normal desktop path, build the launcher and run the native shell instead of
opening a system browser:

```powershell
dotnet build .\tools\windows-launcher\IrodoriStudio.Launcher.csproj -c Release
.\build-launcher.ps1 -CopyToRepositoryRoot
.\IrodoriStudio.exe -NoAutoloadModel
```

The `-NoAutoloadModel` example keeps startup light while verifying WebView2 and the
loopback backend. Use the direct `start-studio.ps1` command above when inspecting
browser devtools, Uvicorn logs or Vite hot reload.

## Verification

```powershell
npm test
npm run build
.\scripts\python-runtime.ps1 -Action Run -PythonArguments @('-m', 'pytest', 'tests/test_windows_launcher.py', '-q', '--tb=short')
.\scripts\python-runtime.ps1 -Action Run -PythonArguments @('-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_*.py', '-v')
.\scripts\python-runtime.ps1 -Action Run -PythonArguments @('-m', 'ruff', 'check', 'server.py', 'studio_backend', 'tests')
dotnet build .\tools\windows-launcher\IrodoriStudio.Launcher.csproj -c Release
.\build-launcher.ps1 -CopyToRepositoryRoot
.\build-release.ps1 -SkipBuild
```

The application code is the behavioral source of truth. Tests must assert current user-visible contracts and persistence boundaries; delete tests only when the corresponding code path is removed. Shared backend helpers have focused tests in `test_audio_utils.py`, `test_path_utils.py` and `test_models.py`; move a test when implementation ownership moves instead of leaving it attached to an unrelated module. `README.md`, `DESIGN.md`, and documents under `docs/` describe implemented behavior unless a section is explicitly labeled as a future candidate. The optional HF cache root is machine-local and must not be committed with an absolute path.

For changes to synthesis, voice selection, take handling or export, also run Studio
against a real loaded model and verify the user-visible interaction. For shell changes,
run `IrodoriStudio.exe` on Windows and verify all of the following: no system browser
opens; the native window shows a loading state until the loopback port is ready; the
SPA appears inside WebView2; `-Port` changes the URL; `-SetupOnly` does not create a
page; a Managed bootstrap path stays in the native window; closing the window leaves
no PowerShell/Python/VOICEVOX descendants; and a second launch works. Also run direct
`start-studio.ps1` with and without `-NoOpen` to preserve browser diagnostics. Avoid
treating build success as runtime verification.

For Drama 3 changes, first validate the local manifest and service without adding model
files to the repository: check manifest version 1 and all three model entries, confirm
`127.0.0.1:18767` is loopback-only with no CORS, observe worker `ready` protocol 4, and
exercise health, model listing, cancellation, unload and process-tree cleanup. Then run
one short Japanese synthesis for each installed variant and inspect the RIFF/WAVE header
at 44,100 Hz mono PCM16. Full Q4_K/Q5_K require Vulkan flags or CPU; small CUDA requires
the patched runtime and `experts_on_cpu=false`. A model-card RTFx or sample is an upstream
measurement, not local evidence; the CPU receipt verifies protocol/container/process behavior,
not speed or quality. Local speed/quality remains unmeasured until a run records the exact
model hash, runtime/patch, device, driver and seed.

## Release packaging

GitHub's automatically generated ZIP and TAR files remain source archives and intentionally contain tracked development documents, tests and frontend source. General users receive the separate `irodori-studio-v<version>-windows.zip` asset built by `build-release.ps1`.

The package builder is allow-list based. It includes the self-contained Windows Forms/WebView2 `IrodoriStudio.exe` shell, launch scripts, Python/runtime orchestration files, prebuilt `dist/client/`, the static `chrome-extension/` Reader asset, the .NET runtime license/third-party notice files under `third_party/dotnet/`, user-facing README, changelog, project license and third-party notices. The target machine must provide the Microsoft Edge WebView2 Runtime; the launcher package includes its managed WebView2 dependency but does not bundle the browser runtime itself. It excludes `AGENTS.md`, `DESIGN.md`, `docs/`, `src/`, `tests/`, `.github/`, local configuration and `workspace/`. The launcher does not contain Irodori-TTS, Torch, Python or model files; Managed/External resolution remains the responsibility of `start-studio.ps1`. Links from the packaged README to excluded reference documents are rewritten to the matching Git tag on GitHub. Do not change this to a broad repository copy followed by exclusions, because a new private or development-only path could then leak into an asset.

The repo bootstrap dependency is included as the single allow-listed file `scripts/python-runtime.ps1`. `Copy-ReleaseFile` creates its `scripts/` parent directory in the package. Keep `.runtime/` and the rest of the source `scripts/` tree outside the release package.

```powershell
.\build-release.ps1
```

`build-launcher.ps1`単体でも`artifacts/launcher/IrodoriStudio.exe`を生成できます。
`-CopyToRepositoryRoot`はローカル確認用のignoredコピーを作るだけで、生成EXEを
Gitへ追加するものではありません。リリースZIPへはbuild-release.ps1がlauncherを
展開ルートへallow-listでコピーします。

The script validates that `package.json` matches the requested version, builds the frontend unless `-SkipBuild` is explicit, writes the ZIP under ignored `artifacts/`, and emits a sibling `.sha256` file. A packaged checkout contains no frontend source and therefore `start-studio.ps1` uses its bundled client without requiring Node.js; a source checkout retains dependency installation and source-freshness rebuilding.

GitHub Actions are disabled. From a clean checkout matching the release tag, run pwsh -NoProfile -File scripts/release-local.ps1 -Tag vX.Y.Z. The local frontend tests/build and launcher contract tests precede ZIP packaging and SHA-256 verification. Add -Upload only to attach the two checked assets to an existing release. -Plan lists commands and is not verification.

## Persistent schema compatibility

Browser projects are hydrated through `hydrateProject()` in `src/defaults.js`. Add migrations or safe defaults there whenever fields change. Existing single-audio lines are migrated into `takes[0]`. Transient generation states and their in-memory job IDs are cleared on hydration. A completed response is accepted only for the same open project and matching synthesis inputs.

`studio_backend/project_store.py` owns atomic local project creation, listing, loading, saving and deletion under `workspace/projects/`, including collection of every generated WAV referenced by selected and alternate takes. `studio_backend/generated_audio.py` removes released WAV basenames and matching JSON metadata. Draft line and capped-take deletion calls `/api/audio/release`. The release check protects all saved snapshots, including the current project's last save. A save or deletion that removes the final saved reference can collect the corresponding audio and metadata. Project writes and reference checks share a lock. The browser keeps edits made during a save and persists the latest snapshot before switching projects.

Script submits the source text with its reading-adjusted synthesis text. For Irodori Live, the planning endpoint validates the source text's 4,000-code-point limit, applies readings to that text, and splits the spoken result into bounded segments. Drama 3 Live receives one request with its tags and reference conditions. Live uses the current Voice Library settings when a queued item starts.

While the page is open, Script and Live keep polling the accepted job ID across status request failures. Polling ends when the server reports completion, failure, cancellation, or a missing job. Live stop clears the local queue and records a cancellation intent for the active job. An unacknowledged cancellation is retried for the same ID, and the history item becomes retryable after the active job is resolved.

Generated WAV and metadata are staged before job completion. Production ZIPs are staged before publication and have unique filenames per export. The ZIP includes the full project snapshot even when blank script rows are omitted from audio and subtitle tracks.

`studio_backend/recording_datasets.py` owns named datasets under human-readable `workspace/recordings/<dataset-name>/` directories. Each directory contains `dataset.json`, accepted-only `dataset.jsonl`, immutable source material in `raw/`, and canonical PCM16 WAV clips in `wavs/`. Parsed manifests and list summaries are cached against manifest modification time and size, invalidated on Studio writes, and reloaded after external changes. Recorder requests the corpus-only dataset view so long-audio imports remain available to Training without sending thousands of unrelated records every time the recording workspace mounts. `studio_backend/dataset_preprocessing.py` is the method-independent boundary shared by microphone and imported utterances: mono 48 kHz PCM16, -45 dBFS edge detection with 10 ms windows and 180 ms padding, internal-pause preservation, -16 LUFS normalization with peak safety, and versioned source/output hashes. Never overwrite RAW. Import FLAC is job-local and temporary: create and validate its canonical WAV, atomically update both manifests, then delete the FLAC. Store initialization rebuilds legacy derived clips from a retained RAW copy and leaves the last usable bytes available if migration fails. The folder name follows the user-visible name and changes on rename, while the opaque ID inside `dataset.json` remains stable and is resolved by scanning manifests. That stable ID and the local API list are the contract for the Training workspace. Migrate legacy ID-named folders on store initialization, adopt a matching user-created `raw/`-only folder without moving its sources, add a numeric suffix only for filesystem collisions, and reject duplicate user-visible names. Deleting a dataset removes Studio-managed derived clips and manifests but leaves its `raw/` sources intact. Recorder saves automatically; do not make ZIP export the primary handoff. Legacy IndexedDB recordings are cleared only after every WAV has been copied successfully.

`studio_backend/audio_import.py` decodes each source as five-minute windows with overlap at least as long as the maximum utterance, so MP3 and multi-gigabyte WAV inputs have bounded memory use and no boundary duplicates. It detects speech with faster-whisper's packaged Silero VAD, transcribes each speech unit independently, writes compact 48 kHz mono FLAC intermediates, and records source offsets plus ASR/audio metrics. Candidate IDs derive from source identity and absolute time, so a rerun resolves to the same dataset WAV. `audio_import_worker.py` isolates GPU memory; `audio_import_jobs.py` owns status, logs, cancellation and the final all-or-rollback WAV commit into the selected dataset under `workspace/imports/<job-id>/`. Interrupted, failed and cancelled jobs set `resume_existing`; the processor validates checkpoint JSONL entries and their FLAC files, reuses valid candidates, and continues missing candidates without duplicating IDs. The Training UI lists these jobs per dataset and may remove a non-active job directory without touching committed dataset WAVs or dataset-owned RAW. Existing WAVs are skipped by default and replaced only when `overwrite_existing` is explicit. Structurally valid candidates are accepted automatically. Review updates may correct text or change acceptance later, but review is not a required stage before Training.

`studio_backend/training_jobs.py` owns job state under `workspace/training/<job-id>/`, invokes the configured external checkout's `prepare_manifest.py` and `train.py`, and writes final assets beneath `workspace/models/speaker-embeddings/` or `workspace/models/lora/`. It verifies every accepted canonical WAV against its recorded hash and creates an immutable job-local `dataset-snapshot/` plus `dataset-snapshot.json`; it does not trim or normalize again. Studio-owned prepared audio must enter this boundary as validated PCM WAV without requiring TorchCodec or a system FFmpeg installation. Irodori preparation runs through Studio's compatibility runner with normalization disabled and creates only model-specific DACVAE latents; every accepted row and latent must exist before training starts, and an empty or partial manifest is never success. During trainer execution it estimates seconds per step from the current process and persists approximate remaining and full-run durations in `training_timing`; no estimate is emitted until at least one new step is observed. Training and long-audio workers run in isolated process groups; cancellation terminates and waits for the complete process tree so child Python trainers cannot retain CUDA memory. This execution and cancellation path is shared by Speaker Inversion and LoRA. Resume validates and skips an unchanged snapshot and fingerprinted complete latent manifest. LoRA passes its latest adapter checkpoint to `train.py --resume`; Speaker Inversion follows the upstream supported behavior and passes the latest periodic embedding as `--speaker-inversion-init-embedding`. Normal resume writes into `resume-runs/<attempt>` so old checkpoints remain immutable. Explicit overwrite removes only validated job/model output roots before rebuilding. The default workflow is Speaker Inversion; LoRA remains an explicit advanced choice. Every completed output carries a `studio-model.json` registry record so the user-visible model name survives deletion of disposable job history. Never overwrite dataset or RAW audio, and never place absolute machine paths in committed files. Bootstrap exposes physical CUDA capacity and method-and-precision recommendations for both training modes, allowing the frontend to warn from stable hardware facts rather than the inference model's temporary allocation. Failed jobs expose a concise cause and recovery action in history, with the local technical log available on demand.

Server-saved voice profiles under `workspace/voices/profiles.json` are the source of truth for the shared Voice Library and require stable `profile_id`, `speaker_uuid` and `style_id`. Projects retain a compatible snapshot plus the profile ID. Reconcile by ID on load; only use a unique exact-name match to migrate legacy projects. Do not regenerate stable IDs during ordinary edits. The legacy `workspace/voicevox/profiles.json` is copied once when the shared store does not yet exist.

### Production dialogue, presets and AI director

The project keeps each dialogue in the existing `lines` array. Its text may include internal newlines. Each line still owns its reading offsets and takes. The optional `defaultVoiceId` controls the voice for new dialogue. A line can store `captionPresetId` and `captionPresetBaseline` alongside its copied `caption` and optional `voiceCaption`. The baseline contains the fields applied at selection time. Comparison is against the baseline, so edits to the template do not change the line or its modified status. Existing projects require no conversion.

Caption preset collections are stored in `workspace/voices/caption-presets.json` and keyed by the existing voice profile ID. Back up this file with `workspace/voices/profiles.json` and the managed voice assets. The collection includes a default preset ID, ordered stable IDs and a revision. The API rejects stale revisions before atomically replacing the index. Project saves and exports include the copied conditions independently of that index.

The editor resolves production commands in `src/features/generation/production-commands.js` after the textarea's completion handling. It checks IME composition before taking over a key. Focus and row selection share the same stable ID. An AI request captures the originating project session and dialogue revision before submitting. A delayed result applies only while that target is current. The editor remaps reading offsets where the same annotated surface remains contiguous.

Provider profiles and the last selection live in `workspace/llm-providers.json`. The settings API returns redacted metadata, and Windows DPAPI protects saved keys for the current user account. Store credentials on each system where they are used. The production selectors list models discovered through each configured OpenAI-compatible endpoint. The director sends the selected dialogue, neighboring context, voice and caption information, direction and a bounded set of official tags. The server verifies original spoken text and scoped tags before returning a result. See [DESIGN.md](../DESIGN.md) for the editor interaction contract.

### Voice Profile reference ownership

Reference audio selected from Downloads, Desktop or another user folder is an import source, not a permanent runtime dependency. A successful save performs **copy-on-save** into `workspace/voices/assets/<profile_id>/references/` and stores only those managed paths in the profile's `ref_wavs`. The profile directory uses the stable `profile_id`, never the display name, so renaming a profile does not move its assets. Managed filenames must be safe and collision-resistant (the shared safe-stem helper plus a content hash is the preferred form), and selecting the same bytes again for one profile must not create an unnecessary duplicate. The existing `VoiceProfileRequest` limit of 32 references and its supported audio extensions remain in force.

Reference validation and managed copying are local Voice Profile requirements and are not gated by `apiEnabled`. API publication validation is a separate concern: a profile may be locally valid and persistent while not being published through the VOICEVOX-compatible API. `VoiceProfileStore` keeps source validation, managed filename generation, staging copies, atomic reference-directory replacement, profile-owned cleanup and legacy migration as separate responsibilities. Validation or copy errors, an atomic JSON-write error, or a cancelled save must leave the previous profile JSON and managed files intact, remove temporary staging, and never modify the external source.

On initialization, legacy profiles whose `ref_wavs` point outside the managed root are migrated idempotently by copying available sources and atomically updating the profile. A missing legacy source keeps its original path so the user can select a replacement. During import and migration, Drama 3 transcripts follow their source WAV when content duplicates are removed. Saving metadata with an unchanged managed reference list reuses the existing files.

Deleting a Voice Profile is the owner deletion for its `workspace/voices/assets/<profile_id>/` tree, performed without touching import-source files, another profile's assets, or any external checkout. Deleting a project never deletes Voice Profile assets. Speaker Inversion and LoRA outputs are training-owned and remain under `workspace/models/speaker-embeddings/` and `workspace/models/lora/`; connecting them to a profile does not copy them into `workspace/voices/assets/` or make profile deletion remove them.

Playback volume and output routing are browser-local preferences. Both Script and Live render the same state and apply it to the single shared audio element. Device discovery requests browser audio permission once at startup, stops the temporary input stream immediately, and falls back to the system default without blocking Studio when permission or `setSinkId()` is unavailable.

## Product UX contracts

`DESIGN.md` is the canonical interaction contract for every workspace. Shared resource controls and dialogs live in `src/components/StudioUI.jsx`; do not recreate tab-specific naming or confirmation overlays.

The user-facing primary navigation is `生成 / 演技タグ / ボイス / 学習`. `ライブ読み上げ` is a
secondary low-latency action, and Recorder is a nested `学習 > コーパス録音` mode.
Internal state names such as `script`, `live` and `recorder` may remain for
compatibility, but they must not leak back into the primary information architecture.
Generation must identify the selected **ベースモデル** and **ボイス** separately;
"モデルをロード" is never a voice-selection label.

The Voice editor follows the same priority as `DESIGN.md`: source (reference audio or
Speaker Inversion), Voice Design/default caption, collapsed Advanced LoRA, then external
API publication. The loaded model's runtime capability flags
(`use_caption_condition`, `use_speaker_condition`, `supports_reference_audio`,
`supports_multiple_reference_audio`, `supports_lora`) control which controls are enabled;
do not infer capability from a version string. Unsupported controls are disabled with a
short reason while saved values remain intact for reuse with a compatible model. The UI
shows managed reference basenames and a file picker, not editable internal paths.

Reorderable lists use `src/components/SortableList.jsx`. Script lines and Voice Library entries must share its insertion-gap animation, opaque drag overlay, handle-only activation, keyboard controls, and reduced-motion behavior instead of implementing tab-specific native drag events.

Named resource APIs currently include:

- `POST /api/projects/{project_name}/rename`
- `POST /api/recording-datasets/{dataset_id}/rename`
- `POST /api/trained-models/{model_id}/rename`
- `DELETE /api/trained-models/{model_id}`

Project and recording-dataset links retain ownership of their content through rename. A trained model keeps its stable model ID, and deletion is blocked while a Voice Library profile points at its asset.

Completed training assets are connected to Voice Library without a filesystem browse:
`method == speaker_inversion` creates a new profile with `source_type: "speaker"` and
the asset as `ref_embed`; `method == lora` applies the validated adapter directory to
an explicitly selected profile's `lora_adapter`. Preserve the existing profile IDs,
reject silent same-name replacement, and mark an asset as `使用中` when a profile
already references it. The `lora_adapter` value must retain the directory shape
expected by `VoiceProfileRequest`; do not reinterpret the trainer artifact format.

## Product decisions

`DESIGN.md` owns durable product, visual and interaction decisions. This guide owns architecture, persistence, runtime and processing contracts. `docs/ROADMAP.md` owns unimplemented candidates, while `AGENTS.md` remains a concise map of repository-wide invariants and these canonical sources. Record a decision in one owning document and link to it instead of duplicating the full rule across files.

## External engine compatibility

Studio follows the checked-out Irodori-TTS source rather than a vendored API snapshot. When upstream inference request fields change:

1. Update `studio_backend/models.py`.
2. Update the request mapping in `studio_backend/engine.py`.
3. Update frontend payload generation in `src/App.jsx`.
4. Add tests and record the required Irodori-TTS revision in release notes.

Do not silently modify the external Irodori-TTS checkout from application code. Environment synchronization belongs to the explicit setup script.

`start-studio.ps1` treats the existing Irodori-TTS `.venv` as the primary backend signal. Unless `-TorchBackend` is explicitly provided, detect the installed Torch build/runtime before consulting the saved Studio configuration or hardware fallback. This prevents setup from replacing an already working CPU, CUDA, ROCm or XPU environment merely because a different accelerator is visible on the host.

### Managed backend and setup mode

Studio can install a managed Irodori-TTS checkout under `%LOCALAPPDATA%\\Irodori Studio\\backends\\Irodori-TTS` via Settings. `start-studio.ps1` merges `.studio/config.json` instead of overwriting it, resolves managed installs before sibling paths, and starts `server.py --bootstrap-only` when no backend exists yet so the SPA can open Settings before inference is available. After managed install completes, restart Studio to load the full runtime. External path mode remains supported and is still the path used by `setup-studio.ps1 -IrodoriPath`.

Managed `uv sync` security floors: the managed install/update/repair/rollback syncs (`BackendManager._install_unlocked`, `_rollback_managed_environment`) and the Managed branch of the backend sync in `start-studio.ps1` (`-ForceSync` or a torch-backend mismatch) append `--upgrade-package certifi>=2026.10.19 --upgrade-package Brotli>=1.2.1` after the existing arguments. These are lower bounds, not pins: they do not override the backend's own constraints, do not exclude compatible newer candidates, and do not ask for a fixed old version. There is no monotonic-version guarantee: a changed upstream upper bound or changed distribution availability can still change what resolves. A conflict (for example an upper bound that excludes every version at or above the floor) makes `uv sync` exit non-zero, which Studio treats as a failed sync (rollback/recovery behaviour is unchanged; no `--override`, `--no-sources` or `--upgrade` fallback). "External" here means an explicit external path: external backend mode, a Managed config whose resolved path is not the managed checkout, a `-IrodoriPath` that is not the managed checkout, and `-Configure` never receive these arguments; an explicit `-IrodoriPath` that resolves to the managed checkout is allowed. The two literals live in `MANAGED_UV_SECURITY_FLOORS` and `Get-ManagedSecurityUpgradeArguments`; `tests/test_managed_uv_security_floor.py` keeps them identical. Raise both together when a newer minimum is required.

Basis for the floors: the Python Discourse notice on the emSign CA incident (https://discuss.python.org/t/information-for-python-users-regarding-emudhra-emsign-ca-certificate-security-incident/109576) says the first root removal landed in certifi 2026.10.18 and recommends 2026.10.19 as the minimum that keeps compatibility; the later 2026.10.23 retirement is not an incident floor. Brotli 1.2.1 fixes CVE-2026-111497 (https://github.com/google/brotli/releases/tag/v1.2.1). Flag semantics: https://docs.astral.sh/uv/reference/cli/#uv-sync--upgrade-package. The tests check the declared specifiers and the argv/handler contract with `packaging` fixtures and mocks; they do not exercise the real uv resolver, so they support only the conditional claim above (the floor itself does not force a downgrade), nothing stronger.

Known limitation: a normal sync may leave the managed checkout's `uv.lock` modified. The next backend update that checks out a conflicting upstream revision then stops at git; Studio does not reset or stash it automatically, and the existing update pipeline is unchanged. Local vendor commits must not be used to hide it. Resolve it manually. Reverting this safeguard is an ordinary revert of the source change and does not roll back an already-synced virtual environment.

### Model lifecycle and guided-training preflight

Workbench の Anime 連携用に限り、`start-studio.ps1 -NoOpen -NoAutoloadModel -NoVoicevoxApi -WorkbenchPrewarmAnime` は listener 開始前に Transformers の `AutoConfig`、`AutoModel`、`no_init_weights` を import する。モデル自体はロードしない。直接 `server.py` を起動する場合の対応オプションは `--workbench-prewarm-anime` で、loopback と上記 3 オプションを必須とする。import が失敗した場合は固定メッセージで起動を中止する。通常起動や Reader、VOICEVOX の設定は変更しない。


外部の一時利用は `/api/health` の `workbench_bridge: true` を確認したうえで既存 API の `operation_id` で明示する。`run_` に英数字・`_`・`-` を続けた ID、または小文字 32 桁の hex を受け付け、アイドル時だけ catalog の Anime（`phasefield-audio/Irodori-TTS-v4.1-Anime`）を確保する。既存モデルはロード要求の全設定が一致する場合だけ再利用し、不一致や他のジョブがある場合は 409 を返す。所有中は他のモデル操作と他クライアントの合成投入を拒否する。既存モデルを解放せず、所有者が新規ロードしたモデルのみ、全合成ジョブが終了した後に同じ `operation_id` の unload で解放する。この経路は推論の優先設定を保存しない。所有情報とジョブはプロセス内だけにあり、再起動後の未確認ジョブの実行結果を推測しない。

所有者は profile synthesis または `no_ref=true` の `/api/synthesis` に同じ `operation_id` と小文字 hex 32 桁の `job_id` を指定できる。同じ ID と同じ要求の再送は既存ジョブを返し、異なる要求は 409 とする。Profile の `speed` は任意の上書きで、未指定時は既存設定を使う。所有なしの従来 API はそのまま利用できる。


Model load/unload operations are serialized independently of the synthesis queue.
On a changed `RuntimeKey`, release the resident upstream runtime before allocating
its replacement; upstream's cache otherwise retains both during construction.
Upstream device/dtype validation for both model and codec happens before downloads.
Header/quantization validation also happens before releasing a usable model.
If replacement allocation fails, report unloaded/error state instead of retaining
an invalid old-runtime reference. A same-key reload keeps the runtime cache.

`model_catalog.py` maps each quantized subfolder explicitly to its protocol type,
validates metadata version/backend, and applies the shared INT4/FP8 hardware gates
to local, cached and remote catalog entries. `StudioEngine` rechecks the selected
device and BF16 precision, including before known quantized Hub downloads. A
catalog entry means discoverability and checked protocol constraints, not measured
inference quality or a minimum-VRAM guarantee. Dynamic LoRA capability is based
on the runtime adapter loader and compile mode, not `TrainConfig` fields queried
on `ModelConfig`. When present, an adapter's Irodori `config.json` supplies an
additional architecture-mismatch check; legacy adapters remain the runtime's responsibility.

Keep the logical Hugging Face snapshot checkpoint path through cache lookup,
catalog inspection and runtime loading. Snapshot files may be symlinks to
extensionless blobs; resolving them loses safetensors dispatch and bundled
tokenizer adjacency. Use resolved paths only for stable identity/deduplication,
and test the real snapshot-to-blob symlink layout without model tensors.

The guided trainer currently owns only the v4-Small templates. Its default must
remain independent from the last successful inference selection. Validate a
known Small full-precision Hub source, or bounded local safetensors metadata,
before unloading inference, creating a job, or resetting resume artifacts. Do not
silently feed Large/v3/quantized/MeanFlow checkpoints to a Small template. The
preflight also retains the existing Anime full-precision catalog source and validates
custom Hub sources already present in the official HF cache, with no download.
Available cached headers take precedence over known-source shortcuts. Unverifiable
`.pt` inputs get an explicit error; existing job metadata and outputs stay intact.
Use the current virtualenv executable path without resolving its symlink when
launching preprocessing/training subprocesses.


### Irodori v5 TensorRT-RTX inference

On Windows, the managed v5 Small RF backend automatically uses TensorRT-RTX
1.7.1 (CUDA 12 package) for CUDA BF16 velocity evaluations; PyTorch 2.10 and
the v4 runtime remain unchanged. The Studio-owned v5 environment installs
ONNX and TensorRT on demand. The text/caption/speaker/prefix encoders, duration
predictor, CFG and codec remain in the pinned upstream PyTorch runtime. The
serialized dynamic engine is keyed by graph version, checkpoint file identity,
precision, GPU and TensorRT version, and stored in the managed v5 backend's
`tensorrt-cache` directory. First-use export/build is slower; later calls use
the engine. The model status and generation messages report the actual backend,
TensorRT and fallback counts and errors. Do not label a fallback as TensorRT.

New lines and direct synthesis requests with omitted steps use the model
standard (v5: 20; v4: 40); explicit saved values and live/API profiles are
preserved. Choose the higher-quality preset to use 40 steps. Set
`IRODORI_V5_TENSORRT=0` before starting Studio to disable acceleration.
LoRA, MeanFlow, non-BF16/non-CUDA, disabled KV cache, unsupported input
shapes (batch >6, latent frames >750, concatenated context >2048), and
TensorRT setup/build/execution failures use the normal PyTorch path. Never
modify the upstream checkout to install or enable TensorRT.

For reproducible GPU benchmarking, run `scripts/benchmark_v5_tensorrt.py`
in the managed v5 Python environment with its upstream checkout on PYTHONPATH.
Pass the local v5 checkpoint and a task-local --output directory; optionally
pass --reference. It records baseline 40/20-step and cold/warm TensorRT 20-step
latencies, stage timings, execution counts, finite output and waveform RMSE.

### v4/v4.1 emoji director

The manual palette and AI director share `studio_backend/irodori_emojis.json`, matching all 45 code-point sequences and bilingual meanings in [the upstream v4.1 annotation specification](https://huggingface.co/Aratako/Irodori-TTS-v4.1-Small/blob/main/EMOJI_ANNOTATIONS.md). The v4 Small and Large specifications match; official quantized variants inherit emoji control. Unknown checkpoints, v3 (also reported as runtime family 4), and the independently annotated Anime fine-tune are excluded from automatic direction. The loaded model publishes `director_annotation_format`; old API clients default to v5 tags. In v4 the same immutable source-boundary planner supplies one direct Choice batch per four positions, with separate event and delivery menus, none, and an explicit optional twofold repeat decision. Dual-use choices are deduplicated by position. The LLM alternative returns the same criterion IDs as JSON. The renderer only inserts dictionary sequences, preserving Unicode and authored marks; reading-span interiors are excluded. Returned code-point insertion metadata drives reading remapping and inverse undo/redo. No EmbeddingGemma retrieval is entered for v4.

### Jev dictionary director

Jev (TypeSafe, jev-latest) is the default tag engine for v5, including a one-time selection migration that preserves previously selected models. The built-in provider uses the official System One endpoint and a saved DPAPI key or the local Studio .env TYPESAFE_API_KEY / JEV_API_KEY. The API key never goes to the frontend. Dialogue and direction are transmitted only when the user invokes the director. The pure-Python index classifies every bundled dictionary entry into multiple event/delivery families and acoustic facets. Stage one selects a family and attribute at immutable text boundaries; stage two selects from at most 32 real candidates with a companion no-match question. Programmatic rendering preserves authored markup and spoken text. Long input is processed in small batches, and errors do not silently fall back to an LLM. Embedding retrieval is optional and disabled by default.

#### Optional semantic tag retrieval

The pinned public unsloth/embeddinggemma-2-GGUF revision 031f0d4b35536f69ab3509d4893c923264fcf253 uses only the 175,673,856-byte UD-Q4_K_XL text backbone. llama.cpp runs with device none, zero GPU layers, no multimodal projector, an ephemeral authenticated loopback endpoint, and a single concurrent worker. No model process is started when disabled. The model is loaded only for preparation or a semantic lookup and the child tree is terminated on completion/error/cancellation. Model files are resolved through the shared Hugging Face cache; the optional machine-local llama-server path is saved in workspace/llm-providers.json. The public dictionary and Japanese translations are fingerprinted; document vectors are truncated to 256 dimensions and L2-normalized before writing workspace/tag-embedding/index.npz atomically. Interrupted preparation checkpoints contain only dictionary vectors and are resumable. A request-local query cache is not persisted. Retrieval adds up to eight distinct candidates from the complete dictionary, respecting event vs delivery, while preserving up to 24 baseline candidates and the existing 32-candidate cap. Jev remains the final selector. Missing/corrupt index or local inference errors are returned as an explicit warning without falling back to another LLM.

### v5 Small MF

The official MeanFlow variant uses four steps by default, fixed guidance and no Voice Caption. The v5 worker exposes its MeanFlow capability in model status and uses PyTorch instead of the RF TensorRT accelerator. The installed v5 exports may be shared via IRODORI_MODEL_ROOT or AI/models/Cold_F/tts on the repository drive. Workbench can acquire the MF checkpoint using its official repository ID. Existing RF selections and saved explicit step counts remain intact.
