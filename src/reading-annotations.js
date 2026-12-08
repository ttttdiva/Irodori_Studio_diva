/**
 * Shared reading annotation helpers.
 *
 * Annotation offsets intentionally use Unicode code points (the same unit as
 * Python's ``str`` indexes), rather than JavaScript UTF-16 code units.  Keep
 * these helpers pure so Script, Live and Reader can use the exact same stale
 * span and synthesis behaviour.
 */

/** @typedef {"english" | "heteronym" | "numeric"} AnnotationKind */

/**
 * @typedef {{ reading: string, label?: string }} AnnotationCandidate
 * @typedef {{ kind: AnnotationKind, start: number, end: number, surface: string,
 *   candidates: AnnotationCandidate[] }} DetectedAnnotation
 * @typedef {{ id: string, kind: AnnotationKind, start: number, end: number,
 *   surface: string, reading: string }} AppliedReading
 */

export const ANNOTATION_KIND_LABEL = Object.freeze({
  english: "英単語",
  heteronym: "同形異音",
  numeric: "数字・単位",
});

/** Return a stable-enough id in browsers and in the Node test runtime. */
export function newReadingId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  // UUID is only an identity for a pending UI edit.  The fallback avoids a
  // hard dependency on Node's crypto module and remains unique per process.
  return `reading-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

export function codePointLength(text) {
  return Array.from(String(text ?? "")).length;
}

function codePoints(text) {
  return Array.from(String(text ?? ""));
}

function finiteInteger(value) {
  return Number.isInteger(value) && Number.isFinite(value);
}

/** Slice a string using code-point offsets. */
export function sliceAt(text, start, end) {
  return codePoints(text).slice(start, end).join("");
}

/** True when two half-open code-point spans intersect. */
export function spansOverlap(aStart, aEnd, bStart, bEnd) {
  return aStart < bEnd && bStart < aEnd;
}

function validSpan(text, reading) {
  if (!reading || typeof reading !== "object") return false;
  const start = reading.start;
  const end = reading.end;
  if (!finiteInteger(start) || !finiteInteger(end) || start < 0 || start >= end) {
    return false;
  }
  if (end > codePointLength(text)) return false;
  if (typeof reading.surface !== "string") return false;
  return sliceAt(text, start, end) === reading.surface;
}

/**
 * Drop stale/malformed readings and overlapping spans.
 *
 * Existing edits are sorted by source position and then retained in their
 * original order for equal spans.  When two valid readings overlap, the first
 * one wins; this makes persistence/reload deterministic and prevents a later
 * splice from corrupting offsets.  Returned entries are newly allocated only
 * as an array; reading objects themselves are not mutated.
 */
export function validateReadings(text, readings) {
  const source = String(text ?? "");
  if (!Array.isArray(readings) || readings.length === 0) return [];
  const valid = readings
    .map((reading, index) => ({ reading, index }))
    .filter(({ reading }) => validSpan(source, reading))
    .sort((a, b) => (
      a.reading.start - b.reading.start ||
      a.reading.end - b.reading.end ||
      a.index - b.index
    ));

  const kept = [];
  for (const { reading } of valid) {
    if (kept.some((previous) => spansOverlap(
      previous.start,
      previous.end,
      reading.start,
      reading.end,
    ))) continue;
    kept.push(reading);
  }
  return kept;
}

/**
 * Build the text sent to synthesis while leaving the displayed source text
 * untouched.  Stale and overlapping entries are ignored as a safety net even
 * when callers did not explicitly validate their persisted line first.
 */
export function buildSynthText(text, readings) {
  const source = String(text ?? "");
  const chars = codePoints(source);
  const valid = validateReadings(source, readings).sort((a, b) => b.start - a.start);
  for (const reading of valid) {
    const replacement = codePoints(String(reading.reading ?? "").trim());
    if (replacement.length === 0) continue;
    chars.splice(reading.start, reading.end - reading.start, ...replacement);
  }
  return chars.join("");
}

export function synthTextForLine(text, applied) {
  return buildSynthText(text, applied ?? []);
}

/**
 * Rebase readings that are fully contained in a source substring. This keeps
 * Live's punctuation-aware segments on the same original-code-point contract
 * as Script without mutating the displayed text.
 */
export function readingsForRange(text, readings, start, end) {
  const source = String(text ?? "");
  const rangeStart = Math.max(0, Number(start) || 0);
  const rangeEnd = Math.min(codePointLength(source), Number(end) || 0);
  if (rangeEnd <= rangeStart) return [];
  return validateReadings(source, readings)
    .filter((reading) => reading.start >= rangeStart && reading.end <= rangeEnd)
    .map((reading) => ({ ...reading, start: reading.start - rangeStart, end: reading.end - rangeStart }));
}

/** Katakana → hiragana for heteronym input; all other code points unchanged. */
export function katakanaToHiragana(value) {
  let result = "";
  for (const character of String(value ?? "")) {
    const code = character.codePointAt(0);
    if (code !== undefined && code >= 0x30a1 && code <= 0x30f6) {
      result += String.fromCodePoint(code - 0x60);
    } else {
      result += character;
    }
  }
  return result;
}

export function readingForApply(kind, reading) {
  const value = String(reading ?? "").trim();
  return kind === "heteronym" ? katakanaToHiragana(value) : value;
}

/**
 * Normalize detector output for the review UI.  Heteronym candidates are
 * represented in hiragana and duplicate katakana/hiragana spellings collapse
 * to the first candidate (labels are retained from that first item).
 */
export function normalizeDetectedAnnotations(annotations) {
  if (!Array.isArray(annotations)) return [];
  return annotations.map((annotation) => {
    if (!annotation || annotation.kind !== "heteronym") return annotation;
    const candidates = [];
    const seen = new Set();
    for (const candidate of Array.isArray(annotation.candidates) ? annotation.candidates : []) {
      const reading = katakanaToHiragana(String(candidate?.reading ?? "").trim());
      if (!reading || seen.has(reading)) continue;
      seen.add(reading);
      candidates.push({ ...candidate, reading });
    }
    return { ...annotation, candidates };
  });
}

export function isNovelCandidate(annotation, reading) {
  const value = String(reading ?? "").trim();
  if (!value || !annotation) return false;
  const normalized = annotation.kind === "heteronym"
    ? katakanaToHiragana(value)
    : value;
  return !(Array.isArray(annotation.candidates) ? annotation.candidates : [])
    .some((candidate) => {
      const candidateReading = String(candidate?.reading ?? "").trim();
      return annotation.kind === "heteronym"
        ? katakanaToHiragana(candidateReading) === normalized
        : candidateReading === normalized;
    });
}

/** Remove detector warnings whose span is already covered by an applied edit. */
export function filterPendingAnnotations(detected, applied) {
  const readings = Array.isArray(applied) ? applied : [];
  return (Array.isArray(detected) ? detected : []).filter((annotation) => (
    !readings.some((reading) => spansOverlap(
      Number(reading?.start),
      Number(reading?.end),
      Number(annotation?.start),
      Number(annotation?.end),
    ))
  ));
}

/** Apply accepted reading edits after normalizing the selected spelling. */
export function appliedReadingFromAnnotation(annotation, reading, id = newReadingId()) {
  if (!annotation || typeof annotation !== "object") return null;
  const normalized = readingForApply(annotation.kind, reading);
  if (!normalized) return null;
  return {
    id,
    kind: annotation.kind,
    start: annotation.start,
    end: annotation.end,
    surface: annotation.surface,
    reading: normalized,
  };
}
