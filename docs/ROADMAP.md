# Implementation status and roadmap

この文書は、現行コードと自動テストから確認できる実装状況をまとめます。将来候補は製品仕様ではなく、実装時に改めて優先度とUXを判断するバックログです。

## 現在のワークスペース

Irodori Studioには4つのトップレベルワークスペースがあります。

| ワークスペース | 実装 | 主なコード |
| --- | --- | --- |
| 台本制作 | プロジェクト、行・テイク・ボイス管理、連続再生、制作パッケージ書き出し | `src/App.jsx`、`src/project-state.js`、`studio_backend/project_store.py`、`studio_backend/exporter.py` |
| 配信 | FIFO生成、自動再生、中断、履歴、台本制作と共通の音量・出力先・ボイス | `src/App.jsx`、`studio_backend/engine.py` |
| 録音 | 3段階コーパス、録音・確認・採用、名前付きデータセット | `src/features/recorder/`、`studio_backend/recording_datasets.py` |
| 長尺音声前処理 | 複数音声、窓分割、VAD、日本語ASR、自動QC・採用、永続ジョブ | `studio_backend/audio_import.py`、`studio_backend/audio_import_jobs.py` |
| 学習 | Speaker Inversion、LoRA、固定データセットスナップショット、進捗・停止・再開・履歴、モデル管理 | `src/features/training/`、`studio_backend/dataset_preprocessing.py`、`studio_backend/training_jobs.py` |
| Drama 3（任意） | speech.cpp常駐サービスのloopback client、manifest v1、3 variant catalog、cancel/unload境界 | `studio_backend/drama3_service.py`、[`docs/DRAMA3.md`](DRAMA3.md) |

共有機能として、`workspace/voices/profiles.json`を正本にするボイスライブラリと、同じ常駐モデル・FIFOキューを利用するVOICEVOX互換APIがあります。

Drama 3はこの共有Irodori engineとは別の任意runtimeですが、公開されたDrama 3 profileはReader/VOICEVOXを含む共有profile synthesisから現在のengineへ送れます。既定endpointは`127.0.0.1:18767`で、Common app `41_AoiTalk`とStudio `75`が一つのresident serviceを共有します。3つのspeech.cpp GGUF variants（small、full Q4_K、full Q5_K）を利用し、runtime rootとmanifest v1は端末ごとのignored設定で指定します。GGUF、voice cache、machine-specific pathはリポジトリへ追加しません。

## 実装済みの境界

- Studioは外部Irodori-TTSの推論・前処理・学習コードを呼び出し、リポジトリ内へ複製しません。
- マイク録音と長尺音声からの分割結果は、48 kHz・モノラル・PCM 16-bit WAVとして名前に対応した`workspace/recordings/<dataset-name>/wavs/`へ統一します。原本は`raw/`へ保持し、lossless FLACは前処理ジョブ内の一時形式としてWAV確定後に削除します。
- マイク録音と長尺音声の確定時に、RAWを維持したまま方式共通の形式統一・前後無音調整・-16 LUFS正規化を行います。版、入出力ハッシュ、処理結果を録音ごとに記録します。
- 学習は採用済みの共通加工済みWAVを検証してジョブ領域へ固定し、無音調整や音量正規化を再適用しません。モデル固有のlatentだけを学習ジョブで作ります。
- 中断した学習は同じジョブから再開し、既定では検証済み成果物をスキップします。全上書き再実行は明示時だけ行い、原本と録音データセットは対象外です。
- 長尺音声前処理はデータセット単位の履歴で管理し、失敗・中断・停止後は保存済み候補を再利用して再開できます。履歴だけを削除しても、確定済みWAVとRAW原本は保持します。
- 学習中はステップ数と、現在の実行速度から算出した残り時間／全体時間の目安を表示します。
- CUDAのSpeaker InversionとLoRAは開始前に方式・精度別の推奨VRAMを確認し、下回る場合だけ明示的な続行確認を行います。
- 学習と長尺音声前処理の停止は子プロセスを含む実行単位全体を終了し、GPU／VRAMを含む計算資源を解放します。
- Speaker InversionとLoRAの成果物はStudio管理ディレクトリと`studio-model.json`へ保存し、ボイスライブラリから選択できます。
- 台本制作と配信は同じブラウザー内再生音量・出力先設定を共有します。
- プロジェクト、録音データセット、ボイス、学習済みモデルは、それぞれ安定したIDまたは保存上の参照関係を維持して管理します。
- Drama 3の`reference_wavs`は正確なtranscriptを必須にし、既存のmanaged`.voice.gguf`には外部transcriptを再入力しません。参照bytes・transcript・speaker・codec hashでcacheし、bare WAVやExternal checkout、RAW、学習snapshotを変更しません。
- Drama 3 model-cardのRTFx/VRAM/品質はupstream measurementsとして扱い、このcheckoutのWindows実機で測定した値とは主張しません。2026-11-25にはsmall IQ3_XXSのCPU HTTPプロトコル/WAV/cache/unload receiptを確認しましたが、比較可能なspeed/quality benchmark、small CUDA HTTP、Q4_K/Q5_K実重みは未測定です。

## 今後の実装候補

### 優先度が高い検証・運用

1. 実環境で完走・台本利用まで確認済みのSpeaker Inversionを回帰試験化し、LoRAも同じ実リポジトリ境界で完走確認する。
2. モデル、codec、キュー、生成段階別時間、直近エラーを確認できる、通常時は閉じた診断パネルを追加する。
3. `server.py`をアプリファクトリー／lifespan構成にし、外部Irodori-TTSをロードせずStudio APIの主要リソース操作を統合テストできるようにする。
4. D&D、モーダル、音声許可、録音IndexedDB移行を、実ブラウザーの統合テストで検証する。
5. Drama 3の実runtimeでmanifest、worker protocol、3 variantのdevice flags、voice transcript/hash cache、44.1 kHz WAV、cancel/unloadとCommon app `41_AoiTalk` / Studio `75`からのresident service共有をWindows回帰試験化する。upstream benchmarkはlocal測定の代用にしない。

### 録音・学習

1. 無音、極端な音量、短すぎる録音、文字との不一致候補だけをより精度よく集めるデータセット検証キュー。
2. 学習チェックポイントの比較試聴と、選択した成果物からボイスを作成する操作。

### 前提機能が整うまで保留

- AICAなどをVoice Design音声で一括合成し、Speaker InversionまたはLoRAへ固定する合成コーパス生成。これは実在話者の再現品質向上には使用せず、非実在のVoice Design音声を蒸留・永続化する機能としてのみ検討します。現在はVoice Designと候補を試聴・選別する制作フローがStudioにないため、単独では実装しません。調査結果と採用条件は`DESIGN.md`の「合成音声から作る学習データの適用範囲」を正本とします。

### 制作・外部連携

1. 動画尺へ厳密に合わせる必要がある場合だけ使う、行単位の目標秒数。
2. CFG時間範囲、Rescale、Speaker KV layersなど、現行ペイロードには存在するがUIに露出していない研究者向け設定。
3. 実クライアント需要を確認した上でのVOICEVOX `/multi_synthesis`などの追加互換経路。

### 保守性と堅牢性

1. 約1,900行の`src/App.jsx`を、共有状態の所有者を維持しながらScript、Live、Voice Libraryの機能単位へ段階的に分割する。
2. トップレベルワークスペースを遅延ロードし、本番バンドルの500 kB超警告を解消する。
3. 完了した合成ジョブへ保持件数または有効期限を設け、長時間稼働時のメモリ増加を防ぐ。
4. 録音WAVをRIFFシグネチャだけでなく実デコードで検証し、WAV、`dataset.json`、`dataset.jsonl`の更新を失敗時にロールバックできるようにする。
5. 制作書き出しとVOICEVOX後処理のリサンプリングを、必要に応じて線形補間より高品質な方式へ切り替え可能にする。

## リファクタリング方針

機能分割そのものを目的にしません。複数ワークスペースで同じ保存、確認、選択、並び替え、状態表示を再利用できる場合だけ共通化します。現在、録音と学習は`src/features/`へ分離済みで、台本制作と配信は共有する再生・プロジェクト・ボイス状態が多いため`src/App.jsx`にあります。将来分割する場合も、この共有状態の所有者を先に定義します。

## TK reference semantic-port status

今回のTK v0.3.1レビューからは、Reader（Bearer認証・resident Engine adapter・
Offscreen継続再生）、読み注釈（日付・時刻・分数・助数詞・同形異音）、およびTXT/
Markdownのpreview importを実装済み候補へ移しました。詳細なcursorと採否は
[`docs/UPSTREAM_SYNC.md`](UPSTREAM_SYNC.md)を参照してください。

以下は依存・ライセンス・既存契約の調査が終わるまで保留です。

- DOCX/PDF import（lazy parser、bundleサイズ、license確認後）
- MP3/Opus export（明示的な外部FFmpeg/encoder policyとrelease allowlist確認後）
- Speaker metadata/rename/delete、2〜3 embedding blend
- vocal separation、slice review/anomaly、Whisper CER
- TK training pipelineの置換（DIVAのsoundfile runner、RAW→canonical境界、cancel/resumeを維持するため実施しない）
