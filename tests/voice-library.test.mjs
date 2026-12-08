import assert from "node:assert/strict";
import test from "node:test";

import { createDefaultProject, hydrateProject } from "../src/defaults.js";
import {
  mergeVoiceLibrary,
  normalizeVoiceReferencePaths,
  voiceFingerprint,
  voiceProfileToVoice,
  voiceThumbnailUrl,
  voicePersistenceError,
  voiceToProfilePayload,
} from "../src/voice-library.js";

const SPEAKER_PROFILE = {
  profile_id: "profile-main",
  display_order: 0,
  speaker_uuid: "speaker-stable",
  style_id: 1000,
  name: "メインボイス",
  style_name: "ノーマル",
  enabled: true,
  source_type: "speaker",
  ref_embed: "C:/voices/main.speaker.safetensors",
  ref_wavs: [],
  lora_adapter: null,
  default_caption: "優しく",
  speed: 1,
  num_steps: 12,
  seed: null,
  cfg_scale_text: 3,
  cfg_scale_caption: 3,
  cfg_scale_speaker: 5,
  policy: "",
};

test("移行前プロジェクトを一意な同名プロフィールへ再接続する", () => {
  const project = createDefaultProject();
  // A persisted project may still carry the old user-chosen name.  Migration
  // reconnects that data without changing the fresh-project default label.
  project.voices[0].name = "メインボイス";
  assert.equal(project.voices[0].sourceType, "none");
  const merged = mergeVoiceLibrary(project, [SPEAKER_PROFILE]);
  assert.equal(merged.voices[0].apiProfileId, "profile-main");
  assert.equal(merged.voices[0].sourceType, "speaker");
  assert.equal(merged.voices[0].refEmbed, "C:/voices/main.speaker.safetensors");
});

test("プロフィールIDを名前より優先し、未使用プロフィールもライブラリへ追加する", () => {
  const project = createDefaultProject();
  project.voices[0].apiProfileId = "profile-main";
  project.voices[0].name = "プロジェクト内の旧名";
  const second = { ...SPEAKER_PROFILE, profile_id: "profile-second", name: "ナレーター", style_id: 1001 };
  const merged = mergeVoiceLibrary(project, [SPEAKER_PROFILE, second]);
  assert.equal(merged.voices[0].name, "メインボイス");
  assert.equal(merged.voices[1].name, "ナレーター");
});

test("ボイスとサーバープロフィールを欠落なく往復できる", () => {
  const voice = voiceProfileToVoice(SPEAKER_PROFILE, { id: "voice-main", color: "#fff" });
  const payload = voiceToProfilePayload(voice);
  assert.equal(payload.profile_id, "profile-main");
  assert.equal(payload.display_order, 0);
  assert.equal(payload.source_type, "speaker");
  assert.equal(payload.ref_embed, SPEAKER_PROFILE.ref_embed);
  assert.equal(voiceFingerprint(voice), voiceFingerprint({ ...voice, apiProfileId: "changed-id" }));
});

test("部分的なプロフィール同期でも既存のstable fieldsを保持する", () => {
  const existing = {
    id: "voice-stable",
    name: "保存済み",
    apiProfileId: "profile-stable",
    apiSpeakerUuid: "speaker-stable",
    apiStyleId: 1002,
    refEmbed: "C:/voices/stable.safetensors",
    loraAdapter: "C:/voices/lora/checkpoint_final",
  };
  const voice = voiceProfileToVoice({ source_type: "speaker" }, existing);
  assert.equal(voice.id, existing.id);
  assert.equal(voice.apiProfileId, existing.apiProfileId);
  assert.equal(voice.apiSpeakerUuid, existing.apiSpeakerUuid);
  assert.equal(voice.apiStyleId, existing.apiStyleId);
  assert.equal(voice.refEmbed, existing.refEmbed);
  assert.equal(voice.loraAdapter, existing.loraAdapter);
});

test("既存プロジェクトのメインボイス名は未設定ステータスだけを追加して保持する", () => {
  const original = createDefaultProject();
  original.voices[0].name = "メインボイス";
  const hydrated = hydrateProject(original);
  assert.equal(hydrated.voices[0].name, "メインボイス");
  assert.equal(hydrated.voices[0].sourceType, "none");
});

test("共有ライブラリの保存順をプロジェクトの表示順へ反映する", () => {
  const project = createDefaultProject();
  project.voices.push({ ...project.voices[0], id: "voice-second", name: "ナレーター" });
  project.voices[0].apiProfileId = "profile-main";
  project.voices[1].apiProfileId = "profile-second";
  const second = {
    ...SPEAKER_PROFILE,
    profile_id: "profile-second",
    name: "ナレーター",
    style_id: 1001,
    display_order: 0,
  };
  const main = { ...SPEAKER_PROFILE, display_order: 1 };
  const merged = mergeVoiceLibrary(project, [second, main]);
  assert.deepEqual(merged.voices.map((voice) => voice.apiProfileId), ["profile-second", "profile-main"]);
});

test("VoiceProfileRequestの数値範囲と文字列長へautosave payloadを正規化する", () => {
  const longText = "x".repeat(5001);
  const payload = voiceToProfilePayload({
    apiProfileId: "profile-stable",
    apiOrder: -1,
    name: longText,
    apiStyleName: `  ${longText}  `,
    apiEnabled: true,
    sourceType: "none",
    defaultCaption: longText,
    apiSpeed: 99,
    apiNumSteps: 999.6,
    apiSeed: 12.6,
    apiCfgScaleText: -1,
    apiCfgScaleCaption: 13,
    apiCfgScaleSpeaker: Number.NaN,
    apiPolicy: longText,
  });

  assert.equal(payload.profile_id, "profile-stable");
  assert.equal(payload.display_order, null);
  assert.equal(payload.name.length, 80);
  assert.equal(payload.style_name.length, 80);
  assert.equal(payload.default_caption.length, 1000);
  assert.equal(payload.policy.length, 4000);
  assert.equal(payload.speed, 2);
  assert.equal(payload.num_steps, 120);
  assert.equal(payload.seed, 13);
  assert.equal(payload.cfg_scale_text, 0);
  assert.equal(payload.cfg_scale_caption, 12);
  assert.equal(payload.cfg_scale_speaker, 5);
});

test("共有プロフィールの不正なAPI値を読み込み時にも正規化する", () => {
  const voice = voiceProfileToVoice({
    profile_id: "profile-invalid-but-stable",
    name: "Voice",
    style_name: "   ",
    speed: 0.1,
    num_steps: 0,
    cfg_scale_text: -3,
    cfg_scale_caption: 99,
    cfg_scale_speaker: "not-a-number",
    default_caption: "x".repeat(2000),
    policy: "x".repeat(5000),
  });

  assert.equal(voice.apiProfileId, "profile-invalid-but-stable");
  assert.equal(voice.apiStyleName, "ノーマル");
  assert.equal(voice.apiSpeed, 0.5);
  assert.equal(voice.apiNumSteps, 1);
  assert.equal(voice.apiCfgScaleText, 0);
  assert.equal(voice.apiCfgScaleCaption, 12);
  assert.equal(voice.apiCfgScaleSpeaker, 5);
  assert.equal(voice.defaultCaption.length, 1000);
  assert.equal(voice.apiPolicy.length, 4000);
});

test("参照音声の配列はVoiceProfileRequestの上限32件へ制限する", () => {
  const paths = Array.from({ length: 40 }, (_, index) => `C:/voices/${index}.wav`);
  const incoming = voiceProfileToVoice({ ref_wavs: paths });
  const payload = voiceToProfilePayload({ refWavs: paths });

  assert.equal(normalizeVoiceReferencePaths(paths).length, 32);
  assert.equal(incoming.refWavs.length, 32);
  assert.equal(payload.ref_wavs.length, 32);
  assert.deepEqual(payload.ref_wavs, paths.slice(0, 32));
});

test("保存レスポンスをcanonical化し、frontendのIDと色を維持する", () => {
  const existing = {
    id: "voice-frontend-stable",
    color: "#123456",
    name: "編集中の名前",
    sourceType: "none",
    refEmbed: "old.safetensors",
    refWavs: ["old.wav"],
    loraAdapter: "old-lora",
    defaultCaption: "old caption",
    apiEnabled: false,
  };
  const response = {
    ...SPEAKER_PROFILE,
    profile_id: "profile-server",
    speaker_uuid: "speaker-server",
    style_id: 1234,
    display_order: 7,
    name: "サーバー名",
    enabled: true,
    source_type: "reference",
    ref_embed: null,
    ref_wavs: ["server-a.wav", "server-b.wav"],
    lora_adapter: "server-lora",
    default_caption: "server caption",
    style_name: "サーバースタイル",
    speed: 1.25,
    num_steps: 24,
    seed: 42,
    cfg_scale_text: 2,
    cfg_scale_caption: 4,
    cfg_scale_speaker: 6,
    policy: "server policy",
  };

  const canonical = voiceProfileToVoice(response, existing, 2);
  assert.equal(canonical.id, existing.id);
  assert.equal(canonical.color, existing.color);
  assert.equal(canonical.apiProfileId, response.profile_id);
  assert.equal(canonical.apiSpeakerUuid, response.speaker_uuid);
  assert.equal(canonical.apiStyleId, response.style_id);
  assert.equal(canonical.apiOrder, response.display_order);
  assert.equal(canonical.name, response.name);
  assert.equal(canonical.sourceType, response.source_type);
  assert.deepEqual(canonical.refWavs, response.ref_wavs);
  assert.equal(canonical.refEmbed, "");
  assert.equal(canonical.loraAdapter, response.lora_adapter);
  assert.equal(canonical.defaultCaption, response.default_caption);
  assert.equal(canonical.apiEnabled, response.enabled);
  assert.equal(canonical.apiStyleName, response.style_name);
  assert.equal(canonical.apiSpeed, response.speed);
  assert.equal(canonical.apiNumSteps, response.num_steps);
  assert.equal(canonical.apiSeed, response.seed);
  assert.equal(canonical.apiCfgScaleText, response.cfg_scale_text);
  assert.equal(canonical.apiCfgScaleCaption, response.cfg_scale_caption);
  assert.equal(canonical.apiCfgScaleSpeaker, response.cfg_scale_speaker);
  assert.equal(canonical.apiPolicy, response.policy);
});

test("ボイスの保存前検証はAPI公開設定に依存せずソースを検証する", () => {
  assert.equal(voicePersistenceError({ name: "未設定", sourceType: "none", apiEnabled: false }), null);
  assert.match(
    voicePersistenceError({ name: "参照", sourceType: "reference", refWavs: [], apiEnabled: false }),
    /参照音声/,
  );
  assert.match(
    voicePersistenceError({ name: "Speaker", sourceType: "speaker", refEmbed: "", apiEnabled: false }),
    /Speaker Inversion/,
  );
  assert.equal(
    voicePersistenceError({ name: "参照", sourceType: "reference", refWavs: ["voice.wav"], apiEnabled: false }),
    null,
  );
  assert.equal(
    voicePersistenceError({ name: "Speaker", sourceType: "speaker", refEmbed: "voice.safetensors", apiEnabled: false }),
    null,
  );
});


test("thumbnail metadata survives API merge without modifying autosave payload", () => {
  const incoming = {
    ...SPEAKER_PROFILE,
    thumbnail_path: "D:/studio/workspace/voices/assets/profile-main/thumbnail-test.webp",
    updated_at: "2026-11-21T08:30:00+00:00",
  };
  const voice = voiceProfileToVoice(incoming, { id: "voice-main" });
  assert.equal(voice.thumbnailPath, incoming.thumbnail_path);
  assert.equal(
    voiceThumbnailUrl(voice),
    "/api/voice-profiles/profile-main/thumbnail?v=2026-11-21T08%3A30%3A00%2B00%3A00",
  );
  assert.equal(Object.hasOwn(voiceToProfilePayload(voice), "thumbnail_path"), false);
  const merged = mergeVoiceLibrary({ ...createDefaultProject(), voices: [voice] }, [incoming]);
  assert.equal(merged.voices[0].thumbnailPath, incoming.thumbnail_path);
  assert.equal(voiceThumbnailUrl({ ...voice, thumbnailPath: "" }), null);
});
