# Drama 3 ローカル連携

Drama 3 は、Irodori-TTS の置き換えではなく、任意で利用できる別系統の
ローカル音声合成エンジンです。Studio の Irodori-TTS、学習データセット、
Voice Profile、Chrome Reader、VOICEVOX互換APIの保存形式とライフサイクルは
そのまま維持します。Drama 3 を選んだ場合に限り、生成テキストを常駐する
speech.cpp サービスへ loopback HTTP で渡します。

この文書は、Studio 側の統合契約と、上流の speech.cpp / Drama 3 の実装上の
注意点を分けて記録します。モデル重み、音声ファイル、外部ランタイム、実機の
絶対パスはリポジトリへ追加しません。

## 連携の境界

- Drama 3 サービスは 127.0.0.1:18767 のみで listen します。認証も LAN 公開も
  想定せず、CORS は設定しません。Studio の既存 API の CORS 設定を Drama 3 の
  ために広げてはいけません。
- 1 つの常駐サービスが 1 つの speech.cpp worker/model を所有します。Common app
  `41_AoiTalk` と Studio `75` は、設定された同じ loopback endpoint を共有し、
  各アプリが別 worker を勝手に起動しません。サービスが既に healthy なら再起動せず、
  model load/switch/unload は StudioEngine のモデル操作として直列化します。
- StudioEngine は Irodori と Drama 3 を同時に常駐させません。Drama 3をロードする
  前にIrodori runtimeを解放し、Irodoriへ戻すときはDrama 3 modelをunloadしてから
  Irodoriをロードします。External の Irodori-TTS checkout自体は編集しません。
- Chrome Reader と VOICEVOX互換APIは、従来どおり共有Voice ProfileとStudioEngineを
  使います。公開されたProfileの`engine`がDrama 3なら同じprofile synthesis builder
  を経由してDrama 3へ届きますが、ReaderのBearer境界、VOICEVOXのspeaker/style ID、
  Irodoriの保存・学習契約は変更しません。
- Irodori 専用の steps、CFG、caption、Speaker Inversion、LoRA、codec 選択などは
  Drama 3 では適用しません。画面では保存済み値を消さずに disabled と理由を
  示し、Drama 3 が受け付ける voice、seed、temperature、top-k、top-p、長さの
  操作だけを有効にします。

## 対応する GGUF と実行方式

Studio の speech.cpp 連携対象は、StudioYebisu-ship-it の
[Drama-3-Japanese-speech-cpp-gguf](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/tree/cca4c0d8cfab67a2bccbb634d52e544199ac5108)
revision cca4c0d8cfab67a2bccbb634d52e544199ac5108 にある次の3 variantsです。
ファイルはダウンロード先のローカル runtime/cache に置き、Gitへ追加しません。

| Studio ID | GGUF | 上流の目安サイズ | 対応 runtime | 必須の実行条件 |
| --- | --- | ---: | --- | --- |
| drama3-small | Drama-35B-A3B-Japanese-v3-small-IQ3_XXS.gguf | 9.09 GiB | speech.cpp v0.11.2 + drama3-speechcpp-fast.patch（または minimal patch） | CUDA では --experts-on-cpu=false。パッチが必要なため unpatched full runtime と混ぜない |
| drama3-q4_k | Drama-35B-A3B-Japanese-v3-Q4_K.gguf | 20.82 GiB | official speech.cpp v0.11.2+ | Vulkan または CPU。Vulkan は下記3つの GGML_VK_DISABLE_* を有効化 |
| drama3-q5_k | Drama-35B-A3B-Japanese-v3-Q5_K.gguf | 24.57 GiB | official speech.cpp v0.11.2+ | Vulkan または CPU。Vulkan は下記3つの GGML_VK_DISABLE_* を有効化 |

Full Q4_K/Q5_K を CUDA で動かす設定は提供しません。Vulkan 実行では runtime
manifest の環境に、少なくとも次を反映します。

    GGML_VK_DISABLE_F16=1
    GGML_VK_DISABLE_COOPMAT=1
    GGML_VK_DISABLE_COOPMAT2=1

同じ配布物にある drama3-japanese-small-IQ3_XXS-audiocpp.gguf は audio.cpp
layout のファイルであり、Studio の speech.cpp 3 variants には含めません。
Full variants の対応する .gguf.json sidecar は GGUF と同じ cache entry に保持し、
sidecar のないファイルを catalog 上の利用可能モデルとして扱いません。

### 参照音声とタグ

上流 Drama 3 の voice は、音声だけの WAV ではなく、録音とその正確な transcript
を speech voice で作った .voice.gguf です。したがって次を契約にします。

1. `reference_wavs` として渡す参照 WAV には、ユーザーが確認した transcript を必須に
   する。transcript が空・推測のみ・別の録音のものなら voice 作成を拒否する。
   すでに作成済みの managed `.voice.gguf` を `voice` に指定する場合は、音声 file 内
   に必要な情報が含まれるため、外部 transcript の再入力は要求しない。
2. voice cache のキーには参照音声 bytes の SHA-256、exact transcript、speaker
   番号、Drama 3 codec hash を含める。同じ入力なら既存の managed voice file を
   再利用し、異なる入力を上書きしない。
3. 入力ファイルを読むだけで、元の Downloads/Desktop、External checkout、学習用
   RAW は変更・削除しない。生成した .voice.gguf は Studio 管理領域に置き、
   外部絶対パスへ永続依存しない。
4. worker の add_voice へ bare WAV を渡さない。Drama 3 では transcript のない
   WAVE は拒否されるため、voice cache の完成ファイルだけを渡す。

Aratako の [TAG_LIST.md](https://huggingface.co/Aratako/Drama-3-Japanese/blob/e3762febfc794eaa1d08ee9931215365f92968a8/TAG_LIST.md)
にある日本語の角括弧タグ（例: [驚いて]、[囁き]、[笑い]）はテキスト中の
delivery cue です。全タグの効果は個別に保証されず、タグ、caption、reference
voice が衝突すると挙動が不安定になり得ます。Studio はタグ候補を Irodori の
45種演技記号と同一視せず、Drama 3 の入力テキスト条件として扱います。

## 常駐サービス HTTP 契約

以下は Studio adapter の loopback 契約です。上流 speech serve の OpenAI互換
surface や speech.cpp worker JSONL と同じものではありません。

| Method/path | 用途 |
| --- | --- |
| GET /health | service と resident worker の状態確認 |
| GET /v1/models | 3つのモデルID、インストール済み/利用可能状態、device 情報を取得 |
| POST /v1/audio/speech | JSON request を1件 enqueue し、完成した WAV を返す |
| POST /v1/drama3/load | `{ "model": "drama3-small" }` で resident model をロード/切替 |
| POST /v1/drama3/cancel | `{ "request_id": "request-id" }` で synthesis の cancel を要求（`id`も受理） |
| POST /v1/drama3/unload | resident model を解放し、service process は共有のため維持 |

`/v1/load` と `/v1/cancel` は互換 alias です。Studio SDK の canonical route は
`/v1/drama3/load` と `/v1/drama3/cancel` です。

/v1/audio/speech の最小 request は次の形です。request_id は JSON と
X-Request-ID header の両方に保持し、retry で同じ生成を二重に作らないように
します。互換のため service は X-Drama3-Request-Id も受け付けますが、SDKの
canonical header は X-Request-ID です。

    {
      "model": "drama3-small",
      "input": "[優しく]明日の予定を教えて。",
      "voice": "none",
      "reference_wavs": [],
      "seed": 42,
      "temperature": 1.0,
      "top_k": 30,
      "top_p": 0.9,
      "response_format": "wav",
      "request_id": "studio-request-id"
    }

voice は none または managed な absolute .voice.gguf のみを受け付けます。
reference_wavs を使う場合は各要素に absolute な WAV path と exact transcript を含めます。
service は同じ hash の voice file を再利用し、既存 voice file を渡す場合は transcript
を再度要求しません。Studio client が使う response_format=wav の応答は、service の
テスト契約どおり RIFF/WAVE header 付き、44,100 Hz、mono、PCM 16-bit little-endian
です。service が許す response_format=pcm は raw mono PCM と `X-Sample-Rate: 44100` を
返しますが、Studioの生成物保存には使いません。StudioEngineは受け取ったWAVを
`wave` readerで確認し、44,100 Hz/monoでない応答を保存しません。

## speech.cpp worker protocol 4

連携 runtime は [speech.cpp v0.11.2 の release](https://github.com/nyosegawa/speech.cpp/releases/tag/v0.11.2)
（commit cc16a71）を基準にします。詳細な正本は
[docs/worker.md](https://raw.githubusercontent.com/nyosegawa/speech.cpp/v0.11.2/docs/worker.md)
です。

- worker は stdin/stdout の UTF-8 JSON Lines を話し、stdout は protocol 専用、ログ
  は stderr です。非 JSON の stdout を読み飛ばさず protocol defect として扱います。
- 起動成功は {"type":"ready","protocol":4,"version":"0.11.2",...}。ロード、
  warmup、add_voice の完了前に ready を返しません。起動失敗は fatal であり、
  Studio service は health failure として扱います。
- synthesis は synthesize request (id、text、option members) です。返答は
  progress / chunk の後に、必ず一つだけ end、error、cancelled の terminal
  message になります。id は terminal message まで重複させません。
- chunk.pcm は base64 の signed 16-bit little-endian mono samples です。Drama 3
  は 44.1 kHz codec で、Studio の response WAV も 44.1 kHz に固定します。
- worker は通常の synthesis を一度に処理しますが、info と count_tokens は
  running synthesis 中にも返ることがあります。service queue の同時実行数を
  増やすことと同義ではありません。
- cancel 自体に返答はありません。実行中 request は次の停止可能地点で
  cancelled になります。add_voice は開始後に停止できないため、voice cache
  作成をキャンセル可能な synthesis と同一視しません。
- Drama 3 の voice は必須で、none または追加済み voice file。seed は
  0..2^53-1、experts_on_cpu の既定値は true です。GPU が全 expert を保持
  できない状態で false を要求すると上流が拒否するため、small CUDA profile だけ
  false を明示し、full Vulkan/CPU profile では設定を混在させません。
- 長文は上流の chunking 境界（文末、読点、空白、タグ内部を分断しない）に任せるか、
  count_tokens で上限を確認します。Studio の行/テイク/原文は分割せず、一つの
  生成結果として保存します。

## Runtime manifest v1 とインストール

Drama 3 runtime はリポジトリへ同梱せず、利用者が用意したローカル directory を
.studio/config.json または環境変数で指定します。保存できるのは利用者の端末に
固有な設定だけで、コミット対象の設定・README・テストへ絶対パスを書きません。

認識する設定名は次のとおりです。

| 設定 | 役割 |
| --- | --- |
| drama3RuntimePath / IRODORI_DRAMA3_RUNTIME | runtime.json と service launcher のあるローカル root |
| drama3ServicePath / IRODORI_DRAMA3_SERVICE | 必要時に起動する service script のローカル path |
| drama3ServiceUrl / IRODORI_DRAMA3_URL | 既定 http://127.0.0.1:18767。LAN URL は拒否する |
| drama3Autostart / IRODORI_DRAMA3_AUTOSTART | service が不在のとき自動起動するか |

<DRAMA3_RUNTIME_DIR>/runtime.json は runtime package が供給する version 1 の manifest
です。`models` objectの各entryは、model pathを含めないspeech executableのargv prefix、
`CUDA0`/`Vulkan0`/`CPU`のdevice、`windows`/`wsl`のpath_style、文字列の`env` objectを
持ちます。model file名はserviceがmodel rootとmodel IDから解決します。値の例は説明用の
placeholderであり、実行可能なmachine pathを意味しません。

    {
      "version": 1,
      "models": {
        "drama3-small": { "argv": ["<speech-worker-executable>"], "device": "CUDA0", "path_style": "windows", "env": {} },
        "drama3-q4_k": { "argv": ["<speech-worker-executable>"], "device": "Vulkan0", "path_style": "windows", "env": {} },
        "drama3-q5_k": { "argv": ["<speech-worker-executable>"], "device": "CPU", "path_style": "windows", "env": {} }
      }
    }

インストール時は次の順で確認します。

1. speech.cpp v0.11.2 と、variant に合う GGUF、sidecar、patch、LICENSE、NOTICE
   を upstream の pinned revision から取得する。3 GiB を超える重みはこの repo や
   release ZIP に含めない。
2. runtime package が出す manifest v1 を <DRAMA3_RUNTIME_DIR> へ置き、3つの
   model entry、executable prefix、device/path_style/env、Vulkan flags、small の
   patch/profile を検証する。argvへGGUF pathを追加してはいけません。
3. Studio Settings または IRODORI_DRAMA3_RUNTIME=<DRAMA3_RUNTIME_DIR> で
   ローカル root を指定する。<DRAMA3_RUNTIME_DIR> は例示名であり、実際の
   Windows drive/path は各端末の ignored config にだけ保存する。
4. service を hidden child process として起動し、GET /health、GET /v1/models
   と resident worker の ready を確認する。TCP listener だけ、または別のHTTP
   service の応答を ready と扱わない。
5. 1件の短い日本語 synthesis で RIFF/WAVE header、44.1 kHz mono PCM16、cancel、
   service 終了時の process tree cleanup を確認する。

The repository installer is `tools/drama3/install.ps1`. Its generic parameters are:

    .\tools\drama3\install.ps1 `
      -RuntimeRoot <DRAMA3_RUNTIME_DIR> `
      -ModelRoot <DRAMA3_MODEL_ROOT> `
      [-PythonPath <python>] [-DataRoot <DRAMA3_DATA_ROOT>] [-Port 18767] [-Start]

It validates `<DRAMA3_RUNTIME_DIR>\runtime.json`, creates the local model/data roots,
writes the ignored service config, copies the adapter, and creates a stable no-argument
`<DRAMA3_RUNTIME_DIR>\start-service.ps1` entry point. The native launcher and Studio
manager invoke that entry point without model/path arguments; it reads the generated
`service-config.json`. `tools/drama3/start-service.ps1` also accepts optional
`-RuntimeRoot`, `-ModelRoot`, `-PythonPath`, `-DataRoot`, `-RuntimeManifest`, `-Port`,
`-NoWait`, and `-StartupTimeoutSeconds` overrides for local diagnostics. These values
remain local configuration and must not be copied into committed examples.

Drama 3 の導入・更新・削除は、Drama 3 runtime/cache の所有領域だけを変更します。
Managed/External Irodori-TTS checkout、workspace/recordings/**/raw/、学習 snapshot、
既存 Voice Profile、Reader token、VOICEVOX profile を移動・削除・書き換えません。
モデル切替時にIrodori runtimeを解放することは、External checkoutのソース変更では
ありません。Voice Profileの`engine`を保持したまま、Reader/VOICEVOXを含む共有
StudioEngineのprofile synthesisが現在のengineへ送られます。

## License と利用制限

モデルと codec の原典は [Fish Audio Community License 1.0](https://huggingface.co/fishaudio/drama-3/blob/main/LICENSE)
です。StudioYebisu の pinned release の [LICENSE](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/blob/cca4c0d8cfab67a2bccbb634d52e544199ac5108/LICENSE)
と [NOTICE](https://huggingface.co/StudioYebisu-ship-it/Drama-3-Japanese-speech-cpp-gguf/blob/cca4c0d8cfab67a2bccbb634d52e544199ac5108/NOTICE)
を一緒に保持します。NOTICE が示す系譜は次のとおりです。

- Fish Audio / 39 AI, INC. の Drama 3 と 44.1 kHz Fish DAC codec
- Aratako/Drama-3-Japanese revision e3762febfc794eaa1d08ee9931215365f92968a8
  の日本語 fine-tune
- StudioYebisu による speech.cpp layout 1 変換と Q4_K/Q5_K/small 量子化
- speech.cpp v0.11.2 の base modifications（LICENSE-SPEECH-CPP の MIT）
- pause-control expected_frames() は pentacoxian-dev/drama3-small-GGUF の
  audio.cpp 系実装に由来し、Sakasegawa の MIT copyright 範囲とは別に扱う

Fish のライセンス本文には、研究・非商用利用、条件付きの年商閾値内 commercial
license、Hosted Service の別契約、Built with Fish Audio attribution、本人同意の
ない声の模倣・なりすまし禁止などが含まれます。この統合で想定する用途は個人利用、
非商用の研究、評価・テストです。これは今回の配布境界であり、FACL v1.0や pinned
NOTICE の法的条件を置き換えるものではありません。

今回の deliverable では、Studio は重み、Derivative Work、voice cache、runtime
patch、常駐 serviceをpublic release、共有download、LAN/API/Hosted Serviceとして
配布しません。商用利用、第三者向けvoice-cloning service、第三者へモデルや
Derivative Workを渡す場合は、原文ライセンス・別契約・attributionを確認してから
別途判断します。適用される原文、輸出規制、本人同意を利用者が確認してください。
詳細な notice は
[THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) を正本とします。

## 検証とベンチマークの扱い

上流 model card の sample、RTFx、VRAM、品質値は、記載された GPU、seed、prompt、
runtime、revision での **upstream measurements** です。製品 SLA・必要 VRAM・音質
保証として引用しません。

2026-11-25 の fresh local HTTP receipt では、実在する small IQ3_XXS GGUFを
`speech.cpp` v0.11.2 patched runtime の CPU profile（CUDA hidden）で合成し、
5.34秒の非ゼロ WAV、44,100 Hz、mono、PCM16を確認しました。同じ参照音声と
exact transcriptによる `.voice.gguf` は初回作成後の再要求で同じ hash/mtimeを再利用し、
PCM endpoint、同一workerの再利用、unload後のworker終了も確認しています。これは
protocol/container/process/cache evidenceであり、音質の聴感評価やquality claimでは
ありません。receiptではQ4_K/Q5_K filesがmissingだったため、これらの実重み推論を
検証済みとは扱いません。small CUDAのHTTP実機測定も未実施です。

その後Q4_Kの取得が完了し、公式v0.11.2 binaryのCPU profileで短文HTTP合成を
試しましたが、22,349,303,840 bytesのCPU重みbuffer確保が`out_of_memory`で失敗しました。
WAV生成は未確認で、worker/process treeの解放を確認しています。Q4_KのVulkan推論と
Q5_Kの実重み推論は未確認です。取得済み表示は推論成功の保証ではありません。

別の retry では一時的なGGML memory-allocation assertionが観測されましたが、fresh
direct/HTTP runは完走しました。これは再試行時にエラーを隠さないための既知制限であり、
品質保証ではありません。

最終ブラウザー確認では、合成音のfixtureを使い、モデル選択の再読み込み、Irodori専用
設定の無効化、参照なし／voiceファイルの作成、参照WAVの文字起こし編集・保存、
安定IDを保った改名、台本生成と停止表示を確認しました。参照WAVは実APIから検証用
データを登録しており、ネイティブのファイル選択ダイアログは未確認です。
Python全体は274件通過・1件skip、最終変更の対象回帰44件、JavaScriptは80件通過、
サービス接続・lifecycleの独立検証52項目とSPA buildを確認しました。Ruffは既存テストの
3件のB905を除く検査が通過しています。音質の聴感評価、GPU HTTP、実WSLは未確認です。

ローカル検証で新しい値を記録する場合は、model SHA、speech.cpp/patch、device、driver、
flags、seed、prompt、WAV header、wall timeを分けて保存し、「upstream」と「local」を
混同しないようにします。

最低限の受け入れ確認は次です。

- manifest v1 の schema、3 model entry、sidecar/patch/license の対応
- 127.0.0.1:18767 bind、CORS header 不在、health identity、worker ready
- small CUDA の experts_on_cpu=false、full Q4/Q5 の Vulkan flags、CPU fallback
- voice transcript 必須、hash cache 再利用、bare WAV の拒否
- cancel/unload と full process-tree cleanup
- 44,100 Hz mono PCM16 RIFF/WAVE の実デコード
- Common app `41_AoiTalk` と Studio `75` が同じ resident service を使い、Reader/VOICEVOX
  を含む共有 profile synthesis、Irodori学習・profileの保存領域を維持すること

### 2026-11-25 追検証

Q4_K を Vulkan でロードすると180秒の worker 起動待ち制限に到達しました。初回ロードを考慮し共有サービスの worker 起動待ち既定を600秒、Studio の Drama3 load/synthesis HTTP 待ちを900秒へ変更しました。この変更自体はフル版の実生成成功を意味しません。
