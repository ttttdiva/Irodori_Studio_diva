import { validateReadings } from "../../reading-annotations.js";

function spokenPositions(text) {
  const tags = /\[([a-z0-9 ',\-]+)\]|<\/?(?:whisper|emphasis|soft|fast|slow|stress|forceful)>/g;
  const characters = [];
  const positions = [];
  let offset = 0;
  let cursor = 0;
  const append = (segment) => {
    for (const character of segment) {
      characters.push(character);
      positions.push(offset++);
    }
  };
  for (const match of text.matchAll(tags)) {
    append(text.slice(cursor, match.index));
    offset += Array.from(match[0]).length;
    cursor = match.index + match[0].length;
  }
  append(text.slice(cursor));
  return { text: characters.join(""), positions };
}

export function remapTaggedReadings(before, after, readings) {
  if (!readings?.length) return [];
  const original = spokenPositions(before);
  const tagged = spokenPositions(after);
  if (original.text !== tagged.text) return validateReadings(after, readings);
  const spokenIndexes = new Map(original.positions.map((offset, index) => [offset, index]));
  const remapped = readings.flatMap((reading) => {
    const start = tagged.positions[spokenIndexes.get(reading.start)];
    const last = tagged.positions[spokenIndexes.get(reading.end - 1)];
    return start === undefined || last === undefined ? [] : [{ ...reading, start, end: last + 1 }];
  });
  return validateReadings(after, remapped);
}


// Exact code-point insertion mapping. Unlike stripping all emoji from both
// strings, this distinguishes ordinary/authored emoji from newly inserted ones.
export function remapInsertedReadings(before, after, readings, insertions, reverse = false) {
  const source = Array.from(reverse ? after : before);
  const expected = reverse ? before : after;
  if (!Array.isArray(insertions)) return [];
  let shift = 0;
  let last = -1;
  const ranges = [];
  const rendered = [...source];
  for (const insertion of insertions) {
    const { position, text } = insertion;
    if (!Number.isInteger(position) || position <= last || position < 0 || position > source.length || typeof text !== "string" || !text) return [];
    const chars = Array.from(text);
    const start = position + shift;
    rendered.splice(start, 0, ...chars);
    ranges.push({ position, start, end: start + chars.length, length: chars.length });
    shift += chars.length;
    last = position;
  }
  if (rendered.join("") !== expected) return [];
  const remapped = validateReadings(before, readings).flatMap((reading) => {
    if (reverse) {
      if (ranges.some(r => r.start < reading.end && reading.start < r.end)) return [];
      const offset = ranges.filter(r => r.end <= reading.start).reduce((n, r) => n + r.length, 0);
      return [{ ...reading, start: reading.start - offset, end: reading.end - offset }];
    }
    if (ranges.some(r => reading.start < r.position && r.position < reading.end)) return [];
    const offset = ranges.filter(r => r.position <= reading.start).reduce((n, r) => n + r.length, 0);
    return [{ ...reading, start: reading.start + offset, end: reading.end + offset }];
  });
  return validateReadings(after, remapped);
}

export function directorAnnotationFormat(model) {
  if (!model?.loaded) return null;
  return model.irodori_version === 5 ? "v5_tag" :
    model.director_annotation_format === "v4_emoji" ? "v4_emoji" : null;
}
