import assert from "node:assert/strict";
import test from "node:test";

import {
  buildSynthText,
  katakanaToHiragana,
  normalizeDetectedAnnotations,
  readingsForRange,
  validateReadings,
} from "../src/reading-annotations.js";
import { detectNumeric } from "../src/reading-candidates.js";

test("reading spans use Unicode code-point offsets and preserve the source text", () => {
  const text = "😀今日は晴れ";
  const readings = [{
    id: "today",
    kind: "heteronym",
    start: 1,
    end: 3,
    surface: "今日",
    reading: "きょう",
  }];
  assert.deepEqual(validateReadings(text, readings), readings);
  assert.equal(buildSynthText(text, readings), "😀きょうは晴れ");
  assert.equal(text, "😀今日は晴れ");
});

test("stale and overlapping persisted readings are ignored deterministically", () => {
  const text = "abcdef";
  const valid = {
    id: "first", kind: "english", start: 1, end: 3, surface: "bc", reading: "ビーシー",
  };
  const overlapping = {
    id: "second", kind: "english", start: 2, end: 5, surface: "cde", reading: "別",
  };
  const stale = {
    id: "stale", kind: "english", start: 0, end: 2, surface: "zz", reading: "無効",
  };
  assert.deepEqual(validateReadings(text, [overlapping, stale, valid]), [valid]);
  assert.equal(buildSynthText(text, [overlapping, stale, valid]), "aビーシーdef");
});

test("heteronym candidates normalize katakana and deduplicate", () => {
  assert.equal(katakanaToHiragana("キョウ・ヴァ"), "きょう・ゔぁ");
  const [normalized] = normalizeDetectedAnnotations([{
    kind: "heteronym",
    start: 0,
    end: 2,
    surface: "今日",
    candidates: [
      { reading: "キョウ", label: "A" },
      { reading: "きょう", label: "duplicate" },
      { reading: "あした", label: "B" },
    ],
  }]);
  assert.deepEqual(normalized.candidates, [
    { reading: "きょう", label: "A" },
    { reading: "あした", label: "B" },
  ]);
});

test("numeric detector handles full-width date, time, fraction and counter", () => {
  const text = "😀２０２４年０１月０２日 １２：３０ １／２ ３本";
  const hits = detectNumeric(text);
  assert.deepEqual(hits.map(({ surface, start, end }) => ({ surface, start, end })), [
    { surface: "２０２４年０１月０２日", start: 1, end: 12 },
    { surface: "１２：３０", start: 13, end: 18 },
    { surface: "１／２", start: 19, end: 22 },
    { surface: "３本", start: 23, end: 25 },
  ]);
  assert.ok(hits[0].candidates.some((c) => c.reading === "2024年1月2日"));
  assert.ok(hits[1].candidates.some((c) => c.reading.includes("じゅうにじ")));
  assert.ok(hits[2].candidates.some((c) => c.reading === "にぶんのいち"));
  assert.ok(hits[3].candidates.some((c) => c.reading === "さんぼん"));
});

test("numeric detector includes version and ordinal candidates", () => {
  const hits = detectNumeric("v３．１ 第４ ５番目");
  assert.equal(hits[0].surface, "v３．１");
  assert.ok(hits[0].candidates.some((c) => c.reading === "バージョン3てん1"));
  assert.deepEqual(hits.slice(1).map((hit) => hit.candidates.map((c) => c.reading)), [
    ["だい4", "4ばんめ"],
    ["だい5", "5ばんめ"],
  ]);
});

test("unknown ordinary text is left unchanged", () => {
  const text = "これは数字のない文章です。";
  assert.deepEqual(detectNumeric(text), []);
  assert.equal(buildSynthText(text, []), text);
});

test("readings can be rebased for a Live punctuation segment", () => {
  const readings = [{ id: "r", kind: "numeric", start: 3, end: 5, surface: "１２", reading: "じゅうに" }];
  assert.deepEqual(readingsForRange("前半。１２時です", readings, 3, 8), [
    { ...readings[0], start: 0, end: 2 },
  ]);
});
