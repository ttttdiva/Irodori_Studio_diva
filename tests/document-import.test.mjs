import test from "node:test";
import assert from "node:assert/strict";

import {
  DocumentImportError,
  parseDocumentImport,
  parseDocumentText,
  parseMarkdown,
  toImportedText,
} from "../src/document-import.js";

test("plain text import returns preview sections and split-compatible lines", async () => {
  const result = await parseDocumentImport({
    name: "script.txt",
    arrayBuffer: async () => new TextEncoder().encode("一行目\r\n\r\n二行目\n三行目").buffer,
  });

  assert.equal(result.format, "txt");
  assert.deepEqual(result.lines, ["一行目", "二行目", "三行目"]);
  assert.equal(result.sections.length, 2);
  assert.equal(toImportedText(result), "一行目\n二行目\n三行目");
  assert.equal(result.preview.lineCount, 3);

  const markdownBlob = new Blob(["# 見出し\n\n本文"], { type: "text/markdown" });
  const blobResult = await parseDocumentImport(markdownBlob);
  assert.equal(blobResult.format, "md");
  assert.deepEqual(blobResult.lines, ["本文"]);
});

test("UTF-8 BOM and Shift_JIS fallback are decoded without dependencies", () => {
  const utf8 = new Uint8Array([0xef, 0xbb, 0xbf, ...new TextEncoder().encode("本文")]);
  assert.deepEqual(parseDocumentText(utf8, { fileName: "bom.txt" }).lines, ["本文"]);

  // あいう in Shift_JIS (the fallback is exercised by invalid UTF-8 bytes).
  const result = parseDocumentText(new Uint8Array([0x82, 0xa0, 0x82, 0xa2, 0x82, 0xa4]), { format: "txt" });
  assert.equal(result.lines[0], "あいう");
  assert.equal(result.encoding, "Shift_JIS");
  assert.match(result.warnings[0], /Shift_JIS/);
});

test("Markdown headings, paragraphs, lists, links and tables are stripped for preview", () => {
  const markdown = `# 章タイトル\n\nこれは **本文** です。\n\n- 箇条書き\n- [リンク](https://example.test)\n\n| 項目 | 内容 |\n| --- | --- |\n| A | B |`;
  const result = parseMarkdown(markdown);
  assert.equal(result.sections[0].heading, "章タイトル");
  assert.deepEqual(result.lines, ["これは 本文 です。", "箇条書き", "リンク"]);
  assert.match(result.warnings[0], /table/i);

  const withTables = parseMarkdown(markdown, { includeTables: true });
  assert.deepEqual(withTables.lines, ["これは 本文 です。", "箇条書き", "リンク", "項目 / 内容", "A / B"]);

  assert.deepEqual(parseMarkdown("A | B は区切り文字です").lines, ["A | B は区切り文字です"]);
});

test("empty, oversized, malformed and deferred documents fail with bounded codes", async () => {
  assert.throws(() => parseDocumentText("   ", { format: "txt" }), (error) => {
    assert.ok(error instanceof DocumentImportError);
    return error.code === "EMPTY_INPUT";
  });
  assert.throws(() => parseDocumentText("12345", { maxBytes: 4 }), (error) => error.code === "TOO_LARGE");
  assert.throws(() => parseDocumentText(new Uint8Array([0xff]), { format: "txt" }), (error) => error.code === "MALFORMED_INPUT");
  await assert.rejects(() => parseDocumentImport({ name: "report.pdf", arrayBuffer: async () => new ArrayBuffer(0) }), (error) => {
    assert.equal(error.code, "UNSUPPORTED_FORMAT");
    assert.equal(error.deferred, true);
    return true;
  });
});
