import assert from "node:assert/strict";
import test from "node:test";

import {
  DRAMA3_DEFAULTS,
  DRAMA3_ENGINE,
  buildSynthesisPayload,
  engineForVoice,
  isDrama3Voice,
  isDrama3VoicePath,
} from "../src/drama3.js";
import { createLine, createDefaultVoice } from "../src/defaults.js";
import {
  voiceFingerprint,
  voicePersistenceError,
  voiceProfileToVoice,
  voiceToProfilePayload,
} from "../src/voice-library.js";

// Keep the fixtures local and pure.  These tests exercise the request and
// persistence boundary without starting a backend or requiring a GGUF file.
const line = createLine({ id: "line-drama", text: "本文です。", readings: [] });

test("Drama3 defaults and model-specific sampling are stable", () => {
  assert.deepEqual(DRAMA3_DEFAULTS, {
    model: "drama3-small",
    mode: "none",
    voice: "none",
    temperature: 1,
    topK: 30,
    topP: 0.9,
    seed: null,
  });
  assert.equal(isDrama3VoicePath("C:\\voices\\speaker.voice.gguf"), true);
  assert.equal(isDrama3VoicePath("C:\\voices\\speaker.wav"), false);
  assert.equal(isDrama3VoicePath("relative.voice.gguf"), false);
});

test("Drama3 none mode maps to the shared synthesis payload", () => {
  const voice = createDefaultVoice({
    engine: DRAMA3_ENGINE,
    dramaModel: "drama3-q4_k",
    dramaVoice: "none",
    dramaTags: "[優しく]",
    dramaTemperature: 0.8,
    dramaTopK: 12,
    dramaTopP: 0.75,
    dramaSeed: 42,
  });
  const payload = buildSynthesisPayload({ line, voice, engine: DRAMA3_ENGINE, synthesisText: line.text });
  assert.equal(payload.engine, DRAMA3_ENGINE);
  assert.equal(payload.model, "drama3-q4_k");
  assert.equal(payload.drama_model, "drama3-q4_k");
  assert.equal(payload.drama_voice, "none");
  assert.deepEqual(payload.drama_references, []);
  assert.equal(payload.drama_tags, "[優しく]");
  assert.equal(payload.temperature, 0.8);
  assert.equal(payload.top_k, 12);
  assert.equal(payload.top_p, 0.75);
  assert.equal(payload.seed, 42);
  assert.equal(Object.hasOwn(payload, "num_steps"), false);
  assert.equal(Object.hasOwn(payload, "cfg_scale_text"), false);
  const candidate = buildSynthesisPayload({
    line: { ...line, params: { ...line.params, seed: 99 } },
    voice,
    engine: DRAMA3_ENGINE,
    synthesisText: line.text,
  });
  assert.equal(candidate.seed, 99);
});

test("Drama3 reference mode preserves one transcript per absolute WAV", () => {
  const voice = createDefaultVoice({
    engine: DRAMA3_ENGINE,
    dramaVoice: "none",
    dramaReferences: [{ path: "C:\\voices\\ref.wav", transcript: "こんにちは。" }],
    referenceTranscripts: ["こんにちは。"],
  });
  const payload = buildSynthesisPayload({ line, voice, engine: DRAMA3_ENGINE, synthesisText: line.text });
  assert.deepEqual(payload.drama_references, [{ path: "C:\\voices\\ref.wav", transcript: "こんにちは。" }]);
  assert.deepEqual(payload.reference_wavs, payload.drama_references);
  const profile = voiceToProfilePayload(voice);
  assert.deepEqual(profile.ref_wavs, ["C:\\voices\\ref.wav"]);
  assert.deepEqual(profile.reference_transcripts, ["こんにちは。"]);
  assert.deepEqual(profile.drama_references, payload.drama_references);
  assert.equal(voicePersistenceError(voice), null);
});

test("Drama3 existing voice file needs no transcript and uses the absolute path", () => {
  const voice = createDefaultVoice({
    engine: DRAMA3_ENGINE,
    dramaVoice: "C:\\voices\\speaker.voice.gguf",
    dramaReferences: [],
    referenceTranscripts: [],
  });
  const payload = buildSynthesisPayload({ line, voice, engine: DRAMA3_ENGINE, synthesisText: line.text });
  assert.equal(payload.drama_voice, "C:\\voices\\speaker.voice.gguf");
  assert.equal(payload.drama_tags, "");
  assert.deepEqual(payload.drama_references, []);
  assert.equal(voicePersistenceError(voice), null);
  assert.match(voicePersistenceError({ ...voice, dramaVoice: "relative.voice.gguf" }), /絶対パス/);
});

test("switching a voice back to Irodori keeps Drama drafts without rerouting synthesis", () => {
  const voice = createDefaultVoice({
    engine: "irodori",
    dramaVoice: "C:\\voices\\speaker.voice.gguf",
    dramaTags: "[優しく]",
    dramaTemperature: 0.6,
    dramaSeed: 9,
  });
  assert.equal(isDrama3Voice(voice), false);
  assert.equal(engineForVoice(voice, { engine: DRAMA3_ENGINE }), "irodori");
  const payload = buildSynthesisPayload({ line, voice, engine: DRAMA3_ENGINE, synthesisText: line.text });
  assert.equal(payload.engine, "irodori");
  assert.equal(payload.speed, line.params.speed);
  assert.equal(payload.num_steps, line.params.numSteps);
  assert.equal(Object.hasOwn(payload, "drama_voice"), false);
  const persisted = voiceToProfilePayload(voice);
  assert.equal(persisted.engine, "irodori");
  assert.equal(persisted.drama_voice, "C:\\voices\\speaker.voice.gguf");
  assert.equal(persisted.drama_tags, "[優しく]");
  assert.equal(voiceFingerprint(voice), voiceFingerprint({ ...voice, apiProfileId: "another-id" }));
});

test("server Voice Profile response hydrates canonical Drama fields", () => {
  const voice = voiceProfileToVoice({
    profile_id: "drama-profile",
    engine: DRAMA3_ENGINE,
    source_type: "none",
    drama_model: "drama3-q5_k",
    drama_voice: "none",
    ref_wavs: ["C:\\voices\\ref.wav"],
    reference_transcripts: ["参照です。"],
    drama_references: [{ path: "C:\\voices\\ref.wav", transcript: "参照です。" }],
    drama_tags: "[ナレーション]",
    temperature: 1.2,
    top_k: 30,
    top_p: 0.9,
    seed: 11,
  });
  assert.equal(voice.engine, DRAMA3_ENGINE);
  assert.equal(voice.dramaModel, "drama3-q5_k");
  assert.deepEqual(voice.dramaReferences, [{ path: "C:\\voices\\ref.wav", transcript: "参照です。" }]);
  assert.deepEqual(voice.referenceTranscripts, ["参照です。"]);
  assert.equal(voice.dramaTags, "[ナレーション]");
  assert.equal(voice.dramaTemperature, 1.2);
  assert.equal(voice.dramaSeed, 11);
});
