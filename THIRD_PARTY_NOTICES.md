# Third-party notices

## AICA corpus

- Name: AICA corpus (AI Character Audio corpus)
- Creator: reinehonoka
- Source: https://github.com/reinehonoka/aica-corpus
- Upstream version: v1.0.0
- Pinned commit: `ce51cdfb3f0d8110cf1266ee3ca1fb7260a9ee88`
- License: CC0 1.0 Universal
- License text: [`third_party/aica-corpus/LICENSE`](third_party/aica-corpus/LICENSE)

Irodori Studio uses the upstream Japanese text corpus and adds a reproducible
Core 200 selection, recording categories, performance directions, estimated
durations, and staged recording views. Upstream prompt IDs and source text are
preserved in exported dataset metadata.

CC0 applies to the upstream AICA text. Audio newly recorded by a user is a
separate recording and is not automatically offered under CC0 by Irodori
Studio. The performer or project owner remains responsible for the rights and
permissions applicable to recorded audio.

## Chrome Reader — Readability

- Component: `chrome-extension/vendor/Readability.js`
- Provenance: Arc90 / Mozilla Readability-derived implementation (the bundled
  file retains its Apache-2.0 header and provenance notice)
- License: Apache License 2.0
- License text: [`chrome-extension/vendor/Readability.LICENSE`](chrome-extension/vendor/Readability.LICENSE)
  (canonical copy: https://www.apache.org/licenses/LICENSE-2.0)

The Reader uses this local parser only for page-content extraction. Page text is
sent only to the loopback Studio API for local synthesis.

## Microsoft .NET runtime

`chrome-extension` is not the only native-style release asset. The self-contained
`IrodoriStudio.exe` Windows Forms shell also redistributes the .NET runtime required
by its `net8.0/win-x64` target. The corresponding Microsoft license and third-party
notice files are shipped in the release allowlist:

- [`third_party/dotnet/DOTNET-LICENSE.txt`](third_party/dotnet/DOTNET-LICENSE.txt)
- [`third_party/dotnet/DOTNET-THIRD-PARTY-NOTICES.txt`](third_party/dotnet/DOTNET-THIRD-PARTY-NOTICES.txt)

The launcher does not redistribute Irodori-TTS, Torch, Python, or model files;
those remain under the Managed/External runtime contract.

## Microsoft Edge WebView2

- Component: `Microsoft.Web.WebView2` NuGet package and the Microsoft Edge WebView2 Runtime
- Pinned package version: `1.0.4129.50` (see `tools/windows-launcher/IrodoriStudio.Launcher.csproj`)
- Use: the native `IrodoriStudio.exe` shell hosts the existing local SPA at a loopback URL; it does not open a system browser for normal EXE startup
- Package reference: [`Microsoft.Web.WebView2`](https://www.nuget.org/packages/Microsoft.Web.WebView2)
- Runtime download and support: [Microsoft Edge WebView2](https://developer.microsoft.com/microsoft-edge/webview2/)
- Terms and notices: [Microsoft software license terms](https://www.microsoft.com/en-us/legal/terms-of-use)

The NuGet package supplies the managed WebView2 integration used by the launcher.
The target Windows machine must have a compatible Evergreen WebView2 Runtime
installed; the release package does not silently download or modify that runtime.
The shell keeps Studio loopback navigation inside WebView2 while delegating external
URLs to the system browser. Microphone permission, file chooser, and download
behavior are part of the native-shell verification contract.

## Drama 3 / speech.cpp optional local runtime

Irodori Studio does not vendor Drama 3 weights, voice files, `speech.cpp`, or its
patches. A user may install them into a separate local runtime/cache and point the
Studio configuration at that runtime. The three supported Studio model IDs and their
process, protocol, cache and license boundaries are documented in
[`docs/DRAMA3.md`](docs/DRAMA3.md). No model file larger than the repository's release
budget (3 GiB) is committed here.

### Model and codec materials

- Base materials: [Fish Audio Drama 3](https://huggingface.co/fishaudio/drama-3), including
  the 44.1 kHz Fish DAC codec, under the [Fish Audio Community License 1.0](https://huggingface.co/fishaudio/drama-3/blob/main/LICENSE).
- Japanese fine-tune: [Aratako/Drama-3-Japanese](https://huggingface.co/Aratako/Drama-3-Japanese),
  pinned for this review at revision `e3762febfc794eaa1d08ee9931215365f92968a8`; its
  `TAG_LIST.md` is the source of the Japanese expressive/stage tag reference.
- GGUF distribution used by the integration: [StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/tree/cca4c0d8cfab67a2bccbb634d52e544199ac5108),
  pinned at revision `cca4c0d8cfab67a2bccbb634d52e544199ac5108`. Keep its
  [`LICENSE`](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/blob/cca4c0d8cfab67a2bccbb634d52e544199ac5108/LICENSE)
  and [`NOTICE`](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/blob/cca4c0d8cfab67a2bccbb634d52e544199ac5108/NOTICE)
  with any local runtime copy. The distribution identifies its model/codec materials as
  Fish Audio Community License 1.0 derivatives and requires the attribution `Built with Fish Audio.`

The StudioYebisu NOTICE describes conversion to speech.cpp layout 1, hybrid Q4_K/Q5_K
quantization, and the small IQ3_XXS variant. Its calibration provenance names JSUT
(non-commercial research/personal use) and JVNV via
[`litagin/jvnv_corpus_v1_no_nv`](https://huggingface.co/datasets/litagin/jvnv_corpus_v1_no_nv)
(CC BY-SA 4.0); no corpus audio is redistributed by this repository.

### Runtime source and patch materials

- [nyosegawa/speech.cpp v0.11.2](https://github.com/nyosegawa/speech.cpp/releases/tag/v0.11.2)
  is MIT-licensed. The worker protocol reference is the upstream
  [`docs/worker.md`](https://raw.githubusercontent.com/nyosegawa/speech.cpp/v0.11.2/docs/worker.md).
- The Drama 3 small compatibility/optimization patches are distributed by the model
  release with [`LICENSE-SPEECH-CPP`](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/blob/cca4c0d8cfab67a2bccbb634d52e544199ac5108/LICENSE-SPEECH-CPP)
  (MIT, Copyright 2026 Sakasegawa) for the base speech.cpp modifications. The NOTICE
  separately identifies the `expected_frames()` pause-control adaptation from
  [`pentacoxian-dev/drama3-small-GGUF`](https://huggingface.co/pentacoxian-dev/drama3-small-GGUF),
  derived from Apache-2.0 `audio.cpp` work by ShugoAI LLC; do not attribute that portion
  to the Sakasegawa MIT notice.

Fish Audio's license text includes research/non-commercial permission, conditional
community commercial terms, a separate agreement requirement for Hosted Services, the
`Built with Fish Audio` attribution, and consent/safety restrictions for voice imitation.
The intended scope of this Studio deliverable is local personal, non-commercial research,
evaluation and testing. This is a delivery boundary for this task, not a replacement for
the Fish Audio Community License or the pinned NOTICE. The repository does not publish or
host Drama 3 weights, derivative models, runtime patches or voice cache, expose a LAN/API
service, or provide a third-party voice-cloning service. Any future commercial, hosted or
third-party distribution use requires a fresh review of the upstream license, attribution,
applicable law and permission to use reference voices.

## Irodori-TTS v5 tag dictionary

- Source: [Aratako/Irodori-TTS, docs/tags.csv](https://github.com/Aratako/Irodori-TTS/blob/2cb61fbec0594815809cb59ed01487b1c7157060/docs/tags.csv).
- 17,425 descriptions and their original frequency tiers are retained in JSON.
- MIT license: [studio_backend/irodori_tags_LICENSE](studio_backend/irodori_tags_LICENSE). The inference runtime and model weights are installed separately; no weights or voice recordings are bundled.

## Irodori v5 tag translations

The Japanese descriptions in `studio_backend/irodori_tags_ja.json` were generated
using [CyberAgent CAT-Translate-1.4b](https://huggingface.co/cyberagent/CAT-Translate-1.4b)
at revision `254120945fd9a61278ac2171ab07c831d56838fa` (MIT License), followed by
automated cleanup and selected manual corrections. The translations are machine
generated and can contain errors; the official English tags and frequency tiers
remain in the separate upstream dictionary. Model weights are not included.

### v0.5.1 Japanese tag glossary revision

The existing Japanese machine-translated dictionary is corrected with a curated speech-direction glossary and deterministic compound-phrase normalization (scripts/normalize_tag_translations.py). Official English tags and tiers remain unchanged. No claim of complete human proofreading is made.
