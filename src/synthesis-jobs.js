const POLL_INTERVAL_MS = 650;
const RECONNECT_INTERVAL_MS = 2000;
const JOB_REQUEST_TIMEOUT_MS = 5000;

export async function waitForSynthesisJob(api, jobId, {
  onProgress,
  onConnectionWait,
  shouldCancel,
  delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
} = {}) {
  let failures = 0;
  let cancelAcknowledged = false;
  while (true) {
    let job;
    try {
      const signal = AbortSignal.timeout(JOB_REQUEST_TIMEOUT_MS);
      if (!cancelAcknowledged && shouldCancel?.()) {
        job = await api.cancelJob(jobId, signal);
        cancelAcknowledged = true;
      } else {
        job = await api.job(jobId, signal);
      }
    } catch (error) {
      if (error.status === 404) {
        throw new Error("生成ジョブが見つかりません。もう一度生成してください");
      }
      // Until the server reports a terminal state, a failed request leaves
      // the accepted job in place. Keep checking that ID, including after stop.
      failures += 1;
      if (failures === 3) onConnectionWait?.(true);
      await delay(failures >= 3 ? RECONNECT_INTERVAL_MS : POLL_INTERVAL_MS);
      continue;
    }

    if (failures >= 3) onConnectionWait?.(false);
    failures = 0;
    if (job.status === "completed") return job;
    if (job.status === "failed") throw new Error(job.error || "音声生成に失敗しました");
    if (job.status === "cancelled") throw new DOMException("生成をキャンセルしました", "AbortError");
    onProgress?.(job);
    await delay(POLL_INTERVAL_MS);
  }
}
