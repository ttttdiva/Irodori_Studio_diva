import { useState } from "react";
import { QUALITY_PRESETS, meanflowQualityPresets, DEFAULT_PARAMS } from "../../defaults.js";
import { isDrama3Voice } from "../../drama3.js";
import { CaptionPresets } from "./CaptionPresets.jsx";
import "./LineInspector.css";

function Slider({ label, value, min, max, step, disabled, onChange }) {
  const [draft, setDraft] = useState(null);
  const commit = () => {
    const parsed = draft === "" || draft === null ? NaN : Number(draft);
    if (Number.isFinite(parsed) && parsed !== value) {
      const next = step === 1 ? Math.round(parsed) : parsed;
      onChange(Math.max(min, Math.min(max, next)));
    }
    setDraft(null);
  };
  return <div className="line-inspector-slider"><span>{label}</span><span className="line-inspector-slider-inputs">
    <input type="range" aria-label={label} min={min} max={max} step={step} value={value} disabled={disabled}
      onChange={(event) => onChange(Number(event.target.value))} />
    <input type="number" aria-label={`${label}の値`} min={min} max={max} step={step} value={draft ?? value} disabled={disabled}
      onChange={(event) => {
        const input = event.target.value;
        setDraft(input);
        const number = Number(input);
        if (input !== "" && number >= min && number <= max && (step !== 1 || Number.isInteger(number))) onChange(number);
      }} onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === "Enter" && !event.nativeEvent.isComposing && event.keyCode !== 229) commit();
      }} />
  </span></div>;
}

export function LineInspector({ line, voice, model = {}, index, presetLibrary, onPatch, onAnnotateAI, canAnnotateAI, aiBusy }) {
  if (!line) return <div className="line-inspector-empty">台詞を選択してください</div>;
  const params = { ...DEFAULT_PARAMS, ...line.params };
  const patchParams = (patch) => onPatch({ params: { ...params, ...patch } });
  const drama = isDrama3Voice(voice || {});
  const available = Boolean(model.loaded) && !drama;
  const caption = available && Boolean(model.use_caption_condition);
  const speaker = available && Boolean(model.use_speaker_condition);
  const v5 = model.irodori_version === 5;
  const emojiDirector = model.director_annotation_format === "v4_emoji";
  const meanflow = model.is_meanflow === true;
  const presets = meanflow ? meanflowQualityPresets : QUALITY_PRESETS;
  const defaultSteps = meanflow ? 4 : v5 ? 20 : 40;
  const voiceCaption = caption && v5 && !meanflow && (!voice || voice.sourceType === "none");
  const slider = (label, key, min, max, step, enabled = available, extra = {}) => <Slider key={`${line.id}-${key}`} label={label} value={params[key] ?? (key === "numSteps" ? defaultSteps : DEFAULT_PARAMS[key])} min={min} max={max} step={step} disabled={!enabled} onChange={(value) => patchParams({ [key]: value, ...extra })} />;
  return <div className="line-inspector">
    <header><strong>台詞設定</strong><span>{index + 1}番目</span></header>
    {drama ? <p className="line-inspector-note">Drama3ではIrodori専用設定を使用しません。保存値は保持されます。</p> : !model.loaded ? <p className="line-inspector-note">モデルをロードすると設定できます。保存値は保持されます。</p> : null}
    {presetLibrary && <CaptionPresets key={voice?.apiProfileId || voice?.id || "unassigned"} library={presetLibrary} line={line} onApply={onPatch} />}
    <label className="line-inspector-field"><span>{v5 ? "Style Caption" : "Voice Design Caption"}</span><textarea rows={3} value={line.caption ?? ""} maxLength={v5 ? 1000 : undefined} disabled={!caption} onChange={(event) => onPatch({ caption: event.target.value, captionOverride: true })} placeholder="演技や話し方" /></label>
    {meanflow && <p className="line-inspector-note">MeanFlow：標準4ステップ。声質は参照音声、CFGは固定です。</p>}
    {v5 && !meanflow && <label className="line-inspector-field"><span>Voice Caption</span><textarea rows={3} value={line.voiceCaption ?? ""} disabled={!voiceCaption} maxLength={1000} onChange={(event) => onPatch({ voiceCaption: event.target.value })} placeholder="声質" />{caption && !voiceCaption && <small>参照音声または話者設定との併用はできません。</small>}</label>}
    <div className="line-inspector-controls">
      {slider("話速", "speed", 0.5, 2, 0.05)}
      {slider("声の寄せ具合", "cfgScaleSpeaker", 0, 12, 0.1, speaker && !meanflow)}
      {slider("Text CFG", "cfgScaleText", 0, 12, 0.1, available && !meanflow)}
      {slider(v5 ? "Voice CFG" : "Caption CFG", "cfgScaleCaption", 0, 12, 0.1, !meanflow && (v5 ? voiceCaption : caption))}
      {v5 && slider("Style CFG", "cfgScaleStyle", 0, 12, 0.1, caption && !meanflow)}
      {v5 && slider("Tag CFG", "cfgScaleTag", 0, 12, 0.1, available && !meanflow)}
      {slider("ステップ数", "numSteps", 1, 120, 1, available, { quality: "custom" })}
      <label className="line-inspector-inline"><span>品質</span><select value={params.quality} disabled={!available} onChange={(event) => { const quality = event.target.value; const preset = presets[quality]; if (quality === "auto") patchParams({ quality, numSteps: null }); else if (preset) patchParams({ quality, numSteps: preset.numSteps }); }}><option value="auto">モデル標準 ({defaultSteps} steps)</option><option value="custom">カスタム</option>{Object.entries(presets).map(([key, preset]) => <option key={key} value={key}>{preset.label}</option>)}</select></label>
      <label className="line-inspector-inline"><span>シード</span><input type="number" min={0} value={params.seed ?? ""} placeholder="ランダム" onChange={(event) => patchParams({ seed: event.target.value === "" ? null : Number(event.target.value) })} /></label>
    </div>
    {(v5 || emojiDirector) && !drama && onAnnotateAI && <button type="button" className="line-inspector-ai" onClick={onAnnotateAI} disabled={!canAnnotateAI || aiBusy}>{aiBusy ? "AI演技付与中…" : emojiDirector ? "AIで演技記号を付与" : "AIで演技タグを付与"}</button>}
    <details className="line-inspector-details"><summary>詳細設定</summary>
      {(v5 || emojiDirector) && !drama && <label className="line-inspector-field"><span>AIの演技方針</span><textarea rows={2} maxLength={1000} value={line.actingDirection ?? ""} onChange={(event) => onPatch({ actingDirection: event.target.value })} /></label>}
      {v5 && <><label className="line-inspector-field"><span>生成尺（秒・空欄で自動）</span><input type="number" min={0.1} max={60} step={0.1} value={line.seconds ?? ""} disabled={!available} onChange={(event) => onPatch({ seconds: event.target.value === "" ? null : Math.min(60, Math.max(0.1, Number(event.target.value))) })} /></label><label className="line-inspector-field"><span>続き生成：先行音声のローカルパス</span><input value={line.continuationWav ?? ""} disabled={!available} onChange={(event) => onPatch({ continuationWav: event.target.value })} /></label><label className="line-inspector-field"><span>先行音声の文字起こし</span><textarea rows={2} value={line.originalText ?? ""} disabled={!available} onChange={(event) => onPatch({ originalText: event.target.value })} /></label></>}
      <label className="line-inspector-field"><span>CFG方式</span><select value={params.cfgGuidanceMode} disabled={!available || meanflow} onChange={(event) => patchParams({ cfgGuidanceMode: event.target.value })}><option value="independent">Independent</option><option value="joint">Joint</option><option value="alternating">Alternating</option></select></label>
      <label className="line-inspector-field"><span>時間スケジュール</span><select value={params.tScheduleMode} disabled={!available || meanflow} onChange={(event) => patchParams({ tScheduleMode: event.target.value })}><option value="linear">Linear</option><option value="sway">Sway</option></select></label>
      {!v5 && [ ["Truncation", "truncationFactor", 0.05], ["Speaker KV Scale", "speakerKvScale", 0.1] ].map(([label, key, step]) => <label className="line-inspector-field" key={key}><span>{label}</span><input type="number" step={step} value={params[key] ?? ""} placeholder="無効" disabled={!available} onChange={(event) => patchParams({ [key]: event.target.value === "" ? null : Number(event.target.value) })} /></label>)}
    </details>
  </div>;
}
