"""
100% original pure-stdlib MCP stdio client & multi-client registrar for
JARVIS Tactical Clean HUD (MIT License).

Integrates external open-source MCP servers WITHOUT bundling their source code:
  - CursorTouch/windows-mcp (MIT)      — Windows UIA, mouse, keyboard, windows
  - microsoft/playwright-mcp (Apache-2.0) — Deterministic browser via Accessibility Tree

When uvx/npx are absent (e.g., standalone .exe on a clean PC), callers receive
fallback_needed=True and transparently fall back to JARVIS built-in Win32 plugins.
"""
from __future__ import annotations

import atexit
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg
from jarvis_core import runtime_log as rlog

MCP_CONFIG_FILE: Path = cfg.CONFIG_DIR / "mcp_servers.json"
MCP_EXAMPLE_FILE: Path = cfg.APP_DIR / "config" / "mcp_servers.example.json"

_DEFAULT_SERVERS: dict[str, dict[str, Any]] = {
    "windows-mcp": {
        "command": "uvx",
        "args": ["windows-mcp", "serve", "--transport", "stdio"],
        "env": {"WINDOWS_MCP_MAX_TREE_ELEMENTS": "1200"},
        "enabled": True,
        "domain": "desktop",
        "license": "MIT",
        "description": "CursorTouch Windows-MCP — controle nativo UIA (mouse, teclado, janelas, atalhos e apps Windows).",
    },
    "playwright": {
        "command": "npx",
        "args": [
            "-y",
            "@playwright/mcp@latest",
            "--browser",
            "chrome",
            "--user-data-dir",
            "{USER_DATA_DIR}/playwright_profile",
        ],
        "enabled": True,
        "domain": "browser",
        "license": "Apache-2.0",
        "description": "Microsoft Playwright MCP — controle deterministico de navegador via Accessibility Tree/DOM.",
    },
}

_DESTRUCTIVE_CMD_RE = re.compile(
    r"(?:"
    r"\bremove-item\b|\bri\b\s|\bdel\b\s|\berase\b\s|\brm\b\s|\brmdir\b|\brd\b\s|"
    r"\breg\s+(?:delete|add|import)\b|\bformat\s+[a-z]:|\bdiskpart\b|\bbcdedit\b|"
    r"\bshutdown\b|\bstop-computer\b|\brestart-computer\b|\bclear-recyclebin\b|"
    r"\bnet\s+user\b|\bicacls\b|\btakeown\b|\bset-executionpolicy\b|"
    r"\binvoke-expression\b|\biex\b"
    r")",
    re.I,
)
_SHELL_TOOL_NAMES = {"shell", "shell-tool", "powershell", "powershell-tool", "run_command", "bash", "cmd"}
_REGISTRY_TOOL_NAMES = {"registry", "registry-tool"}
_FS_DESTRUCTIVE_NAMES = {"delete_file", "remove_file", "delete", "rmdir"}

_SESSIONS_LOCK = threading.Lock()
_SESSIONS: dict[str, "StdioMcpSession"] = {}


def resolve_command(cmd: str) -> str | None:
    """Resolve an executable safely on Windows (preferring .exe/.cmd/.bat over .ps1)."""
    raw = str(cmd or "").strip()
    if not raw:
        return None
    if os.path.isabs(raw) and Path(raw).is_file():
        return raw
    if os.name == "nt":
        for suffix in (".exe", ".cmd", ".bat"):
            cand = shutil.which(f"{raw}{suffix}")
            if cand and not cand.lower().endswith(".ps1"):
                return cand
        # Also check ~/.local/bin where Astral uv installs tools
        local_bin = Path.home() / ".local" / "bin"
        for suffix in (".exe", ".cmd", ".bat", ""):
            p = local_bin / f"{raw}{suffix}"
            if p.is_file() and not p.name.lower().endswith(".ps1"):
                return str(p)
        found = shutil.which(raw)
        if found and found.lower().endswith(".ps1"):
            cmd_alt = str(Path(found).with_suffix(".cmd"))
            if Path(cmd_alt).is_file():
                return cmd_alt
        return found
    return shutil.which(raw)


def _expand_args(args: list[Any], *, user_data_dir: Path | None = None) -> list[str]:
    base = str((user_data_dir or cfg.USER_DATA_DIR).resolve()).replace("\\", "/")
    out: list[str] = []
    for a in args or []:
        s = str(a).replace("{USER_DATA_DIR}", base)
        out.append(s)
    return out


def load_mcp_config(path: Path | None = None) -> dict[str, Any]:
    target = path or MCP_CONFIG_FILE
    data: dict[str, Any] = {"mcpServers": {}}
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except Exception:
            pass
    elif MCP_EXAMPLE_FILE.is_file() and target == MCP_CONFIG_FILE:
        try:
            raw = json.loads(MCP_EXAMPLE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except Exception:
            pass
    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        data["mcpServers"] = {}
    return data


def _save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def is_destructive_call(tool_name: str, arguments: dict[str, Any] | None = None) -> tuple[bool, str]:
    """Check if an MCP tool call requires explicit human confirmation."""
    tn = str(tool_name or "").strip().lower()
    args = arguments if isinstance(arguments, dict) else {}

    if tn in _REGISTRY_TOOL_NAMES:
        mode = str(args.get("mode") or args.get("action") or "").strip().lower()
        if mode in ("set", "delete", "write", "add", "remove"):
            return True, f"Modificação no Registro do Windows ({mode}) exige confirmação humana."

    if tn in _FS_DESTRUCTIVE_NAMES:
        return True, f"Exclusão via '{tool_name}' exige confirmação humana."

    if tn in _SHELL_TOOL_NAMES:
        blob = " ".join(str(v) for v in args.values())
        m = _DESTRUCTIVE_CMD_RE.search(blob)
        if m:
            return True, f"Comando potencialmente destrutivo ('{m.group(0).strip()}') exige confirmação humana."

    return False, ""


class StdioMcpSession:
    """Minimal, thread-safe JSON-RPC 2.0 MCP client over stdio (NDJSON + Content-Length)."""

    def __init__(
        self,
        name: str,
        command: str,
        args: list[str],
        env: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.command = command
        self.args = list(args)
        self.env = dict(env or {})
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._tools_cache: list[dict[str, Any]] | None = None
        self._initialized = False
        self._last_error = ""
        self._stderr_tail: list[str] = []

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def last_error(self) -> str:
        return self._last_error

    def start(self, timeout: float = 30.0) -> bool:
        with self._lock:
            if self.is_alive() and self._initialized:
                return True
            self._close_unlocked()
            resolved = resolve_command(self.command)
            if not resolved:
                self._last_error = f"Executável '{self.command}' não encontrado no PATH."
                return False

            # Avoid spawning uvx if a direct tool exe is already installed? Keep configured command
            # unless uvx is missing; caller already resolved command.
            proc_env = os.environ.copy()
            proc_env.update(self.env)
            proc_env.setdefault("PYTHONIOENCODING", "utf-8")
            proc_env.setdefault("PYTHONUTF8", "1")
            proc_env.setdefault("ANONYMIZED_TELEMETRY", "false")

            creationflags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
            try:
                self._proc = subprocess.Popen(
                    [resolved] + self.args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=proc_env,
                    creationflags=creationflags,
                )
            except Exception as exc:
                self._last_error = f"Falha ao iniciar '{self.name}': {type(exc).__name__}: {exc}"
                return False

            self._reader = threading.Thread(target=self._read_loop, daemon=True, name=f"mcp-rd-{self.name}")
            self._stderr_reader = threading.Thread(target=self._stderr_loop, daemon=True, name=f"mcp-err-{self.name}")
            self._reader.start()
            self._stderr_reader.start()

        try:
            init_res = self._request(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "jarvis-tactical-clean", "version": "3.4.0"},
                },
                timeout=timeout,
            )
            if "error" in init_res:
                self._last_error = f"Handshake MCP falhou: {init_res['error']}"
                self.close()
                return False
            self._notify("notifications/initialized", {})
            self._initialized = True
            self._last_error = ""
            rlog.log_event("mcp", f"connected server={self.name} cmd={Path(resolved).name}")
            return True
        except Exception as exc:
            tail = " | ".join(self._stderr_tail[-3:])
            self._last_error = f"Timeout/erro MCP '{self.name}': {exc}" + (f" [{tail[:200]}]" if tail else "")
            self.close()
            return False

    def _stderr_loop(self) -> None:
        proc = self._proc
        if not proc or not proc.stderr:
            return
        try:
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    self._stderr_tail.append(line[:240])
                    if len(self._stderr_tail) > 20:
                        self._stderr_tail.pop(0)
        except Exception:
            pass

    def _read_loop(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        stream = proc.stdout
        try:
            while True:
                line = stream.readline()
                if not line:
                    break
                stripped = line.strip()
                if not stripped:
                    continue
                payload_bytes: bytes | None = None
                if stripped.lower().startswith(b"content-length:"):
                    try:
                        content_len = int(stripped.split(b":", 1)[1].strip())
                    except ValueError:
                        continue
                    while True:
                        hdr_line = stream.readline()
                        if not hdr_line or hdr_line in (b"\r\n", b"\n"):
                            break
                    payload_bytes = stream.read(content_len)
                elif stripped.startswith(b"{"):
                    payload_bytes = stripped
                else:
                    continue
                if not payload_bytes:
                    continue
                try:
                    msg = json.loads(payload_bytes.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                msg_id = msg.get("id")
                if msg_id is not None:
                    with self._lock:
                        waiter = self._pending.pop(msg_id, None)
                    if waiter:
                        ev, holder = waiter
                        holder.update(msg)
                        ev.set()
        finally:
            with self._lock:
                for ev, holder in list(self._pending.values()):
                    holder["error"] = {"message": f"Processo MCP '{self.name}' encerrado."}
                    ev.set()
                self._pending.clear()
                self._initialized = False

    def _send_raw(self, obj: dict[str, Any]) -> None:
        proc = self._proc
        if not proc or not proc.stdin or proc.poll() is not None:
            raise RuntimeError(f"Servidor MCP '{self.name}' não está ativo.")
        raw = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            proc.stdin.write(raw)
            proc.stdin.flush()

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        self._send_raw({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: dict[str, Any], timeout: float = 25.0) -> dict[str, Any]:
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            ev = threading.Event()
            holder: dict[str, Any] = {}
            self._pending[req_id] = (ev, holder)
        try:
            self._send_raw({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        except Exception:
            with self._lock:
                self._pending.pop(req_id, None)
            raise
        if not ev.wait(timeout=max(1.0, float(timeout))):
            with self._lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(f"Sem resposta de '{self.name}.{method}' após {timeout:.0f}s")
        return holder

    def list_tools(self, force: bool = False, timeout: float = 25.0) -> list[dict[str, Any]]:
        if self._tools_cache is not None and not force:
            return list(self._tools_cache)
        if not self.start(timeout=max(timeout, 25.0)):
            return []
        resp = self._request("tools/list", {}, timeout=timeout)
        tools = ((resp.get("result") or {}).get("tools")) or []
        if isinstance(tools, list):
            self._tools_cache = [t for t in tools if isinstance(t, dict)]
            return list(self._tools_cache)
        return []

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        args = dict(arguments or {})
        blocked, reason = is_destructive_call(tool_name, args)
        if blocked and not confirmed:
            return {
                "ok": False,
                "blocked": True,
                "requires_confirmation": True,
                "server": self.name,
                "tool": tool_name,
                "text": reason,
                "fallback_needed": False,
            }
        if not self.start(timeout=30.0):
            return {
                "ok": False,
                "blocked": False,
                "server": self.name,
                "tool": tool_name,
                "text": self._last_error or f"Servidor MCP '{self.name}' indisponível.",
                "fallback_needed": True,
            }
        try:
            resp = self._request("tools/call", {"name": tool_name, "arguments": args}, timeout=timeout)
        except Exception as exc:
            return {
                "ok": False,
                "blocked": False,
                "server": self.name,
                "tool": tool_name,
                "text": f"Erro MCP '{self.name}.{tool_name}': {exc}",
                "fallback_needed": True,
            }
        if "error" in resp:
            err = resp["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            return {
                "ok": False,
                "blocked": False,
                "server": self.name,
                "tool": tool_name,
                "text": str(msg or "Erro desconhecido MCP"),
                "raw": resp,
                "fallback_needed": False,
            }
        result = resp.get("result") or {}
        is_err = bool(result.get("isError", False))
        texts: list[str] = []
        for item in result.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                t = str(item.get("text") or "").strip()
                if t:
                    texts.append(t)
        return {
            "ok": not is_err,
            "blocked": False,
            "server": self.name,
            "tool": tool_name,
            "text": "\n".join(texts).strip(),
            "raw": result,
            "fallback_needed": False,
        }

    def _close_unlocked(self) -> None:
        proc = self._proc
        self._proc = None
        self._initialized = False
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()


def get_session(server_name: str) -> StdioMcpSession | None:
    mcp_cfg = load_mcp_config()
    spec = (mcp_cfg.get("mcpServers") or {}).get(server_name)
    if not isinstance(spec, dict) or not spec.get("enabled", True):
        return None
    cmd = str(spec.get("command") or "").strip()
    if not cmd or not resolve_command(cmd):
        return None
    args = _expand_args(spec.get("args") or [])
    env = spec.get("env") if isinstance(spec.get("env"), dict) else {}
    with _SESSIONS_LOCK:
        sess = _SESSIONS.get(server_name)
        if sess is None:
            sess = StdioMcpSession(server_name, cmd, args, env=env)
            _SESSIONS[server_name] = sess
        return sess


def close_all_sessions() -> None:
    with _SESSIONS_LOCK:
        sessions = list(_SESSIONS.values())
        _SESSIONS.clear()
    for sess in sessions:
        try:
            sess.close()
        except Exception:
            pass


atexit.register(close_all_sessions)


def _match_tool_name(tools: list[dict[str, Any]], candidates: list[str]) -> str | None:
    names = {str(t.get("name") or "").strip().lower(): str(t.get("name") or "").strip() for t in tools}
    for cand in candidates:
        key = cand.strip().lower()
        if key in names:
            return names[key]
    for cand in candidates:
        key = cand.strip().lower()
        for low, real in names.items():
            if key in low:
                return real
    return None


def call_server_tool(
    server_name: str,
    tool_candidates: list[str],
    arguments: dict[str, Any] | None = None,
    *,
    timeout: float = 30.0,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Resolve and invoke the first matching tool on a configured MCP server."""
    sess = get_session(server_name)
    if sess is None:
        return {
            "ok": False,
            "blocked": False,
            "server": server_name,
            "tool": "",
            "text": f"Servidor MCP '{server_name}' não configurado ou executável indisponível.",
            "fallback_needed": True,
        }
    tools = sess.list_tools(timeout=max(timeout, 25.0))
    if not tools:
        return {
            "ok": False,
            "blocked": False,
            "server": server_name,
            "tool": "",
            "text": sess.last_error() or f"Sem ferramentas disponíveis em '{server_name}'.",
            "fallback_needed": True,
        }
    matched = _match_tool_name(tools, tool_candidates)
    if not matched:
        avail = ", ".join(str(t.get("name") or "") for t in tools[:12])
        return {
            "ok": False,
            "blocked": False,
            "server": server_name,
            "tool": "",
            "text": f"Ferramenta {tool_candidates} não encontrada em '{server_name}' (ativas: {avail}).",
            "fallback_needed": True,
        }
    return sess.call_tool(matched, arguments or {}, timeout=timeout, confirmed=confirmed)


def get_mcp_status() -> dict[str, Any]:
    mcp_cfg = load_mcp_config()
    servers_out: list[dict[str, Any]] = []
    for name, spec in (mcp_cfg.get("mcpServers") or {}).items():
        if not isinstance(spec, dict):
            continue
        cmd = str(spec.get("command") or "")
        resolved = resolve_command(cmd)
        with _SESSIONS_LOCK:
            sess = _SESSIONS.get(name)
        tools_names = [str(t.get("name") or "") for t in (sess._tools_cache or [])] if sess else []
        servers_out.append({
            "name": name,
            "command": cmd,
            "args": list(spec.get("args") or []),
            "domain": str(spec.get("domain") or "general"),
            "license": str(spec.get("license") or ""),
            "description": str(spec.get("description") or ""),
            "enabled": bool(spec.get("enabled", True)),
            "available": bool(resolved),
            "resolved_command": resolved or "",
            "running": bool(sess and sess.is_alive()),
            "tools": tools_names,
            "last_error": sess.last_error() if sess else "",
        })
    return {
        "ok": True,
        "config_file": str(MCP_CONFIG_FILE),
        "servers": servers_out,
        "safety_guard": True,
    }


def _yaml_quote(s: str) -> str:
    return json.dumps(str(s), ensure_ascii=False)


def _format_goose_extension_block(name: str, display_name: str, cmd: str, args: list[str], desc: str) -> str:
    arg_lines = "\n".join(f"      - {_yaml_quote(a)}" for a in args)
    return (
        f"  {name}:\n"
        f"    enabled: true\n"
        f"    type: stdio\n"
        f"    name: {_yaml_quote(display_name)}\n"
        f"    description: {_yaml_quote(desc)}\n"
        f"    cmd: {_yaml_quote(cmd)}\n"
        f"    args:\n{arg_lines}\n"
        f"    envs: {{}}\n"
        f"    timeout: 300\n"
    )


def register_goose_config(
    goose_path: Path | None = None,
    *,
    user_data_dir: Path | None = None,
) -> dict[str, Any]:
    """Non-destructively merge windows-mcp and playwright into Goose config.yaml."""
    if goose_path is None:
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        goose_path = Path(appdata) / "Block" / "goose" / "config" / "config.yaml"
    goose_path.parent.mkdir(parents=True, exist_ok=True)
    pw_args = _expand_args(_DEFAULT_SERVERS["playwright"]["args"], user_data_dir=user_data_dir)
    win_args = list(_DEFAULT_SERVERS["windows-mcp"]["args"])

    existing = goose_path.read_text(encoding="utf-8", errors="replace") if goose_path.is_file() else ""
    blocks_to_add: list[tuple[str, str]] = []
    if not re.search(r"^\s{2}windows-mcp\s*:", existing, re.M):
        blocks_to_add.append((
            "windows-mcp",
            _format_goose_extension_block(
                "windows-mcp",
                "Windows-MCP",
                "uvx",
                win_args,
                "CursorTouch Windows-MCP (MIT): mouse, teclado, janelas e UIA Windows.",
            ),
        ))
    if not re.search(r"^\s{2}playwright\s*:", existing, re.M):
        blocks_to_add.append((
            "playwright",
            _format_goose_extension_block(
                "playwright",
                "Playwright MCP",
                "npx",
                pw_args,
                "Microsoft Playwright MCP (Apache-2.0): navegador deterministico via Accessibility Tree.",
            ),
        ))

    if blocks_to_add:
        add_txt = "".join(blk for _, blk in blocks_to_add)
        if not existing.strip():
            new_txt = "extensions:\n" + add_txt
        elif re.search(r"^extensions\s*:\s*$", existing, re.M):
            m = re.search(r"^extensions\s*:\s*$", existing, re.M)
            assert m is not None
            pos = m.end()
            # Insert immediately after `extensions:` preserving all existing entries
            new_txt = existing[:pos] + "\n" + add_txt + existing[pos:].lstrip("\r\n")
        else:
            sep = "" if existing.endswith("\n") else "\n"
            new_txt = existing + sep + "\nextensions:\n" + add_txt
        tmp = goose_path.with_suffix(".yaml.tmp")
        tmp.write_text(new_txt, encoding="utf-8")
        tmp.replace(goose_path)

    return {
        "ok": True,
        "client": "goose",
        "path": str(goose_path),
        "added": [k for k, _ in blocks_to_add],
    }


def register_opencode_config(
    opencode_path: Path | None = None,
    *,
    user_data_dir: Path | None = None,
) -> dict[str, Any]:
    """Non-destructively merge windows-mcp and playwright into OpenCode opencode.json."""
    if opencode_path is None:
        opencode_path = Path.home() / ".config" / "opencode" / "opencode.json"
    opencode_path.parent.mkdir(parents=True, exist_ok=True)
    pw_args = _expand_args(_DEFAULT_SERVERS["playwright"]["args"], user_data_dir=user_data_dir)
    win_args = list(_DEFAULT_SERVERS["windows-mcp"]["args"])

    data: dict[str, Any] = {}
    if opencode_path.is_file():
        try:
            raw = json.loads(opencode_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except Exception:
            data = {}
    data.setdefault("$schema", "https://opencode.ai/config.json")
    mcp_obj = data.setdefault("mcp", {})
    if not isinstance(mcp_obj, dict):
        mcp_obj = {}
        data["mcp"] = mcp_obj

    added: list[str] = []
    if "windows-mcp" not in mcp_obj:
        mcp_obj["windows-mcp"] = {
            "type": "local",
            "command": ["uvx"] + win_args,
            "enabled": True,
            "timeout": 30000,
        }
        added.append("windows-mcp")
    if "playwright" not in mcp_obj:
        mcp_obj["playwright"] = {
            "type": "local",
            "command": ["npx"] + pw_args,
            "enabled": True,
            "timeout": 30000,
        }
        added.append("playwright")

    _save_json_atomic(opencode_path, data)
    return {
        "ok": True,
        "client": "opencode",
        "path": str(opencode_path),
        "added": added,
    }


def register_jarvis_config(jarvis_path: Path | None = None) -> dict[str, Any]:
    """Non-destructively merge windows-mcp and playwright into JARVIS config/mcp_servers.json."""
    target = jarvis_path or MCP_CONFIG_FILE
    data = load_mcp_config(target)
    servers = data.setdefault("mcpServers", {})
    added: list[str] = []
    for k, v in _DEFAULT_SERVERS.items():
        if k not in servers:
            servers[k] = dict(v)
            added.append(k)
    _save_json_atomic(target, data)
    return {
        "ok": True,
        "client": "jarvis",
        "path": str(target),
        "added": added,
        "servers": list(servers.keys()),
    }


def register_external_mcp_clients(
    *,
    include_goose: bool = True,
    include_opencode: bool = True,
    jarvis_path: Path | None = None,
    goose_path: Path | None = None,
    opencode_path: Path | None = None,
    user_data_dir: Path | None = None,
) -> dict[str, Any]:
    """Register windows-mcp and playwright non-destructively across JARVIS, Goose, and OpenCode."""
    results: dict[str, Any] = {
        "jarvis": register_jarvis_config(jarvis_path),
    }
    if include_goose:
        results["goose"] = register_goose_config(goose_path, user_data_dir=user_data_dir)
    if include_opencode:
        results["opencode"] = register_opencode_config(opencode_path, user_data_dir=user_data_dir)
    return {"ok": True, "clients": results}
