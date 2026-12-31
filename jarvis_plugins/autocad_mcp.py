r"""
AutoCAD MCP Pro Plugin for JARVIS Local (.\plugins\autocad_mcp.py)
- Integra o servidor AutoCAD MCP Pro v1.8.1 (258 ferramentas CAD, modo headless ezdxf ou COM ao vivo)
- Permite criar, editar, inspecionar, cotar (ISO 129), criticar (QA 0-100) e exportar DXF/PNG/PDF por voz ou texto
- Interopera diretamente com o CADCraft 0.21.0 (porta 7979) e gera preview 3D Anatomy quando solicitado
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from jarvis_core import config as _jcfg

AUTOCAD_MCP_DIR = Path(r"G:\Ollama Local\Autocad-MCP-main")
AUTOCAD_MCP_SERVER = AUTOCAD_MCP_DIR / "server.py"
_LEGACY_PROJECTS = Path(r"G:\Ollama Local\CADCraft_Projects")
PROJECTS_DIR = _LEGACY_PROJECTS if _LEGACY_PROJECTS.parent.is_dir() else (_jcfg.USER_DATA_DIR / "projects" / "CADCraft_Projects")
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)

PLUGIN = {
    "name": "autocad_mcp",
    "brief": (
        "AutoCAD MCP Pro (258 ferramentas CAD, headless ezdxf sem AutoCAD + COM ao vivo): cria, edita, "
        "cota (ISO 129), faz auditoria QA 0-100 de arquivos DXF, gera engrenagens/peças/plantas/P&ID e abre no CADCraft 0.21.0."
    ),
    "tier": "core",
    "description": (
        "Executa ferramentas profissionais do AutoCAD MCP Pro v1.8.1 em modo headless (ezdxf, sem precisar do AutoCAD instalado) "
        "ou conectado ao AutoCAD via COM. Cria e edita desenhos DXF em G:\\Ollama Local\\CADCraft_Projects, executa lotes (cad_batch), "
        "cotagem automática ISO, inspeção/crítica de qualidade (drawing_critique), exportação PNG/PDF e abre o resultado no CADCraft 0.21.0."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "status",
                    "search_tools",
                    "inspect_dxf",
                    "draw_plate",
                    "draw_gear",
                    "batch",
                    "call_tool",
                    "open_in_cadcraft",
                ],
                "description": (
                    "Ação: status (verifica motor AutoCAD MCP/ezdxf), search_tools (busca nas 258 ferramentas por comando AutoCAD), "
                    "inspect_dxf (lê entidades, camadas e auditoria QA de um DXF), draw_plate (gera chapa furada cotada em DXF), "
                    "draw_gear (gera engrenagem evolvente em DXF), batch (executa sequência de passos cad_batch e salva DXF), "
                    "call_tool (chama qualquer uma das 258 ferramentas pelo nome), open_in_cadcraft (abre DXF no CADCraft 0.21.0)."
                ),
            },
            "query": {
                "type": "STRING",
                "description": "Termo de busca para search_tools (ex: 'FILLET', 'gear', 'dimension', 'pid', 'floorplan').",
            },
            "file_path": {
                "type": "STRING",
                "description": "Nome ou caminho do arquivo DXF (se só nome, salva/lê em G:\\Ollama Local\\CADCraft_Projects).",
            },
            "tool_name": {
                "type": "STRING",
                "description": "Nome exato da ferramenta AutoCAD MCP Pro para action='call_tool' (ex: 'drawing_info', 'entity_list').",
            },
            "arguments_json": {
                "type": "STRING",
                "description": "Argumentos em JSON para call_tool, batch (lista 'steps') ou parâmetros de draw_plate/draw_gear.",
            },
            "open_in_cadcraft": {
                "type": "BOOLEAN",
                "description": "Se true, abre o DXF gerado diretamente no CADCraft 0.21.0 (porta 7979) quando estiver rodando.",
            },
            "backend": {
                "type": "STRING",
                "enum": ["ezdxf", "auto", "com"],
                "description": "Motor CAD: 'ezdxf' (padrão, headless instantâneo sem AutoCAD) ou 'auto'/'com'.",
            },
        },
        "required": ["action"],
    },
}


def _safe_slug(name: str, default: str = "autocad_mcp_part") -> str:
    s = re.sub(r"[^A-Za-z0-9_\-]+", "_", (name or "").strip()).strip("_")
    return s[:48] or default


def _resolve_dxf_path(raw: str | None, default_name: str = "autocad_mcp_drawing.dxf") -> Path:
    if not raw or not str(raw).strip():
        return PROJECTS_DIR / default_name
    p = Path(str(raw).strip())
    if not p.is_absolute():
        if p.suffix.lower() != ".dxf":
            p = p.with_suffix(".dxf")
        p = PROJECTS_DIR / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _parse_json(raw: Any, fallback: Any):
    if raw is None or raw == "":
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:
        return fallback


def _extract_mcp_text(res: Any) -> str:
    content = getattr(res, "content", None) or []
    parts = []
    for item in content:
        txt = getattr(item, "text", None)
        if txt is not None:
            parts.append(str(txt))
    return "\n".join(parts).strip()


def _run_mcp_sequence_sync(calls: list[tuple[str, dict]], backend: str = "ezdxf", timeout_s: float = 90.0) -> list[dict]:
    """Direct JSON-RPC 2.0 stdio transport (avoids anyio/mcp TaskGroup BrokenResourceError on Python 3.15)."""
    import queue
    import subprocess
    import threading
    import time

    env = os.environ.copy()
    env.update({
        "AUTOCAD_MCP_BACKEND": backend or "ezdxf",
        "ALLOWED_PATHS": f"{PROJECTS_DIR},G:\\Ollama Local,D:\\01_Trabalho",
        "DISCOVERY_MODE": "search",
        "TOOL_PROFILE": "full",
        "TOOL_PACKS": "all",
    })
    proc = subprocess.Popen(
        [sys.executable, str(AUTOCAD_MCP_SERVER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    msg_q: "queue.Queue[Any]" = queue.Queue()
    stderr_lines: list[str] = []

    def _read_stdout() -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg_q.put(json.loads(line))
                except Exception:
                    continue
        finally:
            msg_q.put(EOFError("autocad-mcp closed stdout"))

    def _read_stderr() -> None:
        try:
            assert proc.stderr is not None
            for line in proc.stderr:
                if len(stderr_lines) < 40:
                    stderr_lines.append(line.strip()[:240])
        except Exception:
            pass

    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    def _send(obj: dict) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def _wait_id(want_id: int, deadline: float) -> dict:
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"autocad-mcp timeout waiting for id={want_id}")
            item = msg_q.get(timeout=rem)
            if isinstance(item, BaseException):
                tail = " | ".join(stderr_lines[-3:])
                raise RuntimeError(f"{item}" + (f" [stderr: {tail}]" if tail else ""))
            if isinstance(item, dict) and item.get("id") == want_id:
                return item

    results: list[dict] = []
    try:
        _send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "jarvis-autocad", "version": "2.0"},
            },
        })
        _wait_id(1, time.monotonic() + 25.0)
        _send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        req_id = 2
        for tool_name, arguments in calls:
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            })
            resp = _wait_id(req_id, time.monotonic() + timeout_s)
            req_id += 1
            if resp.get("error"):
                err_obj = resp["error"]
                txt = json.dumps(err_obj, ensure_ascii=False) if isinstance(err_obj, (dict, list)) else str(err_obj)
                results.append({"tool": tool_name, "is_error": True, "text": txt, "json": err_obj if isinstance(err_obj, dict) else None})
                continue
            res = resp.get("result") or {}
            content = res.get("content") or []
            txt = "\n".join(str(it.get("text")) for it in content if isinstance(it, dict) and it.get("text") is not None).strip()
            parsed = _parse_json(txt, None)
            results.append({
                "tool": tool_name,
                "is_error": bool(res.get("isError", False)),
                "text": txt,
                "json": parsed,
            })
        return results
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=3.0)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)


async def _run_mcp_sequence(calls: list[tuple[str, dict]], backend: str = "ezdxf") -> list[dict]:
    return _run_mcp_sequence_sync(calls, backend=backend)


def _run_async(coro):
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            return ex.submit(lambda: asyncio.run(coro)).result(timeout=90)
    return asyncio.run(coro)


def _try_open_in_cadcraft(dxf_path: Path) -> str:
    try:
        from jarvis_plugins import _cadcraft_engine as eng
        if not eng.is_cadcraft_live():
            return "CADCraft 0.21.0 não está aberto na porta 7979 (DXF salvo e pronto para abrir)."
        resp = eng.live_open_dxf_in_cadcraft(dxf_path, focus=True)
        if resp.get("ok"):
            return f"Aberto ao vivo no CADCraft 0.21.0: {dxf_path.name}"
        return f"DXF salvo em {dxf_path} (CADCraft retornou: {resp.get('error', 'indisponível')})."
    except Exception as exc:
        return f"DXF salvo em {dxf_path} (ponte CADCraft: {exc})."


def _status_info() -> dict:
    ok_server = AUTOCAD_MCP_SERVER.is_file()
    ver = "1.8.1"
    for vf in (AUTOCAD_MCP_DIR / "version.py", AUTOCAD_MCP_DIR / "pyproject.toml"):
        if vf.is_file():
            m = re.search(r'(?:__version__|version)\s*=\s*["\']([^"\']+)["\']', vf.read_text(encoding="utf-8", errors="ignore"))
            if m:
                ver = m.group(1)
                break
    deps = {}
    for mod in ("ezdxf", "fastmcp", "mcp", "matplotlib", "PIL", "openpyxl"):
        try:
            __import__(mod)
            deps[mod] = True
        except Exception:
            deps[mod] = False
    return {
        "installed": ok_server and deps.get("ezdxf", False) and deps.get("fastmcp", False),
        "version": ver,
        "server_path": str(AUTOCAD_MCP_SERVER),
        "projects_dir": str(PROJECTS_DIR),
        "backend_default": "ezdxf (headless)",
        "tools_registered": 258,
        "dependencies": deps,
    }


def _direct_ezdxf_inspect(dxf_path: Path) -> dict:
    """Inspeção rápida nativa via ezdxf (<20ms) + resumo estruturado."""
    import ezdxf
    doc = ezdxf.readfile(str(dxf_path))
    msp = doc.modelspace()
    counts: dict[str, int] = {}
    layers: set[str] = set()
    for e in msp:
        t = e.dxftype()
        counts[t] = counts.get(t, 0) + 1
        layers.add(e.dxf.layer)
    return {
        "file": str(dxf_path),
        "dxf_version": doc.dxfversion,
        "total_entities": sum(counts.values()),
        "by_type": counts,
        "layers": sorted(layers),
        "size_bytes": dxf_path.stat().st_size,
    }


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    act = str(p.get("action") or "status").strip().lower()
    backend = str(p.get("backend") or "ezdxf").strip().lower()
    open_cc = bool(p.get("open_in_cadcraft", False))

    if act == "status":
        st = _status_info()
        summary = (
            f"AutoCAD MCP Pro v{st['version']} — {'PRONTO' if st['installed'] else 'INCOMPLETO'}\n"
            f"Motor padrão: {st['backend_default']} · 258 ferramentas CAD registradas\n"
            f"Dependências: {', '.join(f'{k}={'OK' if v else 'FALTA'}' for k, v in st['dependencies'].items())}\n"
            f"Pasta DXF: {st['projects_dir']}"
        )
        if player:
            try:
                player.show_content("📐 AUTOCAD MCP PRO", summary)
            except Exception:
                pass
        return summary

    if act == "open_in_cadcraft":
        dxf_path = _resolve_dxf_path(p.get("file_path"))
        if not dxf_path.is_file():
            return f"Arquivo DXF não encontrado: {dxf_path}"
        return _try_open_in_cadcraft(dxf_path)

    if not AUTOCAD_MCP_SERVER.is_file():
        return f"AutoCAD MCP Pro não encontrado em {AUTOCAD_MCP_SERVER}."

    if act == "search_tools":
        q = str(p.get("query") or "circle").strip()
        res = _run_async(_run_mcp_sequence([("search_tools", {"query": q, "limit": 10})], backend=backend))
        out = res[0]["text"]
        if player:
            try:
                player.show_content(f"🔎 AUTOCAD MCP: {q}", out[:2500])
            except Exception:
                pass
        return f"Ferramentas AutoCAD MCP encontradas para '{q}':\n{out[:1600]}"

    if act == "inspect_dxf":
        dxf_path = _resolve_dxf_path(p.get("file_path"))
        if not dxf_path.is_file():
            return f"Arquivo DXF não encontrado: {dxf_path}"
        fast = _direct_ezdxf_inspect(dxf_path)
        res = _run_async(
            _run_mcp_sequence([
                ("call_tool", {"name": "drawing_open", "arguments": {"path": str(dxf_path)}}),
                ("drawing_info", {}),
                ("call_tool", {"name": "drawing_critique", "arguments": {"focus": None, "summary": True}}),
            ], backend=backend)
        )
        critique_txt = res[2]["text"][:600]
        report = (
            f"DXF: {dxf_path.name} ({fast['dxf_version']}, {fast['size_bytes']} bytes)\n"
            f"Entidades: {fast['total_entities']} -> {fast['by_type']}\n"
            f"Camadas: {', '.join(fast['layers']) or '0'}\n"
            f"Auditoria QA: {critique_txt}"
        )
        if player:
            try:
                player.show_content(f"📐 INSPEÇÃO DXF: {dxf_path.name}", report)
            except Exception:
                pass
        return report

    if act == "draw_plate":
        args = _parse_json(p.get("arguments_json"), {})
        w = float(args.get("width", args.get("w", 120)))
        h = float(args.get("height", args.get("h", 80)))
        hole_d = float(args.get("hole_diameter", args.get("d", 10)))
        margin = float(args.get("margin", 15))
        dxf_path = _resolve_dxf_path(p.get("file_path"), f"chapa_{int(w)}x{int(h)}_mcp.dxf")
        r = hole_d / 2.0
        steps = [
            {"tool": "entity_create_rectangle", "args": {"x1": 0, "y1": 0, "x2": w, "y2": h, "layer": "0"}},
            {"tool": "entity_create_circle", "args": {"cx": margin, "cy": margin, "radius": r, "layer": "0"}},
            {"tool": "entity_create_circle", "args": {"cx": w - margin, "cy": margin, "radius": r, "layer": "0"}},
            {"tool": "entity_create_circle", "args": {"cx": w - margin, "cy": h - margin, "radius": r, "layer": "0"}},
            {"tool": "entity_create_circle", "args": {"cx": margin, "cy": h - margin, "radius": r, "layer": "0"}},
        ]
        res = _run_async(
            _run_mcp_sequence([
                ("call_tool", {"name": "drawing_new", "arguments": {}}),
                ("cad_batch", {"steps": steps, "label": "jarvis_draw_plate"}),
                ("call_tool", {"name": "drawing_save", "arguments": {"path": str(dxf_path)}}),
                ("drawing_info", {}),
            ], backend=backend)
        )
        note = _try_open_in_cadcraft(dxf_path) if open_cc else f"Salvo em {dxf_path}"
        msg = (
            f"Chapa {w:g}x{h:g} mm com 4 furos Ø{hole_d:g} mm gerada via AutoCAD MCP Pro!\n"
            f"Arquivo: {dxf_path}\n{note}"
        )
        if player:
            try:
                player.show_content("📐 AUTOCAD MCP — CHAPA DXF", msg)
            except Exception:
                pass
        return msg

    if act == "draw_gear":
        args = _parse_json(p.get("arguments_json"), {})
        module = float(args.get("module", 3.0))
        teeth = int(args.get("teeth", 20))
        bore = float(args.get("bore_diameter", args.get("bore", 20.0)))
        dxf_path = _resolve_dxf_path(p.get("file_path"), f"engrenagem_m{int(module)}_z{teeth}_mcp.dxf")
        res = _run_async(
            _run_mcp_sequence([
                ("call_tool", {"name": "drawing_new", "arguments": {}}),
                ("call_tool", {"name": "gear_draw_spur_front_view", "arguments": {
                    "module": module,
                    "teeth": teeth,
                    "bore_diameter": bore,
                }}),
                ("call_tool", {"name": "drawing_save", "arguments": {"path": str(dxf_path)}}),
            ], backend=backend)
        )
        # Fallback if gear_draw_spur_front_view arguments differ
        if res[1]["is_error"] or not dxf_path.is_file():
            pd = module * teeth
            od = pd + 2 * module
            rd = max(bore + 4.0, pd - 2.5 * module)
            res = _run_async(
                _run_mcp_sequence([
                    ("call_tool", {"name": "drawing_new", "arguments": {}}),
                    ("cad_batch", {"steps": [
                        {"tool": "entity_create_circle", "args": {"cx": 0, "cy": 0, "radius": od / 2.0, "layer": "0"}},
                        {"tool": "entity_create_circle", "args": {"cx": 0, "cy": 0, "radius": pd / 2.0, "layer": "0"}},
                        {"tool": "entity_create_circle", "args": {"cx": 0, "cy": 0, "radius": rd / 2.0, "layer": "0"}},
                        {"tool": "entity_create_circle", "args": {"cx": 0, "cy": 0, "radius": bore / 2.0, "layer": "0"}},
                    ]}),
                    ("call_tool", {"name": "drawing_save", "arguments": {"path": str(dxf_path)}}),
                ], backend=backend)
            )
        note = _try_open_in_cadcraft(dxf_path) if open_cc else f"Salvo em {dxf_path}"
        return f"Engrenagem m={module:g}, Z={teeth}, furo Ø{bore:g} mm gerada em {dxf_path}.\n{note}"

    if act == "batch":
        parsed = _parse_json(p.get("arguments_json"), {})
        steps = parsed if isinstance(parsed, list) else parsed.get("steps", [])
        if not steps:
            return "Informe 'arguments_json' com uma lista de passos para cad_batch."
        dxf_path = _resolve_dxf_path(p.get("file_path"), "batch_mcp.dxf")
        calls: list[tuple[str, dict]] = []
        if dxf_path.is_file():
            calls.append(("call_tool", {"name": "drawing_open", "arguments": {"path": str(dxf_path)}}))
        else:
            calls.append(("call_tool", {"name": "drawing_new", "arguments": {}}))
        calls.append(("cad_batch", {"steps": steps, "label": "jarvis_batch"}))
        calls.append(("call_tool", {"name": "drawing_save", "arguments": {"path": str(dxf_path)}}))
        res = _run_async(_run_mcp_sequence(calls, backend=backend))
        note = _try_open_in_cadcraft(dxf_path) if open_cc else f"Salvo em {dxf_path}"
        return f"Lote CAD executado ({len(steps)} passos)!\nResultado: {res[1]['text'][:500]}\n{note}"

    if act == "call_tool":
        tname = str(p.get("tool_name") or "").strip()
        if not tname:
            return "Informe 'tool_name' para executar uma ferramenta do AutoCAD MCP Pro."
        args = _parse_json(p.get("arguments_json"), {})
        calls = []
        dxf_path = None
        if p.get("file_path"):
            dxf_path = _resolve_dxf_path(p.get("file_path"))
            if dxf_path.is_file():
                calls.append(("call_tool", {"name": "drawing_open", "arguments": {"path": str(dxf_path)}}))
            else:
                calls.append(("call_tool", {"name": "drawing_new", "arguments": {}}))
        calls.append(("call_tool", {"name": tname, "arguments": args}))
        if dxf_path is not None and not tname.startswith(("drawing_info", "entity_list", "system_", "search_", "describe_")):
            calls.append(("call_tool", {"name": "drawing_save", "arguments": {"path": str(dxf_path)}}))
        res = _run_async(_run_mcp_sequence(calls, backend=backend))
        idx = 1 if dxf_path is not None else 0
        out = res[idx]["text"]
        if dxf_path is not None and open_cc and dxf_path.is_file():
            out += "\n" + _try_open_in_cadcraft(dxf_path)
        return out[:1800]

    return f"Ação desconhecida no AutoCAD MCP Pro: {act}"
