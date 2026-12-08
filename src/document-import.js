import { splitImportedText } from "./project-state.js";

/**
 * Small, dependency-free document import helpers used by the script import
 * preview.  Text and Markdown are intentionally handled here; DOCX/PDF are
 * extension points so the app can lazy-load a parser without bundling a large
 * binary/document stack into the normal SPA entrypoint.
 */

export const SUPPORTED_DOCUMENT_FORMATS = Object.freeze(["txt", "md"]);
export const DEFERRED_DOCUMENT_FORMATS = Object.freeze(["docx", "pdf"]);
export const SUPPORTED_DOCUMENT_EXTENSIONS = Object.freeze([
  ".txt",
  ".md",
  ".markdown",
  ".docx",
  ".pdf",
]);
export const SUPPORTED_EXTENSIONS = SUPPORTED_DOCUMENT_EXTENSIONS;

// Keep accidental drops of a very large file from freezing the preview UI.
// Callers may choose a smaller limit for their own surface.
export const DEFAULT_DOCUMENT_IMPORT_MAX_BYTES = 8 * 1024 * 1024;

export class DocumentImportError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = "DocumentImportError";
    this.code = code;
    Object.assign(this, details);
  }
}

const registeredImporters = new Map();

/**
 * Register a lazy importer for a deferred format (for example a DOCX parser
 * loaded by the training workspace).  The function is deliberately tiny so a
 * caller can unregister/replace it in tests or when a parser is unavailable.
 */
export function registerDocumentImporter(format, importer) {
  const normalized = normalizeFormat(format);
  if (!DEFERRED_DOCUMENT_FORMATS.includes(normalized)) {
    throw new DocumentImportError(
      "INVALID_FORMAT",
      `Only deferred formats can be registered: ${DEFERRED_DOCUMENT_FORMATS.join(", ")}`,
      { format: normalized },
    );
  }
  if (typeof importer !== "function") {
    throw new DocumentImportError("INVALID_IMPORTER", "A document importer must be a function", {
      format: normalized,
    });
  }
  registeredImporters.set(normalized, importer);
  return () => {
    if (registeredImporters.get(normalized) === importer) registeredImporters.delete(normalized);
  };
}

function normalizeFormat(format) {
  const value = String(format || "").trim().toLowerCase().replace(/^\./, "");
  if (value === "text/plain" || value === "text/txt") return "txt";
  if (value === "text/markdown" || value === "text/x-markdown") return "md";
  if (value === "application/pdf") return "pdf";
  if (value === "application/vnd.openxmlformats-officedocument.wordprocessingml.document") return "docx";
  if (value === "markdown") return "md";
  return value;
}

export function inferDocumentFormat(nameOrFormat, fallback = "txt") {
  const raw = String(nameOrFormat || "").trim().toLowerCase();
  if (!raw) return normalizeFormat(fallback) || "txt";
  const value = raw.includes("/") ? raw.split("/").pop() : raw;
  const extension = value.includes(".") ? value.slice(value.lastIndexOf(".") + 1) : value;
  const format = normalizeFormat(extension);
  return format || normalizeFormat(fallback) || "txt";
}

export function isSupportedDocumentName(name) {
  const lower = String(name || "").toLowerCase();
  return SUPPORTED_DOCUMENT_EXTENSIONS.some((extension) => lower.endsWith(extension));
}

function asUint8Array(value) {
  if (value instanceof Uint8Array) return value;
  if (value instanceof ArrayBuffer) return new Uint8Array(value);
  if (ArrayBuffer.isView(value)) {
    return new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
  }
  return null;
}

function byteLength(text) {
  if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(text).byteLength;
  // TextEncoder is available in supported browsers/Node, but this keeps the
  // helper usable in a small test/runtime shim.
  return unescape(encodeURIComponent(text)).length;
}

function maxBytesFor(options) {
  const maxBytes = Number(options?.maxBytes ?? DEFAULT_DOCUMENT_IMPORT_MAX_BYTES);
  if (!Number.isFinite(maxBytes) || maxBytes <= 0) {
    throw new DocumentImportError("INVALID_LIMIT", "maxBytes must be a positive finite number", {
      maxBytes,
    });
  }
  return Math.floor(maxBytes);
}

function assertByteLimit(size, maxBytes, name = "document") {
  if (size > maxBytes) {
    throw new DocumentImportError(
      "TOO_LARGE",
      `${name} is larger than the ${maxBytes.toLocaleString()} byte import limit`,
      { size, maxBytes },
    );
  }
}

function sourceName(source, options) {
  return String(options?.fileName ?? options?.name ?? source?.name ?? "").trim() || null;
}

function sourceType(source, options) {
  return String(options?.mimeType ?? options?.type ?? source?.type ?? "").trim() || null;
}

function stripBom(text) {
  return String(text || "").replace(/^\uFEFF/, "");
}

function decoder(label, options = {}) {
  if (typeof TextDecoder === "undefined") {
    throw new DocumentImportError("MALFORMED_INPUT", "TextDecoder is unavailable in this runtime", {
      encoding: label,
    });
  }
  return new TextDecoder(label, options);
}

/** Decode bytes while retaining a useful encoding label for the preview. */
export function decodeDocumentBytes(value) {
  const bytes = asUint8Array(value);
  if (!bytes) {
    throw new DocumentImportError("INVALID_INPUT", "Expected text, ArrayBuffer, Uint8Array, Blob, or File");
  }
  if (bytes.byteLength === 0) {
    throw new DocumentImportError("EMPTY_INPUT", "The selected document is empty");
  }

  // Prefer an explicit BOM over heuristic decoding.
  if (bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf) {
    try {
      return { text: stripBom(decoder("utf-8", { fatal: true }).decode(bytes)), encoding: "UTF-8 (BOM)" };
    } catch (error) {
      throw new DocumentImportError("MALFORMED_INPUT", "The UTF-8 BOM document is malformed", {
        cause: error,
        encoding: "UTF-8 (BOM)",
      });
    }
  }
  if (bytes[0] === 0xff && bytes[1] === 0xfe) {
    try {
      return { text: stripBom(decoder("utf-16le", { fatal: true }).decode(bytes)), encoding: "UTF-16 LE" };
    } catch (error) {
      throw new DocumentImportError("MALFORMED_INPUT", "The UTF-16 LE document is malformed", {
        cause: error,
        encoding: "UTF-16 LE",
      });
    }
  }
  if (bytes[0] === 0xfe && bytes[1] === 0xff) {
    try {
      return { text: stripBom(decoder("utf-16be", { fatal: true }).decode(bytes)), encoding: "UTF-16 BE" };
    } catch (error) {
      throw new DocumentImportError("MALFORMED_INPUT", "The UTF-16 BE document is malformed", {
        cause: error,
        encoding: "UTF-16 BE",
      });
    }
  }

  try {
    return { text: stripBom(decoder("utf-8", { fatal: true }).decode(bytes)), encoding: "UTF-8" };
  } catch (utf8Error) {
    // TextDecoder's Shift_JIS label is supported by current Chromium, Firefox,
    // Safari, and Node.  It is preferable to shipping encoding-japanese just
    // for a fallback used by the import dialog.
    try {
      const text = stripBom(decoder("shift_jis", { fatal: true }).decode(bytes));
      return {
        text,
        encoding: "Shift_JIS",
        warning: "UTF-8として解釈できなかったため、Shift_JISとして読み込みました",
      };
    } catch (sjisError) {
      throw new DocumentImportError(
        "MALFORMED_INPUT",
        "The document is not valid UTF-8 or Shift_JIS text",
        { cause: sjisError, utf8Error },
      );
    }
  }
}

function normalizeText(text) {
  return stripBom(String(text || "")).replace(/\r\n?/g, "\n");
}

function cleanInlineMarkdown(value) {
  let text = String(value || "");
  text = text.replace(/!\[([^\]]*)\]\([^)]*\)/g, "");
  text = text.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
  text = text.replace(/\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/g, "$1");
  text = text.replace(/<https?:\/\/[^>]+>/g, "");
  text = text.replace(/https?:\/\/[^\s)>]+/g, "");
  text = text.replace(/`([^`]*)`/g, "$1");
  text = text.replace(/(\*{1,3}|_{1,3}|~{2})([^*_~]+)\1/g, "$2");
  text = text.replace(/\\([\\`*_[\]{}()#+.!\-])/g, "$1");
  text = text.replace(/<\/?[A-Za-z][^>]*>/g, "");
  return text.replace(/[ \t]+/g, " ").trim();
}

function tableSeparator(line) {
  const cells = String(line || "").trim().replace(/^\|/, "").replace(/\|$/, "").split("|");
  return cells.length > 0 && cells.every((cell) => /^\s*:?-{2,}:?\s*$/.test(cell));
}

function tableRow(line) {
  const raw = String(line || "").trim();
  if (!raw.includes("|")) return null;
  const cells = raw.replace(/^\|/, "").replace(/\|$/, "").split("|").map(cleanInlineMarkdown);
  const nonEmpty = cells.filter(Boolean);
  if (nonEmpty.length < 2) return null;
  return nonEmpty.join(" / ");
}

function makeSection({ heading = null, level = 0, lines = [] }) {
  const cleanLines = lines.map((line) => String(line || "").trim()).filter(Boolean);
  if (!cleanLines.length) return null;
  const text = cleanLines.join("\n");
  return {
    heading: heading ? String(heading).trim() : null,
    level: Number(level) || 0,
    text,
    lines: cleanLines,
    lineCount: cleanLines.length,
    charCount: text.replace(/\s/g, "").length,
  };
}

function withPreview({ format, fileName, encoding, text, sections, warnings = [] }) {
  const lines = sections.flatMap((section) => section.lines);
  const normalizedWarnings = [...new Set(warnings.filter(Boolean))];
  return {
    fileName: fileName || null,
    format,
    encoding: encoding || "UTF-8",
    text: sections.map((section) => section.text).join("\n\n"),
    sourceText: text,
    sections,
    lines,
    warnings: normalizedWarnings,
    preview: {
      sections,
      lines,
      lineCount: lines.length,
      charCount: lines.join("\n").replace(/\s/g, "").length,
    },
  };
}

export function parsePlainText(text, options = {}) {
  const normalized = normalizeText(text);
  if (!normalized.trim()) {
    throw new DocumentImportError("EMPTY_INPUT", "The document does not contain any text");
  }
  const sections = normalized
    .split(/\n(?:[ \t]*\n)+/)
    .map((paragraph) => makeSection({ lines: paragraph.split("\n") }))
    .filter(Boolean);
  if (!sections.length) throw new DocumentImportError("EMPTY_INPUT", "The document does not contain any text");
  return withPreview({
    format: "txt",
    fileName: options.fileName,
    encoding: options.encoding,
    text: normalized,
    sections,
    warnings: options.warning ? [options.warning] : [],
  });
}

/** Parse Markdown into heading-backed sections and plain text lines. */
export function parseMarkdown(text, options = {}) {
  const normalized = normalizeText(text);
  if (!normalized.trim()) {
    throw new DocumentImportError("EMPTY_INPUT", "The document does not contain any text");
  }
  const includeTables = options.includeTables ?? false;
  const sections = [];
  let heading = null;
  let level = 0;
  let current = [];
  let inFence = false;
  let inHtmlComment = false;
  let skippedTableRows = 0;

  const flush = () => {
    const section = makeSection({ heading, level, lines: current });
    if (section) sections.push(section);
    current = [];
  };

  const sourceLines = normalized.split("\n");
  for (let index = 0; index < sourceLines.length; index += 1) {
    const sourceLine = sourceLines[index];
    const line = sourceLine.trimEnd();
    if (/^\s*(```|~~~)/.test(line)) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    if (inHtmlComment) {
      if (line.includes("-->")) inHtmlComment = false;
      continue;
    }
    if (/^\s*<!--/.test(line)) {
      inHtmlComment = !line.includes("-->");
      continue;
    }
    if (/^\s*\[\^[^\]]+\]:/.test(line)) continue;

    const headingMatch = /^( {0,3})(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line);
    if (headingMatch) {
      flush();
      heading = cleanInlineMarkdown(headingMatch[3]);
      level = headingMatch[2].length;
      continue;
    }
    // Setext headings are handled without requiring a second pass.
    if (index + 1 < sourceLines.length && /^\s*(?:=+|-+)\s*$/.test(sourceLines[index + 1]) && line.trim()) {
      flush();
      heading = cleanInlineMarkdown(line);
      level = /^\s*=/.test(sourceLines[index + 1]) ? 1 : 2;
      index += 1;
      continue;
    }
    if (/^\s*(?:[-*_]\s*){3,}$/.test(line)) continue;

    // A prose sentence may contain a pipe; only treat it as a table when a
    // neighbouring delimiter row or explicit outer pipes make the intent
    // unambiguous.
    const explicitTableRow = /^\s*\|.*\|\s*$/.test(line);
    const adjacentTableSeparator = tableSeparator(sourceLines[index - 1]) || tableSeparator(sourceLines[index + 1]);
    const isTable = line.includes("|") && (
      tableSeparator(line) || (tableRow(line) && (explicitTableRow || adjacentTableSeparator))
    );
    if (isTable) {
      if (!includeTables) {
        skippedTableRows += 1;
        continue;
      }
      if (tableSeparator(line)) continue;
      const row = tableRow(line);
      if (row) current.push(row);
      continue;
    }

    if (!line.trim()) {
      // Keep paragraph boundaries in the section preview, but don't create
      // empty script lines.
      continue;
    }
    const withoutQuote = line.replace(/^\s*>\s?/, "");
    const withoutList = withoutQuote.replace(/^\s*(?:[-+*]|\d+[.)])\s+/, "");
    const cleaned = cleanInlineMarkdown(withoutList);
    if (cleaned) current.push(cleaned);
  }
  flush();
  if (!sections.length) throw new DocumentImportError("EMPTY_INPUT", "The Markdown document has no importable text");
  const warnings = [];
  if (skippedTableRows > 0) warnings.push("Markdown table rows were skipped (set includeTables to true to include them)");
  return withPreview({
    format: "md",
    fileName: options.fileName,
    encoding: options.encoding,
    text: normalized,
    sections,
    warnings: [...(options.warning ? [options.warning] : []), ...warnings],
  });
}

/** Parse an already-decoded string or byte buffer synchronously. */
export function parseDocumentText(value, options = {}) {
  const format = normalizeFormat(options.format || inferDocumentFormat(options.fileName || options.mimeType, "txt"));
  if (format !== "txt" && format !== "md") {
    throw new DocumentImportError("UNSUPPORTED_FORMAT", `No built-in parser is available for .${format || "unknown"}`, {
      format,
      deferred: DEFERRED_DOCUMENT_FORMATS.includes(format),
    });
  }
  const maxBytes = maxBytesFor(options);
  let decoded;
  if (typeof value === "string") {
    assertByteLimit(byteLength(value), maxBytes, options.fileName || "document");
    decoded = { text: value, encoding: "UTF-8" };
  } else {
    const bytes = asUint8Array(value);
    if (!bytes) throw new DocumentImportError("INVALID_INPUT", "Expected text, ArrayBuffer, or a typed byte array");
    assertByteLimit(bytes.byteLength, maxBytes, options.fileName || "document");
    decoded = decodeDocumentBytes(bytes);
  }
  const parserOptions = { ...options, fileName: options.fileName, encoding: decoded.encoding, warning: decoded.warning };
  return format === "md" ? parseMarkdown(decoded.text, parserOptions) : parsePlainText(decoded.text, parserOptions);
}

/**
 * Parse a string, ArrayBuffer, Blob, or File.  File/Blob reads are asynchronous
 * while the pure text parser remains available through parseDocumentText.
 */
export async function parseDocumentImport(source, options = {}) {
  const fileName = sourceName(source, options);
  const format = normalizeFormat(options.format || inferDocumentFormat(fileName || sourceType(source, options), "txt"));
  const deferredImporter = registeredImporters.get(format);
  if (deferredImporter) return deferredImporter(source, { ...options, fileName, format });
  if (format !== "txt" && format !== "md") {
    throw new DocumentImportError(
      "UNSUPPORTED_FORMAT",
      `Import for .${format || "unknown"} is not bundled; register a lazy importer before opening it`,
      { format, fileName, deferred: DEFERRED_DOCUMENT_FORMATS.includes(format) },
    );
  }
  if (typeof source === "string" || asUint8Array(source)) {
    return parseDocumentText(source, { ...options, fileName, format });
  }

  if (source && typeof source.arrayBuffer === "function") {
    const maxBytes = maxBytesFor(options);
    const declaredSize = Number(source.size);
    if (Number.isFinite(declaredSize) && declaredSize >= 0) assertByteLimit(declaredSize, maxBytes, fileName || "document");
    let buffer;
    try {
      buffer = await source.arrayBuffer();
    } catch (error) {
      throw new DocumentImportError("READ_FAILED", "The document could not be read", { cause: error, fileName });
    }
    const bytes = asUint8Array(buffer);
    if (!bytes) throw new DocumentImportError("READ_FAILED", "The document did not return an ArrayBuffer", { fileName });
    assertByteLimit(bytes.byteLength, maxBytes, fileName || "document");
    return parseDocumentText(bytes, { ...options, fileName, format });
  }
  throw new DocumentImportError("INVALID_INPUT", "Expected text, ArrayBuffer, Blob, or File", { fileName });
}

export const parseImportedDocument = parseDocumentImport;
// Names used by the historical importer are kept as aliases so a caller can
// port the preview UI without coupling it to the implementation name.
export const parseDocumentFile = parseDocumentImport;
export const parseDocFile = parseDocumentImport;

export function sectionText(sections, selected = null) {
  const all = Array.isArray(sections) ? sections : [];
  const selectedSet = selected == null ? null : (selected instanceof Set ? selected : new Set(selected));
  return all
    .filter((_, index) => selectedSet == null || selectedSet.has(index))
    .map((section) => String(section?.text || "").trim())
    .filter(Boolean)
    .join("\n\n");
}

/** The exact text expected by the existing splitImportedText helper. */
export function importedText(result) {
  if (!result || !Array.isArray(result.lines)) return "";
  return result.lines.join("\n");
}

export const toImportedText = importedText;

/**
 * Adapter kept separate from parsing so parsing itself never creates project
 * IDs or mutates persistence.  Consumers can opt into the existing project
 * line factory when they are ready to commit the preview.
 */
export function toProjectLines(result, lineDefaults = {}) {
  return splitImportedText(importedText(result), lineDefaults);
}

export const toSplitImportedText = toProjectLines;
