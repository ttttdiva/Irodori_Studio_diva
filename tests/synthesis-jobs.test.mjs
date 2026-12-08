import assert from "node:assert/strict";
import test from "node:test";

import { waitForSynthesisJob } from "../src/synthesis-jobs.js";

const noDelay = async () => {};

test("status polling recovers the same accepted job after three failed requests", async () => {
  const requests = [];
  const connectionWait = [];
  const progress = [];
  const completed = { id: "accepted", status: "completed", audio_file: "fixture.wav" };
  const api = {
    async job(id) {
      requests.push(id);
      if (requests.length <= 3) throw new TypeError("connection lost");
      if (requests.length === 4) return { id, status: "running" };
      return completed;
    },
  };

  const result = await waitForSynthesisJob(api, completed.id, {
    delay: noDelay,
    onConnectionWait: (waiting) => connectionWait.push(waiting),
    onProgress: (job) => progress.push(job.status),
  });

  assert.equal(result, completed);
  assert.deepEqual(requests, Array(5).fill(completed.id));
  assert.deepEqual(connectionWait, [true, false]);
  assert.deepEqual(progress, ["running"]);
});

test("stop during a disconnect retries cancellation for the accepted ID before resuming status polling", async () => {
  const requests = [];
  let stopRequested = false;
  let cancelAttempts = 0;
  let reads = 0;
  const api = {
    async job(id) {
      requests.push(["status", id]);
      reads += 1;
      if (reads <= 3) throw Object.assign(new Error("unavailable"), { status: 503 });
      return { id, status: "cancelled" };
    },
    async cancelJob(id) {
      requests.push(["cancel", id]);
      cancelAttempts += 1;
      if (cancelAttempts === 1) throw new TypeError("connection lost");
      return { id, status: "running" };
    },
  };

  await assert.rejects(waitForSynthesisJob(api, "accepted", {
    delay: noDelay,
    shouldCancel: () => stopRequested,
    onConnectionWait: (waiting) => { if (waiting) stopRequested = true; },
  }), { name: "AbortError" });

  assert.deepEqual(requests, [
    ["status", "accepted"], ["status", "accepted"], ["status", "accepted"],
    ["cancel", "accepted"], ["cancel", "accepted"], ["status", "accepted"],
  ]);
});

test("a failed or missing job ends tracking and lets the caller retry", async () => {
  const failed = { job: async () => ({ id: "accepted", status: "failed", error: "worker failed" }) };
  const missing = { job: async () => { throw Object.assign(new Error("missing"), { status: 404 }); } };
  const delay = () => assert.fail("terminal responses should not poll again");

  await assert.rejects(waitForSynthesisJob(failed, "accepted", { delay }), /worker failed/);
  await assert.rejects(waitForSynthesisJob(missing, "accepted", { delay }), /生成ジョブが見つかりません/);
});
