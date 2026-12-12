import test from "node:test";
import assert from "node:assert/strict";
import { createLine, hydrateProject } from "../src/defaults.js";

test("new lines defer steps to the loaded model, saved explicit steps survive", () => {
  const line = createLine();
  assert.equal(line.params.quality, "auto");
  assert.equal(line.params.numSteps, null);
  const old = hydrateProject({ lines: [{ text: "old", params: { quality: "quality", numSteps: 40 } }] });
  assert.equal(old.lines[0].params.numSteps, 40);
  assert.equal(old.lines[0].params.quality, "quality");
});
