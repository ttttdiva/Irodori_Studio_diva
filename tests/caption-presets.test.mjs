import test from "node:test";
import assert from "node:assert/strict";
import { applyCaptionPreset, captionPresetModified } from "../src/features/generation/caption-presets.js";
import { createLine, hydrateProject, createDefaultProject } from "../src/defaults.js";

test("preset copies its baseline and survives template edits and project reload", () => {
  const preset = { id: "p1", name: "通常", caption: "quiet", voiceCaption: null };
  const line = createLine({ voiceCaption: "existing" });
  const applied = { ...line, ...applyCaptionPreset(preset) };
  preset.caption = "loud";
  assert.equal(applied.caption, "quiet");
  assert.equal(applied.voiceCaption, "existing");
  assert.equal(captionPresetModified(applied), false);
  assert.equal(captionPresetModified({ ...applied, caption: "edited" }), true);
  const project = createDefaultProject();
  project.lines = [applied];
  const restored = hydrateProject(JSON.parse(JSON.stringify(project))).lines[0];
  assert.equal(restored.captionPresetId, "p1");
  assert.equal(captionPresetModified(restored), false);
});
