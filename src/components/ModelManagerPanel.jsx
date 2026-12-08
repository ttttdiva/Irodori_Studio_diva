import { useEffect, useState } from "react";
import { ArrowsClockwise, Check, Cpu, FolderOpen, SpinnerGap, WarningCircle } from "@phosphor-icons/react";
import { ClickHelp, IconButton } from "./StudioUI.jsx";
import { DRAMA3_ENGINE, isDrama3CatalogEntry } from "../drama3.js";

function formatModelSize(bytes) {
  if (!bytes) return "";
  const gb = bytes / (1024 ** 3);
  if (gb >= 1) return `${gb.toFixed(1)} GB`;
  const mb = bytes / (1024 ** 2);
  return `${Math.round(mb)} MB`;
}

export function ModelManagerPanel({
  modelSettings,
  setModelSettings,
  model,
  modelLoading,
  bootstrap,
  modelCatalog,
  onSelectCatalogEntry,
  onRefreshCatalog,
  onLoad,
  onUnload,
  onChooseLocal,
  onUpdateHuggingFaceHome,
  drama3RuntimePath = "",
  onUpdateDrama3RuntimePath,
}) {
  const selection = bootstrap?.studio_config?.modelSelection || {};
  const configuredHuggingFaceHome = bootstrap?.studio_config?.huggingFaceHomePath || "";
  const [huggingFaceHomeDraft, setHuggingFaceHomeDraft] = useState(configuredHuggingFaceHome);
  const [drama3RuntimeDraft, setDrama3RuntimeDraft] = useState(drama3RuntimePath);
  useEffect(() => {
    setHuggingFaceHomeDraft(configuredHuggingFaceHome);
  }, [configuredHuggingFaceHome]);
  useEffect(() => {
    setDrama3RuntimeDraft(drama3RuntimePath);
  }, [drama3RuntimePath]);
  const source = selection.source || "huggingface";
  const selectedEngine = modelSettings.engine || selection.engine || model.engine || "irodori";
  const dramaModelActive = selectedEngine === DRAMA3_ENGINE;
  const repoId = modelSettings.checkpoint?.includes("/") && !modelSettings.checkpoint?.endsWith(".safetensors")
    ? modelSettings.checkpoint
    : selection.repoId || bootstrap?.default_hf_repo || "Aratako/Irodori-TTS-v4.1-Small";
  const localDraft = modelSettings.localPath ?? (source === "local" ? selection.checkpointPath || "" : "");
  const catalog = modelCatalog?.length ? modelCatalog : (bootstrap?.model_catalog || []);

  return (
    <section className="settings-section">
      <header className="settings-section-header">
        <div className="heading-with-help">
          <h3>Model</h3>
          <ClickHelp label="モデル">
            <p>Hugging Face 標準 cache を使用します。Studio 独自 cache へ複製しません。</p>
            <p>公式Largeの名称は v4 Large です。</p>
            <p><a href="https://huggingface.co/Aratako/Irodori-TTS-v4-Large" target="_blank" rel="noreferrer">Largeのモデルカード・利用条件</a> · <a href="https://huggingface.co/Aratako/Irodori-TTS-v4-Large-Quantized" target="_blank" rel="noreferrer">量子化版のGPU要件</a></p>
          </ClickHelp>
        </div>
        <p className="model-selection-warning">量子化版はBF16演算を使い、公式の動作検証はNVIDIA CUDA環境です。チェックポイント容量と必要VRAMは異なります。</p>
      </header>

      <div className="model-cache-settings">
        <label className="full-width">
          <span>Hugging Face cache root</span>
          <input
            value={huggingFaceHomeDraft}
            placeholder="空欄: Hugging Face / 環境変数の既定値"
            onChange={(event) => setHuggingFaceHomeDraft(event.target.value)}
          />
        </label>
        <div className="settings-help"><ClickHelp label="Hugging Face cache root">設定すると、その配下の <code>hub</code> をモデルcacheに使います。保存後、Studioを再起動すると適用されます。</ClickHelp></div>
        <div className="modal-actions">
          <button
            type="button"
            className="secondary-button"
            onClick={() => onUpdateHuggingFaceHome?.(huggingFaceHomeDraft.trim())}
            disabled={huggingFaceHomeDraft.trim() === configuredHuggingFaceHome.trim()}
          >
            cache場所を保存
          </button>
        </div>
      </div>

      <div className="model-catalog-heading">
        <div>
          <div className="heading-with-help">
            <strong>読み上げモデル</strong>
            <ClickHelp label="読み上げモデル">カタログモデルを選択すると Hugging Face から取得します。提供元を確認して選択してください。最後に読み込んだ設定を次回も使用します。</ClickHelp>
          </div>
        </div>
        <IconButton
          label="モデル一覧を更新"
          onClick={() => onRefreshCatalog?.()}
        >
          <ArrowsClockwise size={18} />
        </IconButton>
      </div>

      {catalog.length > 0 && (
        <div className="model-catalog" role="radiogroup" aria-label="読み上げモデル">
          {catalog.map((entry) => {
            const entrySource = entry.source || entry.model || entry.id;
            const entryName = entry.name || entry.id || entrySource;
            const selected = modelSettings.checkpoint === entrySource || modelSettings.checkpoint === entry.id;
            const available = entry.supported !== false && entry.available !== false && entry.status !== "error";
            return (
              <div
                key={entry.id}
                className={`model-catalog-item ${selected ? "selected" : ""} ${!available ? "unsupported" : ""}`}
              >
                <button
                  type="button"
                  className="model-catalog-select"
                  role="radio"
                  aria-checked={selected}
                  disabled={!available}
                  onClick={() => onSelectCatalogEntry?.(entry)}
                >
                  <span className="model-catalog-radio">{selected && <Check size={15} weight="bold" />}</span>
                  <span className="model-catalog-copy">
                    <strong>{entryName}</strong>
                    <small>{entry.description || entry.status || "Drama3 model"}</small>
                    <span className="model-catalog-meta">
                      {isDrama3CatalogEntry(entry) && <em className="engine-badge drama3">Drama3</em>}
                      {entry.quantization?.label && <em>{entry.quantization.label}</em>}
                      {entry.official === true ? <em>Irodori-TTS公式upstream</em> : entry.tier === "community" ? <em>コミュニティ提供</em> : null}
                      {entry.recommended && <em>推奨</em>}
                      {entry.experimental && <em>実験的</em>}
                      {entry.cached ? <em>キャッシュ済み</em> : entry.installed ? <em>ローカル検出</em> : null}
                      {entry.status && entry.status !== "installed" && <em>{entry.status === "available" ? "利用可能" : entry.status}</em>}
                      {formatModelSize(entry.size_bytes) && <em>{formatModelSize(entry.size_bytes)}</em>}
                    </span>
                    {(entry.compatibility_message || entry.error) && (
                      <span className="model-compatibility">
                        <WarningCircle size={16} />
                        {entry.compatibility_message || entry.error}
                      </span>
                    )}
                  </span>
                </button>
              </div>
            );
          })}
        </div>
      )}

      <div className="drama3-runtime-settings">
        <div className="heading-with-help">
          <strong>Drama3 runtime</strong>
          <ClickHelp label="Drama3 runtime">Studio設定で指定したspeech.cpp互換runtimeを使います。空欄はバックエンドの既定値です。</ClickHelp>
        </div>
        <label className="full-width">
          <span>Runtime path（任意）</span>
          <input
            value={drama3RuntimeDraft}
            placeholder="空欄: backendの既定値"
            onChange={(event) => setDrama3RuntimeDraft(event.target.value)}
          />
        </label>
        <div className="modal-actions">
          <button
            type="button"
            className="secondary-button"
            onClick={() => onUpdateDrama3RuntimePath?.(drama3RuntimeDraft.trim())}
            disabled={drama3RuntimeDraft.trim() === drama3RuntimePath.trim()}
          >runtime場所を保存</button>
        </div>
        {selectedEngine === DRAMA3_ENGINE && <p className="model-selection-warning">Drama3ではIrodoriのCodecデバイス、精度、CFG、ステップ数は使いません。</p>}
      </div>

      <details className="advanced-block custom-model-settings">
        <summary>Advanced · Custom repository or local checkpoint</summary>
        <label className="full-width">
          <span>Hugging Face Repository</span>
          <input
            value={source === "huggingface" ? modelSettings.checkpoint || repoId : repoId}
            onChange={(event) => setModelSettings({ ...modelSettings, checkpoint: event.target.value, localPath: "" })}
            placeholder="Aratako/Irodori-TTS-v4.1-Small"
          />
        </label>
        <label className="full-width">
          <span>Local checkpoint path</span>
          <div className="path-input">
            <input
              value={localDraft}
              placeholder="C:\path\to\model.safetensors"
              onChange={(event) => {
                const value = event.target.value;
                setModelSettings({ ...modelSettings, localPath: value, checkpoint: value });
              }}
            />
            <button
              type="button"
              onClick={() => onChooseLocal?.((path) => setModelSettings({
                ...modelSettings,
                localPath: path,
                checkpoint: path,
              }))}
            >
              <FolderOpen size={18} />選択
            </button>
          </div>
        </label>
      </details>

      <div className="form-grid">
        <label><span>Model device</span><select value={modelSettings.modelDevice} disabled={dramaModelActive} title={dramaModelActive ? "Drama3 runtime側の設定を使用します" : undefined} onChange={(event) => setModelSettings({ ...modelSettings, modelDevice: event.target.value })}>{(bootstrap?.devices || ["cuda", "cpu"]).map((device) => <option key={device}>{device}</option>)}</select></label>
        <label><span>Precision</span><select value={modelSettings.modelPrecision} disabled={dramaModelActive} title={dramaModelActive ? "Drama3 runtime側の設定を使用します" : undefined} onChange={(event) => setModelSettings({ ...modelSettings, modelPrecision: event.target.value })}>{(bootstrap?.precisions?.[modelSettings.modelDevice] || ["fp32", "bf16"]).map((precision) => <option key={precision}>{precision}</option>)}</select></label>
      </div>

      {model.notice && <p className="line-error">{model.notice}</p>}

      <div className="modal-actions">
        <button className="secondary-button" onClick={onUnload} disabled={!model.loaded || modelLoading}>Unload</button>
        <button className="primary-button" onClick={onLoad} disabled={modelLoading || !modelSettings.checkpoint}>
          {modelLoading ? <SpinnerGap className="spin" size={20} /> : <Cpu size={20} />}
          {modelLoading ? "Loading…" : model.loaded ? "Reload Model" : "Download & Load Model"}
        </button>
      </div>

      <aside className="runtime-summary compact">
        <small>{model.loaded ? "LOADED" : "NOT LOADED"}</small>
        <h4>{model.loaded ? model.name : "モデル未ロード"}</h4>
        {model.loaded && (
          <dl>
            <div><dt>Caption</dt><dd>{model.use_caption_condition ? "Yes" : "No"}</dd></div>
            <div><dt>Speaker</dt><dd>{model.use_speaker_condition ? "Yes" : "No"}</dd></div>
            {model.quantization?.label && <div><dt>Quantization</dt><dd>{model.quantization.label}</dd></div>}
          </dl>
        )}
      </aside>
    </section>
  );
}
