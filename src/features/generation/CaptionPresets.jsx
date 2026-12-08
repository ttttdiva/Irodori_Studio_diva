import React, { useState } from "react";
import { applyCaptionPreset, captionPresetModified } from "./caption-presets.js";
import "./caption-presets.css";

function newId() {
  return globalThis.crypto?.randomUUID?.() || `preset-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export function CaptionPresets({ library, line, onApply }) {
  const { presets, defaultPresetId, loading, error, available } = library;
  const [selectedId, setSelectedId] = useState("");
  const [name, setName] = useState("");
  const [caption, setCaption] = useState("");
  const [voiceCaption, setVoiceCaption] = useState("");
  const [includeVoice, setIncludeVoice] = useState(false);
  const [quickSaveOpen, setQuickSaveOpen] = useState(false);
  const [quickName, setQuickName] = useState("");
  const [quickVoice, setQuickVoice] = useState(false);
  const selected = presets.find((preset) => preset.id === selectedId);
  const applied = presets.find((preset) => preset.id === line?.captionPresetId);
  const run = (promise) => promise.catch(() => {});
  const select = (id) => {
    const preset = presets.find((item) => item.id === id);
    setSelectedId(id);
    setName(preset?.name ?? "");
    setCaption(preset?.caption ?? "");
    setVoiceCaption(preset?.voiceCaption ?? "");
    setIncludeVoice(preset?.voiceCaption != null);
  };
  const fromEditor = (id) => ({ id, name: name.trim(), caption, voiceCaption: includeVoice ? voiceCaption : null });
  const move = (direction) => {
    const index = presets.findIndex((p) => p.id === selectedId);
    const destination = index + direction;
    if (index < 0 || destination < 0 || destination >= presets.length) return;
    const reordered = [...presets];
    [reordered[index], reordered[destination]] = [reordered[destination], reordered[index]];
    run(library.reorder(reordered));
  };
  const quickSave = (event) => {
    event.preventDefault();
    if (!line || !quickName.trim() || loading) return;
    const preset = { id: newId(), name: quickName.trim(), caption: line.caption ?? "", voiceCaption: quickVoice ? line.voiceCaption ?? "" : null };
    run(library.save(preset).then(() => { setQuickName(""); setQuickVoice(false); setQuickSaveOpen(false); }));
  };
  return <div className="production-caption-presets">
    <div className="caption-presets-current">
      <span title={applied?.name}>{applied?.name || (line?.captionPresetId ? "適用元なし" : "プリセットなし")}{captionPresetModified(line) ? "（変更済み）" : ""}</span>
      <button type="button" disabled={!applied || !line || loading} onClick={() => onApply(applyCaptionPreset(applied))}>再適用</button>
    </div>
    {!available ? <p>保存済みボイスを選択してください。</p> : <>
      {!quickSaveOpen ? <button type="button" disabled={!line || loading} onClick={() => setQuickSaveOpen(true)}>台詞をプリセットとして保存</button> :
        <form className="caption-presets-quick-save" onSubmit={quickSave}>
          <label>新しいプリセット名 <input autoFocus value={quickName} maxLength={100} onChange={(event) => setQuickName(event.target.value)} /></label>
          <label><input type="checkbox" checked={quickVoice} onChange={(event) => setQuickVoice(event.target.checked)} /> Voice Caption を含める</label>
          <div className="caption-presets-actions"><button type="submit" disabled={loading || !quickName.trim()}>保存</button><button type="button" onClick={() => { setQuickSaveOpen(false); setQuickName(""); setQuickVoice(false); }}>キャンセル</button></div>
        </form>}
      <details className="caption-presets-manager">
        <summary>プリセット管理</summary>
        <label>プリセット <select value={selectedId} onChange={(event) => select(event.target.value)}>
          <option value="">新規</option>
          {presets.map((preset) => <option key={preset.id} value={preset.id}>{preset.name}{preset.id === defaultPresetId ? "（既定）" : ""}</option>)}
        </select></label>
        <label>名前 <input value={name} maxLength={100} onChange={(event) => setName(event.target.value)} /></label>
        <label>Style Caption <textarea value={caption} maxLength={1000} rows={2} onChange={(event) => setCaption(event.target.value)} /></label>
        <label><input type="checkbox" checked={includeVoice} onChange={(event) => setIncludeVoice(event.target.checked)} /> Voice Caption を含める</label>
        {includeVoice && <label>Voice Caption <textarea value={voiceCaption} maxLength={1000} rows={2} onChange={(event) => setVoiceCaption(event.target.value)} /></label>}
        <div className="caption-presets-actions">
          <button type="button" disabled={loading || !name.trim()} onClick={() => { const preset = fromEditor(newId()); run(library.save(preset).then(() => setSelectedId(preset.id))); }}>新規保存</button>
          <button type="button" disabled={loading || !selected || !name.trim()} onClick={() => run(library.save(fromEditor(selected.id)))}>上書き保存</button>
          <button type="button" disabled={loading || !selected} onClick={() => { const preset = { ...selected, id: newId(), name: `${selected.name} のコピー`.slice(0, 100) }; run(library.save(preset).then(() => { setSelectedId(preset.id); setName(preset.name); setCaption(preset.caption); setVoiceCaption(preset.voiceCaption ?? ""); setIncludeVoice(preset.voiceCaption != null); })); }}>複製</button>
          <button type="button" disabled={loading || !selected} onClick={() => run(library.setDefault(selected.id))}>既定に設定</button>
          <button type="button" disabled={loading || !selected || presets[0]?.id === selectedId} onClick={() => move(-1)}>↑</button>
          <button type="button" disabled={loading || !selected || presets.at(-1)?.id === selectedId} onClick={() => move(1)}>↓</button>
          <button type="button" disabled={loading || !selected} onClick={() => { run(library.remove(selected.id).then(() => select(""))); }}>削除</button>
        </div>
      </details>
      {error && <p role="alert">{error} <button type="button" onClick={library.refresh}>再読み込み</button></p>}
    </>}
  </div>;
}
