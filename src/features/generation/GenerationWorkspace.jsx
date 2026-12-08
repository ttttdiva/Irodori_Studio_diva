import { useState } from "react";
import { DotsSixVertical, Plus, SidebarSimple, UserSound } from "@phosphor-icons/react";
import { SortableList } from "../../components/SortableList.jsx";
import { IconButton } from "../../components/StudioUI.jsx";
import { VoiceThumbnail } from "../../components/VoiceThumbnail.jsx";
import { voiceDisplayName } from "./voice-display.js";
import "./GenerationWorkspace.css";

const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

function ResizeHandle({ side, value, onChange }) {
  const min = side === "left" ? 180 : 250;
  const max = side === "left" ? 360 : 480;
  const direction = side === "left" ? 1 : -1;
  return <div
    className="generation-resize"
    role="separator"
    aria-label={`${side === "left" ? "ボイス一覧" : "台詞設定"}の幅`}
    aria-orientation="vertical"
    aria-valuemin={min}
    aria-valuemax={max}
    aria-valuenow={value}
    tabIndex={0}
    onKeyDown={(event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      onChange(clamp(value + (event.key === "ArrowRight" ? 10 : -10) * direction, min, max));
    }}
    onPointerDown={(event) => {
      event.currentTarget.setPointerCapture(event.pointerId);
      event.currentTarget.dataset.startX = event.clientX;
      event.currentTarget.dataset.startWidth = value;
    }}
    onPointerMove={(event) => {
      if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
      const { startX, startWidth } = event.currentTarget.dataset;
      onChange(clamp(Number(startWidth) + (event.clientX - Number(startX)) * direction, min, max));
    }}
  />;
}

/** Three independently scrolling panes. The caller owns all production state. */
export function GenerationWorkspace({ left, children, right, status }) {
  const [leftWidth, setLeftWidth] = useState(232);
  const [rightWidth, setRightWidth] = useState(300);
  const [leftOpen, setLeftOpen] = useState(() => !window.matchMedia("(max-width: 1050px)").matches);
  const [rightOpen, setRightOpen] = useState(() => !window.matchMedia("(max-width: 1050px)").matches);
  const toggleVoices = <IconButton label="ボイス一覧の表示切り替え" aria-expanded={leftOpen} aria-controls={leftOpen ? "generation-voices" : undefined} onClick={() => setLeftOpen(!leftOpen)}><SidebarSimple size={16} /></IconButton>;
  const toggleSettings = <IconButton label="台詞設定の表示切り替え" aria-expanded={rightOpen} aria-controls={rightOpen ? "generation-settings" : undefined} onClick={() => setRightOpen(!rightOpen)}><SidebarSimple size={16} mirrored /></IconButton>;
  return <main className="generation-workspace" style={{ "--generation-left-width": `${leftWidth}px`, "--generation-right-width": `${rightWidth}px` }}>
    <div className={`generation-panes ${leftOpen ? "left-open" : ""} ${rightOpen ? "right-open" : ""}`}>
      {leftOpen && <><aside id="generation-voices" className="generation-pane generation-left" aria-label="ボイス一覧">{left}</aside><ResizeHandle side="left" value={leftWidth} onChange={setLeftWidth} /></>}
      <section className="generation-center" aria-label="台詞エディター">{children({ toggleVoices, toggleSettings })}</section>
      {rightOpen && <><ResizeHandle side="right" value={rightWidth} onChange={setRightWidth} /><aside id="generation-settings" className="generation-pane generation-right" aria-label="選択中の台詞の設定">{right}</aside></>}
    </div>
    {status && <footer className="generation-status" aria-live="polite">{status}</footer>}
  </main>;
}

/** Selecting a voice assigns it to the selected line; its caller owns defaults. */
export function GenerationVoiceSidebar({ voices, selectedVoiceId, onSelect, onReorder, onAdd, onManage, renderDefault }) {
  const [query, setQuery] = useState("");
  const filtered = voices.filter((voice) => (voice.name || "").toLocaleLowerCase("ja-JP").includes(query.trim().toLocaleLowerCase("ja-JP")));
  const renderVoice = (voice, index, sortable = {}) => {
    const display = voiceDisplayName(voice);
    return <div
    {...(sortable.containerProps || {})}
    className={`generation-voice-row ${voice.id === selectedVoiceId ? "selected" : ""} ${sortable.isDragging ? "sortable-source-hidden" : ""} ${sortable.overlay ? "sortable-overlay-item" : ""}`}
  >
    <button type="button" className="generation-voice-handle" {...(sortable.handleProps || {})} aria-label={`${voice.name}を並び替え`} disabled={Boolean(query.trim()) || sortable.overlay} title={query.trim() ? "検索を解除すると並び替えできます" : "ボイスを並び替え"}><DotsSixVertical size={17} /></button>
    <button type="button" className="generation-voice-select" title={display.full} aria-label={display.full} aria-pressed={voice.id === selectedVoiceId} onClick={() => onSelect(voice.id)} onKeyDown={(event) => {
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      event.preventDefault();
      const buttons = Array.from(event.currentTarget.closest(".generation-voice-sidebar").querySelectorAll(".generation-voice-select"));
      const next = buttons[clamp(buttons.indexOf(event.currentTarget) + (event.key === "ArrowDown" ? 1 : -1), 0, buttons.length - 1)];
      next?.focus();
      next?.click();
    }} tabIndex={sortable.overlay ? -1 : undefined}>
      <VoiceThumbnail voice={voice} size={32} /><span className="generation-voice-label"><strong>{display.name}</strong>{display.work && <small>{display.work}</small>}</span>
    </button>
    {renderDefault?.(voice)}
  </div>;
  };
  return <div className="generation-voice-sidebar">
    <div className="generation-sidebar-heading"><strong>ボイス</strong><div><button type="button" onClick={onAdd} aria-label="ボイスを追加" title="ボイスを追加"><Plus size={17} /></button><button type="button" onClick={onManage} aria-label="ボイスを管理" title="ボイスを管理"><UserSound size={17} /></button></div></div>
    <label className="generation-voice-search"><span className="sr-only">ボイスを検索</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="ボイスを検索" /></label>
    <p className="generation-sidebar-hint">選択中の台詞に割り当てます</p>
    {filtered.length ? <SortableList items={filtered} label="ボイス" onReorder={(next) => { if (!query.trim()) onReorder(next); }} renderItem={renderVoice} renderOverlay={(voice, index) => renderVoice(voice, index, { overlay: true })} /> : <p className="generation-sidebar-hint">ボイスが見つかりません</p>}
  </div>;
}
