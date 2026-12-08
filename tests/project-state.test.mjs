import test from "node:test";
import assert from "node:assert/strict";

import { createDefaultVoice, createLine, hydrateProject } from "../src/defaults.js";
import {
  audioFilesForLine,
  appendLineTake,
  duplicateLine,
  removedAudioFiles,
  nextCandidateSeeds,
  selectLineTake,
  splitImportedText,
  synthesisErrorState,
  synthesisInputKey,
  updateLine,
} from "../src/project-state.js";

test("cancelled synthesis is shown as stopped without an error", () => {
  assert.deepEqual(synthesisErrorState(new Error("生成をキャンセルしました")), {
    status: "cancelled",
    error: null,
  });
  assert.deepEqual(synthesisErrorState(new Error("backend failed")), {
    status: "failed",
    error: "backend failed",
  });
});

test("editing generated text marks the line stale", () => {
  const line = createLine({ text: "元の文章", audioFile: "one.wav", stale: false });
  const [updated] = updateLine([line], line.id, { text: "新しい文章" });
  assert.equal(updated.stale, true);
  assert.equal(updated.audioFile, "one.wav");
  assert.equal(updated.takes[0].stale, true);
});

test("a queued retry clears the previous error and missing jobs do not persist across reload", () => {
  const line = createLine({ text: "本文", status: "failed", error: "バックエンドが停止しました" });
  assert.equal(synthesisErrorState(new Error(line.error)).status, "failed");
  const [queued] = updateLine([line], line.id, { status: "queued", error: null }, false);
  assert.equal(queued.error, null);
  const restored = hydrateProject({ lines: [
    { ...queued, jobId: "old" },
    { ...queued, status: "running", jobId: "old", audioFile: "retained.wav" },
  ] });
  assert.deepEqual(restored.lines.map(({ status, jobId, audioFile }) => [status, jobId, audioFile]), [
    ["idle", null, null],
    ["ready", null, "retained.wav"],
  ]);
});

test("editing source text drops stale reading spans while preserving valid ones", () => {
  const line = createLine({
    text: "今日です",
    readings: [{ id: "today", kind: "heteronym", start: 0, end: 2, surface: "今日", reading: "きょう" }],
  });
  const [updated] = updateLine([line], line.id, { text: "明日です" });
  assert.deepEqual(updated.readings, []);
});

test("reference changes affect script synthesis while voice renames and API settings do not", () => {
  const line = createLine({ text: "本文" });
  const voice = createDefaultVoice({ sourceType: "reference", refWavs: ["one.wav"] });
  const original = synthesisInputKey(line, voice);
  assert.equal(synthesisInputKey(line, { ...voice, name: "改名", apiProfileId: "profile", apiSpeed: 1.5 }), original);
  assert.notEqual(synthesisInputKey(line, { ...voice, refWavs: ["two.wav"] }), original);
  assert.notEqual(synthesisInputKey(line, { ...voice, defaultCaption: "ゆっくり" }), original);
});

test("duplicate creates an unrendered line directly after the source", () => {
  const first = createLine({ text: "一", audioFile: "one.wav" });
  const second = createLine({ text: "二" });
  const result = duplicateLine([first, second], first.id);
  assert.equal(result.length, 3);
  assert.equal(result[1].text, "一");
  assert.equal(result[1].audioFile, null);
  assert.deepEqual(result[1].takes, []);
  assert.notEqual(result[1].id, first.id);
});

test("new generations become selected takes without losing the previous take", () => {
  const line = createLine({ text: "候補", audioFile: "first.wav", duration: 1.2 });
  const previousTakeId = line.selectedTakeId;
  const [withSecond] = appendLineTake([line], line.id, {
    audioFile: "second.wav",
    duration: 1.4,
    generationSeconds: 0.8,
    usedSeed: 42,
  });
  assert.equal(withSecond.takes.length, 2);
  assert.equal(withSecond.audioFile, "second.wav");
  assert.notEqual(withSecond.selectedTakeId, previousTakeId);

  const [selectedPrevious] = selectLineTake([withSecond], line.id, previousTakeId);
  assert.equal(selectedPrevious.audioFile, "first.wav");
  assert.equal(selectedPrevious.duration, 1.2);
});

test("selecting a take preserves an accepted job waiting to reconnect", () => {
  const line = createLine({
    text: "候補", audioFile: "fixture.wav", status: "queued", jobId: "accepted", error: "reconnecting",
  });
  const [selected] = selectLineTake([line], line.id, line.selectedTakeId);
  assert.equal(selected.status, "queued");
  assert.equal(selected.jobId, "accepted");
  assert.equal(selected.error, "reconnecting");
});

test("a fifth take keeps the previous selection and discards the oldest alternative", () => {
  const line = createLine({ text: "最大4候補" });
  let lines = [line];
  for (let index = 1; index <= 4; index += 1) {
    lines = appendLineTake(lines, line.id, { audioFile: `${index}.wav` });
  }
  const beforeFifth = lines[0];
  const previousSelection = beforeFifth.selectedTakeId;
  lines = appendLineTake(lines, line.id, { audioFile: "5.wav" });
  assert.equal(lines[0].takes.length, 4);
  assert.ok(lines[0].takes.some((take) => take.id === previousSelection));
  assert.equal(lines[0].audioFile, "5.wav");
  assert.equal(lines[0].takes.some((take) => take.audioFile === "1.wav"), false);
});

test("candidate seeds skip seeds already used by persisted takes", () => {
  const line = createLine({
    params: { seed: 27 },
    takes: [
      { id: "a", audioFile: "a.wav", usedSeed: 27 },
      { id: "b", audioFile: "b.wav", usedSeed: 29 },
    ],
  });
  assert.deepEqual(nextCandidateSeeds(line, 2), [30, 31]);
});

test("candidate generation preserves random mode and wraps at the safe integer boundary", () => {
  assert.deepEqual(nextCandidateSeeds(createLine(), 2), [null, null]);
  const maximum = createLine({
    params: { seed: Number.MAX_SAFE_INTEGER },
    takes: [{ audioFile: "older.wav", usedSeed: 0 }],
  });
  assert.deepEqual(nextCandidateSeeds(maximum, 2), [1, 2]);
});

test("multiline import preserves input order and applies the selected voice", () => {
  const imported = splitImportedText("甲\n\n乙\r丙\r\n", { voiceId: "voice-selected" });
  assert.deepEqual(imported.map((line) => line.text), ["甲", "乙", "丙"]);
  assert.ok(imported.every((line) => line.voiceId === "voice-selected"));
});

test("line audio helpers include every take and report discarded files", () => {
  const previous = createLine({
    audioFile: "one.wav",
    takes: [
      { id: "take-one", audioFile: "one.wav" },
      { id: "take-two", audioFile: "two.wav" },
    ],
    selectedTakeId: "take-one",
  });
  const next = createLine({
    ...previous,
    takes: [{ id: "take-two", audioFile: "two.wav" }],
    selectedTakeId: "take-two",
  });
  assert.deepEqual(audioFilesForLine(previous).sort(), ["one.wav", "two.wav"]);
  assert.deepEqual(removedAudioFiles(previous, next), ["one.wav"]);
});
