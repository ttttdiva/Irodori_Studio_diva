import { DEFAULT_DRAMA3_VOICE, DEFAULT_VOICE_API, uid } from "./defaults.js";
import {
  DRAMA3_ENGINE,
  isAbsoluteLocalPath,
  isDrama3Voice,
  isDrama3VoicePath,
  normalizeDrama3Seed,
  normalizeDrama3Model,
  normalizeDrama3References,
  normalizeDrama3Tags,
  normalizeDrama3Temperature,
  normalizeDrama3TopK,
  normalizeDrama3TopP,
  normalizeDrama3VoicePath,
  normalizeDrama3VoiceFields,
  normalizeEngine,
} from "./drama3.js";

export const VOICE_COLORS = ["#c9651b", "#35766d", "#7960a8", "#a94848", "#476b9b", "#7c7138"];

export const VOICE_SOURCE_TYPES = Object.freeze(["none", "reference", "speaker"]);
export const VOICE_SOURCE_LABELS = Object.freeze({
  none: "参照なし",
  reference: "参照音声",
  speaker: "Speaker Inversion",
});
export const VOICE_SOURCE_DESCRIPTIONS = Object.freeze({
  none: "話者条件を指定せず生成します。発話ごとの声質は安定しにくくなります。",
  reference: "登録した参照音声から声質を生成します。",
  speaker: "学習済みのSpeaker Inversion埋め込みを使います。",
});

// Keep these limits in the frontend as well as in VoiceProfileRequest.  A
// profile can be edited while the server is offline and then autosaved later,
// so relying on HTML min/max attributes alone would still allow malformed
// values to reach the API (for example through a persisted project or a
// programmatic update).
export const VOICE_PROFILE_LIMITS = Object.freeze({
  name: 80,
  styleName: 80,
  defaultCaption: 1000,
  policy: 4000,
  refWavs: Object.freeze({ max: 32 }),
  speed: Object.freeze({ min: 0.5, max: 2, default: 1 }),
  numSteps: Object.freeze({ min: 1, max: 120, default: 12, integer: true }),
  cfgScaleText: Object.freeze({ min: 0, max: 12, default: 3 }),
  cfgScaleCaption: Object.freeze({ min: 0, max: 12, default: 3 }),
  cfgScaleSpeaker: Object.freeze({ min: 0, max: 12, default: 5 }),
});

// Alias kept intentionally descriptive for callers editing the API controls.
export const VOICE_API_LIMITS = VOICE_PROFILE_LIMITS;

function boundedText(value, fallback, maxLength, { trim = true } = {}) {
  const source = value == null ? fallback : String(value);
  const normalized = trim ? source.trim() : source;
  // Pydantic counts Unicode code points for max_length; Array.from avoids
  // splitting a surrogate pair when a user enters emoji in a caption/policy.
  return Array.from(normalized).slice(0, maxLength).join("");
}

function finiteNumber(value, fallback) {
  if (value == null || (typeof value === "string" && !value.trim())) return fallback;
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function clampNumber(value, spec) {
  let normalized = finiteNumber(value, spec.default);
  if (spec.integer) normalized = Math.round(normalized);
  return Math.min(spec.max, Math.max(spec.min, normalized));
}

export function normalizeVoiceApiNumber(field, value) {
  const spec = VOICE_PROFILE_LIMITS[field];
  if (!spec || typeof spec !== "object") return value;
  return clampNumber(value, spec);
}

/** Keep reference audio arrays within VoiceProfileRequest.max_length. */
export function normalizeVoiceReferencePaths(value) {
  const paths = Array.isArray(value) ? value : [value];
  return paths
    .filter((path) => typeof path === "string" && path.trim())
    .map((path) => path.trim())
    .slice(0, VOICE_PROFILE_LIMITS.refWavs.max);
}

function normalizeOptionalInteger(value) {
  if (value == null || (typeof value === "string" && !value.trim())) return null;
  const number = Number(value);
  return Number.isFinite(number) ? Math.round(number) : null;
}

function normalizedName(value) {
  return String(value || "").trim().toLocaleLowerCase("ja-JP");
}

export function normalizeVoiceSourceType(value) {
  return VOICE_SOURCE_TYPES.includes(value) ? value : "none";
}

export function voiceSourceTypeLabel(sourceType) {
  return VOICE_SOURCE_LABELS[normalizeVoiceSourceType(sourceType)];
}

export function voiceSourceTypeDescription(sourceType) {
  return VOICE_SOURCE_DESCRIPTIONS[normalizeVoiceSourceType(sourceType)];
}

export const sourceTypeLabel = voiceSourceTypeLabel;
export const sourceTypeDescription = voiceSourceTypeDescription;
export const getVoiceSourceLabel = voiceSourceTypeLabel;
export const getVoiceSourceDescription = voiceSourceTypeDescription;

/**
 * Return the user-facing status for a voice without changing its persisted
 * name.  In particular, old projects named "メインボイス" remain intact;
 * the source badge communicates that a none-source voice is actually unset.
 */
export function voiceStatus(voice = {}) {
  const sourceType = normalizeVoiceSourceType(voice.sourceType);
  const dramaEngine = isDrama3Voice(voice);
  const explicitDramaReferences = voice.dramaReferences || voice.drama_references;
  const dramaReferences = normalizeDrama3References(
    Array.isArray(explicitDramaReferences) && explicitDramaReferences.length
      ? explicitDramaReferences
      : voice.refWavs || explicitDramaReferences,
    voice.referenceTranscripts || voice.reference_transcripts,
  );
  const referenceCount = dramaEngine
    ? dramaReferences.length
    : sourceType === "reference" ? normalizeVoiceReferencePaths(voice.refWavs).length : 0;
  const hasReference = referenceCount > 0;
  const hasSpeaker = sourceType === "speaker" && Boolean(String(voice.refEmbed || "").trim());
  const dramaVoice = String(voice.dramaVoice ?? voice.drama_voice ?? voice.dramaVoicePath ?? "none").trim() || "none";
  const hasDramaVoice = dramaEngine && dramaVoice !== "none" && isDrama3VoicePath(dramaVoice);
  const hasDramaReferences = dramaEngine && dramaReferences.length > 0;
  const lora = Boolean(String(voice.loraAdapter || "").trim());
  const configured = dramaEngine
    ? hasDramaVoice
      || (hasDramaReferences && dramaReferences.every((reference) => Boolean(reference.path && reference.transcript.trim())))
    : sourceType === "none"
      ? false
      : sourceType === "speaker"
        ? hasSpeaker
        : hasReference;
  const baseLabel = dramaEngine
    ? hasDramaVoice
      ? "Drama3 voice file"
      : hasDramaReferences
        ? `Drama3参照音声 ${referenceCount}件`
        : "Drama3（参照なし）"
    : referenceCount ? `${voiceSourceTypeLabel(sourceType)} ${referenceCount}件` : voiceSourceTypeLabel(sourceType);
  return {
    sourceType,
    label: voiceSourceTypeLabel(sourceType),
    description: voiceSourceTypeDescription(sourceType),
    configured,
    isUnset: dramaEngine ? dramaVoice === "none" && !hasDramaReferences : sourceType === "none",
    hasReference,
    referenceCount,
    hasSpeaker,
    hasDramaVoice,
    hasDramaReferences,
    hasLora: lora,
    detail: lora ? `${baseLabel} + LoRA` : baseLabel,
  };
}

export const getVoiceStatus = voiceStatus;
export const sourceStatus = voiceStatus;
export const getVoiceSourceStatus = voiceStatus;
export const voiceStatusLabel = (voice) => voiceStatus(voice).label;

export function voiceDisplayName(voice = {}) {
  return String(voice.name || "").trim() || voiceSourceTypeLabel(voice.sourceType);
}

export function voiceProfileToVoice(profile, existing = {}, index = 0) {
  const profileField = (key, fallback) => (
    Object.prototype.hasOwnProperty.call(profile, key) ? profile[key] : fallback
  );
  const sourceType = normalizeVoiceSourceType(profileField("source_type", existing.sourceType));
  const incomingEngine = profileField("engine", "");
  const dramaFields = normalizeDrama3VoiceFields({
    ...existing,
    dramaModel: profileField("drama_model", existing.dramaModel),
    dramaVoice: profileField("drama_voice", existing.dramaVoice),
    dramaReferences: profileField("drama_references", existing.dramaReferences),
    refWavs: profileField("ref_wavs", existing.refWavs),
    referenceTranscripts: profileField("reference_transcripts", existing.referenceTranscripts),
    dramaVoicePath: profileField("drama_voice_path", profileField("voice_path", existing.dramaVoicePath)),
    dramaRefTranscript: profileField("drama_ref_transcript", profileField("ref_transcript", existing.dramaRefTranscript)),
    dramaTags: profileField("drama_tags", existing.dramaTags),
    dramaTemperature: profileField("temperature", profileField("drama_temperature", existing.dramaTemperature)),
    dramaTopK: profileField("top_k", profileField("drama_top_k", existing.dramaTopK)),
    dramaTopP: profileField("top_p", profileField("drama_top_p", existing.dramaTopP)),
    dramaSeed: profileField("seed", profileField("drama_seed", existing.dramaSeed)),
  });
  // Legacy server profiles use source_type alone to select the engine. Plain
  // Irodori reference WAVs also populate the normalized Drama3 draft fields.
  const legacyEngine = profile.source_type === "drama3" ? DRAMA3_ENGINE : DEFAULT_DRAMA3_VOICE.engine;
  const engine = incomingEngine
    ? normalizeEngine(incomingEngine)
    : profile.source_type == null ? normalizeEngine(existing.engine) : legacyEngine;
  const displayOrder = profileField("display_order", existing.apiOrder);
  const styleName = boundedText(
    profileField("style_name", existing.apiStyleName),
    "ノーマル",
    VOICE_PROFILE_LIMITS.styleName,
  ) || "ノーマル";
  return {
    ...DEFAULT_VOICE_API,
    ...DEFAULT_DRAMA3_VOICE,
    ...existing,
    id: existing.id || uid("voice"),
    name: boundedText(
      profileField("name", existing.name),
      `ボイス ${index + 1}`,
      VOICE_PROFILE_LIMITS.name,
    ) || `ボイス ${index + 1}`,
    color: existing.color || VOICE_COLORS[index % VOICE_COLORS.length],
    engine,
    sourceType,
    refEmbed: profileField("ref_embed", existing.refEmbed) || "",
    refWavs: normalizeVoiceReferencePaths(profileField("ref_wavs", existing.refWavs)),
    referenceTranscripts: dramaFields.referenceTranscripts,
    loraAdapter: profileField("lora_adapter", existing.loraAdapter) || "",
    defaultCaption: boundedText(
      profileField("default_caption", existing.defaultCaption),
      "",
      VOICE_PROFILE_LIMITS.defaultCaption,
      { trim: false },
    ),
    apiProfileId: profileField("profile_id", existing.apiProfileId) || null,
    thumbnailPath: profileField("thumbnail_path", existing.thumbnailPath) || "",
    thumbnailRevision: profileField("updated_at", existing.thumbnailRevision) || "",
    apiOrder: Number.isInteger(displayOrder) ? displayOrder : index,
    apiEnabled: Boolean(profileField("enabled", existing.apiEnabled)),
    apiSpeakerUuid: profileField("speaker_uuid", existing.apiSpeakerUuid) || null,
    apiStyleId: profileField("style_id", existing.apiStyleId) ?? null,
    apiStyleName: styleName,
    apiSpeed: normalizeVoiceApiNumber("speed", profileField("speed", existing.apiSpeed)),
    apiNumSteps: normalizeVoiceApiNumber("numSteps", profileField("num_steps", existing.apiNumSteps)),
    apiSeed: normalizeOptionalInteger(profileField("seed", existing.apiSeed)),
    apiCfgScaleText: normalizeVoiceApiNumber("cfgScaleText", profileField("cfg_scale_text", existing.apiCfgScaleText)),
    apiCfgScaleCaption: normalizeVoiceApiNumber("cfgScaleCaption", profileField("cfg_scale_caption", existing.apiCfgScaleCaption)),
    apiCfgScaleSpeaker: normalizeVoiceApiNumber("cfgScaleSpeaker", profileField("cfg_scale_speaker", existing.apiCfgScaleSpeaker)),
    apiPolicy: boundedText(
      profileField("policy", existing.apiPolicy),
      "",
      VOICE_PROFILE_LIMITS.policy,
      { trim: false },
    ),
    ...dramaFields,
  };
}

export function voiceThumbnailUrl(voice) {
  if (!voice?.apiProfileId || !voice?.thumbnailPath) return null;
  return `/api/voice-profiles/${encodeURIComponent(voice.apiProfileId)}/thumbnail?v=${encodeURIComponent(voice.thumbnailRevision || "1")}`;
}

export function voiceToProfilePayload(voice) {
  const styleName = boundedText(
    voice.apiStyleName,
    "ノーマル",
    VOICE_PROFILE_LIMITS.styleName,
  ) || "ノーマル";
  const payload = {
    profile_id: voice.apiProfileId || null,
    display_order: Number.isInteger(voice.apiOrder) && voice.apiOrder >= 0 ? voice.apiOrder : null,
    name: boundedText(voice.name, "", VOICE_PROFILE_LIMITS.name),
    style_name: styleName,
    enabled: Boolean(voice.apiEnabled),
    source_type: normalizeVoiceSourceType(voice.sourceType),
    ref_embed: voice.refEmbed || null,
    ref_wavs: normalizeVoiceReferencePaths(voice.refWavs),
    engine: voice.engine || DEFAULT_DRAMA3_VOICE.engine,
    lora_adapter: voice.loraAdapter || null,
    default_caption: boundedText(
      voice.defaultCaption,
      "",
      VOICE_PROFILE_LIMITS.defaultCaption,
      { trim: false },
    ),
    speed: normalizeVoiceApiNumber("speed", voice.apiSpeed),
    num_steps: normalizeVoiceApiNumber("numSteps", voice.apiNumSteps),
    seed: normalizeOptionalInteger(voice.apiSeed),
    cfg_scale_text: normalizeVoiceApiNumber("cfgScaleText", voice.apiCfgScaleText),
    cfg_scale_caption: normalizeVoiceApiNumber("cfgScaleCaption", voice.apiCfgScaleCaption),
    cfg_scale_speaker: normalizeVoiceApiNumber("cfgScaleSpeaker", voice.apiCfgScaleSpeaker),
    policy: boundedText(voice.apiPolicy, "", VOICE_PROFILE_LIMITS.policy, { trim: false }),
  };
  const drama = normalizeDrama3VoiceFields(voice);
  payload.ref_wavs = drama.dramaReferences.map((reference) => reference.path);
  Object.assign(payload, {
    drama_model: drama.dramaModel,
    drama_voice: drama.dramaVoice === "none" ? "none" : normalizeDrama3VoicePath(drama.dramaVoice) || "none",
    reference_transcripts: drama.referenceTranscripts,
    drama_references: drama.dramaReferences,
    drama_tags: drama.dramaTags,
    temperature: drama.dramaTemperature,
    top_k: drama.dramaTopK,
    top_p: drama.dramaTopP,
  });
  payload.seed = isDrama3Voice(voice) ? drama.dramaSeed : normalizeOptionalInteger(voice.apiSeed);
  return payload;
}

export function voiceFingerprint(voice) {
  const { profile_id: _profileId, ...content } = voiceToProfilePayload(voice);
  return JSON.stringify(content);
}

export function voicePersistenceError(voice) {
  if (!String(voice.name || "").trim()) return "ボイス名を入力してください";
  const sourceType = normalizeVoiceSourceType(voice.sourceType);
  if (isDrama3Voice(voice)) {
    const drama = normalizeDrama3VoiceFields(voice);
    if (drama.dramaVoice !== "none") {
      if (!isAbsoluteLocalPath(drama.dramaVoice)) return "Drama3 voice fileは絶対パスで指定してください";
      if (!isDrama3VoicePath(drama.dramaVoice)) return "Drama3 voice fileは .voice.gguf を選択してください";
    }
    if (drama.dramaReferences.some((reference) => (
      !isAbsoluteLocalPath(reference.path) || !reference.transcript.trim()
    ))) {
      return "Drama3参照音声は絶対パスと文字起こしをセットで指定してください";
    }
    return null;
  }
  if (sourceType === "speaker" && !String(voice.refEmbed || "").trim()) {
    return "Speaker Inversionファイルを選択してください";
  }
  if (sourceType === "reference" && normalizeVoiceReferencePaths(voice.refWavs).length === 0) {
    return "参照音声を1件以上選択してください";
  }
  return null;
}

export function mergeVoiceLibrary(project, profiles = []) {
  if (!project?.voices?.length || !profiles.length) return project;
  const profilesById = new Map(profiles.map((profile) => [profile.profile_id, profile]));
  const profilesByName = new Map();
  for (const profile of profiles) {
    const name = normalizedName(profile.name);
    if (!profilesByName.has(name)) profilesByName.set(name, []);
    profilesByName.get(name).push(profile);
  }

  const linked = new Set();
  const voices = project.voices.map((voice, index) => {
    let profile = voice.apiProfileId ? profilesById.get(voice.apiProfileId) : null;
    if (!profile) {
      const sameName = profilesByName.get(normalizedName(voice.name)) || [];
      if (sameName.length === 1) profile = sameName[0];
    }
    if (!profile) return voice;
    linked.add(profile.profile_id);
    return voiceProfileToVoice(profile, voice, index);
  });

  for (const profile of profiles) {
    if (linked.has(profile.profile_id)) continue;
    voices.push(voiceProfileToVoice(profile, {}, voices.length));
  }
  return {
    ...project,
    voices: voices
      .map((voice, index) => ({ voice, index }))
      .sort((left, right) => {
        const leftOrder = Number.isInteger(left.voice.apiOrder) ? left.voice.apiOrder : Number.MAX_SAFE_INTEGER;
        const rightOrder = Number.isInteger(right.voice.apiOrder) ? right.voice.apiOrder : Number.MAX_SAFE_INTEGER;
        return leftOrder - rightOrder || left.index - right.index;
      })
      .map(({ voice }) => voice),
  };
}
