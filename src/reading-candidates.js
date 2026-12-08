/**
 * Pure-JavaScript numeric annotation detection.
 *
 * This is deliberately bounded and deterministic: it has no dictionary or
 * model dependency, and only emits candidates for numeric surfaces for which
 * the notation can be parsed locally.  Offsets returned by detectNumeric are
 * Unicode code-point offsets so that they can be passed directly to
 * reading-annotations.js.
 */

const DIGIT_HIRAGANA = Object.freeze({
  0: "ぜろ", 1: "いち", 2: "に", 3: "さん", 4: "よん",
  5: "ご", 6: "ろく", 7: "なな", 8: "はち", 9: "きゅう",
});
const DIGIT_KATAKANA = Object.freeze({
  0: "ゼロ", 1: "イチ", 2: "ニ", 3: "サン", 4: "ヨン",
  5: "ゴ", 6: "ロク", 7: "ナナ", 8: "ハチ", 9: "キュウ",
});
const DIGIT_KANJI = Object.freeze(["零", "一", "二", "三", "四", "五", "六", "七", "八", "九"]);

const DAY_READINGS = Object.freeze({
  1: "ついたち", 2: "ふつか", 3: "みっか", 4: "よっか", 5: "いつか",
  6: "むいか", 7: "なのか", 8: "ようか", 9: "ここのか", 10: "とおか",
  11: "じゅういちにち", 12: "じゅうににち", 13: "じゅうさんにち",
  14: "じゅうよっか", 15: "じゅうごにち", 16: "じゅうろくにち",
  17: "じゅうしちにち", 18: "じゅうはちにち", 19: "じゅうくにち",
  20: "はつか", 21: "にじゅういちにち", 22: "にじゅうににち",
  23: "にじゅうさんにち", 24: "にじゅうよっか", 25: "にじゅうごにち",
  26: "にじゅうろくにち", 27: "にじゅうしちにち", 28: "にじゅうはちにち",
  29: "にじゅうくにち", 30: "さんじゅうにち", 31: "さんじゅういちにち",
});
const MONTH_READINGS = Object.freeze({
  1: "いちがつ", 2: "にがつ", 3: "さんがつ", 4: "しがつ", 5: "ごがつ",
  6: "ろくがつ", 7: "しちがつ", 8: "はちがつ", 9: "くがつ", 10: "じゅうがつ",
  11: "じゅういちがつ", 12: "じゅうにがつ",
});
const HOUR_READINGS = Object.freeze({ 4: "よじ", 7: "しちじ", 9: "くじ" });
const MINUTE_SOUND_CHANGES = Object.freeze({
  1: "いっぷん", 3: "さんぷん", 4: "よんぷん", 6: "ろっぷん",
  8: "はっぷん", 10: "じゅっぷん",
});

// The same bounded counter set shipped by TK's counter_words.json.  The
// special forms cover the common irregular readings; regular values fall back
// to number + counter, keeping detection useful for larger values.
const COUNTER_SPECIAL = Object.freeze({
  "本": { 1: "いっぽん", 3: "さんぼん", 6: "ろっぽん", 8: "はっぽん", 10: "じゅっぽん" },
  "匹": { 1: "いっぴき", 3: "さんびき", 6: "ろっぴき", 8: "はっぴき", 10: "じゅっぴき" },
  "個": { 1: "いっこ", 6: "ろっこ", 8: "はっこ", 10: "じゅっこ" },
  "人": { 1: "ひとり", 2: "ふたり" },
  "杯": { 1: "いっぱい", 3: "さんばい", 6: "ろっぱい", 8: "はっぱい", 10: "じゅっぱい" },
  "枚": { 1: "いちまい", 8: "はちまい", 10: "じゅうまい" },
  "冊": { 1: "いっさつ", 3: "さんさつ", 6: "ろっさつ", 8: "はっさつ", 10: "じゅっさつ" },
  "台": { 1: "いちだい" },
  "階": { 1: "いっかい", 3: "さんがい", 6: "ろっかい", 8: "はっかい", 10: "じゅっかい" },
  "歳": { 1: "いっさい", 8: "はっさい", 10: "じゅっさい" },
  "分": { 1: "いっぷん", 3: "さんぷん", 4: "よんぷん", 6: "ろっぷん", 8: "はっぷん", 10: "じゅっぷん" },
  "秒": { 1: "いちびょう" },
  "年": { 1: "いちねん" },
  "月": { 1: "いちがつ", 4: "しがつ", 7: "しちがつ", 9: "くがつ", 10: "じゅうがつ", 12: "じゅうにがつ" },
  "日": {
    1: "ついたち", 2: "ふつか", 3: "みっか", 4: "よっか", 5: "いつか", 6: "むいか",
    7: "なのか", 8: "ようか", 9: "ここのか", 10: "とおか", 14: "じゅうよっか",
    20: "はつか", 24: "にじゅうよっか",
  },
});
const UNIT_READINGS = Object.freeze({
  "%": ["ぱーせんと", "パーセント"], "％": ["ぱーせんと", "パーセント"],
  km: ["きろめーとる", "キロメートル"], kg: ["きろぐらむ", "キログラム"],
  cm: ["せんちめーとる", "センチメートル"], mm: ["みりめーとる", "ミリメートル"],
  m: ["めーとる", "メートル"], g: ["ぐらむ", "グラム"], 円: ["えん", "エン"],
  時: ["じ", "ジ"], 分: ["ふん", "フン"], 秒: ["びょう", "ビョウ"],
  年: ["ねん", "ネン"], 月: ["がつ", "ガツ"], 日: ["にち", "ニチ"],
});

const COUNTER_PATTERN = "本|匹|個|人|杯|枚|冊|台|階|歳|分|秒|年|月|日";
const UNIT_PATTERN = "%|％|km|kg|cm|mm|m|g|円";
const DIGITS = "0-9０-９";

/** Full-width digits → ASCII digits; full-width punctuation used by patterns. */
export function normalizeNumericSurface(value) {
  return String(value ?? "")
    .replace(/[０-９]/g, (digit) => String.fromCharCode(digit.charCodeAt(0) - 0xfee0))
    .replace(/[：]/g, ":")
    .replace(/[／]/g, "/")
    .replace(/[．]/g, ".")
    .replace(/[－−]/g, "-");
}

export const normalizeAsciiDigits = normalizeNumericSurface;

function integerToHiragana(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || !Number.isInteger(n)) return "";
  if (n === 0) return DIGIT_HIRAGANA[0];
  if (n < 0) return `まいなす${integerToHiragana(-n)}`;
  if (n < 10) return DIGIT_HIRAGANA[n];
  if (n < 100) {
    const [tens, ones] = [Math.floor(n / 10), n % 10];
    const head = tens === 1 ? "じゅう" : `${DIGIT_HIRAGANA[tens]}じゅう`;
    return ones ? `${head}${DIGIT_HIRAGANA[ones]}` : head;
  }
  if (n < 1000) {
    const hundreds = Math.floor(n / 100);
    const rest = n % 100;
    let head = hundreds === 1 ? "ひゃく" : `${DIGIT_HIRAGANA[hundreds]}ひゃく`;
    if (hundreds === 3) head = "さんびゃく";
    if (hundreds === 6) head = "ろっぴゃく";
    if (hundreds === 8) head = "はっぴゃく";
    return rest ? `${head}${integerToHiragana(rest)}` : head;
  }
  if (n < 10000) {
    const thousands = Math.floor(n / 1000);
    const rest = n % 1000;
    let head = thousands === 1 ? "せん" : `${DIGIT_HIRAGANA[thousands]}せん`;
    if (thousands === 3) head = "さんぜん";
    if (thousands === 8) head = "はっせん";
    return rest ? `${head}${integerToHiragana(rest)}` : head;
  }
  // A bounded, stable fallback (and avoids precision surprises for huge input).
  return String(Math.trunc(n)).split("").map((digit) => DIGIT_HIRAGANA[digit] ?? digit).join("");
}

function integerToKanji(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || !Number.isInteger(n) || n < 0) return String(value);
  if (n === 0) return "零";
  if (n < 10) return DIGIT_KANJI[n];
  if (n < 100) {
    const tens = Math.floor(n / 10);
    const ones = n % 10;
    return `${tens === 1 ? "" : DIGIT_KANJI[tens]}十${ones ? DIGIT_KANJI[ones] : ""}`;
  }
  if (n < 1000) {
    const hundreds = Math.floor(n / 100);
    const rest = n % 100;
    return `${hundreds === 1 ? "" : DIGIT_KANJI[hundreds]}百${rest ? integerToKanji(rest) : ""}`;
  }
  if (n < 10000) {
    const thousands = Math.floor(n / 1000);
    const rest = n % 1000;
    return `${thousands === 1 ? "" : DIGIT_KANJI[thousands]}千${rest ? integerToKanji(rest) : ""}`;
  }
  return String(Math.trunc(n)).split("").map((digit) => DIGIT_KANJI[digit] ?? digit).join("");
}

function toKatakana(value) {
  let result = "";
  for (const character of String(value)) {
    const code = character.codePointAt(0);
    // The contiguous hiragana/katakana blocks include voiced and semi-voiced
    // kana (ぎ/ぼ/ゔ etc.), unlike a small hand-written table.
    result += code !== undefined && code >= 0x3041 && code <= 0x3096
      ? String.fromCodePoint(code + 0x60)
      : character;
  }
  return result;
}

function digitByDigit(value, mode = "hiragana") {
  const normalized = normalizeNumericSurface(value);
  return normalized.split("").map((digit) => {
    if (!(digit in DIGIT_HIRAGANA)) return digit;
    if (mode === "katakana") return DIGIT_KATAKANA[digit];
    if (mode === "kanji") return DIGIT_KANJI[Number(digit)];
    return DIGIT_HIRAGANA[digit];
  }).join("");
}

function numberToHiragana(value) {
  const normalized = normalizeNumericSurface(value);
  if (/^\d+$/.test(normalized)) return integerToHiragana(Number(normalized));
  const decimal = normalized.match(/^(\d+)\.(\d+)$/);
  if (!decimal) return normalized;
  return `${integerToHiragana(Number(decimal[1]))}てん${digitByDigit(decimal[2], "hiragana")}`;
}

function monthReading(month) {
  return MONTH_READINGS[month] ?? `${integerToHiragana(month)}がつ`;
}
function dayReading(day) {
  return DAY_READINGS[day] ?? `${integerToHiragana(day)}にち`;
}
function hourReading(hour) {
  return HOUR_READINGS[hour] ?? `${integerToHiragana(hour)}じ`;
}
function minuteReading(minute) {
  if (!minute) return "";
  return MINUTE_SOUND_CHANGES[minute] ?? `${integerToHiragana(minute)}ふん`;
}
function secondReading(second) {
  return second ? `${integerToHiragana(second)}びょう` : "";
}
function timeReading(hour, minute, second = 0) {
  return `${hourReading(hour)}${minuteReading(minute)}${secondReading(second)}`;
}

function pushCandidate(out, reading, label, surface = "") {
  const value = String(reading ?? "");
  if (!value || value === surface || out.some((entry) => entry.reading === value)) return;
  out.push({ reading: value, label });
}

function parseDate(surface) {
  const match = normalizeNumericSurface(surface).match(/^(\d{4})[\/-年](\d{1,2})[\/-月](\d{1,2})日?$/);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  return month >= 1 && month <= 12 && day >= 1 && day <= 31 ? { year, month, day } : null;
}

function parseTime(surface) {
  const normalized = normalizeNumericSurface(surface);
  const colon = normalized.match(/^(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?$/);
  if (colon) return { hour: Number(colon[1]), minute: Number(colon[2]), second: Number(colon[3] ?? 0) };
  const jp = normalized.match(/^(\d{1,2})時(?:(\d{1,2})分)?(?:(\d{1,2})秒)?$/);
  if (jp) return { hour: Number(jp[1]), minute: Number(jp[2] ?? 0), second: Number(jp[3] ?? 0) };
  return null;
}

function validTime(time) {
  return time && time.hour >= 0 && time.hour <= 24 && time.minute >= 0 && time.minute <= 59 && time.second >= 0 && time.second <= 59;
}

function fractionPair(surface) {
  const match = normalizeNumericSurface(surface).match(/^(\d{1,4})\/(\d{1,4})$/);
  return match ? { numerator: Number(match[1]), denominator: Number(match[2]) } : null;
}

function numericParts(surface) {
  const normalized = normalizeNumericSurface(surface);
  const counter = normalized.match(new RegExp(`^([0-9]+(?:\\.[0-9]+)?)(${COUNTER_PATTERN})$`));
  if (counter) return { number: counter[1], unit: counter[2] };
  const unit = normalized.match(new RegExp(`^([0-9]+(?:\\.[0-9]+)?)(${UNIT_PATTERN})$`));
  if (unit) return { number: unit[1], unit: unit[2] };
  const ordinal = normalized.match(/^(?:第([0-9]+)|([0-9]+)番目)$/);
  if (ordinal) return { number: ordinal[1] ?? ordinal[2], unit: "" };
  const digits = normalized.match(/[0-9]+(?:\.[0-9]+)?/);
  return { number: digits?.[0] ?? "", unit: "" };
}

function counterReading(numberText, counter) {
  const normalized = normalizeNumericSurface(numberText);
  const integer = /^\d+$/.test(normalized);
  if (!integer && !/^\d+\.\d+$/.test(normalized)) return null;
  if (integer) {
    const value = Number(normalized);
    const special = COUNTER_SPECIAL[counter]?.[value];
    if (special) return special;
  }
  return `${numberToHiragana(normalized)}${counter}`;
}

/**
 * Return candidate readings for one numeric surface.  ``pattern`` may be one
 * of version/time/date/fraction_date/ordinal/range/counter/unit_suffix or a
 * plain integer/decimal fallback.
 */
export function candidatesForNumber(surface, numPart = "", unitPart = "", pattern = "plain") {
  const original = String(surface ?? "");
  const normalized = normalizeNumericSurface(original);
  const out = [];

  if (pattern === "version") {
    const version = normalized.replace(/^v/i, "");
    pushCandidate(out, `バージョン${version.replace(/\./g, "てん")}`, "バージョン");
    return out;
  }

  if (pattern === "fraction_date") {
    const pair = fractionPair(original);
    if (!pair) return out;
    const { numerator, denominator } = pair;
    if (numerator >= 1 && numerator <= 12 && denominator >= 1 && denominator <= 31) {
      pushCandidate(out, `${numerator}月${denominator}日`, "日付", original);
    }
    pushCandidate(out, `${denominator}分の${numerator}`, "分数", original);
    if (numerator >= 0 && numerator <= 24 && denominator >= 0 && denominator <= 59) {
      pushCandidate(out, `${numerator}時${denominator}分`, "時刻", original);
    }
    if (numerator >= 1 && numerator <= 12 && denominator >= 1 && denominator <= 31) {
      pushCandidate(out, `${monthReading(numerator)}${dayReading(denominator)}`, "日付読み", original);
    }
    pushCandidate(out, `${integerToHiragana(denominator)}ぶんの${integerToHiragana(numerator)}`, "分数読み", original);
    if (numerator >= 0 && numerator <= 24 && denominator >= 0 && denominator <= 59) {
      pushCandidate(out, timeReading(numerator, denominator), "時刻読み", original);
    }
    return out;
  }

  if (pattern === "date") {
    const date = parseDate(original);
    if (!date) return out;
    pushCandidate(out, `${date.year}年${date.month}月${date.day}日`, "日付", original);
    pushCandidate(out, `${integerToHiragana(date.year)}ねん${monthReading(date.month)}${dayReading(date.day)}`, "日付読み", original);
    return out;
  }

  if (pattern === "time" || pattern === "time_jp") {
    const time = parseTime(original);
    if (!validTime(time)) return out;
    const notation = time.second
      ? `${time.hour}時${time.minute}分${time.second}秒`
      : time.minute
        ? `${time.hour}時${time.minute}分`
        : `${time.hour}時`;
    pushCandidate(out, notation, "時刻", original);
    pushCandidate(out, timeReading(time.hour, time.minute, time.second), "時刻読み", original);
    return out;
  }

  if (pattern === "ordinal") {
    const { number } = numericParts(original);
    pushCandidate(out, `だい${number}`, "序数", original);
    pushCandidate(out, `${number}ばんめ`, "番目", original);
    return out;
  }

  if (pattern === "range") {
    // A range is intentionally an unchanged candidate; users can still choose
    // it in the review UI without silently guessing a context-dependent unit.
    out.push({ reading: original, label: "範囲" });
    return out;
  }

  const parts = numericParts(original);
  const number = normalizeNumericSurface(numPart || parts.number);
  const unit = unitPart || parts.unit;
  if (pattern === "counter" && unit) {
    const hiragana = counterReading(number, unit);
    if (hiragana) {
      pushCandidate(out, hiragana, "ひらがな", original);
      pushCandidate(out, toKatakana(hiragana), "カタカナ", original);
    }
    return out;
  }
  if (pattern === "unit_suffix" && unit) {
    const unitPair = UNIT_READINGS[unit] ?? [unit, unit];
    const numberHiragana = numberToHiragana(number);
    pushCandidate(out, `${numberHiragana}${unitPair[0]}`, "ひらがな", original);
    pushCandidate(out, `${toKatakana(numberHiragana)}${unitPair[1]}`, "カタカナ", original);
    return out;
  }

  if (/^\d+$/.test(number)) {
    const numericValue = Number(number);
    pushCandidate(out, integerToHiragana(numericValue), "数", original);
    pushCandidate(out, toKatakana(integerToHiragana(numericValue)), "カタカナ", original);
    pushCandidate(out, integerToKanji(numericValue), "漢数字", original);
    if (number.length >= 2) {
      pushCandidate(out, digitByDigit(number, "hiragana"), "桁読み", original);
      pushCandidate(out, digitByDigit(number, "katakana"), "桁読みカタカナ", original);
    }
  } else if (/^\d+\.\d+$/.test(number)) {
    const [whole, fraction] = number.split(".");
    pushCandidate(out, `${integerToHiragana(Number(whole))}てん${digitByDigit(fraction, "hiragana")}`, "小数", original);
    pushCandidate(out, `${toKatakana(integerToHiragana(Number(whole)))}テン${digitByDigit(fraction, "katakana")}`, "小数カタカナ", original);
  }
  return out;
}

// More specific patterns must run first; the used code-point mask prevents a
// plain integer match from splitting a date or counter into nested hits.
const PATTERNS = [
  ["version", new RegExp(`v[${DIGITS}]+(?:[\\.．][${DIGITS}]+)+`, "i")],
  ["time_jp", new RegExp(`[${DIGITS}]{1,2}時[${DIGITS}]{1,2}分(?:[${DIGITS}]{1,2}秒)?`)],
  ["time", new RegExp(`[${DIGITS}]{1,2}[:：][${DIGITS}]{1,2}(?:[:：][${DIGITS}]{1,2})?`)],
  ["date", new RegExp(`[${DIGITS}]{4}[\\/／\\-年][${DIGITS}]{1,2}[\\/／\\-月][${DIGITS}]{1,2}日?`)],
  ["fraction_date", new RegExp(`[${DIGITS}]{1,4}[\\/／][${DIGITS}]{1,4}`)],
  ["ordinal", new RegExp(`第[${DIGITS}]+|[${DIGITS}]+番目`)],
  ["range", new RegExp(`[${DIGITS}]+[〜~\\-－−][${DIGITS}]+(?:${COUNTER_PATTERN})?`)],
  ["counter", new RegExp(`[${DIGITS}]+(?:[\\.．][${DIGITS}]+)?(?:${COUNTER_PATTERN})`)],
  ["unit_suffix", new RegExp(`[${DIGITS}]+(?:[\\.．][${DIGITS}]+)?(?:${UNIT_PATTERN})`)],
  ["decimal", new RegExp(`[${DIGITS}]+[\\.．][${DIGITS}]+`)],
  ["integer", new RegExp(`[${DIGITS}]+`)],
];

function codePointOffset(text, utf16Offset) {
  return Array.from(text.slice(0, utf16Offset)).length;
}

/** Detect numeric spans and deterministic candidates in source order. */
export function detectNumeric(text) {
  const source = String(text ?? "");
  if (!source) return [];
  const used = new Array(Array.from(source).length).fill(false);
  const hits = [];
  for (const [pattern, regex] of PATTERNS) {
    // Every regex is non-global; walk manually to avoid stateful RegExp reuse.
    let from = 0;
    while (from <= source.length) {
      const segment = source.slice(from);
      const match = regex.exec(segment);
      if (!match) break;
      const utf16Start = from + match.index;
      const utf16End = utf16Start + match[0].length;
      from = utf16Start + Math.max(1, match[0].length);
      const start = codePointOffset(source, utf16Start);
      const end = codePointOffset(source, utf16End);
      if (used.slice(start, end).some(Boolean)) continue;
      const surface = match[0];
      const parts = numericParts(surface);
      const candidates = candidatesForNumber(surface, parts.number, parts.unit, pattern);
      if (!candidates.length) continue;
      for (let index = start; index < end; index += 1) used[index] = true;
      hits.push({ kind: "numeric", start, end, surface, candidates });
    }
  }
  hits.sort((a, b) => a.start - b.start || a.end - b.end);
  return hits;
}

export const detectNumericAnnotations = detectNumeric;
export const detectNumericCandidates = detectNumeric;
