import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { applyReadingSpans, readingSpansForChunks } from "../chrome-extension/lib/readingSpans.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..");
const extension = path.join(root, "chrome-extension");

function read(relative) {
  return fs.readFileSync(path.join(extension, relative), "utf8");
}

test("Reader MV3 manifest keeps page access optional and uses a module service worker", () => {
  const manifest = JSON.parse(read("manifest.json"));
  assert.equal(manifest.manifest_version, 3);
  assert.equal(manifest.background?.service_worker, "background.js");
  assert.equal(manifest.background?.type, "module");
  assert.equal(manifest.side_panel?.default_path, "sidepanel.html");
  for (const permission of [
    "sidePanel",
    "offscreen",
    "storage",
    "scripting",
    "activeTab",
    "contextMenus",
    "tabs",
  ]) {
    assert.ok(manifest.permissions.includes(permission), `missing ${permission}`);
  }
  assert.deepEqual(manifest.optional_host_permissions, ["http://*/*", "https://*/*"]);
  assert.deepEqual(manifest.host_permissions, ["http://127.0.0.1:8765/*"], "Studio API host must be explicit and loopback-only");
});

test("Reader service-worker flow owns playback and recovers the offscreen document", () => {
  const background = read("background.js");
  const playerHost = read("lib/playerHost.js");
  const offscreen = read("offscreen.js");
  assert.match(background, /chrome\.runtime\.onConnect/);
  assert.match(background, /offscreen-keepalive/);
  assert.match(background, /ensureOffscreen\(\)/);
  assert.match(background, /playerReadTab/);
  assert.match(playerHost, /new PlaybackController/);
  assert.match(playerHost, /chrome\.storage\.session/);
  assert.match(offscreen, /startSilentKeepalive/);
  assert.match(offscreen, /connectKeepalivePort/);
  assert.match(offscreen, /OFFSCREEN_SESSION_START/);
  assert.match(offscreen, /OFFSCREEN_QUEUE_CHUNK/);
});

test("Reader extracts, annotates, queues, and caches without broad API access", () => {
  const extract = read("lib/pageExtract.js");
  const page = read("content/extract-page.js");
  const fetchers = read("content/fetchers.js");
  const profiles = read("profiles/default-sites.json");
  const highlight = read("content/highlight.js");
  const queue = read("lib/playbackQueue.js");
  assert.match(extract, /vendor\/Readability\.js/);
  assert.match(extract, /content\/fetchers\.js/);
  assert.match(page, /__irodoriExtract/);
  assert.match(fetchers, /applyRuby/);
  assert.match(fetchers, /nextEpisodeUrl/);
  assert.match(profiles, /aozora\.gr\.jp/);
  assert.match(highlight, /IRODORI_SEEK_CHUNK/);
  assert.match(queue, /PREFETCH = 3/);
  assert.match(fetchers, /rubyAwareText/);
  assert.match(page, /readings:/);
  assert.match(read("lib/readingSpans.js"), /readingSpansForChunks/);
  assert.match(queue, /synthesis_text/);
  assert.match(read("lib/cache.js"), /indexedDB/);
  assert.match(read("lib/cache.js"), /MAX_BYTES = 500/);
});

test("Reader API requests are bearer-authenticated and scoped to /reader-api/v1", () => {
  const api = read("lib/studioApi.js");
  assert.match(api, /READER_API_PREFIX\s*=\s*["']\/reader-api\/v1["']/);
  assert.match(api, /Authorization:\s*`Bearer \$\{token\}`/);
  assert.match(api, /LOCAL_HOSTS/);
  assert.match(api, /Reader 拡張機能から汎用 API へは接続できません/);
  assert.doesNotMatch(api, /fetch\(`\$\{baseUrl\}\/api\//);
  for (const file of ["sidepanel.js", "lib/playerHost.js", "lib/playbackQueue.js"]) {
    assert.match(read(file), /\/reader-api\/v1\//, `${file} should use Reader API paths`);
  }
});

test("Reader extension does not pull Tauri, FFmpeg, or native bundled servers", () => {
  const files = [];
  const visit = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) visit(full);
      else if (/\.(?:js|html|json|md|css)$/i.test(entry.name)) files.push(full);
    }
  };
  visit(extension);
  const source = files.map((file) => fs.readFileSync(file, "utf8")).join("\n");
  assert.doesNotMatch(source, /(?:^|[^\w])(tauri|cargo|ffmpeg)(?:[^\w]|$)/i);
});

test("Reader ruby spans stay on source chunks while synthesis uses the reading", () => {
  const source = "😀漢字です。";
  const spans = [{ kind: "heteronym", start: 1, end: 3, surface: "漢字", reading: "かんじ" }];
  const [chunkSpans] = readingSpansForChunks(source, [source], spans);
  assert.deepEqual(chunkSpans, spans);
  assert.equal(applyReadingSpans(source, chunkSpans), "😀かんじです。");
});

test("Reader rebases ruby spans when packed chunks remove a newline separator", () => {
  const source = "前の漢字。\n次の漢字。";
  const spans = [{ kind: "heteronym", start: 8, end: 10, surface: "漢字", reading: "かんじ" }];
  const [chunkSpans] = readingSpansForChunks(source, ["前の漢字。次の漢字。"], spans);
  assert.deepEqual(chunkSpans, [{ ...spans[0], start: 7, end: 9 }]);
  assert.equal(applyReadingSpans("前の漢字。次の漢字。", chunkSpans), "前の漢字。次のかんじ。");
});
