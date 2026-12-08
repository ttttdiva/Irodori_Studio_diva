/** A qualified legacy voice name is a display label, not a new identity. */
export function voiceDisplayName(voice) {
  const full = String(voice?.name || "").trim() || "名称未設定";
  const match = full.match(/^(.+?)[｜|]\s*(.+)$/u);
  return match
    ? { name: match[2].trim(), work: match[1].trim(), full }
    : { name: full, work: "", full };
}

export function voiceOptionLabel(voice, voices = []) {
  const display = voiceDisplayName(voice);
  const ambiguous = voices.some(item => item.id !== voice.id && voiceDisplayName(item).name === display.name);
  return ambiguous && display.work ? display.full : display.name;
}
