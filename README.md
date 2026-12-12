# Irodori Studio

DIVA fork of [godmt/irodori-studio](https://github.com/godmt/irodori-studio). Windows向け公開配布版です。

**[Windows版ダウンロード（Releases）](https://github.com/ttttdiva/Irodori_Studio_diva/releases/latest)** — ZIPを展開し、同梱の `IrodoriStudio.exe` を起動してください。EXE単体では動作しません。

キーボードで操作できる台詞エディター、Irodori-TTS v5 Small、ボイス別のCaptionプリセット、公式演技タグとAIタグ付与に対応します。モデル・個人のボイス・設定・APIキーは配布物に含まれません。

**Canonical sync upstream:** [godmt/irodori-studio](https://github.com/godmt/irodori-studio)  
**Historical reference:** [TK-design336/irodori-studio](https://github.com/TK-design336/irodori-studio) (`tk-reference` remote)

Upstream integration policy and per-commit decisions: [`docs/UPSTREAM_SYNC.md`](docs/UPSTREAM_SYNC.md).

## Upstream sync (developers)

```powershell
git fetch upstream
git log d9a6c1d..upstream/main --oneline
# Replace d9a6c1d with the cursor in docs/UPSTREAM_SYNC.md after each sync.
# Semantic port — do not blind-merge. See docs/UPSTREAM_SYNC.md
```

Remotes: `origin` → `ttttdiva/Irodori_Studio_diva`, `upstream` → `godmt/irodori-studio`, `tk-reference` → `TK-design336/irodori-studio`.

Irodori Studioは、**Managed**（Studio が Irodori-TTS を `%LOCALAPPDATA%` 配下へインストール・更新）または **External**（ユーザーが配置した既存 checkout を参照）のいずれかで Irodori-TTS を利用する、Windows向けのローカルデスクトップアプリです。`IrodoriStudio.exe` はネイティブWebView2ウィンドウを開き、生成、ボイス、学習、ライブ読み上げ、動画素材の書き出し、VOICEVOX互換APIを一つのローカルランタイムへまとめます。

画面全体の意匠、操作語彙、リソース管理、文字サイズ、アイコン、アクセシビリティの基準は[DESIGN.md](DESIGN.md)にまとめています。新しいタブや操作UIはこの共通ポリシーへ揃えます。

Studioは **Managed**（Studio が `%LOCALAPPDATA%` 配下で lifecycle 管理）または **External**（ユーザーが配置した Irodori-TTS を参照のみ）のいずれかで Irodori-TTS を利用します。初回は Managed インストール UI からセットアップできます。External を使う場合は `setup-studio.ps1` でパスを指定してください。Gradioサーバーや別のIrodori APIサーバーを先に起動する必要はありません。

## Windowsデスクトップ起動

### 通常利用（推奨）

WindowsリリースZIPを展開したら、`IrodoriStudio.exe` をダブルクリックします。EXEはシステムブラウザーを開かず、同梱の `start-studio.ps1 -NoOpen` を子プロセスとして起動します。スクリプトが FastAPI、Irodori-TTSランタイム、VOICEVOX互換APIを起動し、Studio APIがloopbackでlistenすると、EXE内のWebView2へ `http://127.0.0.1:<port>/` を表示します。初回セットアップや依存関係の同期中は、同じネイティブウィンドウに起動中の状態を表示します。ウィンドウを閉じると、Studioが起動したPowerShell、Python、VOICEVOXの子プロセスツリーも終了します。

```text
IrodoriStudio.exe
  ├─ start-studio.ps1 -NoOpen
  │    ├─ FastAPI / server.py
  │    ├─ Irodori-TTS runtime
  │    └─ VOICEVOX互換API
  └─ WebView2
       └─ http://127.0.0.1:<port>/
```

### 開発・診断

`start-studio.ps1` を直接実行した場合は、既存のブラウザー表示動作を利用できます。HTTPログ、Viteの開発サーバー、APIを調べるときだけこの経路を使ってください。`-NoOpen` を付けた直接起動はブラウザーを開かず、別のブラウザーやWebView2からloopback URLへ接続できます。通常利用の入口をスクリプトへ戻す必要はありません。

ネイティブシェルにはMicrosoft Edge WebView2 Runtimeが必要です。Windows 10/11にRuntimeがない場合は、[公式WebView2ダウンロードページ](https://developer.microsoft.com/microsoft-edge/webview2/)からEvergreen Runtimeをインストールしてください。WebView2が初期化できない場合は、システムブラウザーへフォールバックせず、ネイティブエラーを表示します。

## 現在の機能

- 複数行の台本編集、複製、削除、ドラッグ並び替え
- ローカルプロジェクトの作成・保存・切り替え・名前変更・削除
- 行ごとに最大4テイクを保持し、採用テイクを切り替え
- 1行の最大4テイクを順次候補生成（seed違い）し、既存のtake永続化へ統合
- 話速、生成ステップ、Text/Speaker/Caption CFG、seed、詳細生成設定
- v4の公式45種の演技記号、v5の公式演技タグ17,425件と事前生成した日本語訳、ボイス別Captionプリセット
- Speaker Inversion、複数参照音声、参照なし、LoRAをボイスとして保存
- 指定行からの連続生成・再生
- ライブ読み上げのFIFOキュー、自動再生、停止、再生音量、OBS向け音声出力デバイス選択
- 生成・ライブ読み上げ・VOICEVOX互換APIに共通する長文の自動分割生成と、一つの音声への自動連結
- Irodori Starter 120／AICA Character Core 200／AICA Full 500の段階切り換え、波形・音量確認、試聴、採用、録り直し、進捗管理
- 名前付き学習データセットの作成・選択・名前変更・削除と、学習用メタデータの自動保存
- 学習ワークスペースから複数の長尺音声を選択し、一定量ずつ分割・文字起こし・自動採用して学習データセットへ追加する前処理
- 学習データセットからのSpeaker Inversion／LoRA学習、進捗・停止・再開・履歴管理、学習済みモデルの名前変更・削除
- VOICEVOX互換APIと永続するSpeaker/Style ID
- 行別WAV、master WAV、SRT、VTT、CSV、JSON、FFmpeg concat listのZIP書き出し
- 読み注釈（数字・助数詞・日付・時刻・分数・同形異音）の候補確認と合成時だけの読み適用
- TXT / Markdownのプレビュー付き台本一括追加
- `chrome-extension/` のIrodori Studio Reader（本文抽出、青空文庫ruby、次話、後で読む、highlight、先行合成、サイドパネル終了後の継続再生）
- 任意のDrama 3ローカル連携（speech.cppのsmall / full Q4_K / full Q5_K、常駐loopbackサービス）。Irodori-TTS、学習、Reader、VOICEVOX互換APIとは別の生成エンジンです。導入条件とライセンスは[`docs/DRAMA3.md`](docs/DRAMA3.md)を参照してください。

## 画面の構成

ヘッダーから制作と管理の各画面を切り替えられます。

| 画面 | 役割 |
| --- | --- |
| **生成** | ボイス一覧、台詞エディター、選択した台詞の設定を3ペインで扱う |
| **演技タグ** | Irodori v5公式タグを検索し、コピーまたは台詞へ挿入する |
| **ボイス** | ベースモデルへ与える話者・声質の設定。参照音声、Speaker Inversion、学習済みボイス、LoRAを管理する |
| **学習** | 学習データの準備、任意の内容確認、Speaker Inversion／LoRAの実行、履歴と成果物を管理する |

`ライブ読み上げ` は主要ナビゲーションとは分けた補助アクションです。低遅延のFIFO読み上げ、再生履歴、出力先の選択を提供します。「録音」は独立したトップレベル画面ではなく、`学習 → 学習データを用意する → コーパス録音` から開きます。

### Chrome Reader（任意の外部クライアント）

ReaderはStudioの常駐モデルを共有し、専用のloopback-only `/reader-api/v1` だけを
Bearer認証で利用します。通常の `/api` は拡張機能へ公開しません。開発者モードで
`chrome-extension/` を読み込み、Studioの **設定 → Chrome Reader接続 → トークンを
再生成** で表示した値を拡張機能の設定へコピーしてください。初回以降の再生成では
現在のトークン入力が必要です。接続を許可する拡張機能
Originは、起動前に `IRODORI_READER_EXTENSION_ORIGINS` へ完全一致で設定します
（例: `chrome-extension://abcdefghijklmnopabcdefghijklmnop`）。ページ本文の権限は
Readerの「このページを読み上げる」操作時にだけ求められます。

Readerの外部音声はPCM WAVのみです。MP3/Opus、DOCX/PDF import、speaker blend、
vocal separation、slice/QC、Whisper CER、TK側training pipelineは、DIVAのrelease
packaging・Voice Profile・RAW/canonical/training契約を優先して今回の機能対象外です。

## 入手方法

通常利用では、[Releases](https://github.com/ttttdiva/Irodori_Studio_diva/releases)に添付される`irodori-studio-vX.Y.Z-windows.zip`を使用してください。ビルド済みSPAを同梱しているため、Node.jsは不要です。GitHubが自動生成する`Source code (zip)`と`Source code (tar.gz)`は、開発文書、テスト、フロントエンドソースを含む開発者向けのソースアーカイブです。

Windowsパッケージと同じ場所にある`.sha256`ファイルで、ダウンロードしたZIPのSHA-256を確認できます。

## 必要なもの

- Windows 10/11
- PowerShell 5.1以降
- Microsoft Edge WebView2 Runtime（`IrodoriStudio.exe` のネイティブシェル用）
- [uv](https://docs.astral.sh/uv/)
- Managed 初回セットアップ時は **Git**（公式 Irodori-TTS リポジトリの clone 用）
- External 利用時は、あらかじめ配置した Irodori-TTS checkout
- 対応GPU、またはCPU実行環境

ソースアーカイブから起動・開発する場合は Node.js 20以降と Git も必要です。Windows リリース ZIP はビルド済みフロントエンドを同梱するため Node.js は不要です。

推奨配置例（External の場合。Managed では Irodori-TTS を隣接配置する必要はありません）:

```text
<workspace-root>\
├─ Irodori-TTS\       # External 用の手動配置
└─ irodori-studio\    # このリポジトリ
```

## 最短セットアップ

### Managed（Irodori-TTS 未導入の PC）

リリース ZIP またはソースを展開し、通常利用は `IrodoriStudio.exe` から起動します。

```powershell
$studioPath = "<path-to-irodori-studio>" # replace locally; do not commit a machine path
Set-Location $studioPath
.\IrodoriStudio.exe
```

初回はネイティブウィンドウの **設定** から Backend mode を **Managed** にし **Install Backend** を実行します。完了後に Studio を再起動してください。WebView2を開かずにセットアップだけを行う場合は、開発・診断用に `.\start-studio.ps1 -SetupOnly` を直接実行できます。

### External（既存の Irodori-TTS を使う）

初回だけパスを指定します。

```powershell
$studioPath = "<path-to-irodori-studio>" # replace locally; do not commit a machine path
$irodoriPath = "<path-to-Irodori-TTS>" # replace locally; do not commit a machine path
Set-Location $studioPath
.\setup-studio.ps1 -IrodoriPath $irodoriPath
```

以後は次だけで起動できます。

```powershell
.\IrodoriStudio.exe
```

External で未設定の場合は、ネイティブ設定画面からパスを **Validate** → **Apply** してください。`start-studio.ps1` または `start-studio.cmd` の直接起動は、ブラウザーを使う開発・診断経路です。

起動スクリプトは次をまとめて行います。

1. 保存済みのIrodori-TTSパスを検証
2. 必要ならIrodori-TTSのuv環境を作成
3. Windowsパッケージでは同梱SPAを使用し、ソース版では依存定義の変更を検知して必要なNode・Python依存を同期し、SPAをビルド
4. Studio APIを通常 `127.0.0.1:8765` で起動（EXE起動時にポート使用中なら `18765` 以降の空きポートを自動選択。明示指定した `-Port` は変更しません）
5. Irodoriモデルを同じPythonプロセスへバックグラウンドロード
6. VOICEVOX互換APIを`127.0.0.1:50021`で起動
7. `IrodoriStudio.exe` のWebView2へStudioを表示（`start-studio.ps1` の直接起動時だけ既定のブラウザーを開く）

設定は`.studio/config.json`へ保存され、Gitには含まれません。

## 更新方法

### Gitで取得したソース版

Studioを停止してから、Studioのフォルダーで次を実行します。

```powershell
.\update-studio.ps1
.\start-studio.ps1
```

PowerShellを開かず、`update-studio.cmd`をダブルクリックしても更新できます。結果を確認できるよう、完了または失敗後もキーを押すまでウィンドウを閉じません。更新が完了したら`start-studio.cmd`で起動します。

`update-studio`は未コミットの変更がないことを確認してから`git pull --ff-only`を実行し、続けて更新後の準備だけを行います。`package-lock.json`とStudio用Python依存の定義を前回準備時の記録と比較し、変更がある場合だけ`npm ci`、Python依存の更新、SPAの再ビルドを自動実行します。したがって通常の更新では、手作業で`npm install`や`uv pip install`を実行する必要はありません。未コミットのファイルがある場合は、ユーザーの編集を上書きしないよう更新を中止します。

同じ処理を手動で行う場合は次の2コマンドです。

```powershell
git pull --ff-only
.\start-studio.ps1 -SetupOnly
```

依存環境が壊れた場合や、Irodori-TTS側も更新した場合は、一度だけ完全同期します。保存済みのIrodori-TTSパスとbackend設定が使われるため、通常は引数を再指定する必要はありません。

```powershell
.\update-studio.ps1 -ForceSync
.\start-studio.ps1
```

`-ForceSync`は、更新取得後にIrodori-TTSのuv環境、Studio用Python依存、ソース版のNode依存をすべて同期し直します。ユーザーの台本、録音、学習データ、モデルが入る`workspace/`と、保存済み設定が入る`.studio/`は削除しません。

### Windowsリリースパッケージ

リリースZIP版はGitリポジトリではないため、`git pull`せず、ソース版専用の`update-studio`も同梱しません。Studioを停止し、新しいReleaseの`irodori-studio-vX.Y.Z-windows.zip`を新しいフォルダーへ展開したうえで、以前のフォルダーから`workspace/`と`.studio/`を移します。Irodori-TTS本体、モデル、学習成果物は外部リポジトリにあるため移動不要です。移行後は`.\start-studio.ps1 -SetupOnly`を一度実行してから起動します。

## PyTorch backend

| 値 | 用途 |
| --- | --- |
| `cu128` | NVIDIA GPU、CUDA 12.8（Windows 既定） |
| `cpu` | CPU（Windows でも利用可） |

Windows では `cpu` と `cu128` のみサポートします。Linux 等では `xpu` / `rocm` も CLI・API で選択できます。

通常は`-TorchBackend`を指定する必要はありません。判定順は、明示した`-TorchBackend`、Irodori-TTSの既存`.venv`、保存済みStudio設定、検出したハードウェアです。既存環境では`torch`の`+cu128`、`+cpu`、`+xpu`、`+rocm`などのbuild suffixを優先し、suffixがない場合はTorch runtimeのCUDA・HIP・XPU情報を確認します。初回で`.venv`がまだない場合は、NVIDIA GPUを検出すれば`cu128`、それ以外は`cpu`を選びます。

既存環境と異なるbackendへ意図的に切り替える場合だけ明示します。

環境を作り直す、または依存関係を同期し直す場合は`-ForceSync`を付けます。

```powershell
$irodoriPath = "<path-to-Irodori-TTS>" # replace locally; do not commit a machine path
.\setup-studio.ps1 -IrodoriPath $irodoriPath -TorchBackend cu128 -ForceSync
```

Irodori-TTSの保存場所だけを変更する場合は次のどちらかを使います。

```powershell
.\start-studio.ps1 -Configure
.\start-studio.ps1 -IrodoriPath $irodoriPath
```

環境変数`IRODORI_TTS_PATH`でも指定できます。優先順位は、コマンドライン、環境変数、保存設定、隣接する`Irodori-TTS`フォルダーの順です。これはIrodori-TTS **checkout** の場所であり、モデルcacheの場所とは別です。

モデルcacheは設定画面の **Hugging Face cache root** に任意で指定できます。指定したrootの`hub/`を公式Hugging Face Hub cacheとして使い、空欄なら既存の`HF_HOME` / `HF_HUB_CACHE`またはHugging Face既定値をそのまま使います。保存後はStudioを再起動してください。バックエンドcheckout、`workspace/models/`の学習成果物、Voice Profile資産はこの設定では移動しません。

## 起動オプション

`IrodoriStudio.exe` は次の `start-studio.ps1` オプションをそのまま転送し、通常起動時だけ `-NoOpen` を追加します。ユーザーが `-NoOpen` を指定済みでも重複しません。`-Port` を指定した場合、WebView2の接続先も同じポートになります。

```powershell
# EXEが内部的に付けるオプション。スクリプトを直接起動する場合はブラウザーを開かない
.\start-studio.ps1 -NoOpen

# Irodori-TTSの場所を指定／設定画面を開く
.\IrodoriStudio.exe -IrodoriPath $irodoriPath
.\IrodoriStudio.exe -Configure

# backendを明示し、依存環境を完全同期する（必要な場合だけ）
.\IrodoriStudio.exe -TorchBackend cu128 -ForceSync

# 初回セットアップだけを実行（WebView2は開かない）
.\IrodoriStudio.exe -SetupOnly

# モデルの自動ロードを行わず、画面から選択する
.\IrodoriStudio.exe -NoAutoloadModel

# VOICEVOX互換APIを起動しない
.\IrodoriStudio.exe -NoVoicevoxApi

# ポートを変更
.\IrodoriStudio.exe -Port 8876 -VoicevoxPort 50031

# HTTPリクエスト調査用のアクセスログを表示
.\IrodoriStudio.exe -AccessLog
```

画面が定期取得する正常なHTTPリクエストは、重要な学習・エラーログを埋もれさせないよう既定では表示しません。警告、エラー、Studioの処理ログは引き続き表示されます。HTTP通信自体を調査するときだけ`-AccessLog`を指定してください。

既定モデルは外部Irodori-TTSリポジトリの`models/Irodori-TTS-v4.1-Small/model.safetensors`を優先します。ローカルモデルがない場合は`Aratako/Irodori-TTS-v4.1-Small`を公式Hugging Face cacheから使用します。設定済みのHugging Face cacheに公式モデルがあれば、モデル一覧でキャッシュ済みとして表示します。モデル一覧には、追加の選択肢として`phasefield-audio/Irodori-TTS-v4.1-Anime`も表示されます。これはphasefield-audio提供のコミュニティモデルで、Irodori-TTS公式upstreamモデルではありません。選択時はルートのフル精度`model.safetensors`（約3.06 GB）と`tokenizer/`（約6.72 MB）を既存のHugging Face cacheへ取得し、量子化サブディレクトリは対象にしません。Speaker InversionとLoRAの候補は、active backendの`outputs/`から検出してStudioの学習済みモデルとして扱います。参照音声は任意のユーザーフォルダーから選べますが、ボイスへ保存するとStudio管理領域へコピーされ、外部パスへ永続依存しません。

### v4 Large と量子化モデル

2026-10-02時点の公式Largeは **Irodori-TTS-v4-Large** です。v4.1はSmall系の名称で、`v4.1-Large`という未確認のリポジトリ名は使用しません。フル精度に加え、公式Large量子化版のINT8 Weight-only / Dynamic、INT4 Weight-only、FP8 Weight-only / Dynamicをモデル一覧から選択できます。

- 量子化モデルはModel precisionを`bf16`にします。INT4はCUDA Compute Capability 8.0以上、FP8は8.9以上が必要です。INT8を含め、公式の量子化ランタイム検証はNVIDIA CUDA環境です。CPU・ROCm・XPU・Apple MPSでの動作を保証しません。
- 配布チェックポイント容量は必要VRAMと異なります。参照音声長、codecの配置、精度などでも消費量が変わります。モデル切替では旧モデルを解放してから新モデルを確保します。切替が失敗した場合はモデル未ロードとなり、前のモデルを再選択できます。
- LargeはT5Gemma 2テキストエンコーダを使います。古いIrodori-TTS環境では、Managedは設定画面のバックエンド更新、Externalは明示的なsetupで対応する公式runtimeと依存関係を準備してください。StudioはExternal checkoutを暗黙に変更しません。
- LargeにはGemma利用規約とモデル提供者の倫理的制限が適用されます。利用前に[公式モデルカード](https://huggingface.co/Aratako/Irodori-TTS-v4-Large)と[量子化版の要件](https://huggingface.co/Aratako/Irodori-TTS-v4-Large-Quantized)を確認してください。

**読み上げ対応とStudio内学習対応は別です。** Studioのガイド付きSpeaker Inversion / LoRA学習は、公式v4-Small用テンプレートに対応するv4 / v4.1 Smallフル精度ベースに限定します。Large、量子化、MeanFlow、v2/v3、構成未確認のチェックポイントは開始・再開前に拒否し、読み上げモデルや既存成果物を保持します。ローカルsafetensorsはファイル名ではなくメタデータで構成を検証します。既存カタログのAnimeフル精度モデルもSmall派生として使用できます。カスタムHubモデルは、既存HFキャッシュのsafetensorsヘッダーから互換Smallを確認できる場合に利用・再開でき、事前確認のためのダウンロードは行いません。`.pt`など安全に構成確認できない場合は、履歴・成果物を変更せず具体的なエラーを表示します。推論用にLargeを保存していても、学習の既定はSmallです。Small用LoRAをLargeへ適用するなど、アダプターの保存済み構成と不一致が分かる組合せも推論前に拒否します。

この互換性確認はCPU上のプロトコル・回帰テストです。Large実重みでの推論、音質、実機VRAM、Windows WebView2の動作を確認済みとするものではありません。


## Irodori-TTSとの関係

Studioは Irodori-TTS をリポジトリ内へ vendor しません。**Managed** では `%LOCALAPPDATA%\Irodori Studio\backends\Irodori-TTS` を Studio が lifecycle 管理します。**External** ではユーザー配置の checkout を参照し、Studio はそのソースを変更しません（セットアップスクリプトとユーザー明示操作を除く）。

起動時に active backend を Python import path へ追加し、その backend が選択した Python で Studio サーバーを実行します。External は選択した checkout 自身の `.venv` を使います。Managed は、検証済みの app-owned runtime activation marker がない間、既存 checkout の `.venv` を使います。候補 runtime の準備状態は [Managed Python migration preparation](docs/MANAGED_PYTHON_MIGRATION.md) に記録しています。

```text
IrodoriStudio.exe（native Windows shell）
   ├─ start-studio.ps1 -NoOpen
   │    ├─ FastAPI / Studio API :8765
   │    │      └─ Irodori-TTS inference runtime（モデル常駐）
   │    └─ VOICEVOX互換API :50021
   │           └─ 同じ生成キューとモデルを共有
    ├─ Drama 3 service :18767（任意・Common app 41_AoiTalk と共有）
    │      └─ speech.cpp resident worker/model（Irodoriとは同時常駐しない）
   └─ Microsoft Edge WebView2
        └─ http://127.0.0.1:<port>/
```

`start-studio.ps1` を直接実行した場合だけ、同じloopback APIをシステムブラウザーで表示できます。EXEの通常経路にはブラウザー起動のフォールバックを持たせません。

これにより PyTorch/CUDA 環境を二重作成せず、選択した backend profile をそのまま利用します。Managed の Python 3.11.17 候補は構築・検証済みで、明示有効化まで現行 Python 3.10.11 環境が使われます。`workspace/` 内の台本・録音・学習データと、ユーザーのモデルファイルは Studio が移動しません。初回セットアップ時には現在選択中の backend 環境へ FastAPI 等の Studio 依存が不足している場合だけ追加します。

### 任意のDrama 3ローカルサービス

Drama 3はIrodori-TTS checkoutへvendorせず、別の`speech.cpp` runtimeを利用する追加の生成経路です。常駐サービスは既定で`http://127.0.0.1:18767`だけにlistenし、CORSを設定しません。Common app `41_AoiTalk`とStudio `75`は同じresident serviceを共有し、アプリごとに重みを二重ロードしません。IrodoriとDrama 3は同時にmodelを常駐させず、engine切替時は旧modelを解放します。利用可能なモデルはsmall IQ3_XXS、full Q4_K、full Q5_Kの3 variantsです。small CUDAはpatched runtimeと`--experts-on-cpu=false`、full variantsはVulkanまたはCPU（Vulkan flags付き）を使います。

runtime root、service script、manifest v1は利用者のignored `.studio/config.json`または環境変数で指定します。READMEやcommitへ実機のdrive/path、GGUF、voice cacheを含めません。Drama 3へ`reference_wavs`を渡す場合は正確なtranscriptを必須にし、既存のmanaged `.voice.gguf`を使う場合は外部transcriptを再入力しません。元WAVやExternal Irodori-TTS checkoutは変更しません。Chrome ReaderとVOICEVOX互換APIも共有Voice Profile/StudioEngineを使い、公開されたDrama 3 profileを現在のengineへ送れます。Irodoriの学習・stable profile ID・Reader/VOICEVOX契約は維持します。2026-11-25のfresh local receiptではsmall CPU HTTP synthesis/cache/unloadが確認済みですが、Q4_K/Q5_K実重みとsmall CUDA HTTP、聴感品質は未検証です。モデルの利用範囲とupstream benchmark／local evidenceの区別は[`docs/DRAMA3.md`](docs/DRAMA3.md)に記録しています。

## 最初の操作

1. WebView2内で音声アクセス確認が表示されたら、OBSなどへ出力先を切り替える場合は許可します。許可しない場合もシステム既定の出力先で利用できます。
2. ヘッダーでベースモデルがロードされるまで待ちます。これは音声生成に使う **ベースモデル** の状態です。自動ロードを無効化した場合はベースモデル選択から指定します。
3. **ボイス** を開き、参照音声、Speaker Inversion、学習済みボイスのいずれかを設定します。参照音声を保存すると、元ファイルは変更・削除せず、`workspace/voices/assets/<profile_id>/references/`へ管理コピーを作ります。変更は共有ライブラリへ自動保存されます。
   登録済みボイスの「サムネイル画像」からPNG/JPEG/WebP（8MB以下）を設定・変更・削除できます。画像はボイスごとの`workspace/voices/assets/<profile_id>/`にコピーされ、登録ボイス一覧と生成画面に表示されます。元画像は変更せず、画像の保存先もGit管理対象外です。
4. **生成** で台詞にフォーカスし、左の一覧または台詞のボイス欄からボイスを割り当てます。右ペインでCaptionと生成条件を設定できます。
5. Ctrl+Enterで選択中の台詞を試聴します。台詞の操作メニューから新しいテイクを作成し、採用するテイクを切り替えます。

## 台詞編集のショートカット

| キー | 操作 |
| --- | --- |
| Enter / Shift+Enter | 次の台詞へ移動（末尾なら追加） / 台詞内で改行 |
| Alt+↑ / Alt+↓ | 前後の台詞へ移動 |
| Ctrl+Enter / Ctrl+Shift+Enter | 台詞を試聴（必要なら生成） / ここから連続再生 |
| Alt+Enter | AIで演技タグを付与 |
| Ctrl+D / Ctrl+S | 台詞を複製 / プロジェクトを保存 |
| Ctrl+K / Esc | コマンドパレット / メニューを閉じる、処理や再生を停止 |
| Ctrl+Z | テキスト編集やAIタグ付与を取り消す |

Captionプリセットは右ペインからボイス単位で登録します。新規台詞にはそのボイスの既定プリセットをコピーします。適用後は台詞ごとに設定を編集でき、プリセットを変更しても適用済みの台詞はそのままです。元の条件に戻すには再適用を選びます。

v5で台詞に `[` または `<` を入力すると頻出度と日本語訳付きの候補が出ます。上下キーで候補を選び、EnterまたはTabで公式英語表記を入力します。演技タグ画面では検索、頻出度・種類の絞り込み、お気に入り、最近使用、コピー、台詞への挿入を利用できます。日本語訳は機械翻訳をもとにしています。

対応するIrodori v4/v4.1またはv5でAI演技付与を使うには、設定でAIの接続先を登録し、生成ヘッダーでプロバイダーとカタログに表示されたモデルを選択します。ローカル推論と OpenAI 互換 API の両方に対応します。送信されるのは台詞、前後の文脈、ボイス名と演技の指示です。外部のプロバイダーを選んだ場合、AI付与を実行したときにこれらのテキストがそのサービスに送られます。

## 学習 > コーパス録音

**学習** の「学習データを用意する」から **コーパス録音** を開きます。録音は一般的なトップレベル機能ではなく、学習用の文章を順番に収録するための学習内モードです。左上のコーパス選択で3段階の収録範囲を切り換えられます。第1段階のIrodori Starter 120 v2は、重複のない120文で日本語の主要なモーラ、外来音、数字、基本感情と20種類のフィラー／相づちを収録します。第2段階はフィラー・笑い・短い応答をさらに拡張するAICA Character Core 200、第3段階はAICA Full 500です。Core 200はFull 500と同じ文章IDと録音を共有するため、第3段階へ進んでも録り直す必要はありません。

初回表示時にブラウザー標準のマイク許可だけを求め、許可後は使用するマイクを選択できます。録音中は別ワークスペースやコーパスの切り換えを無効にし、停止後に波形、録音時間、音量、クリッピングを確認して、試聴・採用・録り直しを行えます。

録音画面では、話者や収録目的ごとに名前を付けた学習データセットを作成・選択・名前変更・削除できます。録音は全段階で共通のルートデータセットとして扱い、48 kHz・モノラル・PCM 16-bit WAVへ変換して`workspace/recordings/<データセット名>/`へ自動保存します。画面で名前を変更するとフォルダ名も変わりますが、学習連携に使う内部IDは維持されます。以前のID名フォルダは起動時にデータセット名へ安全に移行します。Core 200で採用した録音は、同じデータセットのFull 500でもそのまま採用済みとして扱われます。

各データセットには管理情報の`dataset.json`、採用済み音声だけを列挙する学習用`dataset.jsonl`、音声を保持する`wavs/`があり、録音や採用のたびにStudioが更新します。外部サービスへの送信や手動のZIP書き出しは必要ありません。学習ワークスペースは、この一覧と安定したデータセットIDを直接使用します。以前のブラウザー保存録音がある場合は、最初の読み込み時に名前付きデータセットへ安全に移してから元データを消去します。

### 長尺音声の前処理コア

ローカルAPIは、同じ話者の複数のWAV、FLAC、MP3、M4Aなどを1件の前処理ジョブとして受け取れます。音声全体を巨大なWAVへ変換したりメモリへ読み込んだりせず、5分単位の重複窓でデコードし、Silero VADで発話を分け、既定の`faster-whisper large-v3`で日本語を文字起こしします。ASRモデルは初回利用時に取得され、利用可能ならCUDA／float16を、なければCPU／int8を選びます。

短すぎる区間、空の文字起こし、明確に信頼度が不足する区間だけを確認対象とし、それ以外は自動採用します。**学習** の「学習データを用意する」から複数ファイルを選択し、進捗と停止を管理できます。処理後の文字修正・採用・除外は「内容を確認」から任意で行え、全件確認は学習の前提ではありません。選択した元ファイルはデータセットの`raw/imports/`へそのまま複製して以後の再加工元とし、ジョブ内では一時的にlossless FLACを使用します。データセットへ確定するときに48 kHz・モノラル・PCM 16-bit WAVへ変換し、前後だけを180 msの余白で調整して-16 LUFSへ正規化します。文中の間は維持し、管理情報の保存成功後に一時FLACを削除します。原本と出力のハッシュ、時刻範囲、ASR確信度、音量・クリッピング等の監査情報は保持します。同じ元ファイルの同じ区間には安定したIDが付くため、再実行は同じ加工版の有効なWAVを既定でスキップし、明示した場合だけ全上書きします。ジョブ状態とログは`workspace/imports/<job-id>/`へ保存し、全処理が完了してからデータセットへまとめて確定します。失敗・中断・停止したジョブは、同じデータセットの前処理履歴から再開できます。再開時は保存済みの分割音声と文字起こしを再利用し、未完了区間だけを続行します。履歴と再開用一時ファイルは個別に削除できますが、確定済みWAVと`raw/`原本は残ります。

AICAの文章には出典、固定した上流バージョン、CC0 1.0 Universalを記録します。AICAの文章と、新しく収録した音声の権利条件は別に扱います。

AICA corpusの出典とライセンスは[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)を参照してください。

## ボイス学習

上部の **学習** は、学習データを用意してボイス用の成果物を作るワークスペースです。説明は「手持ち音声またはコーパス録音から、Speaker InversionやLoRAを作成します。」とします。コーパスを収録する場合は同じ画面内の **コーパス録音** を開き、手持ちのWAV・FLAC・MP3等を使う場合は複数ファイルを選んで前処理します。どちらも同じ学習データセットへ合流し、任意確認の後はモデル名と学習方法を選んで開始できます。既定は、基盤となるベースモデルを変更せず話者性だけを軽量に学ぶSpeaker Inversionです。Speaker Inversionは500 stepを既定とし、より高品質を求める場合は1000 step以上を設定欄で案内します。LoRAは1,500 stepを既定とし、高品質・追い込みでは3,000 stepを目安にします。LoRAの学習率スケジュールは、上流30,000-step設定の比率に合わせて指定step内へ自動短縮します。LoRAは同じ画面から選択できますが、より多くの録音、GPUメモリ、学習時間が必要な上級者向けの選択肢です。

CUDAで学習を開始するときはGPUの総VRAMを確認します。現行構成ではSpeaker InversionにBF16/FP16で12 GB、FP32で16 GB、LoRAにBF16/FP16で24 GB、FP32で32 GBを推奨します。下回る場合は共有メモリへの退避による極端な低速化や開始失敗の可能性を確認ダイアログで知らせます。キャンセルした場合は学習ジョブを作成せず、読み上げ用モデルも解放しません。環境差があるため一律には禁止せず、確認後の明示的な続行も選べます。

録音と外部音声の追加時点で、StudioはRAW原本を維持したまま、方式に依存しない共通加工済みWAVをデータセットへ作ります。学習開始時は採用済みWAVのハッシュを検証して`dataset-snapshot/`へ固定し、無音調整や音量正規化を繰り返しません。Irodori-TTSの`prepare_manifest.py`には正規化なしで渡してDACVAE latentへ変換し、外部リポジトリの公式v4-Small設定と`train.py`をバックグラウンドで実行します。開始時にはGPUメモリを確保するため、読み上げ用の常駐モデルを自動的にアンロードします。学習画面にはデータ準備、ステップ進捗、観測済みステップ速度から求めた残り時間／全体時間の目安、停止、完了・失敗履歴が表示されます。開始直後は「計算中」とし、GPU負荷などで速度が変われば予測も更新します。共通加工の版・原本と出力のハッシュ・調整値は各録音の管理情報へ、学習時の固定内容は`dataset-snapshot.json`へ記録します。

停止・異常終了した学習は同じジョブから再開できます。停止時はSpeaker InversionとLoRAのどちらもトレーナーの子プロセスまで終了を待ち、学習に使ったGPU／VRAMを解放します。既定の再開では、検証済みのデータセットスナップショットと完成済みlatentをスキップし、LoRAは最新チェックポイントの学習状態を継続、Speaker Inversionは最新の途中埋め込みからウォームスタートします。以前のチェックポイントは上書きせず、新しい試行フォルダへ保存します。明示的な「全上書き」再実行だけがジョブ生成物と未完成のモデル出力を削除して最初から処理し、`raw/`と学習データセットは常に保持します。

学習済みモデルは名前と学習データセットの関係を`studio-model.json`へ記録し、学習履歴とは独立して保持します。Speaker Inversionの完了成果物は学習履歴から **ボイスとして使う** を選ぶだけでボイスライブラリへ追加できます。LoRAの完了成果物は **ボイスに適用** から対象ボイスを選び、既存ボイスのLoRA adapterへ適用します。同名のボイスや同じ成果物が既に使われている場合は上書きせず、名前変更または既存ボイスの選択を求めます。成果物のパスをユーザーがファイルシステムから探す必要はありません。

## プロジェクト管理

上部のフォルダーアイコンから「プロジェクト管理」を開きます。ここで名前を付けた新規作成、保存済みプロジェクトを開く操作、名前変更、不要なプロジェクトの削除ができます。別のプロジェクトを開く前には現在の作業が保存されるため、切り替えによって編集中の内容が失われることはありません。行やプロジェクトを削除すると、ほかの保存済みプロジェクトから参照されていない生成音声と付随メタデータも`workspace/audio/`から回収されます。ボイスへ選んだ元の参照音声は削除せず、管理コピーもプロジェクト削除では保持します。管理コピーを削除するのはVoice Profile自体を削除した場合だけです。

通常の保存は上部の保存アイコンから行います。未保存の行やテイクを削除しても、前回の保存内容が参照する音声は保持します。削除を保存した時点で、参照がなくなった音声を回収します。台本行の選択、並び替え、複製、削除、追加は中央の読み上げ台本へ集約されています。複数の文章を一度に追加する場合だけ、中央エディター上部の「文章・文書をまとめて追加」を使用します。

生成中に台本やボイス設定を変更した場合は、変更後の内容で再生成できます。一括生成、連続再生、制作パッケージの音声・字幕は、文章が入っている行を対象にします。空行は台本とパッケージ内のプロジェクトデータに残ります。

## 再生音量と出力先

生成とライブ読み上げには同じ再生音量と出力先が表示され、どちらで変更してももう一方とすべてのアプリ内再生へ即時反映されます。生成WAVや書き出しファイル自体の音量は変更しません。

ブラウザーの音声アクセスを許可すると、利用可能なスピーカーや仮想オーディオデバイスが出力先一覧へ追加されます。OBSへ送る場合はVB-CABLEなどの仮想出力を選択します。アクセスを許可しなかった場合、未対応ブラウザーの場合、または選択中のデバイスが外れた場合は、システム既定の出力先を使用します。

Irodori-TTSで長い文章を読み上げるときは、読み注釈を適用してから句読点に沿って内部で分け、順番に生成・再生します。ライブ読み上げで生成に失敗したり停止したりした場合は、履歴の「もう一度生成」で入力中の下書きをそのままに再試行できます。生成済みの音声は履歴の「もう一度再生」から確認できます。選択中の出力先が利用できなくなった場合は、通知してシステム既定で再試行します。

## ローカルデータ

Studio自身の実行データは`workspace/`へ保存します。

| パス | 内容 |
| --- | --- |
| `workspace/audio/` | 生成WAVと生成メタデータ |
| `workspace/projects/` | Studioで保存したローカルプロジェクト |
| `workspace/recordings/` | 名前付き学習データセット、原本`raw/`、採用済み学習マニフェスト、統一された学習用WAV |
| `workspace/imports/` | 長尺音声前処理ジョブの設定、ログ、候補一覧、一時FLAC、監査レポート |
| `workspace/training/` | 学習ジョブの設定、検証済みデータセットスナップショット、モデル固有latent、ログ、履歴 |
| `workspace/models/speaker-embeddings/` | 名前付きSpeaker Inversionモデル |
| `workspace/models/lora/` | 名前付きLoRAモデル |
| `workspace/exports/` | 動画・ライブ読み上げ用ZIP |
| `workspace/voices/profiles.json` | ボイスライブラリ本体、固定Style ID、API公開設定 |
| `workspace/voices/assets/<profile_id>/references/` | Voice ProfileごとのStudio管理参照音声コピー |

`workspace/`、`.studio/`、モデル、個人音声はGit管理されません。ブラウザー側の作業中プロジェクトは`localStorage`にも自動保存されます。学習データセット、学習モデル、ボイスライブラリはプロジェクトとは独立してローカルサーバーへ自動保存され、別の制作プロジェクトから利用できます。プロジェクトを開き直すと安定したプロフィールIDでボイス設定を復元します。旧`workspace/voicevox/profiles.json`は初回起動時に新しい保存先へ安全に移行されます。

## VOICEVOX互換API

ボイスライブラリで「外部アプリから選べるようにする」を有効にして保存すると、VOICEVOX対応アプリから`127.0.0.1:50021`を利用できます。

```powershell
$query = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:50021/audio_query?text=こんにちは&speaker=1000'
Invoke-WebRequest -Method Post -Uri 'http://127.0.0.1:50021/synthesis?speaker=1000' -ContentType 'application/json' -Body ($query | ConvertTo-Json -Depth 20) -OutFile output.wav
```

対応範囲は[docs/VOICEVOX_API_COMPATIBILITY.md](docs/VOICEVOX_API_COMPATIBILITY.md)を参照してください。

## 開発

アーキテクチャと開発手順は[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)、プロダクトとUI/UXの判断は[DESIGN.md](DESIGN.md)、現在の実装状況と今後の候補は[docs/ROADMAP.md](docs/ROADMAP.md)にまとめています。`AGENTS.md`は、リポジトリ全体の不変条件とこれら正本文書への案内に限定しています。

基本的な検証コマンドです。

```powershell
npm ci
npm test
npm run build
.\scripts\python-runtime.ps1 -Action Setup
.\scripts\python-runtime.ps1 -Action Run -PythonArguments @('-m', 'pytest', 'tests/test_windows_launcher.py', '-q', '--tb=short')
.\scripts\python-runtime.ps1 -Action Run -PythonArguments @('-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_*.py', '-v')
.\scripts\python-runtime.ps1 -Action Run -PythonArguments @('-m', 'ruff', 'check', 'server.py', 'studio_backend', 'tests')
```

`scripts/python-runtime.ps1` owns only the repo-local bootstrap and development Python. The normal full-engine launch uses the selected backend runtime: External always uses its own checkout `.venv`, while Managed keeps its existing `.venv` active until the validated app-owned candidate is explicitly activated. The bootstrap/development environment does not replace either backend runtime.

実際のIrodori importとローカル起動を含むブラウザー診断は次のように行います。通常の利用確認には `IrodoriStudio.exe` を使い、直接スクリプトを起動する場合だけこのブラウザー経路を使います。

```powershell
.\start-studio.ps1 -NoOpen -NoAutoloadModel -NoVoicevoxApi
```

Windowsネイティブシェルとリリース成果物の確認には、追加で次を実行します。`build-launcher.ps1` は .NET 8 のWindows Forms/WebView2 launcherを作り、`build-release.ps1` は許可リストでリリースZIPを作成します。

```powershell
dotnet build .\tools\windows-launcher\IrodoriStudio.Launcher.csproj -c Release
.\build-launcher.ps1 -CopyToRepositoryRoot
.\build-release.ps1 -SkipBuild
```

ビルド成功だけで完了にせず、Windows上で `IrodoriStudio.exe` を起動して、システムブラウザーを開かないこと、WebView2内でloopback Studioが表示されること、`-Port` 指定が反映されること、ウィンドウ終了時にPowerShell/Python/VOICEVOXの子プロセスが残らないことを確認します。初回Managedセットアップ、`-SetupOnly`、直接 `start-studio.ps1` のブラウザー診断もそれぞれ確認します。

ソースチェックアウトでは、一般ユーザー向けWindowsパッケージを次のコマンドで`artifacts/`へ生成できます。ZIPには許可リストで選んだ実行ファイル、ビルド済みSPA、利用者向け文書とライセンスだけを含め、開発文書、テスト、`src/`、`.github/`は含めません。

```powershell
.\build-release.ps1
```

`IrodoriStudio.exe` はZIPの展開ルートへ同梱される、Windows Forms + WebView2の
ネイティブシェルです。生成物はGit管理対象にせず、ソースチェックアウトでは
`artifacts/launcher/`へ出力します。シェルはIrodori-TTS、Python、Torch、モデル、
HF cacheを内包・変更せず、`start-studio.ps1 -NoOpen` のプロセスツリーを所有して
loopbackのStudio APIをWebView2へ表示します。
個別にビルドする場合は次を実行します。

```powershell
.\build-launcher.ps1
```

必要な場合だけ`-CopyToRepositoryRoot`を付けると、ローカル確認用の
`IrodoriStudio.exe`コピーをリポジトリ直下へ置けます。このコピーは`.gitignore`
対象であり、コミットやZIPの入力には使いません。

したがって、External backendを使う場合は従来どおり、例えば
`.\IrodoriStudio.exe -IrodoriPath $irodoriPath` と起動します。`$irodoriPath`は端末ごとの
ローカル値であり、READMEやcommitへ実際のdrive/pathを書きません。

公開リリースにはローカルで検証・ビルドしたWindows ZIPとSHA-256を添付します。開発者向けの手順は [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) を参照してください。

## セキュリティ

既定では両APIとも`127.0.0.1`だけをlistenします。認証機能はないため、listen先をLANへ変更して公開することは推奨しません。音声生成はローカルです。AIタグ付与は設定したLLM接続先にテキストを送信します。


### Irodori-TTS v5 Small
モデル一覧から `Irodori-TTS v5 Small` を選択できます。従来モデルの既定値はそのままです。v5専用のPython 3.12推論バックエンドはStudio管理領域に自動構築され、旧版とは別プロセスで動作します（初回はgit、uv、依存パッケージ取得が必要）。ロード・アンロード時に世代間の重みを同時保持しません。行インスペクターの声質、演技、生成尺、先行音声とその文字起こしでv5を操作できます。既存captionはStyle Captionとして使用されます。参照音声とVoice Captionの同時指定はできません。v5の学習・量子化・コンパイル経路は今回の対象外です。

### v0.5.1 制作・LLM接続の改善

- 台詞は内容・折り返し・ペイン幅・モデル切替に応じて高さが変わります。作品名付きボイス（`作品｜キャラ`）は、制作画面でキャラ名と小さな作品名に分けて表示します。保存名・IDは変更しません。
- AI演技には OpenAI API（gpt-6.1-sol / gpt-5.6-luna はAPIが返す利用可能モデルに含まれる場合に優先表示）、Codex、Claude Code、Grok Build、ローカルOpenAI互換LLMを利用できます。CLIはインストールとログインが必要で、履歴を再開しない単発テキスト処理です。
- ローカルLLMは稼働中のOpenAI互換APIを共有し、モデルを重複起動しません。停止中は既存ランタイムを起動してモデル再取得を行ってください。
- APIキーは設定画面でDPAPI保護付きで保存するか、公式OpenAI接続ではプロセス環境のOPENAI_API_KEYを使用します。CLIは既存ログインを使用しURL/APIキー入力は不要です。
- 公式英語タグは不変です。日本語辞書は演技用語の用語集と複合語処理で全件再処理しました。機械翻訳由来の残りの誤訳があり得ます。

### OpenAI API のローカル起動設定

Studio本体（server.py）と同じフォルダの `.env` に `OPENAI_API_KEY` を設定すると、通常起動・初回セットアップ起動時に自動で読み込みます。変更後はアプリを再起動してください。優先順位は設定画面で保存したキー、起動時の環境変数、Studioの `.env` です。公式OpenAI APIへの接続だけに使用し、他のCLIプロバイダーに引き渡しません。`.env` はGit・配布ZIPに含めないでください。

### Jev (TypeSafe) 演技タグ付与

Irodori v4/v4.1（公式Small・Largeおよびその公式量子化版）の演技記号とv5のタグ付与は既定で Jev (jev-latest) を使用します。ロード済みモデルに応じて自動切替します。v4系は45種の公式絵文字を1段階で選択し、本文を変更せず必要な位置に挿入します。コミュニティ版・世代不明のモデルは互換性未確認のため自動付与対象外です。Studio の .env に TYPESAFE_API_KEY（または JEV_API_KEY）を設定するか、設定のタグ付与エンジンでAPIキーを登録してください。タグ付与時だけ台詞・演技指示・関連文脈がTypeSafe APIに送信されます。従来のLLMエンジンも選択できます。

#### 任意の意味検索（EmbeddingGemma 2）

v5専用のオプションです。設定 → タグ付与エンジン → Jev (TypeSafe) にある「意味検索で候補を補完する」で切り替えられます（既定OFF）。対応版 llama.cpp の llama-server が必要です。PATH または絶対パスの設定を使用します。「索引を準備する」は共通HFキャッシュのテキスト専用4bit GGUF（約176 MB）だけを使用し、CPUで公式辞書の256次元L2正規化索引を作成します。初回のみ時間がかかり、中断時は再開できます。索引準備後は通常の辞書候補24件と意味検索候補最大8件をJevに渡します。Embeddingの入力本文はローカルで処理され、索引に保存されません。モデルプロセスは準備・タグ付与が終わると停止します。意味検索に失敗しても警告とともにJev単体に戻ります。
