// Frontend-only helpers for the optional Drama 3 speech engine.
//
// Keep these functions side-effect free.  The backend remains the source of
// truth for validation, but a persisted project may be edited while Studio is
// offline, so the UI needs the same conservative defaults and shape checks.

export const DRAMA3_ENGINE = "drama3";
export const IRODORI_ENGINE = "irodori";
export const DRAMA3_MODEL_IDS = Object.freeze(["drama3-small", "drama3-q4_k", "drama3-q5_k"]);

export const DRAMA3_DEFAULTS = Object.freeze({
  model: "drama3-small",
  mode: "none",
  voice: "none",
  temperature: 1,
  topK: 30,
  topP: 0.9,
  seed: null,
});

export const DRAMA3_LIMITS = Object.freeze({
  temperature: Object.freeze({ min: 0.000001, max: 2, step: 0.01 }),
  topK: Object.freeze({ min: 1, max: 4097, step: 1 }),
  topP: Object.freeze({ min: 0.000001, max: 1, step: 0.01 }),
  seed: Object.freeze({ min: 0, max: 9_007_199_254_740_991 }),
});

function finiteNumber(value, fallback) {
  if (value == null || (typeof value === "string" && !value.trim())) return fallback;
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function clamp(value, { min, max }, fallback) {
  const number = finiteNumber(value, fallback);
  return Math.min(max, Math.max(min, number));
}

export function normalizeDrama3Temperature(value) {
  return clamp(value, DRAMA3_LIMITS.temperature, DRAMA3_DEFAULTS.temperature);
}

export function normalizeDrama3TopK(value) {
  return Math.round(clamp(value, DRAMA3_LIMITS.topK, DRAMA3_DEFAULTS.topK));
}

export function normalizeDrama3TopP(value) {
  return clamp(value, DRAMA3_LIMITS.topP, DRAMA3_DEFAULTS.topP);
}

export function normalizeDrama3Seed(value) {
  if (value == null || (typeof value === "string" && !value.trim())) return null;
  const number = Number(value);
  if (!Number.isFinite(number)) return null;
  return Math.min(DRAMA3_LIMITS.seed.max, Math.max(DRAMA3_LIMITS.seed.min, Math.round(number)));
}

export function normalizeDrama3Tags(value) {
  if (Array.isArray(value)) return value.map((tag) => String(tag || "").trim()).filter(Boolean).join(" ");
  return String(value || "").trim();
}

export function normalizeDrama3Model(value) {
  const model = String(value || "").trim();
  return DRAMA3_MODEL_IDS.includes(model) ? model : DRAMA3_DEFAULTS.model;
}

export function normalizeDrama3References(value, transcripts = []) {
  const source = Array.isArray(value) ? value : [];
  const fallbackTranscripts = Array.isArray(transcripts) ? transcripts : [];
  return source
    .map((reference, index) => {
      const path = typeof reference === "string" ? reference : reference?.path;
      const transcript = typeof reference === "string"
        ? fallbackTranscripts[index]
        : reference?.transcript ?? fallbackTranscripts[index];
      return {
        path: String(path || "").trim(),
        transcript: String(transcript || ""),
      };
    })
    .filter((reference) => reference.path || reference.transcript)
    .slice(0, 32);
}

/**
 * Windows drive paths, UNC paths and POSIX absolute paths are accepted.  Do
 * not resolve or canonicalize them in the browser: the selected path belongs
 * to the local machine and the backend needs the original absolute locator.
 */
export function isAbsoluteLocalPath(value) {
  const path = String(value || "").trim();
  return Boolean(path && (/^[A-Za-z]:[\\/]/.test(path) || /^\\\\/.test(path) || /^\//.test(path)));
}

export function isDrama3VoicePath(value) {
  return isAbsoluteLocalPath(value) && /\.voice\.gguf$/i.test(String(value).trim());
}

export function normalizeDrama3VoicePath(value) {
  const path = String(value || "").trim();
  return isDrama3VoicePath(path) ? path : "";
}

export function normalizeDrama3VoiceFields(voice = {}) {
  const explicitReferences = voice.dramaReferences ?? voice.drama_references;
  const referencePaths = (Array.isArray(explicitReferences) && explicitReferences.length)
    ? explicitReferences
    : (voice.refWavs ?? voice.ref_wavs ?? explicitReferences ?? []);
  const references = normalizeDrama3References(
    referencePaths,
    voice.referenceTranscripts ?? voice.reference_transcripts ?? [],
  );
  const explicitDramaVoice = voice.dramaVoice ?? voice.drama_voice;
  const legacyVoicePath = voice.dramaVoicePath ?? voice.drama_voice_path ?? voice.voicePath;
  const dramaVoice = explicitDramaVoice == null
    ? (legacyVoicePath || "none")
    : String(explicitDramaVoice || "none").trim() || "none";
  const explicitMode = voice.dramaMode ?? voice.drama_mode;
  const dramaMode = ["none", "voice", "reference"].includes(explicitMode)
    ? explicitMode
    : dramaVoice !== "none" ? "voice" : references.length ? "reference" : DRAMA3_DEFAULTS.mode;
  return {
    dramaModel: normalizeDrama3Model(voice.dramaModel ?? voice.drama_model),
    dramaMode,
    dramaVoice,
    dramaVoicePath: dramaVoice === "none" ? String(legacyVoicePath || "").trim() : dramaVoice,
    dramaReferences: references,
    referenceTranscripts: references.map((reference) => reference.transcript),
    dramaRefTranscript: String(voice.dramaRefTranscript ?? voice.drama_ref_transcript ?? voice.refTranscript ?? references[0]?.transcript ?? ""),
    dramaTags: normalizeDrama3Tags(voice.dramaTags ?? voice.drama_tags ?? ""),
    dramaTemperature: normalizeDrama3Temperature(voice.dramaTemperature ?? voice.drama_temperature),
    dramaTopK: normalizeDrama3TopK(voice.dramaTopK ?? voice.drama_top_k),
    dramaTopP: normalizeDrama3TopP(voice.dramaTopP ?? voice.drama_top_p),
    dramaSeed: normalizeDrama3Seed(voice.dramaSeed ?? voice.drama_seed),
  };
}

export function isDrama3Voice(voice = {}) {
  // An explicit engine always wins.  Retained draft fields are deliberately
  // ignored when a user switches a voice back to Irodori.
  if (Object.prototype.hasOwnProperty.call(voice, "engine") || Object.prototype.hasOwnProperty.call(voice, "engine_type")) {
    return String(voice.engine ?? voice.engine_type).trim().toLowerCase() === DRAMA3_ENGINE;
  }
  return Boolean(voice.dramaVoice || voice.drama_voice || voice.dramaVoicePath || voice.drama_voice_path
    || voice.dramaReferences || voice.drama_references);
}

export function normalizeEngine(value, fallback = IRODORI_ENGINE) {
  const engine = String(value || "").trim().toLowerCase();
  return engine === DRAMA3_ENGINE ? DRAMA3_ENGINE : fallback;
}

function catalogEngine(entry = {}) {
  return normalizeEngine(entry.engine ?? entry.model_engine ?? entry.architecture ?? entry.family, "");
}

export function isDrama3CatalogEntry(entry = {}) {
  const engine = catalogEngine(entry);
  if (engine) return engine === DRAMA3_ENGINE;
  const identity = [entry.id, entry.source, entry.name, entry.hf_source, entry.path]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return identity.includes("drama3") || identity.includes("drama-3") || identity.includes("drama_3");
}

export function engineForCatalogEntry(entry = {}, fallback = IRODORI_ENGINE) {
  return isDrama3CatalogEntry(entry) ? DRAMA3_ENGINE : normalizeEngine(entry.engine ?? entry.model_engine, fallback);
}

export function engineForVoice(voice = {}, model = {}) {
  const explicit = voice.engine ?? voice.engine_type;
  if (explicit != null && String(explicit).trim()) return normalizeEngine(explicit, IRODORI_ENGINE);
  if (isDrama3Voice(voice)) return DRAMA3_ENGINE;
  return normalizeEngine(model.engine ?? model.model_engine ?? model.architecture, IRODORI_ENGINE);
}

export function voiceSeedForEngine(voice = {}, engine = IRODORI_ENGINE) {
  if (engine === DRAMA3_ENGINE) {
    return normalizeDrama3Seed(voice.dramaSeed ?? voice.drama_seed ?? voice.apiSeed);
  }
  if (voice.apiSeed == null || (typeof voice.apiSeed === "string" && !voice.apiSeed.trim())) return null;
  const seed = Number(voice.apiSeed);
  return Number.isFinite(seed) ? Math.round(seed) : null;
}

/**
 * Build the shared synthesis request fields.  The Irodori branch intentionally
 * preserves its historical payload, while Drama 3 receives only options that
 * its runtime accepts.  This keeps an old Irodori voice from being sent to
 * the Drama runtime just because the model selector changed.
 */
export function buildSynthesisPayload({
  line,
  voice,
  engine = IRODORI_ENGINE,
  synthesisText,
  irodoriVersion,
  meanflow = false,
}) {
  const resolvedEngine = engineForVoice(voice, { engine });
  const text = synthesisText ?? line?.text ?? "";
  const common = {
    line_id: line?.id,
    text: line?.text ?? "",
    synthesis_text: text,
    readings: Array.isArray(line?.readings) ? line.readings : [],
    engine: resolvedEngine,
  };

  if (resolvedEngine === DRAMA3_ENGINE) {
    const drama = normalizeDrama3VoiceFields(voice);
    return {
      ...common,
      // The backend accepts the voice file as an absolute local path.  Keep an
      // invalid draft visible in the profile editor, but never send it as a
      // misleading relative asset.
      model: drama.dramaModel,
      drama_model: drama.dramaModel,
      drama_voice: drama.dramaVoice === "none"
        ? "none"
        : normalizeDrama3VoicePath(drama.dramaVoice) || null,
      drama_references: drama.dramaReferences,
      reference_wavs: drama.dramaReferences,
      // SynthesisPayload declares this as a non-null string.  Keep an empty
      // tag set explicit so ordinary untagged Drama3 speech validates.
      drama_tags: drama.dramaTags || "",
      temperature: drama.dramaTemperature,
      top_k: drama.dramaTopK,
      top_p: drama.dramaTopP,
      seed: line?.params?.seed != null && line?.params?.seed !== ""
        ? normalizeDrama3Seed(line.params.seed)
        : voiceSeedForEngine(voice, DRAMA3_ENGINE),
      voice_profile_id: voice?.apiProfileId || null,
    };
  }

  const params = line?.params || {};
  const explicitCaption = line?.captionOverride || line?.captionPresetId;
  const caption = String(line?.caption || "").trim()
    || (!explicitCaption ? String(voice?.defaultCaption || "").trim() : "")
    || null;
  return {
    ...common,
    caption,
    ...(irodoriVersion === 5 ? {
      voice_caption: !meanflow && (!voice || voice.sourceType === "none") ? String(line?.voiceCaption || "").trim() || null : null,
      style_caption: caption,
      original_text: String(line?.originalText || "").trim() || null,
      continuation_wav: String(line?.continuationWav || "").trim() || null,
      seconds: line?.seconds ? Number(line.seconds) : null,
      cfg_scale_voice: params.cfgScaleCaption,
      cfg_scale_style: params.cfgScaleStyle,
      cfg_scale_tag: params.cfgScaleTag,
    } : {}),
    ref_wavs: voice?.sourceType === "reference" ? (voice.refWavs || []).filter(Boolean) : [],
    ref_embed: voice?.sourceType === "speaker" ? voice.refEmbed || null : null,
    no_ref: !voice || voice.sourceType === "none",
    lora_adapter: voice?.loraAdapter || null,
    speed: params.speed,
    num_steps: params.numSteps,
    seed: params.seed === "" ? null : params.seed,
    cfg_guidance_mode: params.cfgGuidanceMode,
    cfg_scale_text: params.cfgScaleText,
    cfg_scale_caption: params.cfgScaleCaption,
    cfg_scale_speaker: params.cfgScaleSpeaker,
    t_schedule_mode: params.tScheduleMode,
    sway_coeff: params.swayCoeff,
    truncation_factor: params.truncationFactor,
    speaker_kv_scale: params.speakerKvScale,
    speaker_kv_min_t: params.speakerKvMinT,
    context_kv_cache: params.contextKvCache,
    trim_tail: true,
    voice_profile_id: voice?.apiProfileId || null,
  };
}

export function drama3ProfilePayload(voice = {}) {
  const drama = normalizeDrama3VoiceFields(voice);
  return {
    engine: DRAMA3_ENGINE,
    drama_model: drama.dramaModel,
    drama_voice: drama.dramaVoice === "none" ? "none" : normalizeDrama3VoicePath(drama.dramaVoice) || "none",
    ref_wavs: drama.dramaReferences.map((reference) => reference.path),
    reference_transcripts: drama.referenceTranscripts,
    drama_references: drama.dramaReferences,
    drama_tags: drama.dramaTags,
    temperature: drama.dramaTemperature,
    top_k: drama.dramaTopK,
    top_p: drama.dramaTopP,
    seed: drama.dramaSeed,
  };
}
