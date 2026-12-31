r"""
Fast, self-contained CLI wrapper for SolidCraft MCP operations
(jarvis_core/solidcraft_quick.py)

Used by Antigravity (agy.EXE) during SolidCraft brain takeover so it completes
inspection, 1-pass modeling, file opening, and sketch hiding in 2-3 fast calls
without reading the 9,000-line _solidcraft_engine.py or guessing HTTP endpoints.

Usage:
  python solidcraft_quick.py inspect
  python solidcraft_quick.py run <script.ts> --slug <name> [--keep] [--headless] [--no-interference]
  python solidcraft_quick.py open <file.sc>
  python solidcraft_quick.py hide [--slug <name>]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from jarvis_plugins import _solidcraft_engine as eng  # noqa: E402


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def _compact_bbox(body: Any) -> Any:
    if not isinstance(body, dict):
        return None
    for key in ("bbox", "bounds", "bounding_box"):
        val = body.get(key)
        if val is not None:
            return val
    return None


def _compact_bodies(bodies: Any, limit: int = 30) -> list[dict[str, Any]]:
    if not isinstance(bodies, list):
        return []
    out: list[dict[str, Any]] = []
    for b in bodies[:limit]:
        if isinstance(b, dict):
            item: dict[str, Any] = {"name": str(b.get("name") or b.get("id") or "")}
            bb = _compact_bbox(b)
            if bb is not None:
                item["bbox"] = bb
            if b.get("size") is not None:
                item["size"] = b.get("size")
            out.append(item)
        else:
            out.append({"name": str(b)})
    return out


def _recent_project_files(limit: int = 8) -> list[dict[str, Any]]:
    root = eng.SOLIDCRAFT_PROJECTS
    if not root.is_dir():
        return []
    found: list[tuple[float, Path]] = []
    for pat in ("*.sc", "*.solidcraft"):
        try:
            for p in root.rglob(pat):
                if p.is_file():
                    found.append((p.stat().st_mtime, p))
        except Exception:
            pass
    found.sort(key=lambda pair: pair[0], reverse=True)
    out: list[dict[str, Any]] = []
    for mtime, p in found[:limit]:
        try:
            st = p.stat()
            out.append({
                "name": p.name,
                "path": str(p),
                "mtime": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "bytes": st.st_size,
            })
        except Exception:
            continue
    return out


def _cmd_inspect(_args: argparse.Namespace) -> None:
    live_port = eng.detect_live_port()
    payload: dict[str, Any] = {
        "ok": True,
        "live": bool(live_port),
        "live_port": live_port,
        "body_count": 0,
        "bodies": [],
        "selected_bodies": [],
        "selection_items": [],
        "timeline_count": 0,
        "user_parameters_count": 0,
        "recent_files": _recent_project_files(8),
    }
    if live_port:
        ctx = eng.get_live_design_context(force_headless=False)
        bodies = ctx.get("bodies") or []
        payload.update({
            "ok": bool(ctx.get("ok", True)),
            "body_count": int(ctx.get("body_count") if ctx.get("body_count") is not None else len(bodies)),
            "bodies": _compact_bodies(bodies, limit=30),
            "selected_bodies": list(ctx.get("selected_bodies") or [])[:20],
            "selection_items": list(ctx.get("selection_items") or [])[:12],
            "timeline_count": len(ctx.get("timeline") or []),
            "user_parameters_count": len(ctx.get("user_parameters") or []),
        })
    _print_json(payload)


def _cmd_run(args: argparse.Namespace) -> None:
    script_path = Path(args.script)
    if not script_path.is_file():
        _print_json({"ok": False, "error": f"Script não encontrado: {script_path}"})
        return
    user_code = script_path.read_text(encoding="utf-8", errors="replace")
    live_port = None if args.headless else eng.detect_live_port()
    pace = 0.0 if args.headless else max(0.0, float(args.pace))
    res = eng.run_script_and_export(
        source_code=user_code,
        project_name=str(args.slug or script_path.stem or "script_solidcraft"),
        keep_existing=bool(args.keep),
        force_headless=bool(args.headless),
        check_interference=not bool(args.no_interference),
        original_prompt=f"solidcraft_quick run {script_path.name}",
        live_stages=not bool(args.no_stages),
        stage_pause_s=pace,
        prepend_toolkit=not bool(args.raw),
    )
    meas = res.get("measure") or {}
    bodies = meas.get("bodies") if isinstance(meas, dict) else []
    inter = res.get("interference") or {}
    pairs = inter.get("pairs") or inter.get("clashes") or inter.get("interferences") or []
    files_compact: dict[str, str] = {}
    raw_files = res.get("files") or {}
    if isinstance(raw_files, dict):
        for k, v in raw_files.items():
            if isinstance(v, dict) and v.get("path"):
                files_compact[str(k)] = str(v["path"])
            elif isinstance(v, str):
                files_compact[str(k)] = v
    err_txt = str(res.get("error") or "")[:600]
    if not err_txt and not res.get("ok") and res.get("raw_script"):
        err_txt = str(res.get("raw_script"))[:600]
    out: dict[str, Any] = {
        "ok": bool(res.get("ok")),
        "slug": str(res.get("slug") or ""),
        "live_mode": bool(res.get("live_mode")),
        "live_port": live_port,
        "body_count": len(bodies) if isinstance(bodies, list) else 0,
        "bodies_preview": _compact_bodies(bodies, limit=30),
        "interference_checked": bool(inter.get("checked")) if isinstance(inter, dict) else False,
        "interference_count": int(inter.get("count") or 0) if isinstance(inter, dict) else 0,
        "interference_pairs": list(pairs)[:5] if isinstance(pairs, list) else [],
        "stages_executed": list(res.get("stages_executed") or []),
        "stage_fallback": str(res.get("stage_fallback") or ""),
        "failed_stage": str(res.get("failed_stage") or ""),
        "files": files_compact,
        "error": err_txt,
        "user_code_line": res.get("user_code_line"),
    }
    _print_json(out)


def _cmd_open(args: argparse.Namespace) -> None:
    sc_path = Path(args.file)
    if not sc_path.is_file():
        _print_json({"ok": False, "path": str(sc_path), "error": f"Arquivo não encontrado: {sc_path}"})
        return
    live_port = eng.detect_live_port()
    if not live_port:
        _print_json({"ok": False, "path": str(sc_path), "error": "SolidCraft não está aberto ao vivo na porta 7878."})
        return
    calls: list[tuple[str, dict[str, Any]]] = [
        ("call_command", {"id": "file.open", "params": {"path": str(sc_path)}}),
        ("measure", {"summary": True}),
        ("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}}),
        ("call_command", {"id": "view.home", "params": {}}),
    ]
    res = eng.run_mcp(calls, force_headless=False)
    open_err = bool(res[0].get("is_error")) if res else True
    meas_json = (res[1].get("json") or {}) if len(res) > 1 and isinstance(res[1], dict) else {}
    bodies = meas_json.get("bodies") if isinstance(meas_json, dict) else []
    err_txt = str((res[0].get("text") if res else "") or "")[:400] if open_err else ""
    _print_json({
        "ok": not open_err,
        "path": str(sc_path),
        "live_port": live_port,
        "body_count": len(bodies) if isinstance(bodies, list) else 0,
        "bodies_preview": _compact_bodies(bodies, limit=20),
        "error": err_txt,
    })


def _cmd_hide(args: argparse.Namespace) -> None:
    res = eng.hide_live_sketches_and_frame(save_slug=str(args.slug or ""))
    _print_json(dict(res) if isinstance(res, dict) else {"ok": False, "error": str(res)})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fast SolidCraft CLI helper for Antigravity")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("inspect", help="Inspect live SolidCraft scene and list recent project files")

    p_run = sub.add_parser("run", help="Run a TypeScript file through SolidCraft toolkit + export")
    p_run.add_argument("script", help="Path to .ts script file")
    p_run.add_argument("--slug", default="", help="Project slug for saved outputs")
    p_run.add_argument("--keep", action="store_true", help="Keep existing bodies in the open scene")
    p_run.add_argument("--headless", action="store_true", help="Run headless instead of live :7878")
    p_run.add_argument("--no-interference", action="store_true", help="Skip B-Rep interference check")
    p_run.add_argument("--pace", type=float, default=0.85, help="Pause in seconds between live stages (default 0.85)")
    p_run.add_argument("--no-stages", action="store_true", help="Disable automatic // @etapa live stage splitting")
    p_run.add_argument("--raw", action="store_true", help="Do not prepend SOLIDCRAFT_TS_TOOLKIT")

    p_open = sub.add_parser("open", help="Open a .sc file in the live SolidCraft window")
    p_open.add_argument("file", help="Path to .sc or .solidcraft file")

    p_hide = sub.add_parser("hide", help="Hide sketches, frame view.home, and optionally save")
    p_hide.add_argument("--slug", default="", help="Optional slug to save .sc file")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "inspect":
            _cmd_inspect(args)
        elif args.cmd == "run":
            _cmd_run(args)
        elif args.cmd == "open":
            _cmd_open(args)
        elif args.cmd == "hide":
            _cmd_hide(args)
        else:
            _print_json({"ok": False, "error": f"Subcomando desconhecido: {args.cmd}"})
    except Exception as exc:
        _print_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
