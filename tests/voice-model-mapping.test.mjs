import assert from "node:assert/strict";
import test from "node:test";

import {
  createDefaultProject,
  QUALITY_PRESETS,
} from "../src/defaults.js";
import {
  findVoiceNameCollision,
  findVoiceUsingAsset,
  hasVoiceAsset,
  isTrainedModelUsed,
  mapLoraModelToVoice,
  mapSpeakerInversionModel,
  normalizeAssetPath,
  trainedModelUsage,
} from "../src/features/voices/voice-model-mapping.js";
import {
  voiceSourceTypeDescription,
  voiceSourceTypeLabel,
  voiceDisplayName,
  voiceStatus,
} from "../src/voice-library.js";

test("新規プロジェクトは未設定ボイスを参照なしとして表示できる", () => {
  const voice = createDefaultProject().voices[0];
  assert.equal(voice.name, "参照なし");
  assert.equal(voice.sourceType, "none");
  assert.equal(voiceStatus(voice).isUnset, true);
  assert.equal(voiceDisplayName({ name: "メインボイス", sourceType: "none" }), "メインボイス");
  assert.equal(voiceSourceTypeLabel("none"), "参照なし");
  assert.match(voiceSourceTypeDescription("none"), /安定しにくく/);
});

test("ボイスソースの表示ラベルと低遅延プリセットを提供する", () => {
  assert.equal(voiceSourceTypeLabel("reference"), "参照音声");
  assert.equal(voiceSourceTypeLabel("speaker"), "Speaker Inversion");
  assert.equal(voiceStatus({ sourceType: "reference", refWavs: ["a.wav", "b.wav"] }).detail, "参照音声 2件");
  assert.equal(QUALITY_PRESETS.live.label, "低遅延");
  assert.match(QUALITY_PRESETS.live.description, /即時読み上げ/);
});

test("Speaker Inversionモデルはcanonicalな新規ボイスへ変換される", () => {
  const model = {
    id: "model-speaker",
    name: "Usako",
    method: "speaker_inversion",
    asset_path: "C:\\workspace\\models\\speaker-embeddings\\model\\checkpoint_final.speaker.safetensors",
  };
  const voice = mapSpeakerInversionModel(model, { existingVoices: [] });
  assert.equal(voice.name, "Usako");
  assert.equal(voice.sourceType, "speaker");
  assert.equal(voice.refEmbed, model.asset_path);
  assert.deepEqual(voice.refWavs, []);
  assert.equal(voice.loraAdapter, "");
  assert.equal(voice.defaultCaption, "");
  assert.equal(voice.apiEnabled, false);
});

test("LoRAモデルは既存ボイスのstable fieldsを保ったままdirectoryへ適用される", () => {
  const voice = {
    id: "voice-1",
    name: "Usako",
    sourceType: "speaker",
    refEmbed: "C:/speaker.safetensors",
    refWavs: [],
    loraAdapter: "",
    apiProfileId: "profile-1",
    apiSpeakerUuid: "speaker-1",
  };
  const model = {
    name: "Usako LoRA",
    method: "lora",
    asset_path: "C:\\workspace\\models\\lora\\model\\checkpoint_final",
  };
  const updated = mapLoraModelToVoice(model, voice);
  assert.equal(updated.id, voice.id);
  assert.equal(updated.apiProfileId, voice.apiProfileId);
  assert.equal(updated.refEmbed, voice.refEmbed);
  assert.equal(updated.loraAdapter, model.asset_path);
});

test("同一assetの重複追加と同名ボイスを検出する", () => {
  const voices = [{
    id: "voice-1",
    name: "Usako",
    sourceType: "speaker",
    refEmbed: "C:/Models/Speaker.safetensors",
    refWavs: ["C:/Models/Reference.wav"],
    loraAdapter: "C:/Models/LoRA/checkpoint_final/",
  }];
  assert.equal(normalizeAssetPath("C:\\Models\\Speaker.safetensors"), "c:/models/speaker.safetensors");
  assert.equal(findVoiceUsingAsset(voices, "c:/models/speaker.safetensors", "speaker_inversion").id, "voice-1");
  assert.equal(hasVoiceAsset(voices, "C:/Models/LoRA/checkpoint_final", "lora"), true);
  assert.equal(hasVoiceAsset([{ ...voices[0], sourceType: "reference" }], "c:/models/reference.wav", "reference"), true);
  assert.equal(isTrainedModelUsed({ method: "speaker_inversion", asset_path: "C:/Models/Speaker.safetensors" }, voices), true);
  assert.equal(trainedModelUsage({ method: "lora", asset_path: "C:/Models/LoRA/checkpoint_final" }, voices).voice.id, "voice-1");
  assert.equal(findVoiceNameCollision(voices, " usako ").id, "voice-1");
  assert.equal(findVoiceNameCollision(voices, "Usako", { excludeId: "voice-1" }), null);
  assert.throws(
    () => mapSpeakerInversionModel({ name: "Usako", method: "speaker_inversion", asset_path: "C:/new.safetensors" }, { existingVoices: voices }),
    /同じ名前のボイス/,
  );
});
