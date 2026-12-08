import { DEFAULT_VOICE_API, uid } from "../../defaults.js";
import { VOICE_COLORS } from "../../voice-library.js";

/**
 * Training output contract.  TrainingJobManager writes a speaker embedding as
 * a file (`checkpoint_final.speaker.safetensors`) and a LoRA result as the
 * `checkpoint_final` directory.  Keep the paths opaque here: the server owns
 * their layout and VoiceProfileStore validates the same path shape.
 */
export function trainedModelMethod(model = {}) {
  return String(model.method || model.training_method || "").trim().toLowerCase().replace(/\s+/g, "_");
}

export function trainedModelAssetPath(model = {}) {
  return String(model.asset_path ?? model.assetPath ?? model.output_path ?? model.outputPath ?? "").trim();
}

export function normalizeAssetPath(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  const slash = raw.replaceAll("\\", "/").replace(/\/{2,}/g, "/");
  // A trailing separator does not change the identity of a LoRA directory.
  const withoutTrailing = slash.length > 1 ? slash.replace(/\/$/, "") : slash;
  return withoutTrailing.toLocaleLowerCase("en-US");
}

export function trainedModelAssetPaths(model = {}) {
  return [...new Set([
    trainedModelAssetPath(model),
    model.asset_path,
    model.assetPath,
    model.output_path,
    model.outputPath,
  ].map(normalizeAssetPath).filter(Boolean))];
}

function modelName(model) {
  return String(model.name || "学習済みボイス").trim() || "学習済みボイス";
}

function sameName(left, right) {
  return String(left || "").trim().toLocaleLowerCase("ja-JP")
    === String(right || "").trim().toLocaleLowerCase("ja-JP");
}

function nextVoiceColor(existingVoices = []) {
  return VOICE_COLORS[existingVoices.length % VOICE_COLORS.length];
}

/** Create the canonical new profile for a completed Speaker Inversion model. */
export function mapSpeakerInversionModel(model, {
  existingVoices = [],
  id = null,
  color = null,
  apiOrder = null,
} = {}) {
  const assetPath = trainedModelAssetPath(model);
  if (trainedModelMethod(model) !== "speaker_inversion") {
    throw new Error("Speaker Inversionモデルではありません");
  }
  if (!assetPath) throw new Error("学習済みモデルのasset_pathがありません");
  if ((existingVoices || []).some((voice) => sameName(voice?.name, modelName(model)))) {
    throw new Error(`同じ名前のボイス「${modelName(model)}」がすでにあります`);
  }
  return {
    ...DEFAULT_VOICE_API,
    id: id || uid("voice"),
    name: modelName(model),
    color: color || nextVoiceColor(existingVoices),
    sourceType: "speaker",
    refEmbed: assetPath,
    refWavs: [],
    loraAdapter: "",
    defaultCaption: "",
    apiOrder: Number.isInteger(apiOrder) ? apiOrder : existingVoices.length,
    apiEnabled: false,
  };
}

/** The server-facing subset used when callers only need the canonical mapping. */
export function speakerInversionVoicePayload(model) {
  const voice = mapSpeakerInversionModel(model);
  return {
    name: voice.name,
    sourceType: voice.sourceType,
    refEmbed: voice.refEmbed,
    refWavs: [],
    loraAdapter: "",
    defaultCaption: "",
    apiEnabled: false,
  };
}

/** Apply a completed LoRA model to an existing voice without dropping fields. */
export function mapLoraModelToVoice(model, targetVoice) {
  const assetPath = trainedModelAssetPath(model);
  if (trainedModelMethod(model) !== "lora") throw new Error("LoRAモデルではありません");
  if (!targetVoice?.id) throw new Error("LoRAを適用するボイスを選択してください");
  if (!assetPath) throw new Error("学習済みモデルのasset_pathがありません");
  return {
    ...targetVoice,
    loraAdapter: assetPath,
  };
}

/**
 * Dispatch the canonical mapping.  Speaker Inversion creates a new profile;
 * LoRA requires an existing target profile and returns a patched copy.
 */
export function mapTrainedModelToVoice(model, targetVoice = null, options = {}) {
  const method = trainedModelMethod(model);
  if (method === "speaker_inversion") {
    const speakerOptions = Array.isArray(targetVoice)
      ? { ...options, existingVoices: targetVoice }
      : options;
    return mapSpeakerInversionModel(model, speakerOptions);
  }
  if (method === "lora") return mapLoraModelToVoice(model, targetVoice);
  throw new Error(`対応していない学習方式です: ${method || "不明"}`);
}

export const trainedModelToVoice = mapTrainedModelToVoice;
export const createVoiceFromTrainedModel = mapSpeakerInversionModel;
export const applyLoraModelToVoice = mapLoraModelToVoice;

function sourceAssets(voice = {}) {
  const assets = [];
  if (voice.sourceType === "speaker" && voice.refEmbed) assets.push(voice.refEmbed);
  if (voice.sourceType === "reference") assets.push(...(voice.refWavs || []).filter(Boolean));
  if (voice.loraAdapter) assets.push(voice.loraAdapter);
  return assets;
}

/** Return the voice that already references an asset, if any. */
export function findVoiceUsingAsset(voices = [], assetPath, method = "") {
  const wanted = normalizeAssetPath(assetPath);
  if (!wanted) return null;
  const normalizedMethod = String(method || "").trim().toLowerCase();
  return (Array.isArray(voices) ? voices : []).find((voice) => {
    const assets = sourceAssets(voice).map(normalizeAssetPath);
    if (normalizedMethod === "speaker_inversion") {
      return voice.sourceType === "speaker" && normalizeAssetPath(voice.refEmbed) === wanted;
    }
    if (normalizedMethod === "lora") return normalizeAssetPath(voice.loraAdapter) === wanted;
    if (normalizedMethod === "reference") {
      return voice.sourceType === "reference"
        && (voice.refWavs || []).some((path) => normalizeAssetPath(path) === wanted);
    }
    return assets.includes(wanted);
  }) || null;
}

export function hasVoiceAsset(voices, assetPath, method = "") {
  return Boolean(findVoiceUsingAsset(voices, assetPath, method));
}

export const voiceUsesAsset = hasVoiceAsset;
export const findVoiceByAsset = findVoiceUsingAsset;
export const isAssetUsed = hasVoiceAsset;

/** Find a case-insensitive duplicate display name, excluding one profile id. */
export function findVoiceNameCollision(voicesOrName = [], nameOrVoices = "", options = {}) {
  const voices = Array.isArray(voicesOrName) ? voicesOrName : nameOrVoices;
  const name = Array.isArray(voicesOrName) ? nameOrVoices : voicesOrName;
  const excludeId = typeof options === "string" ? options : options?.excludeId;
  const wanted = String(name || "").trim().toLocaleLowerCase("ja-JP");
  if (!wanted) return null;
  return (Array.isArray(voices) ? voices : []).find((voice) => (
    voice?.id !== excludeId
    && String(voice?.name || "").trim().toLocaleLowerCase("ja-JP") === wanted
  )) || null;
}

export function hasVoiceNameCollision(voices, name, options = {}) {
  return Boolean(findVoiceNameCollision(voices, name, options));
}

export const isVoiceNameTaken = hasVoiceNameCollision;
export const findNameCollision = findVoiceNameCollision;

/** Describe whether a trained model is already represented by a profile. */
export function trainedModelUsage(model, voices = []) {
  const method = trainedModelMethod(model);
  const paths = trainedModelAssetPaths(model);
  for (const path of paths) {
    const voice = findVoiceUsingAsset(voices, path, method);
    if (voice) return { used: true, voice, method, assetPath: path };
  }
  return { used: false, voice: null, method, assetPath: trainedModelAssetPath(model) };
}

export function isTrainedModelUsed(model, voices = []) {
  return trainedModelUsage(model, voices).used;
}

export const isTrainedModelAlreadyUsed = isTrainedModelUsed;
