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
