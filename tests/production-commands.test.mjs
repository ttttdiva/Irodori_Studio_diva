import test from "node:test";
import assert from "node:assert/strict";
import { synthesisInputKey } from "../src/project-state.js";
import { productionCommandForKey } from "../src/features/generation/production-commands.js";
import { remapTaggedReadings } from "../src/features/generation/tagged-readings.js";
import { voiceProfileToVoice } from "../src/voice-library.js";

test("production shortcuts preserve IME, multiline editing and tag completion", () => {
  const enter = (modifiers, inDialogue = true) => productionCommandForKey({ key: "Enter", ...modifiers }, inDialogue);
  assert.equal(enter({ isComposing: true, ctrlKey: true }), null);
  assert.equal(enter({ keyCode: 229 }), null);
  assert.equal(enter({ defaultPrevented: true }), null);
  assert.equal(enter({ shiftKey: true }), null);
  assert.equal(enter({}, false), null);
  assert.equal(enter({}), "advance");
  assert.equal(enter({ ctrlKey: true }), "play");
  assert.equal(enter({ ctrlKey: true, shiftKey: true }), "sequence");
  assert.equal(enter({ altKey: true }), "annotate");
});

test("tag changes keep readings at their spoken Unicode positions", () => {
  const source = "🎙 明日は1日です";
  const reading = { start: 5, end: 7, surface: "1日", reading: "ついたち" };
  const prefix = "[calm]<soft>";
  const text = `${prefix}${source}</soft>`;
  const annotations = remapTaggedReadings(source, text, [reading]);
  assert.deepEqual(annotations, [{ ...reading, start: prefix.length + 5, end: prefix.length + 7 }]);
  assert.deepEqual(remapTaggedReadings(text, source, annotations), [reading]);
});

test("a v5 take generated with old Voice Caption or continuation is stale", () => {
  const line = { text: "台詞", voiceCaption: "明るい声", params: {} };
  const updated = { ...line, voiceCaption: "落ち着いた声", originalText: "先行音声" };
  const voice = { sourceType: "none" };
  assert.notEqual(synthesisInputKey(line, voice, 5), synthesisInputKey(updated, voice, 5));
  assert.equal(synthesisInputKey(line, voice, 4), synthesisInputKey(updated, voice, 4));
});

test("legacy server profiles with reference WAVs remain Irodori voices", () => {
  const profile = { profile_id: "legacy", source_type: "reference", ref_wavs: ["C:\\voices\\ref.wav"] };
  assert.equal(voiceProfileToVoice(profile).engine, "irodori");
  assert.equal(voiceProfileToVoice(profile, { engine: "drama3" }).engine, "irodori");
  assert.equal(voiceProfileToVoice({ ...profile, source_type: "drama3" }).engine, "drama3");
});
