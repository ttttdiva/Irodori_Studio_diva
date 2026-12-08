/** Pure helpers for rebasing page ruby/readings onto speech chunks. */

export function readingSpansForChunks(sourceText, chunks, readings) {
  const source = String(sourceText || "");
  const sourceChars = Array.from(source);
  const spans = Array.isArray(readings) ? readings : [];
  let sourceCursor = 0;
  return (Array.isArray(chunks) ? chunks : []).map((chunk) => {
    const value = String(chunk || "");
    const chunkChars = Array.from(value);
    const sourcePositions = [];
    let scan = sourceCursor;
    for (const character of chunkChars) {
      while (
        scan < sourceChars.length
        && sourceChars[scan] !== character
        && /\s/.test(sourceChars[scan])
      ) scan += 1;
      if (scan >= sourceChars.length || sourceChars[scan] !== character) break;
      sourcePositions.push(scan);
      scan += 1;
    }
    if (sourcePositions.length === chunkChars.length) {
      sourceCursor = sourcePositions[sourcePositions.length - 1] + 1;
    }
    const start = sourcePositions[0] ?? sourceCursor;
    const end = sourcePositions.at(-1) + 1 || start;
    return spans
      .filter((span) => (
        Number.isInteger(span?.start)
        && Number.isInteger(span?.end)
        && span.start >= start
        && span.end <= end
      ))
      .map((span) => {
        const first = sourcePositions.indexOf(span.start);
        const last = sourcePositions.indexOf(span.end - 1);
        if (first < 0 || last < first) return null;
        return { ...span, start: first, end: last + 1 };
      })
      .filter(Boolean);
  });
}

export function applyReadingSpans(text, readings) {
  const source = String(text || "");
  const chars = Array.from(source);
  const valid = (Array.isArray(readings) ? readings : [])
    .filter((span) => (
      Number.isInteger(span?.start)
      && Number.isInteger(span?.end)
      && span.start >= 0
      && span.end > span.start
      && span.end <= chars.length
      && chars.slice(span.start, span.end).join("") === span.surface
      && String(span.reading || "").trim()
    ))
    .sort((a, b) => b.start - a.start);
  for (const span of valid) {
    chars.splice(span.start, span.end - span.start, ...Array.from(String(span.reading).trim()));
  }
  return chars.join("");
}
