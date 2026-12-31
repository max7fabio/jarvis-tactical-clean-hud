r"""
Structured CAD Drawing Telemetry for JARVIS Local & MaxFabio AI HUD
(.\core\cad_telemetry.py)

Records stage-by-stage traces for every SolidCraft / CAD operation to:
    .\logs\cad_telemetry.jsonl
Auto-rotates to cad_telemetry.prev.jsonl once the file exceeds 5 MB.
Zero external dependencies; thread-safe and safe inside asyncio/TaskGroup code.
"""
from __future__ import annotations

import contextvars
import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis_core import config as _jcfg
BASE_DIR = _jcfg.USER_DATA_DIR
LOGS_DIR = _jcfg.LOGS_DIR
TELEMETRY_PATH = LOGS_DIR / "cad_telemetry.jsonl"
TELEMETRY_PREV_PATH = LOGS_DIR / "cad_telemetry.prev.jsonl"
MAX_FILE_BYTES = 5 * 1024 * 1024

_write_lock = threading.Lock()
_ctx_trace: contextvars.ContextVar["CadTrace | None"] = contextvars.ContextVar(
    "jarvis_cad_trace", default=None
)
_tls = threading.local()

VALID_ERROR_STAGES = frozenset({
    "none",
    "routing",
    "live_connect",
    "mcp_transport",
    "llm_generate",
    "ts_compile",
    "ts_runtime",
    "geometry_empty",
    "interference",
    "batch_error",
    "command_error",
    "export",
    "timeout",
    "exception",
})


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def format_exception_deep(exc: BaseException, _depth: int = 0) -> str:
    """Recursively unwraps BaseExceptionGroup/ExceptionGroup and __cause__ chains."""
    if _depth > 6:
        return f"{type(exc).__name__}: {exc}"
    base = f"{type(exc).__name__}: {exc}"
    subs = getattr(exc, "exceptions", None)
    if subs:
        inner_parts = [format_exception_deep(s, _depth + 1) for s in list(subs)[:5]]
        if len(subs) > 5:
            inner_parts.append(f"... (+{len(subs) - 5} sub-exceptions)")
        return f"{base} [sub: {' | '.join(inner_parts)}]"
    cause = getattr(exc, "__cause__", None)
    if cause is not None and cause is not exc:
        return f"{base} [cause: {format_exception_deep(cause, _depth + 1)}]"
    return base


def _truncate_params(params: Any, max_len: int = 360) -> str:
    if params is None:
        return ""
    if isinstance(params, dict):
        cleaned: dict[str, Any] = {}
        for k, v in params.items():
            if k in ("script_code", "source_code") and isinstance(v, str) and len(v) > 120:
                cleaned[k] = f"<script {len(v)} chars>"
            elif isinstance(v, str) and len(v) > 140:
                cleaned[k] = v[:140] + "..."
            else:
                cleaned[k] = v
        try:
            txt = json.dumps(cleaned, ensure_ascii=False)
        except Exception:
            txt = str(cleaned)
    else:
        txt = str(params)
    return txt[:max_len]


def _rotate_if_needed() -> None:
    try:
        if TELEMETRY_PATH.is_file() and TELEMETRY_PATH.stat().st_size > MAX_FILE_BYTES:
            if TELEMETRY_PREV_PATH.is_file():
                TELEMETRY_PREV_PATH.unlink(missing_ok=True)
            TELEMETRY_PATH.replace(TELEMETRY_PREV_PATH)
    except Exception:
        pass


def _append_record(record: dict[str, Any]) -> None:
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with _write_lock:
            _rotate_if_needed()
            with TELEMETRY_PATH.open("a", encoding="utf-8") as fh:
                fh.write(line)
    except Exception:
        pass


class CadTrace:
    """Context manager capturing end-to-end CAD execution telemetry."""

    def __init__(
        self,
        *,
        software: str = "solidcraft",
        action: str = "",
        prompt: str = "",
        params: Any = None,
        source: str = "jarvis",
        keep_existing: bool = False,
        persist: bool = True,
    ) -> None:
        self._t0 = time.perf_counter()
        self._lock = threading.Lock()
        self._finished = False
        self._cv_token: contextvars.Token | None = None
        self._prev_tls: CadTrace | None = None
        self.persist = persist
        self.data: dict[str, Any] = {
            "trace_id": uuid.uuid4().hex[:10],
            "ts_start": _now_iso(),
            "ts_end": "",
            "duration_ms": 0.0,
            "source": str(source or "jarvis"),
            "software": str(software or "solidcraft"),
            "action": str(action or ""),
            "prompt": str(prompt or "")[:400],
            "params_preview": _truncate_params(params),
            "live_port": None,
            "version": "",
            "keep_existing": bool(keep_existing),
            "route": {},
            "llm_calls": [],
            "mcp_calls": [],
            "sanitizer_fixes": [],
            "ok": False,
            "error_stage": "none",
            "error_message": "",
            "user_code_line": None,
            "body_count": None,
            "interference_count": None,
            "rolled_back": False,
            "files": [],
        }

    def __enter__(self) -> "CadTrace":
        self._cv_token = _ctx_trace.set(self)
        self._prev_tls = getattr(_tls, "active", None)
        _tls.active = self
        return self

    def __exit__(self, exc_type, exc, _tb) -> bool:
        if exc is not None:
            stage = "timeout" if isinstance(exc, TimeoutError) else "exception"
            self.finish(
                ok=False,
                error_stage=stage,
                error_message=format_exception_deep(exc),
            )
        elif not self._finished:
            self.finish(
                ok=bool(self.data.get("ok")),
                error_stage=str(self.data.get("error_stage") or "none"),
                error_message=str(self.data.get("error_message") or ""),
            )
        if self._cv_token is not None:
            try:
                _ctx_trace.reset(self._cv_token)
            except Exception:
                pass
            self._cv_token = None
        _tls.active = self._prev_tls
        self._prev_tls = None
        return False

    def set_meta(
        self,
        *,
        live_port: int | None = None,
        version: str | None = None,
        action: str | None = None,
        source: str | None = None,
        keep_existing: bool | None = None,
    ) -> None:
        with self._lock:
            if live_port is not None:
                self.data["live_port"] = live_port
            if version:
                self.data["version"] = str(version)
            if action:
                self.data["action"] = str(action)
            if source:
                self.data["source"] = str(source)
            if keep_existing is not None:
                self.data["keep_existing"] = bool(keep_existing)

    def set_route(
        self,
        route_type: str,
        target: str = "",
        inferred_params: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self.data["route"] = {
                "type": str(route_type),
                "target": str(target),
                "inferred_params": dict(inferred_params or {}),
            }

    def add_llm_call(
        self,
        *,
        backend: str,
        duration_ms: float,
        prompt_chars: int = 0,
        code_chars: int = 0,
        ok: bool = True,
        error: str = "",
    ) -> None:
        with self._lock:
            if len(self.data["llm_calls"]) < 20:
                self.data["llm_calls"].append({
                    "backend": str(backend),
                    "duration_ms": round(float(duration_ms), 1),
                    "prompt_chars": int(prompt_chars),
                    "code_chars": int(code_chars),
                    "ok": bool(ok),
                    "error": str(error or "")[:260],
                })

    def add_mcp_call(
        self,
        *,
        tool: str,
        command_id: str = "",
        duration_ms: float = 0.0,
        ok: bool = True,
        error: str = "",
        live_port: int | None = None,
        stderr: str = "",
    ) -> None:
        with self._lock:
            if live_port is not None and self.data.get("live_port") is None:
                self.data["live_port"] = live_port
            if len(self.data["mcp_calls"]) < 40:
                entry: dict[str, Any] = {
                    "tool": str(tool),
                    "duration_ms": round(float(duration_ms), 1),
                    "ok": bool(ok),
                }
                if command_id:
                    entry["command_id"] = str(command_id)
                if error:
                    entry["error"] = str(error)[:260]
                if stderr:
                    entry["stderr"] = str(stderr)[:200]
                self.data["mcp_calls"].append(entry)

    def add_sanitizer_fixes(self, fixes: list[str]) -> None:
        if not fixes:
            return
        with self._lock:
            existing = self.data["sanitizer_fixes"]
            for fx in fixes:
                fs = str(fx)
                if fs and fs not in existing and len(existing) < 24:
                    existing.append(fs)

    def apply_build_result(self, res: dict[str, Any] | None) -> None:
        if not isinstance(res, dict):
            return
        with self._lock:
            if res.get("live_mode") is False and self.data.get("live_port") is None:
                self.data["live_port"] = None
            bodies = ((res.get("measure") or {}).get("bodies"))
            if isinstance(bodies, list):
                self.data["body_count"] = len(bodies)
            inter = res.get("interference") or {}
            if inter.get("checked"):
                self.data["interference_count"] = int(inter.get("count") or 0)
            if res.get("rolled_back"):
                self.data["rolled_back"] = True
            files_dict = res.get("files") or {}
            if isinstance(files_dict, dict) and files_dict:
                self.data["files"] = [
                    {"ext": str(k), "bytes": int((v or {}).get("bytes") or 0)}
                    for k, v in files_dict.items()
                    if isinstance(v, dict)
                ]
            if res.get("user_code_line") is not None:
                self.data["user_code_line"] = res.get("user_code_line")
            ok = bool(res.get("ok"))
            self.data["ok"] = ok
            if not ok:
                err_txt = str(res.get("error") or res.get("raw_script") or res.get("raw_batch") or "")
                stage = classify_error_stage(err_txt)
                self.data["error_stage"] = stage
                self.data["error_message"] = err_txt[:480]
            else:
                self.data["error_stage"] = "none"
                self.data["error_message"] = ""

    def finish(
        self,
        *,
        ok: bool | None = None,
        error_stage: str | None = None,
        error_message: str | None = None,
        body_count: int | None = None,
        interference_count: int | None = None,
        rolled_back: bool | None = None,
        user_code_line: int | None = None,
        duration_ms: float | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._finished:
                return dict(self.data)
            self._finished = True
            self.data["ts_end"] = _now_iso()
            actual_ms = float(duration_ms) if duration_ms is not None else ((time.perf_counter() - self._t0) * 1000.0)
            self.data["duration_ms"] = round(max(0.0, actual_ms), 1)
            if ok is not None:
                self.data["ok"] = bool(ok)
            if error_stage is not None:
                st = str(error_stage)
                self.data["error_stage"] = st if st in VALID_ERROR_STAGES else "exception"
            elif self.data["ok"]:
                self.data["error_stage"] = "none"
            if error_message is not None:
                self.data["error_message"] = str(error_message)[:500]
            if body_count is not None:
                self.data["body_count"] = int(body_count)
            if interference_count is not None:
                self.data["interference_count"] = int(interference_count)
            if rolled_back is not None:
                self.data["rolled_back"] = bool(rolled_back)
            if user_code_line is not None:
                self.data["user_code_line"] = int(user_code_line)
            snap = dict(self.data)
        if self.persist:
            _append_record(snap)
        return snap


def classify_error_stage(error_text: str) -> str:
    low = (error_text or "").lower()
    if not low:
        return "none"
    if "does not parse" in low or "syntaxerror" in low or "compile" in low or "import modules" in low:
        return "ts_compile"
    if "referenceerror" in low or "typeerror" in low or "script failed" in low or "runtime" in low:
        return "ts_runtime"
    if "nenhum sólido" in low or "0 sólido" in low or "body_count=0" in low or "cena vazia" in low:
        return "geometry_empty"
    if "interfer" in low or "colis" in low:
        return "interference"
    if "falha ao gerar script" in low or "nenhum llm" in low:
        return "llm_generate"
    if "brokenresourceerror" in low or "taskgroup" in low or "closed stdout" in low or "eof" in low:
        return "mcp_transport"
    if "timeout" in low or "tempo limite" in low or "deadline" in low:
        return "timeout"
    if "batch" in low:
        return "batch_error"
    if "unknown command" in low or "comando '" in low:
        return "command_error"
    if "export" in low:
        return "export"
    if "porta" in low and ("não está aberto" in low or "connection refused" in low):
        return "live_connect"
    return "exception"


def current_trace() -> CadTrace | None:
    tr = _ctx_trace.get()
    if tr is not None:
        return tr
    return getattr(_tls, "active", None)


def start_trace(
    *,
    software: str = "solidcraft",
    action: str = "",
    prompt: str = "",
    params: Any = None,
    source: str = "jarvis",
    keep_existing: bool = False,
    persist: bool = True,
) -> CadTrace:
    return CadTrace(
        software=software,
        action=action,
        prompt=prompt,
        params=params,
        source=source,
        keep_existing=keep_existing,
        persist=persist,
    )


def record_route(route_type: str, target: str = "", inferred_params: dict[str, Any] | None = None) -> None:
    tr = current_trace()
    if tr is not None:
        tr.set_route(route_type, target, inferred_params)


def record_llm_call(
    *,
    backend: str,
    duration_ms: float,
    prompt_chars: int = 0,
    code_chars: int = 0,
    ok: bool = True,
    error: str = "",
) -> None:
    tr = current_trace()
    if tr is not None:
        tr.add_llm_call(
            backend=backend,
            duration_ms=duration_ms,
            prompt_chars=prompt_chars,
            code_chars=code_chars,
            ok=ok,
            error=error,
        )


def record_mcp_call(
    *,
    tool: str,
    command_id: str = "",
    duration_ms: float = 0.0,
    ok: bool = True,
    error: str = "",
    live_port: int | None = None,
    stderr: str = "",
) -> None:
    tr = current_trace()
    if tr is not None:
        tr.add_mcp_call(
            tool=tool,
            command_id=command_id,
            duration_ms=duration_ms,
            ok=ok,
            error=error,
            live_port=live_port,
            stderr=stderr,
        )


def record_sanitizer_fixes(fixes: list[str]) -> None:
    tr = current_trace()
    if tr is not None:
        tr.add_sanitizer_fixes(fixes)


def finish_trace(**kwargs: Any) -> dict[str, Any] | None:
    tr = current_trace()
    if tr is not None:
        return tr.finish(**kwargs)
    return None


def read_recent_traces(limit: int = 30) -> list[dict[str, Any]]:
    if not TELEMETRY_PATH.is_file():
        return []
    lim = max(1, min(500, int(limit or 30)))
    try:
        with _write_lock:
            lines = TELEMETRY_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                out.append(obj)
                if len(out) >= lim:
                    break
        except Exception:
            continue
    return list(reversed(out))


def summarize_telemetry(limit: int = 50) -> dict[str, Any]:
    traces = read_recent_traces(limit=limit)
    total = len(traces)
    ok_count = sum(1 for t in traces if t.get("ok"))
    fail_count = total - ok_count
    avg_ms = round(sum(float(t.get("duration_ms") or 0.0) for t in traces) / total, 1) if total else 0.0
    by_stage: dict[str, int] = {}
    last_error: dict[str, Any] | None = None
    for t in traces:
        if not t.get("ok"):
            st = str(t.get("error_stage") or "exception")
            by_stage[st] = by_stage.get(st, 0) + 1
            last_error = {
                "trace_id": t.get("trace_id"),
                "ts": t.get("ts_start"),
                "action": t.get("action"),
                "stage": st,
                "message": str(t.get("error_message") or "")[:240],
                "user_code_line": t.get("user_code_line"),
                "prompt": str(t.get("prompt") or "")[:140],
            }
    compact_recent = [
        {
            "trace_id": t.get("trace_id"),
            "ts": t.get("ts_start"),
            "source": t.get("source"),
            "action": t.get("action"),
            "ok": bool(t.get("ok")),
            "duration_ms": t.get("duration_ms"),
            "live_port": t.get("live_port"),
            "route": (t.get("route") or {}).get("target") or (t.get("route") or {}).get("type") or "",
            "body_count": t.get("body_count"),
            "interference_count": t.get("interference_count"),
            "error_stage": t.get("error_stage"),
            "error_message": str(t.get("error_message") or "")[:180],
            "sanitizer_fixes": t.get("sanitizer_fixes") or [],
            "llm_count": len(t.get("llm_calls") or []),
            "mcp_count": len(t.get("mcp_calls") or []),
            "prompt": str(t.get("prompt") or "")[:120],
        }
        for t in traces[-15:]
    ]
    return {
        "log_path": str(TELEMETRY_PATH),
        "total_recent": total,
        "ok_count": ok_count,
        "fail_count": fail_count,
        "success_rate_pct": round((ok_count / total) * 100.0, 1) if total else 0.0,
        "avg_duration_ms": avg_ms,
        "failures_by_stage": by_stage,
        "last_error": last_error,
        "recent": compact_recent,
    }


def format_telemetry_report(limit: int = 15) -> str:
    s = summarize_telemetry(limit=max(limit, 30))
    if s["total_recent"] == 0:
        return f"Telemetria CAD vazia ainda ({s['log_path']})."
    lines = [
        f"Telemetria CAD SolidCraft — {s['total_recent']} execução(ões) recente(s)",
        f"Sucesso: {s['ok_count']} | Falhas: {s['fail_count']} ({s['success_rate_pct']}%) | Tempo médio: {s['avg_duration_ms']:.0f} ms",
    ]
    if s["failures_by_stage"]:
        st_txt = ", ".join(f"{k}={v}" for k, v in sorted(s["failures_by_stage"].items(), key=lambda kv: -kv[1]))
        lines.append(f"Falhas por estágio: {st_txt}")
    le = s.get("last_error")
    if le:
        ln = f" (linha ~{le['user_code_line']})" if le.get("user_code_line") else ""
        lines.append(f"Último erro [{le['ts']}] {le['action']} @ {le['stage']}{ln}: {le['message']}")
    lines.append("\nÚltimas execuções:")
    for r in s["recent"][-limit:]:
        icon = "OK" if r["ok"] else f"ERR:{r['error_stage']}"
        port = f":{r['live_port']}" if r.get("live_port") else "headless"
        bc = f" corpos={r['body_count']}" if r.get("body_count") is not None else ""
        rt = f" rota={r['route']}" if r.get("route") else ""
        fx = f" fix={','.join(r['sanitizer_fixes'][:3])}" if r.get("sanitizer_fixes") else ""
        lines.append(
            f"- [{r['ts']}] {r['action']} ({port}, {r['duration_ms']:.0f}ms) -> {icon}{rt}{bc}{fx}"
            + (f" | {r['error_message'][:120]}" if not r["ok"] and r.get("error_message") else "")
        )
    lines.append(f"\nLog completo: {s['log_path']}")
    return "\n".join(lines)
