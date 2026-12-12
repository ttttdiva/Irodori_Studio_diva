"""Optional CPU-only semantic retrieval of official dictionary tags."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import zipfile

import numpy as np

from studio_backend import jev_director as jev
from studio_backend.process_utils import isolated_process_kwargs, terminate_process_tree

MODEL_REPO = "unsloth/embeddinggemma-2-GGUF"
MODEL_REVISION = "031f0d4b35536f69ab3509d4893c923264fcf253"
MODEL_FILE = "embeddinggemma-2-UD-Q4_K_XL.gguf"
MODEL_SIZE = 175673856
DIM = 256
NATIVE_DIM = 768
BATCH = 32
INDEX_VERSION = "eg2-v1-title-doc-searchquery-l2"
_WORKER_LOCK = threading.Lock()


def _check(cancelled):
    if cancelled is not None and cancelled.is_set():
        raise ValueError("EmbeddingGemma 2 の処理を中止しました")


def _model_path(download: bool = False) -> Path:
    from huggingface_hub import hf_hub_download
    try:
        path = Path(hf_hub_download(
            repo_id=MODEL_REPO, filename=MODEL_FILE, revision=MODEL_REVISION,
            token=False, local_files_only=not download,
        ))
        if path.stat().st_size != MODEL_SIZE:
            raise ValueError("EmbeddingGemma 2 GGUF のサイズが一致しません")
        return path
    except ValueError:
        raise
    except Exception:
        raise ValueError("EmbeddingGemma 2 モデルを取得できません。HFキャッシュを確認してください") from None


def _executable(configured: str = "") -> str:
    override = configured.strip() or os.environ.get("IRODORI_EMBEDDING_LLAMA_SERVER", "").strip()
    exe = override or shutil.which("llama-server")
    if not exe or not Path(exe).is_file():
        raise ValueError("llama-server が見つかりません。対応版の llama.cpp を導入してください")
    return exe


def _port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _normalize(vectors, expected: int) -> np.ndarray:
    a = np.asarray(vectors, dtype=np.float32)
    if a.shape != (expected, NATIVE_DIM) or not np.isfinite(a).all():
        raise ValueError("EmbeddingGemma 2 のベクトル形式が不正です")
    a = np.ascontiguousarray(a[:, :DIM])
    norms = np.linalg.norm(a, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or np.any(norms <= 1e-12):
        raise ValueError("EmbeddingGemma 2 のベクトルが不正です")
    return a / norms


def document(tag: jev.Tag) -> str:
    return f"title: {tag.text} | text: {tag.text} / {tag.ja}"


def query(text: str) -> str:
    return "task: search result | query: " + text


def _fingerprint() -> str:
    h = hashlib.sha256()
    h.update(f"{MODEL_REPO}/{MODEL_REVISION}/{MODEL_FILE}/{DIM}/{INDEX_VERSION}".encode())
    for name in ("irodori_tags.json", "irodori_tags_ja.json"):
        h.update(Path(__file__).with_name(name).read_bytes())
    return h.hexdigest()


def _rows() -> tuple[jev.Tag, ...]:
    return tuple(sorted(jev.tag_index(), key=lambda t: t.text))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LlamaEmbedder:
    """A short-lived, authenticated, CPU-only loopback process."""
    def __init__(self, model: Path, cancelled=None, executable=""):
        self.model = model
        self.executable = executable
        self.cancelled = cancelled
        self.proc = None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        self.key = secrets.token_urlsafe(32)
        self.base = ""
        self.locked = False

    def _request(self, route, payload=None, timeout=30):
        _check(self.cancelled)
        headers = {"Authorization": "Bearer " + self.key}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base + route, data=None if payload is None else json.dumps(payload).encode("utf-8"),
            headers=headers,
        )
        with self.opener.open(request, timeout=timeout) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("EmbeddingGemma 2 の応答が大きすぎます")
        return json.loads(raw)

    def __enter__(self):
        try:
            while not _WORKER_LOCK.acquire(timeout=0.2):
                _check(self.cancelled)
            self.locked = True
            _check(self.cancelled)
            port = _port()
            self.base = f"http://127.0.0.1:{port}"
            args = [
                _executable(self.executable), "-m", str(self.model), "--host", "127.0.0.1",
                "--port", str(port), "--embeddings", "--device", "none",
                "-ngl", "0", "--no-mmproj", "--no-webui", "--parallel", "1",
                "-c", "4096", "-b", "4096", "-ub", "4096",
                "-t", str(min(8, os.cpu_count() or 1)), "--api-key", self.key,
            ]
            self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                **isolated_process_kwargs(hide_window=True))
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                _check(self.cancelled)
                if self.proc.poll() is not None:
                    raise ValueError("llama.cpp の起動に失敗しました。EmbeddingGemma 2 対応版を確認してください")
                try:
                    health = self._request("/health", timeout=0.5)
                    if health.get("status") == "ok":
                        return self
                except (OSError, ValueError):
                    pass
                time.sleep(0.15)
            raise ValueError("EmbeddingGemma 2 の起動がタイムアウトしました")
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc):
        try:
            if self.proc is not None:
                terminate_process_tree(self.proc)
                self.proc = None
        finally:
            if self.locked:
                self.locked = False
                _WORKER_LOCK.release()

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts or len(texts) > BATCH:
            raise ValueError("EmbeddingGemma 2 バッチサイズが不正です")
        try:
            result = self._request("/v1/embeddings", {"input": texts, "model": MODEL_FILE})
            data = result["data"]
            if len(data) != len(texts):
                raise ValueError
            by_id = {row["index"]: row["embedding"] for row in data}
            if set(by_id) != set(range(len(texts))):
                raise ValueError
            _check(self.cancelled)
            return _normalize([by_id[i] for i in range(len(texts))], len(texts))
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            _check(self.cancelled)
            raise ValueError("EmbeddingGemma 2 のローカル推論に失敗しました") from None


class TagEmbeddings:
    """Store only public dictionary vectors, never user queries."""
    def __init__(self, workspace: Path, *, embedder=LlamaEmbedder, runtime_path=lambda: ""):
        self.path = workspace / "tag-embedding" / "index.npz"
        self.partial = self.path.with_name("building.npy")
        self.checkpoint = self.path.with_name("building.json")
        self.embedder = embedder
        self.runtime_path = runtime_path
        self.lock = threading.RLock()
        self.build_lock = threading.Lock()
        self.progress = {"state": "idle", "done": 0, "error": ""}
        self._cache_stamp = None
        self._cache_data = None

    def _read(self):
        with self.lock:
            try:
                stamp = (self.path.stat().st_mtime_ns, self.path.stat().st_size, _fingerprint())
                if stamp == self._cache_stamp:
                    return self._cache_data
                self._cache_stamp, self._cache_data = stamp, None
                rows = _rows()
                with np.load(self.path, allow_pickle=False) as f:
                    if str(f["fingerprint"].item()) != stamp[2]:
                        return None
                    matrix = f["vectors"]
                if (matrix.dtype != np.float32 or matrix.shape != (len(rows), DIM)
                        or not np.isfinite(matrix).all()
                        or not np.allclose(np.linalg.norm(matrix, axis=1), 1, atol=1e-4)):
                    return None
                self._cache_data = rows, matrix
                return self._cache_data
            except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
                return None

    def _resume(self, total: int, fingerprint: str) -> int:
        try:
            checkpoint = json.loads(self.checkpoint.read_text(encoding="utf-8"))
            done = checkpoint["done"]
            if (checkpoint["fingerprint"] != fingerprint or type(done) is not int
                    or not 0 <= done <= total):
                return 0
            matrix = np.load(self.partial, mmap_mode="r", allow_pickle=False)
            try:
                if matrix.shape != (total, DIM) or matrix.dtype != np.float32:
                    return 0
                if done and (not np.isfinite(matrix[:done]).all()
                        or not np.allclose(np.linalg.norm(matrix[:done], axis=1), 1, atol=1e-4)):
                    return 0
                return done
            finally:
                del matrix
        except (OSError, ValueError, KeyError, TypeError, EOFError):
            return 0

    def _checkpoint(self, fingerprint: str, done: int):
        temp = self.checkpoint.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps({"fingerprint": fingerprint, "done": done}), encoding="utf-8")
            temp.replace(self.checkpoint)
        finally:
            temp.unlink(missing_ok=True)

    def status(self) -> dict:
        with self.lock:
            state = dict(self.progress)
        total = len(jev.official_tags())
        ready = self._read() is not None if self.path.is_file() else False
        if state["state"] != "building":
            state["state"] = "ready" if ready else ("idle" if state["state"] == "ready" else state["state"])
            state["done"] = total if ready else max(state["done"], self._resume(total, _fingerprint()) if self.checkpoint.is_file() else 0)
        return {**state, "total": total, "ready": ready,
                "model": MODEL_REPO, "dimensions": DIM}

    def prepare(self, cancelled=None) -> dict:
        if not self.build_lock.acquire(blocking=False):
            raise ValueError("EmbeddingGemma 2 索引を準備中です")
        temp = None
        try:
            cached = self._read()
            if cached is not None:
                with self.lock:
                    self.progress = {"state": "ready", "done": len(cached[0]), "error": ""}
                return self.status()
            with self.lock:
                self.progress = {"state": "building", "done": 0, "error": ""}
            _check(cancelled)
            model = _model_path(download=True)
            rows = _rows()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fingerprint = _fingerprint()
            done = self._resume(len(rows), fingerprint)
            if not done:
                self.checkpoint.unlink(missing_ok=True)
            matrix = np.lib.format.open_memmap(self.partial, mode="r+" if done else "w+",
                dtype=np.float32, shape=(len(rows), DIM))
            try:
                with self.lock:
                    self.progress["done"] = done
                if done < len(rows):
                    with self.embedder(model, cancelled, self.runtime_path()) as encoder:
                        for start in range(done, len(rows), BATCH):
                            _check(cancelled)
                            batch = rows[start:start+BATCH]
                            matrix[start:start+len(batch)] = encoder.encode([document(t) for t in batch])
                            matrix.flush()
                            self._checkpoint(fingerprint, start + len(batch))
                            with self.lock:
                                self.progress["done"] = start + len(batch)
                _check(cancelled)
                temp = self.path.with_name("index-" + secrets.token_hex(8) + ".tmp")
                with temp.open("wb") as f:
                    np.savez(f, fingerprint=np.array(fingerprint), vectors=matrix)
                temp.replace(self.path)
            finally:
                del matrix
            self.checkpoint.unlink(missing_ok=True)
            self.partial.unlink(missing_ok=True)
            with self.lock:
                self.progress = {"state": "ready", "done": len(rows), "error": ""}
            return self.status()
        except Exception as exc:
            error = str(exc) if isinstance(exc, ValueError) else "EmbeddingGemma 2 の索引準備に失敗しました"
            with self.lock:
                self.progress.update(state="idle" if cancelled and cancelled.is_set() else "error", error=error)
            raise ValueError(error) from None
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
            self.build_lock.release()

    @contextlib.contextmanager
    def retrieval(self, cancelled=None):
        data = self._read()
        if data is None:
            raise ValueError("EmbeddingGemma 2 の索引が未準備です")
        rows, matrix = data
        cache = {}
        with contextlib.ExitStack() as stack:
            encoder = None

            def retrieve(text: str, event: bool, excluded: set[str], limit: int = 8):
                nonlocal encoder
                _check(cancelled)
                if text not in cache:
                    if encoder is None:
                        encoder = stack.enter_context(self.embedder(_model_path(), cancelled, self.runtime_path()))
                    vector = encoder.encode([query(text)])[0]
                    cache[text] = matrix @ vector
                order = np.argsort(-cache[text], kind="stable")
                results = []
                for i in order:
                    t = rows[int(i)]
                    if bool(t.groups & jev.EVENTS.keys()) != event or t.text in excluded:
                        continue
                    results.append(t)
                    if len(results) == limit:
                        break
                return results

            yield retrieve
