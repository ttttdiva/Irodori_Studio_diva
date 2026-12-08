/**
 * Prefetch + playback coordination.
 * Service worker owns the session; talks to offscreen via chrome.runtime.
 */

import { cacheKey, getCached, putCached } from "./cache.js";
import { ensureOffscreen } from "./offscreenDoc.js";
import { applyReadingSpans, readingSpansForChunks } from "./readingSpans.js";

const PREFETCH = 3;
// Reader API bounds one persistent job to 256 lines.  Long pages are
// submitted in sequential batches while the client keeps one playback queue.
const MAX_JOB_LINES = 256;
const CHARS_PER_SEC = 8;

export class PlaybackController {
  /**
   * @param {{ apiFetch: Function, onStatus: Function, tabId: number|null }} opts
   */
  constructor(opts) {
    this.apiFetch = opts.apiFetch;
    this.onStatus = opts.onStatus || (() => {});
    this.tabId = opts.tabId;
    this.chunks = [];
    this.sourceText = "";
    this.readingsByChunk = [];
    this.title = "";
    this.url = "";
    this.speakerId = "";
    this.speed = 1;
    this.volume = 0.8;
    this.jobId = null;
    this._jobOffset = 0;
    this._jobEnd = 0;
    this.index = 0;
    this.playing = false;
    this.paused = false;
    this.waiting = false;
    this.aborted = false;
    this.durations = [];
    this.buffersReady = new Set();
    this.episodesRead = 1;
    this._skipToken = 0;
  }

  async ensureOffscreen() {
    await ensureOffscreen();
  }

  invalidateOffscreenBuffers() {
    this.buffersReady.clear();
  }

  async sendOffscreen(msg) {
    await this.ensureOffscreen();
    let lastErr;
    for (let i = 0; i < 8; i++) {
      try {
        const res = await chrome.runtime.sendMessage(msg);
        return res;
      } catch (e) {
        lastErr = e;
        await sleep(100);
      }
    }
    throw lastErr || new Error("Offscreen に接続できません");
  }

  emit() {
    const played = this.durations
      .slice(0, this.index)
      .reduce((a, d) => a + (d || 0), 0);
    let total = 0;
    for (let i = 0; i < this.chunks.length; i++) {
      if (this.durations[i] != null) total += this.durations[i];
      else total += Math.max(1, this.chunks[i].length / CHARS_PER_SEC / this.speed);
    }
    this.onStatus({
      title: this.title,
      index: this.index,
      total: this.chunks.length,
      currentText: this.chunks[this.index] || "",
      nextText: this.chunks[this.index + 1] || "",
      playedSecs: played / this.speed,
      totalSecs: total,
      playing: this.playing && !this.paused,
      paused: this.paused,
      waiting: this.waiting,
      stopped: this.aborted && !this.playing,
      episodesRead: this.episodesRead,
      jobId: this.jobId,
    });
  }

  async start({ title, url, chunks, sourceText, readingSpans, speakerId, speed, volume, episodesRead }) {
    await this.stop(false);
    this.aborted = false;
    this.title = title || "";
    this.url = url || "";
    this.chunks = chunks.filter((c) => c && String(c).trim());
    this.sourceText = String(sourceText || this.chunks.join("\n"));
    this.readingsByChunk = readingSpansForChunks(this.sourceText, this.chunks, readingSpans);
    this.speakerId = speakerId;
    this.speed = speed || 1;
    this.volume = volume ?? 0.8;
    this.index = 0;
    this._jobOffset = 0;
    this.durations = new Array(this.chunks.length).fill(null);
    this.buffersReady = new Set();
    this.playing = true;
    this.paused = false;
    this.waiting = false;
    this.episodesRead = episodesRead || 1;

    if (this.chunks.length === 0) throw new Error("読み上げる本文がありません");

    try {
      await this.sendOffscreen({
        type: "OFFSCREEN_SESSION_START",
        rate: this.speed,
        gain: this.volume,
      });
      await this.startJobBatch(0);
      this.emit();
      return await this.runLoop();
    } catch (e) {
      try {
        await this.stop(true);
      } catch (_) {
        /* ignore */
      }
      throw e;
    }
  }

  async runLoop() {
    while (!this.aborted && this.index < this.chunks.length) {
      if (this.paused) {
        await sleep(100);
        continue;
      }
      if (this.index >= this._jobEnd) await this.startJobBatch(this.index);
      await this.prefetchAround(this.index);

      const skipAtStart = this._skipToken;
      try {
        const ready = await this.waitForChunk(this.index);
        if (!ready || this.aborted) break;
      } catch (e) {
        this.playing = false;
        this.waiting = false;
        this.emit();
        throw e;
      }

      this.waiting = false;
      this.emit();
      await this.highlight(this.index);

      if (this._skipToken !== skipAtStart) continue;

      const playToken = this._skipToken;
      await this.playChunk(this.index);
      if (this.aborted) break;
      if (this._skipToken !== playToken) {
        // seek/skip adjusted index already
        continue;
      }
      this.index += 1;
      this.emit();
    }

    if (!this.aborted && this.index >= this.chunks.length) {
      this.playing = false;
      this.emit();
      await this.sendOffscreen({ type: "OFFSCREEN_SESSION_END" });
      await this.clearHighlight();
      return { done: true };
    }
    return { done: false };
  }

  async prefetchAround(from) {
    const end = Math.min(this.chunks.length, this._jobEnd || this.chunks.length, from + PREFETCH + 1);
    for (let i = from; i < end; i++) {
      if (this.buffersReady.has(i) || this.aborted) continue;
      void this.fetchChunk(i).catch(() => {});
    }
  }

  async fetchChunk(i) {
    if (this.buffersReady.has(i)) return true;
    const text = this.chunks[i];
    const key = await cacheKey({
      url: this.url,
      text,
      speakerId: this.speakerId,
      speed: 1,
      readings: this.readingsByChunk[i] || [],
    });
    let blob = await getCached(key);
    if (!blob) {
      if (!this.jobId || i >= this._jobEnd) return false;
      const jobLine = i - this._jobOffset;
      if (jobLine < 0) return false;
      for (;;) {
        if (this.aborted) return false;
        const st = await this.apiFetch(`/reader-api/v1/jobs/${this.jobId}`);
        const line = (st.lines || [])[jobLine];
        if (!line) return false;
        if (line.status === "failed") {
          throw new Error(line.error || `チャンク ${i} の合成に失敗しました`);
        }
        if (line.status === "cancelled") {
          throw new Error(`チャンク ${i} の合成がキャンセルされました`);
        }
        if (line.status === "done" || line.status === "completed" || line.ready) break;
        this.waiting = true;
        this.emit();
        await sleep(400);
      }
      const { buf } = await this.apiFetch(
        `/reader-api/v1/jobs/${this.jobId}/lines/${jobLine}`,
        { expectBinary: true },
      );
      blob = new Blob([buf], { type: "audio/wav" });
      void putCached(key, blob);
      try {
        const st = await this.apiFetch(`/reader-api/v1/jobs/${this.jobId}`);
        const line = (st.lines || [])[jobLine];
        const duration = line?.durationSecs ?? line?.duration;
        if (duration != null) this.durations[i] = duration;
      } catch (_) {
        /* ignore */
      }
    }

    const ab = await blob.arrayBuffer();
    await this.sendOffscreen({
      type: "OFFSCREEN_QUEUE_CHUNK",
      index: i,
      audioBase64: arrayBufferToBase64(ab),
      mimeType: "audio/wav",
    });
    this.buffersReady.add(i);
    this.emit();
    return true;
  }

  async waitForChunk(i) {
    while (!this.aborted) {
      if (this.paused) {
        await sleep(100);
        continue;
      }
      if (this.buffersReady.has(i)) return true;
      this.waiting = true;
      this.emit();
      await this.fetchChunk(i);
      if (this.buffersReady.has(i)) return true;
      await sleep(300);
    }
    return false;
  }

  async playChunk(i) {
    const res = await this.sendOffscreen({
      type: "OFFSCREEN_PLAY_INDEX",
      index: i,
    });
    if (res && res.ok === false) throw new Error(res.error || "再生失敗");
    return this.waitUntilChunkDone(i);
  }

  async waitUntilChunkDone(i) {
    const token = this._skipToken;
    let sawPlaying = false;
    for (;;) {
      if (this.aborted || this._skipToken !== token) return false;
      if (this.paused) {
        await sleep(100);
        continue;
      }
      const st = await this.sendOffscreen({ type: "OFFSCREEN_GET_STATE" });
      if (st?.durationSecs != null && this.durations[i] == null) {
        this.durations[i] = st.durationSecs;
      }
      if (st?.paused) {
        await sleep(60);
        continue;
      }
      if (st && st.chunkPlaying && st.currentIndex === i) {
        sawPlaying = true;
        await sleep(60);
        continue;
      }
      if (st && st.lastFinishedIndex === i) return true;
      if (sawPlaying && st && !st.chunkPlaying && !st.paused) return true;
      await sleep(60);
    }
  }

  async highlight(i) {
    if (this.tabId == null) return;
    try {
      await chrome.tabs.sendMessage(this.tabId, {
        type: "IRODORI_HIGHLIGHT",
        index: i,
        text: this.chunks[i],
        total: this.chunks.length,
      });
    } catch (_) {
      /* ignore */
    }
  }

  async clearHighlight() {
    if (this.tabId == null) return;
    try {
      await chrome.tabs.sendMessage(this.tabId, {
        type: "IRODORI_CLEAR_HIGHLIGHT",
      });
    } catch (_) {
      /* ignore */
    }
  }

  async pause() {
    this.paused = true;
    await this.sendOffscreen({ type: "OFFSCREEN_PAUSE" });
    this.emit();
  }

  async resume() {
    this.paused = false;
    await this.sendOffscreen({ type: "OFFSCREEN_RESUME" });
    this.emit();
  }

  async togglePause() {
    if (this.paused) await this.resume();
    else await this.pause();
  }

  async stop(cancelJob = true) {
    this.aborted = true;
    this.playing = false;
    this.paused = false;
    this._skipToken++;
    if (cancelJob && this.jobId) {
      try {
        await this.apiFetch(`/reader-api/v1/jobs/${this.jobId}/cancel`, { method: "POST" });
      } catch (_) {
        /* ignore */
      }
    }
    this.jobId = null;
    this._jobOffset = 0;
    this._jobEnd = 0;
    try {
      await this.sendOffscreen({ type: "OFFSCREEN_STOP" });
    } catch (_) {
      /* ignore */
    }
    await this.clearHighlight();
    this.waiting = false;
    this.chunks = [];
    this.title = "";
    this.index = 0;
    this.durations = [];
    this.buffersReady = new Set();
    this.episodesRead = 1;
    this.emit();
  }

  async next() {
    if (this.index >= this.chunks.length - 1) return;
    this._skipToken++;
    this.index = Math.min(this.chunks.length - 1, this.index + 1);
    await this.sendOffscreen({ type: "OFFSCREEN_STOP_CHUNK" });
    this.emit();
  }

  async prev() {
    this._skipToken++;
    this.index = Math.max(0, this.index - 1);
    await this.sendOffscreen({ type: "OFFSCREEN_STOP_CHUNK" });
    this.emit();
  }

  async seekTo(index) {
    if (index < 0 || index >= this.chunks.length) return;
    this._skipToken++;
    this.index = index;
    await this.sendOffscreen({ type: "OFFSCREEN_STOP_CHUNK" });
    this.emit();
  }

  async setRate(rate) {
    this.speed = rate;
    await this.sendOffscreen({ type: "OFFSCREEN_SET_RATE", rate });
    this.emit();
  }

  async setGain(gain) {
    this.volume = gain;
    await this.sendOffscreen({ type: "OFFSCREEN_SET_GAIN", gain });
  }

  async changeSpeaker(speakerId) {
    this.speakerId = speakerId;
    if (!this.playing) return;
    if (this.jobId) {
      try {
        await this.apiFetch(`/reader-api/v1/jobs/${this.jobId}/cancel`, { method: "POST" });
      } catch (_) {
        /* ignore */
      }
    }
    this.buffersReady = new Set(
      [...this.buffersReady].filter((i) => i < this.index),
    );
    if (this.index >= this.chunks.length) return;
    await this.startJobBatch(this.index);
    this.emit();
  }

  async startJobBatch(offset) {
    if (offset >= this.chunks.length) return;
    const end = Math.min(this.chunks.length, offset + MAX_JOB_LINES);
    const lines = this.chunks.slice(offset, end).map((text, relativeIndex) => ({
      text,
      // The dedicated API treats speaker as a stable DIVA Voice Profile ID.
      speaker: this.speakerId,
      readings: this.readingsByChunk[offset + relativeIndex] || [],
      synthesis_text: applyReadingSpans(
        text,
        this.readingsByChunk[offset + relativeIndex] || [],
      ),
    }));
    const job = await this.apiFetch("/reader-api/v1/jobs", {
      method: "POST",
      body: { lines },
    });
    const id = job.jobId || job.job_id || job.id;
    if (!id) throw new Error("Reader ジョブ ID が返されませんでした");
    this.jobId = id;
    this._jobOffset = offset;
    this._jobEnd = end;
    this.buffersReady = new Set([...this.buffersReady].filter((i) => i < offset));
  }
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}
