import assert from "node:assert/strict";
import test from "node:test";

import {
  CAPTION_PRESETS,
  EMOJI_PALETTE,
  FEATURED_EMOJI,
  insertAtSelection,
} from "../src/emoji-data.js";

test("Irodori公式の演技記号45種を重複なく提供する", () => {
  assert.equal(EMOJI_PALETTE.length, 45);
  assert.equal(new Set(EMOJI_PALETTE.map((item) => item.emoji)).size, 45);
  assert.ok(EMOJI_PALETTE.some((item) => item.emoji === "👂" && item.label === "囁き"));
  assert.ok(EMOJI_PALETTE.some((item) => item.emoji === "📖" && item.label === "朗読"));
});

test("よく使う演技は公式パレットの部分集合である", () => {
  assert.equal(FEATURED_EMOJI.length, 10);
  assert.ok(FEATURED_EMOJI.every((item) => EMOJI_PALETTE.includes(item)));
});

test("選択範囲を演技記号で置換し、その直後へカーソルを戻す", () => {
  const result = insertAtSelection("今日は嬉しいです", "😆", 3, 6);
  assert.deepEqual(result, { text: "今日は😆です", caret: 5 });
});

test("captionプリセットは空でない一意な指示を持つ", () => {
  assert.equal(CAPTION_PRESETS.length, 9);
  assert.equal(new Set(CAPTION_PRESETS.map((preset) => preset.caption)).size, 9);
  assert.ok(CAPTION_PRESETS.every((preset) => preset.caption.trim().length > 0));
});


// AI insertion metadata preserves code-point offsets even for ZWJ sequences.
import { directorAnnotationFormat, remapInsertedReadings } from "../src/features/generation/tagged-readings.js";

test("emoji director uses supported model contract rather than generic runtime version", () => {
  assert.equal(directorAnnotationFormat({ loaded: true, irodori_version: 4, director_annotation_format: "v4_emoji" }), "v4_emoji");
  assert.equal(directorAnnotationFormat({ loaded: true, irodori_version: 4 }), null);
  assert.equal(directorAnnotationFormat({ loaded: true, irodori_version: 5 }), "v5_tag");
  assert.equal(directorAnnotationFormat({ loaded: false, irodori_version: 5 }), null);
});

test("emoji insertions remap reading positions and undo/redo without stripping ordinary emoji", () => {
  const before = "👩‍💻今日、明日。";
  const after = "😮‍💨👩‍💻今日、🌬️明日。";
  const insertions = [{ position: 0, text: "😮‍💨" }, { position: 6, text: "🌬️" }];
  const original = [{ start: 3, end: 5, surface: "今日", reading: "きょう" }, { start: 6, end: 8, surface: "明日", reading: "あした" }];
  const shifted = remapInsertedReadings(before, after, original, insertions);
  assert.deepEqual(shifted, [{ ...original[0], start: 6, end: 8 }, { ...original[1], start: 11, end: 13 }]);
  assert.deepEqual(remapInsertedReadings(after, before, shifted, insertions, true), original);
  assert.deepEqual(remapInsertedReadings(before, after, original, insertions), shifted);
  assert.deepEqual(remapInsertedReadings(before, after + "x", original, insertions), []);
});
