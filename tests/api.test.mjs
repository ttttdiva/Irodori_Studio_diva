import assert from "node:assert/strict";
import test from "node:test";

import { api, exportFilename } from "../src/api.js";

test("production downloads retain the Japanese filename sent by FastAPI", () => {
  assert.equal(exportFilename("attachment; filename*=utf-8''%E7%95%AA%E7%B5%84.zip"), "番組.zip");
  assert.equal(exportFilename('attachment; filename="a;b.zip"'), "a;b.zip");
  assert.equal(exportFilename("attachment; filename*=UTF-8''%GG; filename=safe.zip"), "safe.zip");
});

test("synthesis validation errors report fields and messages", async (context) => {
  context.mock.method(globalThis, "fetch", async () => Response.json({
    detail: [{ loc: ["body", "text"], msg: "String should have at most 4000 characters" }],
  }, { status: 422 }));
  await assert.rejects(api.synthesisPlan("長".repeat(4001)), {
    message: "text: String should have at most 4000 characters",
    status: 422,
  });
});

test("synthesis planning includes the original text and reading offsets", async (context) => {
  const readings = [{ start: 1, end: 2, surface: "1", reading: "いち" }];
  context.mock.method(globalThis, "fetch", async (path, options) => {
    assert.equal(path, "/api/synthesis/plan");
    assert.equal(options.method, "POST");
    assert.deepEqual(JSON.parse(options.body), { text: "😀1", readings });
    return Response.json({ segments: ["😀いち"] });
  });
  assert.deepEqual(await api.synthesisPlan("😀1", readings), { segments: ["😀いち"] });
});
