import { DRAMA3_DEFAULTS, IRODORI_ENGINE } from "./drama3.js";

export const QUALITY_PRESETS = {
  live: { label: "低遅延", short: "LIVE", numSteps: 12, description: "待ち時間を抑えた即時読み上げ用" },
  balanced: { label: "バランス", short: "BAL", numSteps: 24, description: "確認と仮編集に最適" },
  quality: { label: "最高品質", short: "HQ", numSteps: 40, description: "最終音声の標準設定" },
  studio: { label: "仕上げ", short: "MAX", numSteps: 60, description: "時間をかけた最終書き出し" },
};

export const meanflowQualityPresets = Object.fromEntries(Object.entries(QUALITY_PRESETS).map(([key, preset]) => [key, { ...preset, numSteps: { live: 4, balanced: 6, quality: 8, studio: 12 }[key] }]));

export const DEFAULT_PARAMS = {
  quality: "auto",
  speed: 1,
  numSteps: null,
  cfgScaleText: 3,
  cfgScaleSpeaker: 5,
  cfgScaleCaption: 3,
  cfgScaleStyle: 5,
  cfgScaleTag: 5,
  seed: null,
  cfgGuidanceMode: "independent",
  tScheduleMode: "linear",
  swayCoeff: -1,
  truncationFactor: null,
  speakerKvScale: null,
  speakerKvMinT: 0.9,
  contextKvCache: true,
};

export const DEFAULT_VOICE_API = {
  apiProfileId: null,
  apiOrder: null,
  apiEnabled: false,
  apiSpeakerUuid: null,
  apiStyleId: null,
  apiStyleName: "ノーマル",
  apiSpeed: 1,
  apiNumSteps: 12,
  apiSeed: null,
  apiCfgScaleText: 3,
  apiCfgScaleCaption: 3,
  apiCfgScaleSpeaker: 5,
  apiPolicy: "",
};

// Engine is persisted per voice.  Keeping the engine beside the profile data
// prevents an Irodori profile from being sent through Drama 3 after a model
// selector change (and keeps old projects compatible via the Irodori default).
export const DEFAULT_VOICE_ENGINE = IRODORI_ENGINE;
export const DEFAULT_DRAMA3_VOICE = {
  engine: DEFAULT_VOICE_ENGINE,
  dramaModel: DRAMA3_DEFAULTS.model,
  dramaMode: DRAMA3_DEFAULTS.mode,
  dramaVoice: DRAMA3_DEFAULTS.voice,
  dramaReferences: [],
  referenceTranscripts: [],
  dramaVoicePath: "",
  dramaRefTranscript: "",
  dramaTags: "",
  dramaTemperature: DRAMA3_DEFAULTS.temperature,
  dramaTopK: DRAMA3_DEFAULTS.topK,
  dramaTopP: DRAMA3_DEFAULTS.topP,
  dramaSeed: DRAMA3_DEFAULTS.seed,
};

// A newly-created project intentionally starts without a voice condition.  Keep
// this label separate from the legacy "メインボイス" name so saved projects
// are never renamed as a side effect of hydration or migration.
export const DEFAULT_VOICE_NAME = "参照なし";
export const DEFAULT_VOICE_SOURCE_TYPE = "none";

export function createDefaultVoice(overrides = {}) {
  return {
    ...DEFAULT_VOICE_API,
    ...DEFAULT_DRAMA3_VOICE,
    id: "voice-main",
    name: DEFAULT_VOICE_NAME,
    color: "#c9651b",
    sourceType: DEFAULT_VOICE_SOURCE_TYPE,
    refEmbed: "",
    refWavs: [],
    loraAdapter: "",
    defaultCaption: "",
    ...overrides,
  };
}

export function uid(prefix = "line") {
  if (globalThis.crypto?.randomUUID) return `${prefix}-${globalThis.crypto.randomUUID()}`;
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export function createTake(overrides = {}) {
  const id = overrides.id || uid("take");
  return {
    id,
    audioFile: null,
    duration: null,
    generationSeconds: null,
    usedSeed: null,
    stale: false,
    createdAt: new Date().toISOString(),
    ...overrides,
    id,
  };
}

export function createLine(overrides = {}) {
  const suppliedTakes = Array.isArray(overrides.takes)
    ? overrides.takes.filter((take) => take?.audioFile).map((take) => createTake(take))
    : [];
  const takes = suppliedTakes.length
    ? suppliedTakes
    : overrides.audioFile
      ? [createTake({
        id: overrides.selectedTakeId || undefined,
        audioFile: overrides.audioFile,
        duration: overrides.duration ?? null,
        generationSeconds: overrides.generationSeconds ?? null,
        usedSeed: overrides.usedSeed ?? null,
        stale: Boolean(overrides.stale),
      })]
      : [];
  const selectedTakeId = takes.some((take) => take.id === overrides.selectedTakeId)
    ? overrides.selectedTakeId
    : takes.at(-1)?.id || null;
  const selectedTake = takes.find((take) => take.id === selectedTakeId) || null;
  return {
    id: uid("line"),
    text: "",
    // Applied readings are persisted against the original display text. They
    // are validated and transformed only at synthesis time.
    readings: Array.isArray(overrides.readings) ? overrides.readings : [],
    caption: "",
    voiceId: "voice-main",
    params: { ...DEFAULT_PARAMS },
    status: "idle",
    audioFile: null,
    duration: null,
    generationSeconds: null,
    usedSeed: null,
    jobId: null,
    error: null,
    stale: false,
    ...overrides,
    params: { ...DEFAULT_PARAMS, ...(overrides.params || {}) },
    readings: Array.isArray(overrides.readings) ? overrides.readings : [],
    takes,
    selectedTakeId,
    audioFile: selectedTake?.audioFile || null,
    duration: selectedTake?.duration ?? null,
    generationSeconds: selectedTake?.generationSeconds ?? null,
    usedSeed: selectedTake?.usedSeed ?? null,
    stale: selectedTake ? Boolean(selectedTake.stale) : Boolean(overrides.stale),
  };
}

const SAMPLE_LINES = [
  ["今日は少しだけ、聞いてほしい話があるんです。", "落ち着いた自然な声で、相手に語りかける"],
  ["窓の外には、やわらかな朝の光が広がっていました。", "穏やかなナレーション。情景を丁寧に描く"],
  ["えっ、本当に？　それはすごくうれしい！", "驚きから喜びへ。明るく弾むように"],
  ["大丈夫。焦らなくても、ひとつずつ進めばいいよ。", "安心させる優しい声で、少しゆっくり"],
  ["次のコーナーは、皆さんから届いたメッセージをご紹介します。", "配信番組の進行。明瞭で軽快に"],
  ["それでは最後に、今日の出来事を振り返ってみましょう。", "締めのナレーション。余韻を残して"],
];

export function createDefaultProject() {
  return {
    version: 3,
    title: "新しい音声プロジェクト",
    updatedAt: new Date().toISOString(),
    voices: [createDefaultVoice()],
    lines: SAMPLE_LINES.map(([text, caption], index) => createLine({
      text,
      caption,
      params: { ...DEFAULT_PARAMS, seed: 27 + index },
    })),
    exportSettings: {
      gapMs: 250,
      includeMaster: true,
      includeSrt: true,
      includeVtt: true,
      includeCsv: true,
    },
  };
}

export function hydrateProject(raw) {
  const fallback = createDefaultProject();
  if (!raw || !Array.isArray(raw.lines)) return fallback;
  const voices = Array.isArray(raw.voices) && raw.voices.length
    ? raw.voices.map((voice) => createDefaultVoice({
      id: voice?.id || uid("voice"),
      ...voice,
    }))
    : fallback.voices;
  return {
    ...fallback,
    ...raw,
    version: Math.max(3, Number(raw.version) || 0),
    voices,
    lines: raw.lines.map((storedLine) => {
      const line = createLine(storedLine);
      if (["queued", "running", "completed"].includes(line.status)) {
        return { ...line, status: line.audioFile ? "ready" : "idle", jobId: null, error: null };
      }
      return line;
    }),
    exportSettings: { ...fallback.exportSettings, ...(raw.exportSettings || {}) },
  };
}

export function formatDuration(value) {
  if (!Number.isFinite(Number(value))) return "—";
  const seconds = Number(value);
  if (seconds < 60) return `${seconds.toFixed(1)}秒`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes}分${Math.round(seconds % 60)}秒`;
}
