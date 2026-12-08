export function productionCommandForKey(event, inDialogue) {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return null;
  const key = event.key.toLowerCase();
  const control = event.ctrlKey || event.metaKey;
  if (key === "escape") return "cancel";
  if (control && !event.altKey) {
    if (key === "s" && !event.shiftKey) return "save";
    if (key === "k" && !event.shiftKey) return "palette";
    if (key === "d" && !event.shiftKey) return "duplicate";
    if (key === "enter") return event.shiftKey ? "sequence" : "play";
    if (inDialogue && key === "z") return event.shiftKey ? "redo" : "undo";
    if (inDialogue && key === "y" && !event.shiftKey) return "redo";
  }
  if (control || event.shiftKey) return null;
  if (event.altKey && key === "enter") return "annotate";
  if (!inDialogue) return null;
  if (event.altKey && key === "arrowup") return "previous";
  if ((event.altKey && key === "arrowdown") || (!event.altKey && key === "enter")) {
    return event.altKey ? "next" : "advance";
  }
  return null;
}
