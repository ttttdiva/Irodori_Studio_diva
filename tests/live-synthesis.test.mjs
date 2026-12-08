import assert from "node:assert/strict";
import test from "node:test";

import { planLiveSegments, runLiveSegmentPipeline } from "../src/features/live/live-synthesis.js";

test("ライブは原文4000字と読み注釈をまとめて分割APIに渡す", async () => {
  const prefix = "😀" + "あ".repeat(61);
  const surface = "12,345円";
  const suffix = "い".repeat(4000 - Array.from(prefix + surface).length);
  const text = prefix + surface + suffix;
  const reading = "いちまんにせんさんびゃくよんじゅうごえん";
  const readings = [{ start: 62, end: 69, surface, reading }];
  const spoken = Array.from(prefix + reading + suffix);
  const planned = Array.from({ length: Math.ceil(spoken.length / 64) }, (_, index) => (
    spoken.slice(index * 64, (index + 1) * 64).join("")
  ));
  const segments = await planLiveSegments({
    text,
    readings,
    engine: "irodori",
    planSynthesis: async (source, annotations) => {
      assert.equal(source, text);
      assert.deepEqual(annotations, readings);
      return { segments: planned };
    },
  });
  assert.deepEqual(segments, planned);
});

test("Drama 3のライブではタグと読み上げ本文をまとめて渡す", async () => {
  const text = "[囁き]1" + "あ".repeat(90);
  assert.deepEqual(await planLiveSegments({
    text,
    readings: [{ start: 4, end: 5, surface: "1", reading: "いち" }],
    engine: "drama3",
    planSynthesis: async () => assert.fail("Drama 3 should not call the Irodori splitter"),
  }), ["[囁き]いち" + "あ".repeat(90)]);
});

test("配信の生成は先頭音声の再生完了を待たず全分割片を処理する", async () => {
  let releaseFirstPlayback;
  const firstPlayback = new Promise((resolve) => { releaseFirstPlayback = resolve; });
  let allProducedResolve;
  const allProduced = new Promise((resolve) => { allProducedResolve = resolve; });
  const produced = [];
  const consumed = [];

  const pipeline = runLiveSegmentPipeline({
    segmentCount: 4,
    produce: async (index) => {
      produced.push(index);
      if (produced.length === 4) allProducedResolve();
      return `audio-${index}`;
    },
    consume: async (audioFile, index) => {
      consumed.push(audioFile);
      if (index === 0) await firstPlayback;
    },
  });

  await allProduced;
  assert.deepEqual(produced, [0, 1, 2, 3]);
  assert.deepEqual(consumed, ["audio-0"]);

  releaseFirstPlayback();
  assert.deepEqual(await pipeline, ["audio-0", "audio-1", "audio-2", "audio-3"]);
  assert.deepEqual(consumed, ["audio-0", "audio-1", "audio-2", "audio-3"]);
});

test("生成失敗は待機中の再生側へ伝播する", async () => {
  await assert.rejects(
    runLiveSegmentPipeline({
      segmentCount: 3,
      produce: async (index) => {
        if (index === 1) throw new Error("segment failed");
        return `audio-${index}`;
      },
      consume: async () => {},
    }),
    /segment failed/,
  );
});
