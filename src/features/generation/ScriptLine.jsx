import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { DotsSixVertical, DotsThree, Play, SpinnerGap } from "@phosphor-icons/react";
import { audioUrl } from "../../api.js";
import { IrodoriTagTextarea } from "../../irodori-tags/IrodoriTagTextarea.jsx";
import { voiceDisplayName, voiceOptionLabel } from "./voice-display.js";

function lineStatus(line) {
  if (line.status === "queued") return "待機中";
  if (line.status === "running") return "生成中";
  if (line.status === "cancelled") return "停止";
  if (line.status === "failed") return "失敗";
  if (line.audioFile && line.stale) return "要再生成";
  return line.audioFile ? "生成済み" : "未生成";
}

export function ScriptLine({ line, index, sortable = {}, voice, voices, presets = [], selected, speaking, canGenerate, isV5, textareaRef, onSelect, onTextChange, onTextSelection, onChangeVoice, onApplyPreset, onDuplicate, onAnnotateReading, onCandidates, onRegenerate, onPlay, onChooseTake, onRemove, onEmoji, aiBusy }) {
  const overlay = Boolean(sortable.overlay);
  const generating = ["queued", "running"].includes(line.status);
  const canPlay = line.audioFile && !line.stale;
  const editor = useRef(null);
  const menuButton = useRef(null);
  const menuRef = useRef(null);
  const [menu, setMenu] = useState(null);
  useEffect(() => { if (menu) menuRef.current?.querySelector("button:not(:disabled), a")?.focus(); }, [menu]);
  useLayoutEffect(() => {
    const node = editor.current;
    if (!node) return undefined;
    const resize = () => {
      if (CSS.supports("field-sizing", "content")) { node.style.removeProperty("height"); return; }
      node.style.height = "0px";
      const style = getComputedStyle(node);
      const borders = parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth);
      node.style.height = `${node.scrollHeight + borders}px`;
    };
    resize();
    let lastWidth = node.getBoundingClientRect().width;
    const widthObserver = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => {
      const width = node.getBoundingClientRect().width;
      if (width !== lastWidth) { lastWidth = width; resize(); }
    });
    widthObserver?.observe(node);
    return () => widthObserver?.disconnect();
  }, [line.text, isV5, overlay]);
  const closeMenu = () => { setMenu(null); menuButton.current?.focus(); };
  const action = (fn) => { closeMenu(); fn?.(); };
  const missingPreset = line.captionPresetId && !presets.some((preset) => preset.id === line.captionPresetId);
  return <article {...(sortable.containerProps || {})} className={`generation-line ${selected ? "selected" : ""} ${speaking ? "speaking" : ""} ${sortable.isDragging ? "sortable-source-hidden" : ""} ${overlay ? "sortable-overlay-item" : ""}`} aria-hidden={overlay || undefined} onClick={overlay ? undefined : onSelect} onFocusCapture={overlay ? undefined : onSelect}>
    <button {...(sortable.handleProps || {})} className="generation-line-handle" type="button" aria-label={`${index + 1}番目の台詞を並び替え`} tabIndex={overlay ? -1 : undefined}><DotsSixVertical size={17} /></button>
    <span className="generation-line-number" aria-hidden="true">{index + 1}</span>
    <select className="generation-line-voice" title={voiceDisplayName(voice).full} value={voice?.id || ""} aria-label={`${index + 1}番目の台詞のボイス`} disabled={generating || overlay} onChange={(event) => onChangeVoice(event.target.value)}>{voices.map((item) => <option key={item.id} value={item.id}>{voiceOptionLabel(item, voices)}</option>)}</select>
    <select className="generation-line-preset" value={line.captionPresetId || ""} aria-label={`${index + 1}番目の台詞のキャプションプリセット`} disabled={overlay} onChange={(event) => onApplyPreset(presets.find((item) => item.id === event.target.value) || null)}>
      <option value="">プリセットなし</option>
      {missingPreset && <option value={line.captionPresetId} disabled>適用元なし</option>}
      {presets.map((preset) => <option key={preset.id} value={preset.id}>{preset.name}</option>)}
    </select>
    <div className="generation-line-text"><IrodoriTagTextarea enabled={!overlay && isV5} showTools={false} ref={(node) => { editor.current = node; if (typeof textareaRef === "function") textareaRef(node); else if (textareaRef) textareaRef.current = node; }} value={line.text} rows={1} wrap="soft" placeholder="台詞を入力" aria-label={`${index + 1}番目の台詞`} readOnly={overlay} tabIndex={overlay ? -1 : undefined} onValueChange={onTextChange} onSelect={(event) => onTextSelection(event.currentTarget)} onKeyUp={(event) => onTextSelection(event.currentTarget)} onClick={(event) => onTextSelection(event.currentTarget)} /></div>
    <span className={`generation-line-status ${line.status === "failed" ? "error" : ""}`} title={line.error || lineStatus(line)}>{aiBusy ? "AI処理中" : speaking ? "再生中" : lineStatus(line)}</span>
    <button type="button" className="generation-line-play" aria-label={canPlay ? "再生" : "生成して再生"} title={canPlay ? "再生" : "生成して再生"} disabled={overlay || (!canGenerate && !canPlay) || generating} onClick={onPlay}>{generating ? <SpinnerGap className="spin" size={17} /> : <Play size={17} weight="fill" />}</button>
    <button ref={menuButton} type="button" className="generation-line-menu-button" aria-label="台詞の操作" aria-haspopup="menu" aria-expanded={Boolean(menu)} disabled={overlay} onClick={(event) => { const r = event.currentTarget.getBoundingClientRect(); setMenu(menu ? null : { top: Math.min(r.bottom, window.innerHeight - 280), right: window.innerWidth - r.right }); }}><DotsThree size={20} weight="bold" /></button>
    {menu && createPortal(<><div className="generation-menu-backdrop" onClick={closeMenu} /><div ref={menuRef} className="generation-line-menu" role="menu" style={{ top: Math.max(4, menu.top), right: Math.max(4, menu.right) }} onKeyDown={(event) => {
      if (event.key === "Escape") { event.stopPropagation(); closeMenu(); return; }
      if (event.key === "Tab") { event.preventDefault(); closeMenu(); return; }
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const items = Array.from(event.currentTarget.querySelectorAll("button:not(:disabled), a"));
        const current = items.indexOf(document.activeElement);
        items[(current + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
      }
    }}>
      <button role="menuitem" onClick={() => action(onDuplicate)}>台詞を複製</button>
      <button role="menuitem" disabled={generating} onClick={() => action(onAnnotateReading)}>読み注釈を編集{line.readings?.length ? ` (${line.readings.length})` : ""}</button>
      {!isV5 && onEmoji && <button role="menuitem" onClick={(event) => { setMenu(null); onEmoji(event); }}>演技記号を挿入</button>}
      <button role="menuitem" disabled={!canGenerate || generating || (line.takes || []).length >= 4} onClick={() => action(onCandidates)}>候補テイクを生成</button>
      <button role="menuitem" disabled={!canGenerate || generating} onClick={() => action(onRegenerate)}>新しいテイクを生成</button>
      {(line.takes || []).map((take, takeIndex) => <button role="menuitemradio" aria-checked={take.id === line.selectedTakeId} disabled={generating} key={take.id} onClick={() => action(() => onChooseTake(take.id))}>テイク {takeIndex + 1}{take.stale ? "（旧設定）" : ""}</button>)}
      {line.audioFile && <a role="menuitem" href={audioUrl(line.audioFile)} download onClick={closeMenu}>WAVを保存</a>}
      <button role="menuitem" disabled={!onRemove} onClick={() => action(onRemove)}>台詞を削除</button>
    </div></>, document.body)}
  </article>;
}
