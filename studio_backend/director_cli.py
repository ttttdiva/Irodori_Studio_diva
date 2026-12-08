"""One-shot text-only adapters for installed CLI subscriptions.

No user dialogue is interpolated into a shell command. No session is resumed.
The CLI is invoked in an empty task directory, with native tools disabled.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

CLI_MODELS = {
    "codex": ("default", "gpt-6.2-sol"),
    "claude": ("default", "opus", "sonnet", "haiku"),
    "grok": ("default", "grok-4.7"),
}
CLI_NAMES = {"codex": "Codex", "claude": "Claude Code", "grok": "Grok Build"}
_MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,255}\Z")
_TIMEOUT = 120
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def executable(kind: str) -> list[str]:
    if kind not in CLI_NAMES:
        raise ValueError("未対応のCLIプロバイダーです")
    path = shutil.which(kind)
    if not path:
        raise ValueError(f"{CLI_NAMES[kind]} CLIが見つかりません。インストール・ログインを確認してください")
    p = Path(path)
    # Do not use cmd.exe /c with untrusted prompt or model parameters.
    if p.suffix.lower() in {".cmd", ".bat"}:
        if kind == "codex":
            entry = p.parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
            node = shutil.which("node")
            if entry.is_file() and node:
                return [node, str(entry)]
        raise ValueError(f"{CLI_NAMES[kind]}の安全に実行可能なランチャーが見つかりません")
    return [str(p)]


def list_models(kind: str) -> list[str]:
    executable(kind)
    # The CLIs need not expose a model catalog endpoint. These are supported
    # selection IDs / provider aliases, not a claim of account entitlement.
    return list(CLI_MODELS[kind])


def command(kind: str, model: str, directory: Path) -> list[str]:
    if not _MODEL.fullmatch(model):
        raise ValueError("CLIモデルIDが不正です")
    args = executable(kind)
    model_args = [] if model == "default" else ["--model", model]
    if kind == "codex":
        args += ["exec", "--json", "--color", "never", "--ephemeral",
                 "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
                 "--sandbox", "read-only", "-c", 'approval_policy="never"',
                 "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0"]
        for feature in ("shell_tool", "unified_exec", "apps", "plugins", "remote_plugin",
                        "computer_use", "browser_use", "browser_use_external",
                        "browser_use_full_cdp_access", "in_app_browser", "multi_agent",
                        "multi_agent_v2", "image_generation", "view_image", "code_mode",
                        "code_mode_host", "skill_search", "skill_mcp_dependency_install",
                        "hooks", "workspace_dependencies", "tool_suggest",
                        "auth_elicitation", "request_permissions_tool", "memories",
                        "goals", "in_app_local_automation"):
            args += ["--disable", feature]
        args += ["--enable", "skip_host_skill_discovery"]
        return args + model_args + ["-"]
    if kind == "claude":
        empty_mcp = directory / "mcp.json"
        empty_mcp.write_text('{"mcpServers":{}}', encoding="utf-8")
        return args + ["-p", "--output-format", "json", "--tools", "",
                       "--disallowedTools", "*", "--strict-mcp-config",
                       "--mcp-config", str(empty_mcp), "--setting-sources", "",
                       "--no-session-persistence", "--no-chrome",
                       "--disable-slash-commands", "--max-turns", "1"] + model_args
    # --prompt-file is Grok Build's explicit single-turn mode. The prompt
    # is never placed in the command line and native tools/search are denied.
    return args + ["--prompt-file", str(directory / "prompt.txt"),
                   "--output-format", "plain", "--permission-mode", "default",
                   "--tools", "", "--deny", "*", "--disable-web-search",
                   "--no-subagents", "--no-memory", "--no-plan",
                   "--no-auto-update", "--max-turns", "1"] + model_args


def output_text(kind: str, stdout: str) -> str:
    if kind == "codex":
        texts = []
        completed = False
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "turn.completed":
                completed = True
            if event.get("type") == "item.completed":
                item = event.get("item", {})
                if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                    texts.append(item["text"])
        if completed and texts:
            return texts[-1].strip()
    elif kind == "claude":
        try:
            result = json.loads(stdout)
            if isinstance(result, dict) and not result.get("is_error") and isinstance(result.get("result"), str):
                return result["result"].strip()
        except ValueError:
            pass
    elif kind == "grok" and stdout.strip():
        return stdout.strip()
    raise ValueError(f"{CLI_NAMES[kind]}から完了したテキスト応答を取得できませんでした")


def _terminate(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW,
                       timeout=10, check=False)
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)


def complete(kind: str, model: str, messages: list[dict], scratch: Path,
             cancelled: threading.Event | None = None) -> str:
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="turn-", dir=scratch) as td:
        directory = Path(td)
        prompt = "\n\n".join(f"{m['role'].upper()}:\n{m['content']}" for m in messages)
        if kind == "grok":
            (directory / "prompt.txt").write_text(prompt, encoding="utf-8")
        args = command(kind, model, directory)
        # Don't inherit unrelated API keys or agent workspace/session controls.
        # Provider login state is still available from the ordinary home directory.
        env = {k: v for k, v in os.environ.items()
               if not (k.upper().endswith(("_API_KEY", "_ACCESS_TOKEN", "_SECRET_KEY"))
                       or k.upper().startswith(("AOTALK_", "AOITALK_", "MCP_")))}
        # Preserve deliberately configured credentials only for the chosen CLI.
        permitted = {"codex": ("OPENAI_API_KEY",), "claude": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"),
                     "grok": ("XAI_API_KEY", "GROK_API_KEY")}[kind]
        for key in permitted:
            if os.environ.get(key):
                env[key] = os.environ[key]
        env.update(PYTHONUTF8="1", NO_COLOR="1", TERM="dumb",
                   TEMP=str(directory), TMP=str(directory), TMPDIR=str(directory))
        if cancelled is not None and cancelled.is_set():
            raise ValueError("AIタグ付与を停止しました")
        # Use binary files for output so polling and cancellation never block
        # on a full pipe. Prompt input is a file, not an argument.
        input_path = directory / "stdin.txt"
        input_path.write_text(prompt if kind != "grok" else "", encoding="utf-8")
        with input_path.open("rb") as source, (directory / "stdout.txt").open("w+b") as out, (directory / "stderr.txt").open("w+b") as err:
            try:
                proc = subprocess.Popen(args, cwd=directory, env=env, stdin=source, stdout=out, stderr=err,
                                        shell=False, creationflags=_CREATE_NO_WINDOW)
            except OSError as exc:
                raise ValueError(f"{CLI_NAMES[kind]}を起動できませんでした") from exc
            deadline = time.monotonic() + _TIMEOUT
            try:
                while proc.poll() is None:
                    if cancelled is not None and cancelled.is_set():
                        raise ValueError("AIタグ付与を停止しました")
                    if time.monotonic() >= deadline:
                        raise ValueError(f"{CLI_NAMES[kind]}の応答がタイムアウトしました")
                    if out.tell() > 2 * 1024 * 1024 or err.tell() > 2 * 1024 * 1024:
                        raise ValueError("CLI応答が大きすぎます")
                    time.sleep(0.15)
                if proc.returncode:
                    # Never include raw CLI diagnostics: they can contain
                    # credentials or dialogue. Show an actionable provider error.
                    raise ValueError(f"{CLI_NAMES[kind]}が終了コード {proc.returncode} を返しました。ログイン・モデル・利用枠を確認してください")
                out.seek(0)
                raw = out.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise ValueError("CLI応答が大きすぎます")
                return output_text(kind, raw.decode("utf-8", errors="replace"))
            finally:
                _terminate(proc)
