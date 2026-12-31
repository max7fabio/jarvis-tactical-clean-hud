r"""
SolidCraft 0.68.0 Engine Bridge for JARVIS Local
- Suporta modo LIVE conectado ao app desktop (solidcraft.exe --control 7878) E modo HEADLESS ultrarrápido
- Toolkit TypeScript 3D embutido (tube, coneBetween, torusAt, boxAt, sphereAt, spokedWheel, paint, safeJoin)
- Suporta peças mecânicas paramétricas de precisão (eixo escalonado com rosca 3D ISO real, engrenagem envolvente 3D,
  parafuso com rosca 3D, flange, chapa furada, caixa, bucha/cilindro, suporte em L) E montagens complexas 3D
  (bicicleta completa multi-peça, roda raiada com eixo, drone quadricóptero) + geração IA com auto-correção
- Enquadramento automático da câmera (view.home) no modo ao vivo e exportação STEP/STL/DXF/3MF/PNG
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import queue
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from jarvis_core import config as _jcfg


def _portable_dir(candidate: str, fallback_name: str) -> Path:
    cand = Path(candidate)
    return cand if cand.parent.is_dir() else (_jcfg.USER_DATA_DIR / "projects" / fallback_name)


SOLIDCRAFT_ROOT = Path(r"G:\Ollama Local\SolidCraft")
SOLIDCRAFT_PROJECTS = _portable_dir(r"G:\Ollama Local\SolidCraft_Projects", "SolidCraft_Projects")
CADCRAFT_PROJECTS = _portable_dir(r"G:\Ollama Local\CADCraft_Projects", "CADCraft_Projects")
ADDONS_DIR = SOLIDCRAFT_ROOT / "addons"
_env_ecc_sc = os.environ.get("JARVIS_ECC_SKILLS_DIR", "").strip()
ECC_SKILLS_DIR = (
    Path(_env_ecc_sc)
    if _env_ecc_sc
    else (
        Path(r"G:\Ollama Local\ECC_Curated\skills")
        if Path(r"G:\Ollama Local\ECC_Curated\skills").is_dir()
        else _jcfg.USER_DATA_DIR / "skills"
    )
)
SHOWCASE_ROVER_FILE = SOLIDCRAFT_PROJECTS / "Showcase_Rover" / "Rover-recorded.solidcraft"
SOLIDCRAFT_PROJECTS.mkdir(parents=True, exist_ok=True)
CADCRAFT_PROJECTS.mkdir(parents=True, exist_ok=True)
_CACHED_VERSION: str | None = None
_CACHED_TOOLKIT_LINES: int | None = None


def get_toolkit_line_count() -> int:
    """Line count of SOLIDCRAFT_TS_TOOLKIT for translating TS error line numbers to user code."""
    global _CACHED_TOOLKIT_LINES
    if _CACHED_TOOLKIT_LINES is None:
        _CACHED_TOOLKIT_LINES = SOLIDCRAFT_TS_TOOLKIT.count("\n") + 1
    return _CACHED_TOOLKIT_LINES


def _build_mcp_args(force_headless: bool = False, input_file: Path | None = None) -> tuple[list[str], int | None]:
    args = [
        "mcp",
        "--allow-path", str(SOLIDCRAFT_PROJECTS),
        "--allow-path", str(CADCRAFT_PROJECTS),
    ]
    if Path(r"G:\Ollama Local").is_dir():
        args.extend(["--allow-path", r"G:\Ollama Local"])
    plug_dir_local = Path(os.environ.get("LOCALAPPDATA", "")) / "SolidCraft" / "plugins"
    if plug_dir_local.is_dir():
        args.extend(["--allow-path", str(plug_dir_local)])
    plug_dir_roam = Path(os.environ.get("APPDATA", "")) / "SolidCraft" / "plugins"
    if plug_dir_roam.is_dir() and plug_dir_roam != plug_dir_local:
        args.extend(["--allow-path", str(plug_dir_roam)])
    live_port = None if force_headless else detect_live_port()
    if live_port and not input_file:
        args.extend(["--connect", f"127.0.0.1:{live_port}"])
        return args, live_port
    args.append("--headless")
    if input_file and input_file.is_file():
        args.extend(["--in", str(input_file)])
    return args, None


class _StdioMcpSession:
    """Direct JSON-RPC 2.0 stdio client for solidcraft-cli.exe (zero anyio/TaskGroup crashes)."""

    def __init__(self, force_headless: bool = False, input_file: Path | None = None, init_timeout: float = 20.0) -> None:
        self.force_headless = force_headless
        self.input_file = input_file
        self.init_timeout = init_timeout
        self.live_port: int | None = None
        self.proc: subprocess.Popen | None = None
        self._msg_q: "queue.Queue[Any]" = queue.Queue()
        self._stderr_lines: list[str] = []
        self._t_out: threading.Thread | None = None
        self._t_err: threading.Thread | None = None
        self._next_id = 2

    def _stderr_tail(self) -> str:
        return " | ".join(self._stderr_lines[-3:])

    def _send(self, obj: dict[str, Any]) -> None:
        if not self.proc or not self.proc.stdin:
            raise RuntimeError("solidcraft-cli stdin indisponível")
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def _wait_id(self, want_id: int, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + max(1.0, float(timeout))
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"solidcraft-cli timeout aguardando resposta id={want_id}")
            try:
                item = self._msg_q.get(timeout=rem)
            except queue.Empty as exc:
                raise TimeoutError(f"solidcraft-cli timeout aguardando resposta id={want_id}") from exc
            if isinstance(item, BaseException):
                tail = self._stderr_tail()
                raise RuntimeError(f"{item}" + (f" [stderr: {tail}]" if tail else ""))
            if isinstance(item, dict) and item.get("id") == want_id:
                return item

    def __enter__(self) -> "_StdioMcpSession":
        _, cli_exe = find_solidcraft_bins()
        if not cli_exe or not cli_exe.is_file():
            raise FileNotFoundError("solidcraft-cli.exe não encontrado em G:\\Ollama Local\\SolidCraft")
        args, live_port = _build_mcp_args(force_headless=self.force_headless, input_file=self.input_file)
        self.live_port = live_port
        self.proc = subprocess.Popen(
            [str(cli_exe), *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        def _read_stdout() -> None:
            try:
                assert self.proc is not None and self.proc.stdout is not None
                for line in self.proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        self._msg_q.put(json.loads(line))
                    except Exception:
                        continue
            finally:
                self._msg_q.put(EOFError("solidcraft-cli closed stdout"))

        def _read_stderr() -> None:
            try:
                assert self.proc is not None and self.proc.stderr is not None
                for line in self.proc.stderr:
                    s = line.strip()
                    if s and len(self._stderr_lines) < 40:
                        self._stderr_lines.append(s[:240])
            except Exception:
                pass

        self._t_out = threading.Thread(target=_read_stdout, daemon=True, name="sc-mcp-stdout")
        self._t_err = threading.Thread(target=_read_stderr, daemon=True, name="sc-mcp-stderr")
        self._t_out.start()
        self._t_err.start()

        try:
            self._send({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "jarvis-solidcraft", "version": "2.0"},
                },
            })
            self._wait_id(1, self.init_timeout)
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def call_tool(self, tool_name: str, arguments: dict[str, Any], timeout: float = 150.0) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        cmd_id = str(arguments.get("id") or "") if tool_name == "call_command" and isinstance(arguments, dict) else ""
        t0 = time.perf_counter()
        err_note = ""
        try:
            self._send({
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            })
            resp = self._wait_id(req_id, timeout)
            if resp.get("error"):
                err_obj = resp["error"]
                txt = json.dumps(err_obj, ensure_ascii=False) if isinstance(err_obj, (dict, list)) else str(err_obj)
                err_note = txt[:240]
                return {
                    "tool": tool_name,
                    "args": arguments,
                    "is_error": True,
                    "text": txt,
                    "json": err_obj if isinstance(err_obj, dict) else None,
                }
            res = resp.get("result") or {}
            content = res.get("content") or []
            txt = "\n".join(
                str(it.get("text")) for it in content if isinstance(it, dict) and it.get("text") is not None
            ).strip()
            parsed = None
            try:
                parsed = json.loads(txt)
            except Exception:
                pass
            is_err = bool(res.get("isError", False))
            if is_err:
                err_note = txt[:240]
            elif isinstance(parsed, dict) and parsed.get("error"):
                err_note = str(parsed.get("error"))[:240]
            return {
                "tool": tool_name,
                "args": arguments,
                "is_error": is_err,
                "text": txt,
                "json": parsed,
            }
        except Exception as exc:
            err_note = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            try:
                from jarvis_core import cad_telemetry
                cad_telemetry.record_mcp_call(
                    tool=tool_name,
                    command_id=cmd_id,
                    duration_ms=dt_ms,
                    ok=(err_note == ""),
                    error=err_note,
                    live_port=self.live_port,
                    stderr=self._stderr_tail() if err_note else "",
                )
            except Exception:
                pass

    def __exit__(self, _exc_type, _exc, _tb) -> bool:
        proc = self.proc
        if proc is not None:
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
            for pipe in (proc.stdout, proc.stderr):
                try:
                    if pipe:
                        pipe.close()
                except Exception:
                    pass
        if self._t_out is not None:
            self._t_out.join(timeout=1.0)
        if self._t_err is not None:
            self._t_err.join(timeout=1.0)
        self.proc = None
        return False

LAST_STATE_FILE = SOLIDCRAFT_PROJECTS / "_last_solidcraft.json"
DEFAULT_CONTROL_PORT = 7878

_ISO_METRIC_SIZES = [3, 4, 5, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 42, 48, 56, 64]

# ── Reusable SolidCraft 0.68.0 TypeScript 3D Geometry Toolkit ────────────────
SOLIDCRAFT_TS_TOOLKIT = r"""
// === SOLIDCRAFT 3D GEOMETRY TOOLKIT (JARVIS ENGINE) ===
let _SC_LIVE_AUTO_FRAME = false;
let _scLiveSolidCount = 0;
function liveFrame(hideSketches = false) {
  if (hideSketches) {
    try { cmd("browser.visibility", { visible: false, folder: "sketches" }); } catch (_e) {}
  }
  try { cmd("view.home", {}); } catch (_e) {}
}
function _maybeLiveFrame() {
  if (!_SC_LIVE_AUTO_FRAME) return;
  _scLiveSolidCount += 1;
  if (_scLiveSolidCount === 1 || _scLiveSolidCount === 3 || _scLiveSolidCount === 6 || _scLiveSolidCount % 8 === 0) {
    liveFrame(false);
  }
}
function _dist(a: number[], b: number[]): number {
  const dx = b[0] - a[0], dy = b[1] - a[1], dz = b[2] - a[2];
  return Math.sqrt(dx * dx + dy * dy + dz * dz);
}
function tube(a: number[], b: number[], diameter: number, body_name: string, op = "new", target?: string) {
  const dx = b[0] - a[0], dy = b[1] - a[1], dz = b[2] - a[2];
  const h = Math.sqrt(dx * dx + dy * dy + dz * dz);
  if (h < 0.05) return null;
  const p: any = { diameter, height: h, base: a, axis: [dx, dy, dz], operation: op, body_name };
  if (target && op !== "new") p.targets = [target];
  const _r = cmd("solid.cylinder", p);
  if (op === "new") _maybeLiveFrame();
  return _r;
}
function coneBetween(a: number[], b: number[], d1: number, d2: number, body_name: string, op = "new", target?: string) {
  const dx = b[0] - a[0], dy = b[1] - a[1], dz = b[2] - a[2];
  const h = Math.sqrt(dx * dx + dy * dy + dz * dz);
  if (h < 0.05) return null;
  const p: any = { diameter: d1, top_diameter: d2, height: h, base: a, axis: [dx, dy, dz], operation: op, body_name };
  if (target && op !== "new") p.targets = [target];
  const _r = cmd("solid.cone", p);
  if (op === "new") _maybeLiveFrame();
  return _r;
}
function cylAt(base: number[], axis: any, diameter: number, height: number, body_name: string, op = "new", target?: string) {
  const p: any = { diameter, height, base, axis, operation: op, body_name };
  if (target && op !== "new") p.targets = [target];
  const _r = cmd("solid.cylinder", p);
  if (op === "new") _maybeLiveFrame();
  return _r;
}
function boxAt(center: number[], length: number, width: number, height: number, body_name: string, op = "new", target?: string) {
  const p: any = { length, width, height, center, operation: op, body_name };
  if (target && op !== "new") p.targets = [target];
  const _r = cmd("solid.box", p);
  if (op === "new") _maybeLiveFrame();
  return _r;
}
function sphereAt(center: number[], diameter: number, body_name: string, op = "new", target?: string) {
  const p: any = { diameter, center, operation: op, body_name };
  if (target && op !== "new") p.targets = [target];
  const _r = cmd("solid.sphere", p);
  if (op === "new") _maybeLiveFrame();
  return _r;
}
function torusAt(center: number[], major: number, minor: number, axis: string, body_name: string) {
  const r = cmd("solid.torus", { major, minor, center, operation: "new", body_name });
  const ax = (axis || "Z").toUpperCase();
  if (ax === "Y") {
    cmd("solid.move", { bodies: [body_name], axis: [1, 0, 0], angle: 90, origin: center });
  } else if (ax === "X") {
    cmd("solid.move", { bodies: [body_name], axis: [0, 1, 0], angle: 90, origin: center });
  }
  _maybeLiveFrame();
  return r;
}
let _paintBatchActive = false;
let _paintQueue: Record<string, { bodies: string[]; color: string; metallic: number; roughness: number; opacity: number }> = {};
function paintBatchStart() {
  _paintBatchActive = true;
  _paintQueue = {};
}
function paintBatchFlush() {
  _paintBatchActive = false;
  const q = _paintQueue;
  _paintQueue = {};
  for (const k of Object.keys(q)) {
    const e = q[k];
    paint(e.bodies, e.color, e.metallic, e.roughness, e.opacity);
  }
}
function paint(bodies: string[], color: string, metallic = 0.2, roughness = 0.45, opacity = 1.0) {
  if (!bodies || !bodies.length) return;
  if (_paintBatchActive) {
    const key = `${color}|${metallic.toFixed(3)}|${roughness.toFixed(3)}|${opacity.toFixed(3)}`;
    if (!_paintQueue[key]) _paintQueue[key] = { bodies: [], color, metallic, roughness, opacity };
    for (const b of bodies) _paintQueue[key].bodies.push(b);
    return;
  }
  try {
    if (opacity < 0.999) {
      const op = Math.max(0.05, Math.min(0.99, opacity));
      cmd("appearance.assign", { bodies, color, opacity: op });
    } else {
      const m = Math.max(0.0, Math.min(1.0, metallic));
      const r = Math.max(0.05, Math.min(1.0, roughness));
      cmd("appearance.assign", { bodies, color, pbr: { metallic: m, roughness: r, dielectric_ior: 1.5 } });
    }
  } catch (_e) {
    try {
      cmd("appearance.assign", { bodies, color });
    } catch (_e2) {}
  }
}
function safeJoin(target: string, tools: string[]) {
  for (const t of tools) {
    try {
      cmd("solid.combine", { target, tools: [t], operation: "join" });
    } catch (_e) {}
  }
}
function hollowTube(
  a: number[], b: number[],
  outerDiam: number, wall: number,
  body_name: string
) {
  const dx = b[0] - a[0], dy = b[1] - a[1], dz = b[2] - a[2];
  const h = Math.sqrt(dx * dx + dy * dy + dz * dz);
  if (h < 0.1) return null;
  const effWall = Math.max(0.4, Math.min(wall, outerDiam * 0.45));
  const innerDiam = Math.max(0.8, outerDiam - 2 * effWall);
  const ux = dx / h, uy = dy / h, uz = dz / h;
  // Fast zero-boolean concentric 2-circle sketch extrude for axis-aligned X/Y/Z tubes!
  let plane: any = null;
  let dist = h;
  if (Math.abs(uy) < 1e-6 && Math.abs(uz) < 1e-6) {
    plane = { origin: [Math.min(a[0], b[0]), a[1], a[2]], x_dir: [0, 1, 0], y_dir: [0, 0, 1] };
    dist = Math.abs(dx);
  } else if (Math.abs(ux) < 1e-6 && Math.abs(uy) < 1e-6) {
    plane = { origin: [a[0], a[1], Math.min(a[2], b[2])], x_dir: [1, 0, 0], y_dir: [0, 1, 0] };
    dist = Math.abs(dz);
  } else if (Math.abs(ux) < 1e-6 && Math.abs(uz) < 1e-6) {
    plane = { origin: [a[0], Math.max(a[1], b[1]), a[2]], x_dir: [1, 0, 0], y_dir: [0, 0, 1] };
    dist = Math.abs(dy);
  }
  if (plane) {
    const sk = cmd("sketch.create", { plane, name: `Sk_${body_name}` });
    const sN = (sk && (sk.sketch || sk.name)) || `Sk_${body_name}`;
    cmd("sketch.circle.center", { sketch: sN, center: [0, 0], radius: outerDiam / 2 });
    cmd("sketch.circle.center", { sketch: sN, center: [0, 0], radius: innerDiam / 2 });
    cmd("sketch.finish", {});
    return cmd("solid.extrude", { sketch: sN, distance: dist, operation: "new", body_name });
  }
  const ext = 0.6;
  const boreBase = [a[0] - ux * ext, a[1] - uy * ext, a[2] - uz * ext];
  const boreH = h + 2 * ext;
  const boreName = `__bore_${body_name}`;
  const res = tube(a, b, outerDiam, body_name);
  cmd("solid.cylinder", { diameter: innerDiam, height: boreH, base: boreBase, axis: [ux, uy, uz], operation: "new", body_name: boreName });
  try {
    cmd("solid.combine", { target: body_name, tools: [boreName], operation: "cut", keep_tools: false });
  } catch (_e) {
    try { cmd("solid.remove", { bodies: [boreName] }); } catch (_e2) {}
  }
  return res;
}
function hollowRectTube(
  center: number[],
  length: number, width: number, height: number,
  wall: number, openAxis: string,
  body_name: string
) {
  const ax = (openAxis || "Z").toUpperCase();
  const minSpan = ax === "X" ? Math.min(width, height) : (ax === "Y" ? Math.min(length, height) : Math.min(length, width));
  const effWall = Math.max(0.4, Math.min(wall, minSpan * 0.45));
  const ext = 1.0;
  const inL = ax === "X" ? length + ext : Math.max(0.8, length - 2 * effWall);
  const inW = ax === "Y" ? width + ext : Math.max(0.8, width - 2 * effWall);
  const inH = ax === "Z" ? height + ext : Math.max(0.8, height - 2 * effWall);
  const boreName = `__rbore_${body_name}`;
  const res = boxAt(center, length, width, height, body_name);
  boxAt(center, inL, inW, inH, boreName);
  try {
    cmd("solid.combine", { target: body_name, tools: [boreName], operation: "cut", keep_tools: false });
  } catch (_e) {
    try { cmd("solid.remove", { bodies: [boreName] }); } catch (_e2) {}
  }
  return res;
}
function copeTube(targetBody: string, cutterBodies: string[], clearance = 0) {
  for (const c of cutterBodies) {
    if (!c || c === targetBody) continue;
    try {
      const p: any = { target: targetBody, tools: [c], operation: "cut", keep_tools: true };
      if (clearance > 0) p.offset = clearance;
      cmd("solid.combine", p);
    } catch (_e) {}
  }
}
function miterTrim(body: string, planes: Array<{ origin: number[]; normal: number[] }>) {
  // Exact 45-degree (or arbitrary angle) miter cut using solid.split_body.
  // NEVER pass trim_piece.at inside a hollow tube cavity (SolidCraft would fail to locate the shell).
  if (!planes || !planes.length) return null;
  return cmd("solid.split_body", {
    body,
    trim_planes: planes,
    trim_piece: { sides: planes.map(() => true) },
  });
}
function miterRectFrame(
  cx: number, cy: number, cz: number,
  outerL: number, outerW: number,
  tubeW: number, tubeH: number, wall: number,
  prefix = "Quadro"
) {
  // Builds a closed rectangular hollow metalon frame with exact 45-degree mitered corners.
  // Outer bbox is EXACTLY [cx-outerL/2..cx+outerL/2, cy-outerW/2..cy+outerW/2, cz..cz+tubeH], 0 clashes!
  const x0 = cx - outerL / 2, x1 = cx + outerL / 2;
  const y0 = cy - outerW / 2, y1 = cy + outerW / 2;
  const zc = cz + tubeH / 2;
  const nTras = `${prefix}_Long_Tras`;
  const nFrente = `${prefix}_Long_Frente`;
  const nEsq = `${prefix}_Trav_Esq`;
  const nDir = `${prefix}_Trav_Dir`;

  hollowRectTube([cx, y0 + tubeW / 2, zc], outerL, tubeW, tubeH, wall, "X", nTras);
  hollowRectTube([cx, y1 - tubeW / 2, zc], outerL, tubeW, tubeH, wall, "X", nFrente);
  hollowRectTube([x0 + tubeW / 2, cy, zc], tubeW, outerW, tubeH, wall, "Y", nEsq);
  hollowRectTube([x1 - tubeW / 2, cy, zc], tubeW, outerW, tubeH, wall, "Y", nDir);

  miterTrim(nTras, [
    { origin: [x0, y0, zc], normal: [1, -1, 0] },
    { origin: [x1, y0, zc], normal: [-1, -1, 0] },
  ]);
  miterTrim(nFrente, [
    { origin: [x0, y1, zc], normal: [1, 1, 0] },
    { origin: [x1, y1, zc], normal: [-1, 1, 0] },
  ]);
  miterTrim(nEsq, [
    { origin: [x0, y0, zc], normal: [-1, 1, 0] },
    { origin: [x0, y1, zc], normal: [-1, -1, 0] },
  ]);
  miterTrim(nDir, [
    { origin: [x1, y0, zc], normal: [1, 1, 0] },
    { origin: [x1, y1, zc], normal: [1, -1, 0] },
  ]);
  const names = [nTras, nFrente, nEsq, nDir];
  paint(names, "#2F3640", 0.78, 0.36);
  return names;
}
function miterTubeTable(
  outerL: number, outerW: number, height: number,
  tubeSize: number, wall: number,
  addTop = false, topThick = 25,
  prefix = "Mesa"
) {
  // Complete welded-style metalon table: 45-degree mitered top frame + 4 hollow legs sitting cleanly below frame.
  const frameZ = Math.max(tubeSize, height - tubeSize);
  const frameNames = miterRectFrame(0, 0, frameZ, outerL, outerW, tubeSize, tubeSize, wall, `${prefix}_Quadro`);
  const legH = frameZ;
  const lx = outerL / 2 - tubeSize / 2;
  const ly = outerW / 2 - tubeSize / 2;
  const legs = [
    [`${prefix}_Pe_TE`, -lx, -ly],
    [`${prefix}_Pe_TD`,  lx, -ly],
    [`${prefix}_Pe_FE`, -lx,  ly],
    [`${prefix}_Pe_FD`,  lx,  ly],
  ];
  const legNames: string[] = [];
  if (legH >= 10) {
    for (const [nm, x, y] of legs) {
      hollowRectTube([x, y, legH / 2], tubeSize, tubeSize, legH, wall, "Z", nm as string);
      legNames.push(nm as string);
    }
    paint(legNames, "#2F3640", 0.78, 0.36);
  }
  const topNames: string[] = [];
  if (addTop && topThick > 0) {
    const tn = `${prefix}_Tampo`;
    boxAt([0, 0, height + topThick / 2], outerL, outerW, topThick, tn);
    paint([tn], "#8B5A2B", 0.08, 0.62);
    topNames.push(tn);
  }
  return [...frameNames, ...legNames, ...topNames];
}
function spokedWheel(
  cx: number, cy: number, cz: number,
  outerR: number, tireR: number, hubW: number,
  spokeCount: number, prefix: string, addRotor = true
) {
  const majorTire = outerR - tireR;
  const rimMinor = Math.max(5, tireR * 0.34);
  const majorRim = majorTire - tireR * 0.72;
  torusAt([cx, cy, cz], majorTire, tireR, "Y", `${prefix}_Pneu`);
  paint([`${prefix}_Pneu`], "#1B1E24", 0.05, 0.88);

  torusAt([cx, cy, cz], majorRim, rimMinor, "Y", `${prefix}_Aro`);
  paint([`${prefix}_Aro`], "#D4DCE6", 0.85, 0.25);

  const hubD = Math.max(28, outerR * 0.11);
  const flangeD = hubD * 1.58;
  const axleD = Math.max(12, outerR * 0.042);
  const axleW = hubW + 44;

  cylAt([cx, cy - hubW / 2, cz], "Y", hubD, hubW, `${prefix}_Cubo`);
  cylAt([cx, cy - hubW * 0.34, cz], "Y", flangeD, 6, `${prefix}_FlangeE`, "join", `${prefix}_Cubo`);
  cylAt([cx, cy + hubW * 0.34 - 6, cz], "Y", flangeD, 6, `${prefix}_FlangeD`, "join", `${prefix}_Cubo`);
  paint([`${prefix}_Cubo`], "#A8B3C0", 0.85, 0.28);

  cylAt([cx, cy - axleW / 2, cz], "Y", axleD, axleW, `${prefix}_Eixo`);
  cylAt([cx, cy - axleW / 2 - 4, cz], "Y", axleD * 1.65, 10, `${prefix}_PorcaE`, "join", `${prefix}_Eixo`);
  cylAt([cx, cy + axleW / 2 - 6, cz], "Y", axleD * 1.65, 10, `${prefix}_PorcaD`, "join", `${prefix}_Eixo`);
  paint([`${prefix}_Eixo`], "#475260", 0.9, 0.3);

  if (addRotor) {
    const rotorD = Math.round(outerR * 0.48);
    cylAt([cx, cy - hubW * 0.43, cz], "Y", rotorD, 3.2, `${prefix}_DiscoFreio`);
    paint([`${prefix}_DiscoFreio`], "#B9C4D0", 0.92, 0.22);
  }

  const spokeNames: string[] = [];
  const spokeR0 = flangeD * 0.42;
  const spokeR1 = majorRim - rimMinor * 0.4;
  for (let i = 0; i < spokeCount; i++) {
    const ang = (2 * Math.PI * i) / spokeCount;
    const side = (i % 2 === 0 ? -1 : 1) * (hubW * 0.31);
    const p0 = [cx + spokeR0 * Math.cos(ang), cy + side, cz + spokeR0 * Math.sin(ang)];
    const p1 = [cx + spokeR1 * Math.cos(ang), cy, cz + spokeR1 * Math.sin(ang)];
    const sName = `${prefix}_Raio_${i + 1}`;
    tube(p0, p1, Math.max(2.6, outerR * 0.0095), sName);
    spokeNames.push(sName);
  }
  paint(spokeNames, "#DCE4EE", 0.9, 0.22);
}

// === METALCRAFT NATIVE STRUCTURAL / SHEET-METAL / WELD HELPERS (SolidCraft 0.72.0) ===
// IMPORTANT: Always use upright plane { origin:[0,y,0], x_dir:[1,0,0], y_dir:[0,0,1] } instead of "XZ" (which flips +Y -> -Z)!
function uprightXZ(y = 0) {
  return { origin: [0, y, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] };
}
function pickFace(body: string, nrm: number[], near?: number[]) {
  const res = cmd("model.faces", { body });
  const faces = (res && res.faces) || [];
  let best: any = null, bestScore = -1e12;
  for (const f of faces) {
    if (f.surface_type !== "plane" || !f.plane_normal) continue;
    const dot = f.plane_normal[0]*nrm[0] + f.plane_normal[1]*nrm[1] + f.plane_normal[2]*nrm[2];
    if (dot < 0.90) continue;
    let score = dot * 1000 + (f.area || 0) * 0.001;
    if (near && f.centroid) {
      const d = Math.hypot(f.centroid[0]-near[0], f.centroid[1]-near[1], f.centroid[2]-near[2]);
      score -= d * 2.5;
    }
    if (score > bestScore) { bestScore = score; best = f; }
  }
  return best ? { body, face: best.point, index: best.index, name: best.name } : null;
}
function pickEdgeNear(body: string, nearPt: number[], tol = 35) {
  const res = cmd("model.edges", { body });
  const edges = (res && res.edges) || [];
  let best: any = null, bestD = tol;
  for (const e of edges) {
    if (!e.mid) continue;
    const d = Math.hypot(e.mid[0]-nearPt[0], e.mid[1]-nearPt[1], e.mid[2]-nearPt[2]);
    if (d <= bestD) { bestD = d; best = e; }
  }
  return best ? { body, edge: best.mid, index: best.index, name: best.name } : null;
}
function structFrame(
  plane: any,
  polylines: Array<{ pts: number[][]; closed?: boolean }>,
  profile: any,
  corner = "mitre",
  anchor = "center",
  skName = "SkStruct"
) {
  const sk = cmd("sketch.create", { plane, name: skName });
  const sName = (sk && (sk.sketch || sk.name)) || skName;
  for (const pl of polylines) {
    cmd("sketch.line", { sketch: sName, points: pl.pts, closed: !!pl.closed });
  }
  cmd("sketch.finish", {});
  return cmd("frame.member", { sketch: sName, profile, corner, anchor });
}
function trimAngle(body: string, originPt: number[], normalVec: number[], end = "auto") {
  return cmd("frame.trim", {
    members: [body],
    end,
    to: [{ plane: { origin: originPt, normal: normalVec } }],
  });
}
function addGusset(bodyA: string, nrmA: number[], bodyB: string, nrmB: number[], leg1: number, leg2: number, thick = 8, clip = 12, bodyName?: string, nearA?: number[], nearB?: number[]) {
  const fa = pickFace(bodyA, nrmA, nearA);
  const fb = pickFace(bodyB, nrmB, nearB);
  if (!fa || !fb) return null;
  const p: any = {
    supports: [{ body: fa.body, face: fa.face, index: fa.index }, { body: fb.body, face: fb.face, index: fb.index }],
    leg1, leg2, thickness: thick, clip,
  };
  if (bodyName) p.body_name = bodyName;
  return cmd("frame.gusset", p);
}
function addBasePlate(body: string, nrm: number[], w: number, h: number, thick = 10, holeD = 11, pitchX?: number, pitchY?: number, bodyName?: string, near?: number[]) {
  const fp = pickFace(body, nrm, near);
  if (!fp) return null;
  const p: any = {
    body: fp.body, face: fp.face, index: fp.index,
    shape: "rectangle", width: w, height: h, thickness: thick,
    holes: { pattern: "rectangle", diameter: holeD, pitch_x: pitchX || Math.max(20, w - 40), pitch_y: pitchY || Math.max(20, h - 40) },
  };
  if (bodyName) p.body_name = bodyName;
  return cmd("frame.plate", p);
}
function addEndCap(body: string, nrm: number[], thick = 4, bodyName?: string, near?: number[]) {
  const fp = pickFace(body, nrm, near);
  if (!fp) return null;
  const p: any = { faces: [{ body: fp.body, face: fp.face, index: fp.index }], thickness: thick, chamfer: 0 };
  if (bodyName) p.body_name = bodyName;
  return cmd("frame.end_cap", p);
}
function addFilletWeld(body: string, nearPt: number[], legMm = 6, process = "135", bothSides = true, tol = 45) {
  const ep = pickEdgeNear(body, nearPt, tol);
  if (!ep) return null;
  return cmd("weld.create", {
    weld_type: "fillet",
    size: { z: legMm },
    process,
    both_sides: bothSides,
    picks: { line: [{ body: ep.body, edge: ep.edge, index: ep.index }] },
  });
}
function sheetBaseAndFlanges(
  ruleName: string, thick: number, lenX: number, widY: number, defaultH: number,
  edgesSpec: Array<{ point: number[]; angle: string; height?: number }>,
  bodyName = "ChapaBase", kFactor = 0.44, bendRadius?: number
) {
  cmd("sheet.manage_rules", { name: ruleName, thickness: thick, k_factor: kFactor, bend_radius: bendRadius || thick, active: true });
  const sk = cmd("sketch.create", { plane: { origin: [0,0,0], x_dir: [1,0,0], y_dir: [0,1,0] }, name: `Sk_${bodyName}` });
  const sName = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  const hx = lenX / 2, hy = widY / 2;
  cmd("sketch.line", { sketch: sName, points: [[-hx, -hy], [hx, -hy], [hx, hy], [-hx, hy]], closed: true });
  cmd("sketch.finish", {});
  cmd("sheet.flange", { type: "base", sketch: sName, rule: ruleName, body_name: bodyName });
  if (edgesSpec && edgesSpec.length) {
    cmd("sheet.flange", {
      type: "edge", body: bodyName, height: defaultH,
      edges: edgesSpec.map((e) => ({ point: e.point, angle: e.angle, height: e.height || defaultH })),
    });
  }
  return bodyName;
}
function sheetContourProfile(ruleName: string, thick: number, pts2d: number[][], dist: number, bodyName = "PerfilChapa", flip = false, kFactor = 0.44, bendRadius?: number) {
  cmd("sheet.manage_rules", { name: ruleName, thickness: thick, k_factor: kFactor, bend_radius: bendRadius || thick, active: true });
  const sk = cmd("sketch.create", { plane: uprightXZ(0), name: `Sk_${bodyName}` });
  const sName = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  const lRes = cmd("sketch.line", { sketch: sName, points: pts2d, closed: false });
  const curves = (lRes && (lRes.curves || lRes.lines)) || pts2d.slice(0, -1).map((_: any, i: number) => `l${i + 1}`);
  cmd("sketch.finish", {});
  cmd("sheet.flange", { type: "contour", sketch: sName, curves, distance: dist, rule: ruleName, flip, body_name: bodyName });
  return bodyName;
}
function metalChair(
  cx: number, cy: number, rotDeg = 0,
  seatW = 420, seatD = 420, seatH = 450, backH = 880,
  prefix = "Cadeira", tubeD = 25, wall = 1.8, profileKind = "round_tube"
) {
  // Complete 0-clash welded tubular steel chair:
  // Rear inverted-U backrest built with native frame.member (corner: "mitre") for EXACT 45-degree miter cuts at both top corners!
  // Orientation: rotDeg = 0 places backrest at +Y facing -Y; rotDeg = 180 places backrest at -Y facing +Y.
  const hw = seatW / 2 - tubeD / 2;
  const hd = seatD / 2 - tubeD / 2;
  const r = tubeD / 2;
  const seatThick = 20;
  const frameZ = seatH - seatThick - r;
  const zBackTop = backH - r;
  const zBackLow = seatH + (backH - seatH) * 0.34;
  const spindleD = 18;
  const spindleR = spindleD / 2;
  const prof = profileKind === "rect_tube"
    ? { kind: "rect_tube", width: tubeD, height: tubeD, wall }
    : { kind: "round_tube", diameter: tubeD, wall };
  const spProf = profileKind === "rect_tube"
    ? { kind: "rect_tube", width: spindleD, height: spindleD, wall: 1.5 }
    : { kind: "round_tube", diameter: spindleD, wall: 1.5 };

  // 1) Rear backrest inverted-U with EXACT 45-degree miter cuts at both top corners
  const skB = cmd("sketch.create", { plane: uprightXZ(hd), name: `Sk_${prefix}_Back` });
  const snB = (skB && (skB.sketch || skB.name)) || `Sk_${prefix}_Back`;
  cmd("sketch.line", { sketch: snB, points: [[-hw, 0], [-hw, zBackTop], [hw, zBackTop], [hw, 0]], closed: false });
  cmd("sketch.finish", {});
  cmd("frame.member", {
    sketch: snB,
    profile: prof,
    corner: "mitre",
    anchor: "center",
    names: { l1: `${prefix}_Pe_TE`, l2: `${prefix}_Encosto_Sup`, l3: `${prefix}_Pe_TD` },
  });

  // 2) Lower horizontal backrest rail + 3 vertical spindles sitting flush (0 gap, 0 clash)
  const skS = cmd("sketch.create", { plane: uprightXZ(hd), name: `Sk_${prefix}_Spindles` });
  const snS = (skS && (skS.sketch || skS.name)) || `Sk_${prefix}_Spindles`;
  cmd("sketch.line", { sketch: snS, points: [[-hw + r, zBackLow], [hw - r, zBackLow]] });
  for (const sx of [-hw * 0.48, 0, hw * 0.48]) {
    cmd("sketch.line", { sketch: snS, points: [[sx, zBackLow + spindleR], [sx, zBackTop - r]] });
  }
  cmd("sketch.finish", {});
  cmd("frame.member", {
    sketch: snS,
    profile: spProf,
    corner: "none",
    anchor: "center",
    names: { l1: `${prefix}_Encosto_Inf`, l2: `${prefix}_Vert_1`, l3: `${prefix}_Vert_2`, l4: `${prefix}_Vert_3` },
  });

  // 3) Front 2 legs (hollow)
  const skF = cmd("sketch.create", { plane: uprightXZ(-hd), name: `Sk_${prefix}_Front` });
  const snF = (skF && (skF.sketch || skF.name)) || `Sk_${prefix}_Front`;
  cmd("sketch.line", { sketch: snF, points: [[-hw, 0], [-hw, seatH - seatThick]] });
  cmd("sketch.line", { sketch: snF, points: [[ hw, 0], [ hw, seatH - seatThick]] });
  cmd("sketch.finish", {});
  cmd("frame.member", {
    sketch: snF,
    profile: prof,
    corner: "none",
    anchor: "center",
    names: { l1: `${prefix}_Pe_FE`, l2: `${prefix}_Pe_FD` },
  });

  // 4) Under-seat perimeter rails stopping cleanly on leg outer faces
  const skR = cmd("sketch.create", { plane: { origin: [0, 0, frameZ], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: `Sk_${prefix}_Rails` });
  const snR = (skR && (skR.sketch || skR.name)) || `Sk_${prefix}_Rails`;
  cmd("sketch.line", { sketch: snR, points: [[-hw + r, -hd], [hw - r, -hd]] });
  cmd("sketch.line", { sketch: snR, points: [[-hw + r,  hd], [hw - r,  hd]] });
  cmd("sketch.line", { sketch: snR, points: [[-hw, -hd + r], [-hw, hd - r]] });
  cmd("sketch.line", { sketch: snR, points: [[ hw, -hd + r], [ hw, hd - r]] });
  cmd("sketch.finish", {});
  cmd("frame.member", {
    sketch: snR,
    profile: prof,
    corner: "none",
    anchor: "center",
    names: { l1: `${prefix}_Trav_F`, l2: `${prefix}_Trav_T`, l3: `${prefix}_Trav_E`, l4: `${prefix}_Trav_D` },
  });

  // 5) Seat panel sitting cleanly on top of front legs & rails (clear of rear uprights)
  boxAt([0, -r - 1, seatH - seatThick / 2], seatW, seatD - tubeD - 2, seatThick, `${prefix}_Assento`);

  const steel = [
    `${prefix}_Pe_TE`, `${prefix}_Encosto_Sup`, `${prefix}_Pe_TD`,
    `${prefix}_Encosto_Inf`, `${prefix}_Vert_1`, `${prefix}_Vert_2`, `${prefix}_Vert_3`,
    `${prefix}_Pe_FE`, `${prefix}_Pe_FD`,
    `${prefix}_Trav_F`, `${prefix}_Trav_T`, `${prefix}_Trav_E`, `${prefix}_Trav_D`,
  ];
  const all = [...steel, `${prefix}_Assento`];
  paint(steel, "#475569", 0.78, 0.36);
  paint([`${prefix}_Assento`], "#8D6E63", 0.06, 0.72);

  if (Math.abs(rotDeg) > 0.01) {
    cmd("solid.move", { bodies: all, axis: [0, 0, 1], angle: rotDeg, origin: [0, 0, 0] });
  }
  if (Math.abs(cx) > 0.01 || Math.abs(cy) > 0.01) {
    cmd("solid.move", { bodies: all, translate: [cx, cy, 0] });
  }
  return all;
}
function tableWithChairs(
  tableL = 1600, tableW = 900, tableH = 750,
  tubeSize = 50, wall = 2, topThick = 20,
  chairCount = 4, chairProfile = "round_tube", prefix = "Conjunto"
) {
  const created: string[] = [
    ...miterTubeTable(tableL, tableW, tableH, tubeSize, wall, true, topThick, `${prefix}_Mesa`),
  ];
  const xs = chairCount === 2
    ? [0]
    : chairCount === 6
      ? [-tableL * 0.31, 0, tableL * 0.31]
      : [-tableL * 0.24, tableL * 0.24];
  const cy = tableW / 2 + 270;
  xs.forEach((cx, i) => {
    created.push(...metalChair(cx,  cy,   0, 420, 420, 450, 880, `${prefix}_Cad_P${i + 1}`, 25, 1.8, chairProfile));
    created.push(...metalChair(cx, -cy, 180, 420, 420, 450, 880, `${prefix}_Cad_N${i + 1}`, 25, 1.8, chairProfile));
  });
  return created;
}

// === SURGICAL EDIT, MULTI-AXIS HOLES, SURFACE, SHEET METAL & GROUPS TOOLKIT (SolidCraft 0.72.1) ===
function _vnorm(v: number[]): number[] {
  const m = Math.hypot(v[0], v[1], v[2]);
  return m > 1e-9 ? [v[0] / m, v[1] / m, v[2] / m] : [0, 0, 1];
}
function _vcross(a: number[], b: number[]): number[] {
  return [a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0]];
}
function _orthoBasis(nrm: number[]): { n: number[]; u: number[]; v: number[] } {
  const n = _vnorm(nrm);
  const ref = Math.abs(n[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
  const u = _vnorm(_vcross(ref, n));
  const v = _vnorm(_vcross(n, u));
  return { n, u, v };
}
function _projectPtOnPlane(pt: number[], planePt: number[], n: number[]): number[] {
  const d = (pt[0] - planePt[0])*n[0] + (pt[1] - planePt[1])*n[1] + (pt[2] - planePt[2])*n[2];
  return [pt[0] - d*n[0], pt[1] - d*n[1], pt[2] - d*n[2]];
}
function getBodyInfo(bodyName: string) {
  const m = cmd("inspect.measure", { bodies: [bodyName] });
  const list = (m && m.bodies) || (m && m.bbox ? [m] : []);
  const b = list.find((x: any) => x.name === bodyName) || list[0];
  if (!b || !b.bbox) return null;
  const mn = b.bbox.min, mx = b.bbox.max;
  return {
    name: b.name,
    min: mn,
    max: mx,
    size: [mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]],
    center: [(mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2, (mn[2] + mx[2]) / 2],
    volume: b.volume_mm3,
    closed: b.closed,
  };
}
function holeOnFace(
  body: string, faceNormal: number[],
  offsetU: number, offsetV: number,
  diameter: number, depth = 0, nearPt?: number[]
) {
  // Multi-axis hole guaranteed to land on planar faces in ANY orientation (horizontal Z or vertical X/Y)!
  const f = pickFace(body, faceNormal, nearPt);
  if (!f) throw new Error(`holeOnFace: nenhuma face planar com normal [${faceNormal.join(",")}] encontrada em '${body}'.`);
  const mf = cmd("model.faces", { body });
  const fObj = ((mf && mf.faces) || []).find((x: any) => x.index === f.index) || {};
  const n = _vnorm(fObj.plane_normal || faceNormal);
  const anchor = nearPt ? _projectPtOnPlane(nearPt, fObj.point || f.face, n) : (fObj.centroid || fObj.point || f.face);
  const basis = _orthoBasis(n);
  const pos = [
    anchor[0] + basis.u[0]*offsetU + basis.v[0]*offsetV,
    anchor[1] + basis.u[1]*offsetU + basis.v[1]*offsetV,
    anchor[2] + basis.u[2]*offsetU + basis.v[2]*offsetV,
  ];
  const p: any = {
    body,
    position: pos,
    diameter,
    direction: [-n[0], -n[1], -n[2]],
  };
  if (depth > 0) p.depth = depth;
  return cmd("solid.hole", p);
}
function endHolesOnFlange(
  body: string, faceNormal: number[],
  count = 2, diameter = 6, edgeInset = 12,
  depth = 0, nearPt?: number[]
) {
  // Places 2 or 4 symmetric holes near the outer ends of a horizontal or vertical flange face!
  const info = getBodyInfo(body);
  if (!info) throw new Error(`endHolesOnFlange: corpo '${body}' não encontrado.`);
  const n = _vnorm(faceNormal);
  const f = pickFace(body, n, nearPt);
  if (!f) throw new Error(`endHolesOnFlange: face [${n.join(",")}] não encontrada em '${body}'.`);
  const mf = cmd("model.faces", { body });
  const fObj = ((mf && mf.faces) || []).find((x: any) => x.index === f.index) || {};
  const basePt = fObj.point || f.face;
  // Determine dominant tangent axes from bbox projected perpendicular to n
  const absN = [Math.abs(n[0]), Math.abs(n[1]), Math.abs(n[2])];
  const freeAxes: number[] = [];
  if (absN[0] < 0.7) freeAxes.push(0);
  if (absN[1] < 0.7) freeAxes.push(1);
  if (absN[2] < 0.7) freeAxes.push(2);
  const axA = freeAxes[0] !== undefined ? freeAxes[0] : 0;
  const axB = freeAxes[1] !== undefined ? freeAxes[1] : 1;
  // Pick span of the flange: longer axis holds edge offset from far end; narrower axis holds symmetric spacing
  const spanA = info.size[axA], spanB = info.size[axB];
  const longAx = spanA >= spanB ? axA : axB;
  const shortAx = spanA >= spanB ? axB : axA;
  const longPos = info.max[longAx] - edgeInset;
  const sMin = info.min[shortAx] + Math.max(edgeInset, diameter * 1.4);
  const sMax = info.max[shortAx] - Math.max(edgeInset, diameter * 1.4);
  const sMid = (info.min[shortAx] + info.max[shortAx]) / 2;
  const coordsShort = count >= 4
    ? [sMin, sMin + (sMax - sMin) / 3, sMax - (sMax - sMin) / 3, sMax]
    : (count === 1 ? [sMid] : (count === 3 ? [sMin, sMid, sMax] : [sMin, sMax]));
  const out: any[] = [];
  for (const sv of coordsShort) {
    const rawPt = [info.center[0], info.center[1], info.center[2]];
    rawPt[longAx] = longPos;
    rawPt[shortAx] = sv;
    const pos = _projectPtOnPlane(rawPt, basePt, n);
    const p: any = { body, position: pos, diameter, direction: [-n[0], -n[1], -n[2]] };
    if (depth > 0) p.depth = depth;
    out.push(cmd("solid.hole", p));
  }
  return out;
}
function trimTubeToFace(targetTube: string, stopBody: string, stopFaceNormal: number[], gap = 0, end = "auto") {
  // Surgically trims or extends a tube end flush against the planar outer face of stopBody!
  const stopFace = pickFace(stopBody, stopFaceNormal);
  if (!stopFace) return null;
  const n = _vnorm(stopFaceNormal);
  const origin = [stopFace.face[0] + n[0] * gap, stopFace.face[1] + n[1] * gap, stopFace.face[2] + n[2] * gap];
  try {
    return cmd("frame.trim", {
      members: [targetTube],
      end,
      gap: gap || 0,
      to: [{ plane: { origin, normal: n } }],
    });
  } catch (_e) {
    return cmd("solid.split_body", {
      body: targetTube,
      trim_planes: [{ origin, normal: [-n[0], -n[1], -n[2]] }],
      trim_piece: { sides: [true] },
    });
  }
}
function cutTubeAtAngle(body: string, originPt: number[], planeNormal: number[], end = "auto") {
  const n = _vnorm(planeNormal);
  try {
    return cmd("frame.trim", {
      members: [body],
      end,
      to: [{ plane: { origin: originPt, normal: n } }],
    });
  } catch (_e) {
    return cmd("solid.split_body", {
      body,
      trim_planes: [{ origin: originPt, normal: n }],
      trim_piece: { sides: [true] },
    });
  }
}
function replaceTubeInPlace(oldBodyName: string, kind: string, dimA: number, dimB: number, wall = 1.8, newName?: string) {
  // Replaces ONLY one tube body in-place using its exact bbox and dominant axis, leaving the rest of the assembly untouched!
  const info = getBodyInfo(oldBodyName);
  if (!info) throw new Error(`replaceTubeInPlace: corpo '${oldBodyName}' não existe na cena.`);
  const sx = info.size[0], sy = info.size[1], sz = info.size[2];
  let openAxis = "Z";
  if (sx >= sy && sx >= sz) openAxis = "X";
  else if (sy >= sx && sy >= sz) openAxis = "Y";
  const targetName = newName || oldBodyName;
  cmd("solid.remove", { bodies: [oldBodyName] });
  if (kind === "round_tube" || kind === "round" || kind === "redondo") {
    const a = openAxis === "X" ? [info.min[0], info.center[1], info.center[2]]
      : openAxis === "Y" ? [info.center[0], info.min[1], info.center[2]]
      : [info.center[0], info.center[1], info.min[2]];
    const b = openAxis === "X" ? [info.max[0], info.center[1], info.center[2]]
      : openAxis === "Y" ? [info.center[0], info.max[1], info.center[2]]
      : [info.center[0], info.center[1], info.max[2]];
    return hollowTube(a, b, dimA, wall, targetName);
  }
  const lenX = openAxis === "X" ? sx : dimA;
  const lenY = openAxis === "Y" ? sy : (openAxis === "X" ? dimA : dimB);
  const lenZ = openAxis === "Z" ? sz : dimB;
  return hollowRectTube(info.center, lenX, lenY, lenZ, wall, openAxis, targetName);
}
// === SURFACE WORKBENCH HELPERS (surface.*) ===
function surfExtrude(plane: any, pts2d: number[][], closed: boolean, dist: number, bodyName: string, skName?: string) {
  const sn = skName || `SkSurf_${bodyName}`;
  const sk = cmd("sketch.create", { plane, name: sn });
  const realSk = (sk && (sk.sketch || sk.name)) || sn;
  const lr = cmd("sketch.line", { sketch: realSk, points: pts2d, closed });
  const curves = (lr && (lr.curves || lr.lines || lr.created)) || pts2d.slice(0, closed ? pts2d.length : pts2d.length - 1).map((_: any, i: number) => `l${i + 1}`);
  cmd("sketch.finish", {});
  const p: any = { sketch: realSk, distance: dist, body_name: bodyName };
  if (!closed) p.curves = curves;
  return cmd("surface.extrude", p);
}
function surfRevolve(plane: any, pts2d: number[][], axis: any, angleDeg: number, bodyName: string, skName?: string) {
  const sn = skName || `SkSurfRev_${bodyName}`;
  const sk = cmd("sketch.create", { plane, name: sn });
  const realSk = (sk && (sk.sketch || sk.name)) || sn;
  const lr = cmd("sketch.line", { sketch: realSk, points: pts2d, closed: false });
  const curves = (lr && (lr.curves || lr.lines || lr.created)) || pts2d.slice(0, -1).map((_: any, i: number) => `l${i + 1}`);
  cmd("sketch.finish", {});
  return cmd("surface.revolve", { sketch: realSk, curves, axis, angle: angleDeg, body_name: bodyName });
}
function surfLoft(sections: any[], bodyName: string) {
  return cmd("surface.loft", { sections, body_name: bodyName });
}
function surfOffset(body: string, faceNormal: number[], dist: number, bodyName?: string, nearPt?: number[]) {
  const f = pickFace(body, faceNormal, nearPt);
  if (!f) throw new Error(`surfOffset: face não encontrada em '${body}'.`);
  const p: any = { body, faces: [f.face], distance: dist };
  if (bodyName) p.body_name = bodyName;
  return cmd("surface.offset", p);
}
function surfPatch(body: string, edgePts: number[][], bodyName?: string) {
  const p: any = { body, edges: edgePts };
  if (bodyName) p.body_name = bodyName;
  return cmd("surface.patch", p);
}
function surfStitch(bodies: string[], bodyName?: string, tol = 0.05) {
  const p: any = { bodies, tolerance: tol };
  if (bodyName) p.body_name = bodyName;
  return cmd("surface.stitch", p);
}
function surfThicken(surfaceBodies: string[], thickness: number, op = "new", bodyName?: string) {
  const p: any = { bodies: surfaceBodies, thickness, operation: op };
  if (bodyName) p.body_name = bodyName;
  return cmd("surface.thicken", p);
}
// === SHEET METAL EXTRA HELPERS (sheet.*) ===
function sheetConvert(body: string, baseFaceNormal: number[], thick: number, kFactor = 0.44, bendRadius?: number, bodyName?: string) {
  const ruleName = `Rule_${body}_${thick}`;
  cmd("sheet.manage_rules", { name: ruleName, thickness: thick, k_factor: kFactor, bend_radius: bendRadius || thick, active: true });
  const f = pickFace(body, baseFaceNormal);
  const p: any = { body, rule: ruleName };
  if (f) p.face = f.name || f.face;
  if (bodyName) p.body_name = bodyName;
  return cmd("sheet.convert", p);
}
function sheetUnfold(body: string) {
  return cmd("sheet.unfold", { body });
}
function sheetRefold(body: string) {
  return cmd("sheet.refold", { body });
}
function sheetExportFlat(body: string, dxfPath: string, csvPath?: string) {
  const res = cmd("sheet.export_dxf", { body, path: dxfPath, bend_notes: true });
  if (csvPath) {
    try { cmd("sheet.export_bend_table", { body, format: "csv", path: csvPath }); } catch (_e) {}
  }
  return res;
}
// === GROUPS & COMPONENTS HELPERS (browser.group / component.*) ===
function groupBodies(groupName: string, bodies: string[]) {
  if (!bodies || !bodies.length) return null;
  try {
    return cmd("browser.group", { folder: "bodies", name: groupName, items: bodies });
  } catch (_e) {
    return null;
  }
}
function createComponent(name: string, activate = false) {
  return cmd("component.create", { name, activate });
}
function transformGroup(bodies: string[], translate?: number[], rotateAxis?: number[], angleDeg = 0, origin?: number[]) {
  if (!bodies || !bodies.length) return null;
  const p: any = { bodies };
  if (rotateAxis && Math.abs(angleDeg) > 1e-4) {
    p.axis = rotateAxis;
    p.angle = angleDeg;
    p.origin = origin || [0, 0, 0];
  }
  if (translate) p.translate = translate;
  return cmd("solid.move", p);
}
// === SKATEBOARD STREET COMPLETO (INTERSEÇÃO B-REP DUPLA PROJEÇÃO: PERFIL CURVO ∩ PLANTA POPSICLE) ===
function skateboardComplete(
  deckL = 800, deckW = 208, deckThick = 10.5,
  wheelD = 54, wheelW = 32, truckH = 55,
  kickAngleDeg = 20.5,
  deckColor = "#12151C", gripColor = "#1C1F24",
  wheelColor = "#17191E", bushingColor = "#A4161A", truckColor = "#CFD6DE",
  prefix = "Skate"
) {
  const wheelR = wheelD / 2;
  const zAxle = wheelR;
  const zDeckBot = zAxle + truckH;
  const flatHalf = Math.min(deckL * 0.285, 228);
  const transR = 135;
  const kickRad = (kickAngleDeg * Math.PI) / 180;
  const arcX = transR * Math.sin(kickRad);
  const arcZ = transR * (1 - Math.cos(kickRad));

  function _deckZ(absX: number, zBase: number): number {
    if (absX <= flatHalf) return zBase;
    if (absX <= flatHalf + arcX) {
      const dx = absX - flatHalf;
      const sinA = Math.min(0.99, dx / transR);
      return zBase + transR * (1 - Math.sqrt(Math.max(0, 1 - sinA * sinA)));
    }
    return zBase + arcZ + (absX - (flatHalf + arcX)) * Math.tan(kickRad);
  }

  function _curvedDeckLayer(zCenter: number, offIn: number, offOut: number, insetMm: number, bodyName: string) {
    // TRUE normal-offset deck layer from shared centerline => uniform thickness & 0 clash even on 20.5° kicks!
    const halfL = deckL / 2 - insetMm;
    const widthEff = deckW - 2 * insetMm;
    const xs: number[] = [];
    const nKick = 6;
    const nArc = 12;
    const xArcEnd = flatHalf + arcX;
    for (let i = nKick; i >= 1; i--) xs.push(-(xArcEnd + ((halfL - xArcEnd) * i) / nKick));
    for (let i = nArc; i >= 1; i--) xs.push(-(flatHalf + (arcX * i) / nArc));
    xs.push(-flatHalf, 0, flatHalf);
    for (let i = 1; i <= nArc; i++) xs.push(flatHalf + (arcX * i) / nArc);
    for (let i = 1; i <= nKick; i++) xs.push(xArcEnd + ((halfL - xArcEnd) * i) / nKick);

    const refPts = xs.map((x) => [x, _deckZ(Math.abs(x), zCenter)]);
    const normals = refPts.map((_pt, i) => {
      const iPrev = Math.max(0, i - 1);
      const iNext = Math.min(refPts.length - 1, i + 1);
      const tx = refPts[iNext][0] - refPts[iPrev][0];
      const tz = refPts[iNext][1] - refPts[iPrev][1];
      const tl = Math.hypot(tx, tz) || 1;
      return [-tz / tl, tx / tl];
    });
    const botPts = refPts.map((pt, i) => [pt[0] + normals[i][0] * offIn, pt[1] + normals[i][1] * offIn]);
    const topPts: number[][] = [];
    for (let i = refPts.length - 1; i >= 0; i--) {
      topPts.push([refPts[i][0] + normals[i][0] * offOut, refPts[i][1] + normals[i][1] * offOut]);
    }
    const profilePts = [...botPts, ...topPts];

    const sideSkName = `Sk_${bodyName}_Side`;
    // uprightXZ normal = x_dir × y_dir = [0, -1, 0], so start at +Y and extrude positive distance toward -Y!
    const skS = cmd("sketch.create", { plane: uprightXZ(deckW / 2 + 15), name: sideSkName });
    const snS = (skS && (skS.sketch || skS.name)) || sideSkName;
    cmd("sketch.line", { sketch: snS, points: profilePts, closed: true });
    cmd("sketch.finish", {});
    cmd("solid.extrude", { sketch: snS, distance: deckW + 30, body_name: bodyName });

    const planBody = `__plan_${bodyName}`;
    const planSkName = `Sk_${bodyName}_Plan`;
    const slotEnd = Math.max(10, deckL / 2 - deckW / 2);
    const skP = cmd("sketch.create", { plane: { origin: [0, 0, zCenter - 25], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: planSkName });
    const snP = (skP && (skP.sketch || skP.name)) || planSkName;
    cmd("sketch.slot.center_point", { sketch: snP, center: [0, 0], end: [slotEnd, 0], width: widthEff });
    cmd("sketch.finish", {});
    cmd("solid.extrude", { sketch: snP, distance: 195, body_name: planBody });

    cmd("solid.combine", { target: bodyName, tools: [planBody], operation: "intersect", keep_tools: false });
    return bodyName;
  }

  // A) 3-layer curved deck via shared centerline + TRUE normal offsets (0.10 mm gap everywhere!)
  const nGraphic = `${prefix}_Shape_Base_Grafica`;
  const nMaple = `${prefix}_Shape_Maple`;
  const nGrip = `${prefix}_Lixa_Griptape`;
  const zGraphicBot = zDeckBot - 0.70;
  const zGripTop = zDeckBot + deckThick + 0.90;

  _curvedDeckLayer(zDeckBot, -0.70, -0.10, 0.8, nGraphic);
  _curvedDeckLayer(zDeckBot, 0.00, deckThick, 0.0, nMaple);
  _curvedDeckLayer(zDeckBot, deckThick + 0.10, deckThick + 0.90, 3.5, nGrip);
  paint([nGraphic], deckColor, 0.15, 0.22);
  paint([nMaple], "#D9A76A", 0.05, 0.55);
  paint([nGrip], gripColor, 0.02, 0.95);

  const shapeBodies = [nGraphic, nMaple, nGrip];

  // Mounting hole positions (New School 54 x 41.2 mm)
  const truckBaseCenters = [196, -196];
  const allMountHoles: number[][] = [];
  for (const bc of truckBaseCenters) {
    for (const dx of [-27, 27]) {
      for (const dy of [-20.6, 20.6]) {
        allMountHoles.push([bc + dx, dy]);
      }
    }
  }
  for (const lb of shapeBodies) {
    for (const [hx, hy] of allMountHoles) {
      cmd("solid.hole", { body: lb, position: [hx, hy, zGripTop], diameter: 5.4, depth: 15, direction: [0, 0, -1] });
    }
  }

  // B) Helper for ring/bushing along an arbitrary 3D axis
  function _axisRing(p0: number[], u: number[], t0: number, t1: number, od: number, id: number, name: string) {
    const a = [p0[0] + u[0] * t0, p0[1] + u[1] * t0, p0[2] + u[2] * t0];
    const b = [p0[0] + u[0] * t1, p0[1] + u[1] * t1, p0[2] + u[2] * t1];
    const wall = Math.max(0.4, (od - id) / 2);
    return hollowTube(a, b, od, wall, name);
  }

  // C) Build Front (dir=+1) and Rear (dir=-1) trucks + wheels + bearings
  const wheelGroupBodies: string[] = [];
  const truckGroups: Record<string, string[]> = { D: [], T: [] };
  const halfAxle = Math.max(deckW / 2 + 1, 105);
  const hangerHalf = halfAxle - wheelW - 7.0; // ~66 mm

  for (const dir of [1, -1]) {
    const tag = dir > 0 ? "D" : "T";
    const tList = truckGroups[tag];
    const baseX = dir * 196;
    const axleX = dir * 210;
    const zBpBot = zGraphicBot - 7.15; // 74.15 (0.15 mm gap below Shape_Base_Grafica)
    const zBpCenter = zBpBot + 3.5;

    // Baseplate (66 x 52 x 7.0 mm) + 4 holes
    const bpName = `${prefix}_Truck_${tag}_Baseplate`;
    boxAt([baseX, 0, zBpCenter], 66, 52, 7.0, bpName);
    for (const dx of [-27, 27]) {
      for (const dy of [-20.6, 20.6]) {
        cmd("solid.hole", { body: bpName, position: [baseX + dx, dy, zBpBot + 7.0], diameter: 5.4, depth: 8.5, direction: [0, 0, -1] });
      }
    }
    paint([bpName], truckColor, 0.88, 0.28);
    tList.push(bpName);

    // 4 mounting bolts (head on grip, shank Ø4.8 through Ø5.4 holes, hollow nut below baseplate)
    let bi = 1;
    for (const dx of [-27, 27]) {
      for (const dy of [-20.6, 20.6]) {
        const bx = baseX + dx;
        const nShank = `${prefix}_Paraf_${tag}_${bi}`;
        const nHead = `${prefix}_Cab_${tag}_${bi}`;
        const nNut = `${prefix}_Porca_${tag}_${bi}`;
        tube([bx, dy, zBpBot - 3.9], [bx, dy, zGripTop - 0.1], 4.8, nShank);
        cylAt([bx, dy, zGripTop + 0.12], "Z", 8.8, 0.9, nHead);
        hollowTube([bx, dy, zBpBot - 3.8], [bx, dy, zBpBot - 0.2], 9.0, 1.9, nNut);
        paint([nShank, nNut], "#3E4652", 0.9, 0.30);
        paint([nHead], "#7C8796", 0.88, 0.28);
        tList.push(nShank, nHead, nNut);
        bi++;
      }
    }

    // Pivot housing + pivot cup + pivot pin (strictly below Baseplate with exact tilt drop => 0 clash!)
    const pvTop = [dir * 221, 0, zBpBot - 3.0];
    const pvBot = [dir * 212, 0, zAxle + 15.2];
    const pvLen = Math.hypot(pvBot[0] - pvTop[0], pvBot[1] - pvTop[1], pvBot[2] - pvTop[2]);
    const pvU = [(pvBot[0] - pvTop[0]) / pvLen, (pvBot[1] - pvTop[1]) / pvLen, (pvBot[2] - pvTop[2]) / pvLen];
    const nPvSleeve = `${prefix}_Truck_${tag}_PivotBase`;
    const nPvCup = `${prefix}_Truck_${tag}_PivotCup`;
    const nPvPin = `${prefix}_Truck_${tag}_PivotPin`;
    _axisRing(pvTop, pvU, 0.0, 13.0, 19.0, 16.4, nPvSleeve);
    _axisRing(pvTop, pvU, 0.3, 12.8, 16.0, 10.4, nPvCup);
    tube(
      [pvTop[0] + pvU[0] * 1.4, pvTop[1] + pvU[1] * 1.4, pvTop[2] + pvU[2] * 1.4],
      pvBot,
      9.8,
      nPvPin
    );
    paint([nPvSleeve, nPvPin], truckColor, 0.88, 0.28);
    paint([nPvCup], "#181B20", 0.05, 0.85);
    tList.push(nPvSleeve, nPvCup, nPvPin);

    // Kingpin bolt + disjoint washers + crimson barrel/cone bushings + yoke ring + locknut (strictly clear of Baseplate & Hanger!)
    const kpTop = [dir * 179, 0, zBpBot - 3.5];
    const kpBot = [dir * 184, 0, zAxle + 10.5];
    const kpLen = Math.hypot(kpBot[0] - kpTop[0], kpBot[1] - kpTop[1], kpBot[2] - kpTop[2]);
    const kpU = [(kpBot[0] - kpTop[0]) / kpLen, (kpBot[1] - kpTop[1]) / kpLen, (kpBot[2] - kpTop[2]) / kpLen];
    const nKp = `${prefix}_Truck_${tag}_Kingpin`;
    const nW1 = `${prefix}_Truck_${tag}_ArruelaSup`;
    const nB1 = `${prefix}_Truck_${tag}_BuchaBarrel`;
    const nYoke = `${prefix}_Truck_${tag}_Yoke`;
    const nB2 = `${prefix}_Truck_${tag}_BuchaCone`;
    const nW2 = `${prefix}_Truck_${tag}_ArruelaInf`;
    const nKpNut = `${prefix}_Truck_${tag}_PorcaKP`;
    tube(kpTop, kpBot, 8.8, nKp);
    _axisRing(kpTop, kpU, 0.4, 2.0, 23.0, 9.4, nW1);
    _axisRing(kpTop, kpU, 2.3, 11.3, 22.5, 9.4, nB1);
    _axisRing(kpTop, kpU, 11.6, 17.6, 26.0, 10.6, nYoke);
    _axisRing(kpTop, kpU, 17.9, 25.4, 20.0, 9.4, nB2);
    _axisRing(kpTop, kpU, 25.7, 27.3, 20.0, 9.4, nW2);
    _axisRing(kpTop, kpU, 27.6, 32.8, 15.0, 9.4, nKpNut);
    paint([nKp, nW1, nW2, nKpNut], "#B0BAC6", 0.92, 0.24);
    paint([nB1, nB2], bushingColor, 0.08, 0.55);
    paint([nYoke], truckColor, 0.88, 0.28);
    tList.push(nKp, nW1, nB1, nYoke, nB2, nW2, nKpNut);

    // Hanger wings (hollow tube clearing axle Ø7.8!) + center collar + yoke bridge + axle
    const nHanger = `${prefix}_Truck_${tag}_Hanger`;
    const nCollar = `${prefix}_Truck_${tag}_Collar`;
    const nAxle = `${prefix}_Truck_${tag}_Eixo`;
    hollowTube([axleX, -hangerHalf, zAxle], [axleX, hangerHalf, zAxle], 22.0, 6.9, nHanger);
    hollowTube([axleX, -22, zAxle], [axleX, 22, zAxle], 28.0, 2.8, nCollar);
    tube([axleX, -halfAxle, zAxle], [axleX, halfAxle, zAxle], 7.8, nAxle);

    // Bridge strut exiting sideways from Yoke outer wall to upper-inner Collar face (0 clashes with bushings/nut!)
    const yokeMid = [kpTop[0] + kpU[0] * 14.6, 0, kpTop[2] + kpU[2] * 14.6];
    const brStart = [yokeMid[0] + dir * 13.4, 0, yokeMid[2] + 0.4];
    const brEnd = [axleX - dir * 10.5, 0, zAxle + 10.5];
    const nBridge = `${prefix}_Truck_${tag}_Braco`;
    tube(brStart, brEnd, 9.0, nBridge);
    copeTube(nBridge, [nYoke, nB1, nB2, nW1, nW2, nKpNut, nKp, nCollar, nHanger], 0.25);
    paint([nBridge], truckColor, 0.88, 0.28);
    tList.push(nBridge);
    paint([nHanger, nCollar], truckColor, 0.88, 0.28);
    paint([nAxle], "#64748B", 0.92, 0.26);
    tList.push(nHanger, nCollar, nAxle);

    // Left & Right Street Wheels (revolved profile with rounded shoulders + bearing pockets!)
    for (const side of [-1, 1]) {
      const wTag = side < 0 ? "E" : "D";
      const yIn = hangerHalf + 1.2;            // 67.2
      const yOut = yIn + wheelW;               // 99.2
      const sY1 = side > 0 ? yIn : -yOut;
      const sY2 = side > 0 ? yOut : -yIn;
      const wName = `${prefix}_Roda_${tag}_${wTag}`;
      const skWName = `Sk_${wName}`;
      const ptsW = [
        [11.1, sY1], [17.0, sY1], [23.8, sY1 + 1.2], [wheelR, sY1 + 4.5],
        [wheelR, sY2 - 4.5], [23.8, sY2 - 1.2], [17.0, sY2], [11.1, sY2],
        [11.1, sY2 - 7.1], [5.2, sY2 - 7.1], [5.2, sY1 + 7.1], [11.1, sY1 + 7.1],
      ];
      const skW = cmd("sketch.create", {
        plane: { origin: [axleX, 0, zAxle], x_dir: [1, 0, 0], y_dir: [0, 1, 0] },
        name: skWName,
      });
      const snW = (skW && (skW.sketch || skW.name)) || skWName;
      cmd("sketch.line", { sketch: snW, points: ptsW, closed: true });
      cmd("sketch.finish", {});
      cmd("solid.revolve", { sketch: snW, axis: "y", angle: 360, body_name: wName });
      paint([wName], wheelColor, 0.10, 0.28);
      wheelGroupBodies.push(wName);

      // 2x 608 bearings + 2x speed rings + axle locknut
      const nBrgIn = `${prefix}_Rol_${tag}_${wTag}_Int`;
      const nBrgOut = `${prefix}_Rol_${tag}_${wTag}_Ext`;
      const nSpIn = `${prefix}_SpRing_${tag}_${wTag}_Int`;
      const nSpOut = `${prefix}_SpRing_${tag}_${wTag}_Ext`;
      const nAxNut = `${prefix}_PorcaEixo_${tag}_${wTag}`;
      hollowTube([axleX, side * (yIn + 0.1), zAxle], [axleX, side * (yIn + 6.9), zAxle], 21.8, 6.8, nBrgIn);
      hollowTube([axleX, side * (yOut - 6.9), zAxle], [axleX, side * (yOut - 0.1), zAxle], 21.8, 6.8, nBrgOut);
      hollowTube([axleX, side * (hangerHalf + 0.3), zAxle], [axleX, side * (hangerHalf + 1.0), zAxle], 13.0, 2.4, nSpIn);
      hollowTube([axleX, side * (yOut + 0.2), zAxle], [axleX, side * (yOut + 0.9), zAxle], 13.0, 2.4, nSpOut);
      hollowTube([axleX, side * (yOut + 1.2), zAxle], [axleX, side * (yOut + 5.6), zAxle], 13.5, 2.65, nAxNut);
      paint([nBrgIn, nBrgOut, nSpIn, nSpOut], "#D8E0EA", 0.94, 0.20);
      paint([nAxNut], "#4A5568", 0.90, 0.30);
      wheelGroupBodies.push(nBrgIn, nBrgOut, nSpIn, nSpOut, nAxNut);
    }
  }

  groupBodies("Grupo_Shape", shapeBodies);
  groupBodies("Grupo_Truck_Dianteiro", truckGroups.D);
  groupBodies("Grupo_Truck_Traseiro", truckGroups.T);
  groupBodies("Grupo_Rodas_Rolamentos", wheelGroupBodies);
  return [...shapeBodies, ...truckGroups.D, ...truckGroups.T, ...wheelGroupBodies];
}

// === MESA DE JANTAR ESCULTURAL (NURBS C-CURVE + TAMPO CHANFRADO + REVESTIMENTO INTERNO) & CADEIRA ESTOFADA COM GOMOS ===
function sculpturalDiningTable(
  tableL = 1600,
  tableW = 900,
  tableH = 778,
  topThick = 44,
  baseL = 0,
  baseW = 0,
  topCornerR = 45,
  baseStyle = "curva",
  woodColor = "#B47036",
  topMdfColor = "#DBD4C9",
  glassColor = "#F0ECE4",
  inlayColor = "#ECE7DF",
  prefix = "Mesa"
) {
  const L = Math.max(1000, Math.min(3200, tableL));
  const W = Math.max(700, Math.min(1400, tableW));
  const H = Math.max(680, Math.min(920, tableH));
  const tTop = Math.max(28, Math.min(70, topThick));
  const effBaseL = baseL > 0 ? baseL : Math.round(L * 0.5875);
  const effBaseW = baseW > 0 ? baseW : Math.round(W * 0.5333);
  const cornerR = Math.max(5, Math.min(topCornerR, W / 2 - 20, 120));
  const style = String(baseStyle || "curva").toLowerCase();
  const zTopBot = H - tTop;
  const z0 = 26.3;
  const z1 = zTopBot - 0.3;
  const hW = z1 - z0;
  const bodies: string[] = [];

  // 1) Base inferior escalonada (sapata + deck chanfrado, Z=0..26.0)
  const plinthL = style === "curva_dupla" ? Math.max(effBaseL, Math.round(L * 0.72)) : effBaseL;
  const plinthW = effBaseW;
  const nSap = `${prefix}_Base_Sapatas`;
  boxAt([0, 0, 6.0], plinthL, plinthW, 12.0, nSap);
  try {
    cmd("solid.chamfer", {
      body: nSap,
      edges: [[0, plinthW / 2, 12.0]],
      distance: 3.5,
      distance2: 3.5,
      tangent_chain: true,
    });
  } catch (_e) {}
  paint([nSap], woodColor, 0.05, 0.52);
  bodies.push(nSap);

  const nDeck = `${prefix}_Base_Deck`;
  boxAt([0, 0, 19.125], plinthL - 26, plinthW - 26, 13.75, nDeck);
  try {
    cmd("solid.chamfer", {
      body: nDeck,
      edges: [[0, (plinthW - 26) / 2, 26.0]],
      distance: 2.0,
      distance2: 2.0,
      tangent_chain: true,
    });
  } catch (_e) {}
  paint([nDeck], woodColor, 0.05, 0.52);
  bodies.push(nDeck);

  // Helper interno: par de asas escultóricas opostas + revestimento interno off-white + travessa subtampo
  function _buildWingPair(cxOff: number, spanL: number, wingW: number, tagSuffix: string) {
    const halfB = spanL / 2;
    const wingT = Math.max(92, Math.min(132, spanL * 0.128));
    const zSt = [z0, z0 + 0.21 * hW, z0 + 0.45 * hW, z0 + 0.74 * hW, z1];
    const outRatios = [0.895, 1.055, 1.135, 1.025, 0.865];
    const xOut = outRatios.map((r) => halfB * r);
    const xIn = xOut.map((xo) => xo - wingT);
    const useSpline = style !== "trapezio";

    for (const dir of [1, -1]) {
      const sideTag = dir > 0 ? "D" : "E";
      const nWing = `${prefix}_Pe_Curvo_${sideTag}${tagSuffix}`;
      const skName = `Sk_${nWing}`;
      const sk = cmd("sketch.create", { plane: uprightXZ(wingW / 2), name: skName });
      const sn = (sk && (sk.sketch || sk.name)) || skName;
      const ptsOut = zSt.map((z, i) => [cxOff + dir * xOut[i], z]);
      const ptsInRev = [4, 3, 2, 1, 0].map((idx) => [cxOff + dir * xIn[idx], zSt[idx]]);
      if (useSpline) {
        cmd("sketch.spline.fit_point", { sketch: sn, points: ptsOut });
        cmd("sketch.line", { sketch: sn, points: [ptsOut[4], ptsInRev[0]], closed: false });
        cmd("sketch.spline.fit_point", { sketch: sn, points: ptsInRev });
        cmd("sketch.line", { sketch: sn, points: [ptsInRev[4], ptsOut[0]], closed: false });
      } else {
        cmd("sketch.line", { sketch: sn, points: [...ptsOut, ...ptsInRev], closed: true });
      }
      cmd("sketch.finish", {});
      cmd("solid.extrude", { sketch: sn, distance: wingW, body_name: nWing });
      paint([nWing], woodColor, 0.05, 0.52);
      bodies.push(nWing);

      // Revestimento interno off-white curvo (mesma curva deslocada horizontalmente => 0 colisão!)
      const gapX = 1.2;
      const linerT = 14.0;
      const zLo = z0 + 0.4;
      const zHi = z1 - 0.4;
      const inlayW = Math.max(80, wingW - 14);
      const zInlay = [zLo, zSt[1], zSt[2], zSt[3], zHi];
      const nInlay = `${prefix}_Revest_Int_${sideTag}${tagSuffix}`;
      const skIName = `Sk_${nInlay}`;
      const skI = cmd("sketch.create", { plane: uprightXZ(inlayW / 2), name: skIName });
      const snI = (skI && (skI.sketch || skI.name)) || skIName;
      const ptsIOut = zInlay.map((z, i) => [cxOff + dir * (xIn[i] - gapX), z]);
      const ptsIInRev = [4, 3, 2, 1, 0].map((idx) => [cxOff + dir * (xIn[idx] - gapX - linerT), zInlay[idx]]);
      if (useSpline) {
        cmd("sketch.spline.fit_point", { sketch: snI, points: ptsIOut });
        cmd("sketch.line", { sketch: snI, points: [ptsIOut[4], ptsIInRev[0]], closed: false });
        cmd("sketch.spline.fit_point", { sketch: snI, points: ptsIInRev });
        cmd("sketch.line", { sketch: snI, points: [ptsIInRev[4], ptsIOut[0]], closed: false });
      } else {
        cmd("sketch.line", { sketch: snI, points: [...ptsIOut, ...ptsIInRev], closed: true });
      }
      cmd("sketch.finish", {});
      cmd("solid.extrude", { sketch: snI, distance: inlayW, body_name: nInlay });
      paint([nInlay], inlayColor, 0.10, 0.16);
      bodies.push(nInlay);
    }

    // Travessa estrutural subtampo (afastada dos revestimentos e abaixo do tampo)
    const subL = Math.max(80, 2 * (halfB * 0.865 - wingT - 18) - 4);
    const nSub = `${prefix}_Travessa_Subtampo${tagSuffix}`;
    boxAt([cxOff, 0, zTopBot - 11.3], subL, Math.max(80, wingW - 40), 22.0, nSub);
    paint([nSub], woodColor, 0.05, 0.52);
    bodies.push(nSub);
  }

  if (style === "curva_dupla") {
    const pedSpan = Math.min(effBaseL * 0.46, 560);
    _buildWingPair(-L * 0.23, pedSpan, Math.max(220, plinthW - 50), "_1");
    _buildWingPair(L * 0.23, pedSpan, Math.max(220, plinthW - 50), "_2");
  } else {
    _buildWingPair(0, effBaseL, Math.max(220, plinthW - 50), "");
  }

  // 2) Tampo bicamada chanfrado com cantos arredondados (MDF laqueado + vidro off-white)
  const glassT = Math.min(6.0, tTop * 0.16);
  const mdfT = tTop - glassT - 0.3;
  const nMdf = `${prefix}_Tampo_MDF`;
  boxAt([0, 0, zTopBot + mdfT / 2], L, W, mdfT, nMdf);
  try {
    cmd("solid.fillet", {
      body: nMdf,
      edges: [
        [L / 2, W / 2, zTopBot + mdfT / 2],
        [-L / 2, W / 2, zTopBot + mdfT / 2],
        [-L / 2, -W / 2, zTopBot + mdfT / 2],
        [L / 2, -W / 2, zTopBot + mdfT / 2],
      ],
      radius: cornerR,
    });
  } catch (_e) {}
  try {
    cmd("solid.chamfer", {
      body: nMdf,
      edges: [[0, W / 2, zTopBot]],
      distance: Math.min(18, mdfT * 0.52),
      distance2: Math.min(11, mdfT * 0.32),
      tangent_chain: true,
    });
  } catch (_e) {}
  paint([nMdf], topMdfColor, 0.06, 0.26);
  bodies.push(nMdf);

  const gL = L - 3.0;
  const gW = W - 3.0;
  const nGlass = `${prefix}_Tampo_Vidro`;
  boxAt([0, 0, H - glassT / 2], gL, gW, glassT, nGlass);
  try {
    cmd("solid.fillet", {
      body: nGlass,
      edges: [
        [gL / 2, gW / 2, H - glassT / 2],
        [-gL / 2, gW / 2, H - glassT / 2],
        [-gL / 2, -gW / 2, H - glassT / 2],
        [gL / 2, -gW / 2, H - glassT / 2],
      ],
      radius: Math.max(4, cornerR - 1.5),
    });
  } catch (_e) {}
  try {
    cmd("solid.fillet", {
      body: nGlass,
      edges: [[0, gW / 2, H]],
      radius: 1.5,
      tangent_chain: true,
    });
  } catch (_e) {}
  paint([nGlass], glassColor, 0.16, 0.07);
  bodies.push(nGlass);

  groupBodies(prefix === "Mesa" ? "Grupo_Mesa" : `Grupo_${prefix}`, bodies);
  return bodies;
}

function upholsteredFlutedChair(
  cx = 0,
  cy = 0,
  yawDeg = 0,
  seatW = 415,
  seatD = 410,
  seatH = 490,
  chairH = 1010,
  backW = 420,
  chairD = 585,
  ribCount = 8,
  reclineDeg = 7.5,
  hasWoodHandle = true,
  woodColor = "#B47036",
  fabricColor = "#DDD4C7",
  prefix = "Cad_1",
  groupName = ""
) {
  const rad = (yawDeg * Math.PI) / 180;
  const c = Math.cos(rad);
  const s = Math.sin(rad);
  const fwd = [c, s, 0];
  const lft = [-s, c, 0];
  function pt(u: number, v: number, z: number): number[] {
    return [cx + u * c - v * s, cy + u * s + v * c, z];
  }

  const seatThick = 105.0;
  const zSeatBot = Math.max(260, seatH - seatThick);
  const uSeatFront = Math.round(seatD * 0.6585);
  const uBackFront = uSeatFront - seatD;
  const a = (reclineDeg * Math.PI) / 180;
  const ca = Math.cos(a);
  const sa = Math.sin(a);
  const ta = Math.tan(a);
  const ribDepth = 19.0;
  const backCore = 52.5;
  const uOrig = uBackFront - ribDepth * ca;
  const uBackRear = uOrig - backCore * ca;
  const uFrontTop = uSeatFront - 38;
  const uFrontBot = uSeatFront - 18;
  const uRearTop = uBackFront - 36;
  const uRearBot = uSeatFront - chairD + 13;
  const bodies: string[] = [];

  // 1) 4 pés cônicos inclinados em madeira maciça via solid.loft
  function _makeLeg(tag: string, uBot: number, uTop: number, vPos: number) {
    const legName = `${prefix}_Pe_${tag}`;
    const skBName = `Sk_${legName}_B`;
    const skTName = `Sk_${legName}_T`;
    const skB = cmd("sketch.create", {
      plane: { origin: pt(uBot, vPos, 0.0), x_dir: fwd, y_dir: lft },
      name: skBName,
    });
    const snB = (skB && (skB.sketch || skB.name)) || skBName;
    cmd("sketch.line", { sketch: snB, points: [[-13, -13], [13, -13], [13, 13], [-13, 13]], closed: true });
    cmd("sketch.finish", {});
    const skT = cmd("sketch.create", {
      plane: { origin: pt(uTop, vPos, zSeatBot - 0.3), x_dir: fwd, y_dir: lft },
      name: skTName,
    });
    const snT = (skT && (skT.sketch || skT.name)) || skTName;
    cmd("sketch.line", { sketch: snT, points: [[-21, -21], [21, -21], [21, 21], [-21, 21]], closed: true });
    cmd("sketch.finish", {});
    cmd("solid.loft", { sections: [{ sketch: snB }, { sketch: snT }], body_name: legName });
    paint([legName], woodColor, 0.05, 0.52);
    bodies.push(legName);
  }

  const vF = seatW / 2 - 36;
  const vR = backW / 2 - 38;
  _makeLeg("FE", uFrontBot, uFrontTop, vF);
  _makeLeg("FD", uFrontBot, uFrontTop, -vF);
  _makeLeg("TE", uRearBot, uRearTop, vR);
  _makeLeg("TD", uRearBot, uRearTop, -vR);

  // 2) Assento estofado chanfrado/boleado
  const nSeat = `${prefix}_Assento`;
  const skSName = `Sk_${nSeat}`;
  const skS = cmd("sketch.create", {
    plane: { origin: pt(0, 0, zSeatBot), x_dir: fwd, y_dir: lft },
    name: skSName,
  });
  const snS = (skS && (skS.sketch || skS.name)) || skSName;
  const uSeatBack = uBackFront + 0.5;
  cmd("sketch.line", {
    sketch: snS,
    points: [
      [uSeatBack, -seatW / 2],
      [uSeatFront, -seatW / 2],
      [uSeatFront, seatW / 2],
      [uSeatBack, seatW / 2],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: snS, distance: seatThick, body_name: nSeat });
  try {
    cmd("solid.fillet", {
      body: nSeat,
      edges: [
        pt(uSeatFront, seatW / 2, zSeatBot + seatThick / 2),
        pt(uSeatFront, -seatW / 2, zSeatBot + seatThick / 2),
      ],
      radius: 10.0,
    });
  } catch (_e) {}
  try {
    cmd("solid.fillet", {
      body: nSeat,
      faces: [pt((uSeatBack + uSeatFront) / 2, 0, seatH)],
      radius: 8.0,
    });
  } catch (_e) {}
  paint([nSeat], fabricColor, 0.02, 0.88);
  bodies.push(nSeat);

  // 3) Base inferior do encosto com topo em cunha paralelo ao encosto inclinado (folga exata 0.75 mm)
  const nBase = `${prefix}_Encosto_Base`;
  const skBName2 = `Sk_${nBase}`;
  const skB2 = cmd("sketch.create", {
    plane: { origin: pt(0, backW / 2, 0), x_dir: fwd, y_dir: [0, 0, 1] },
    name: skBName2,
  });
  const snB2 = (skB2 && (skB2.sketch || skB2.name)) || skBName2;
  const zFrontTop = seatH + 0.3 + (uBackFront - uOrig) * ta - 0.75;
  const zRearTop = seatH + 0.3 + (uBackRear - uOrig) * ta - 0.75;
  cmd("sketch.line", {
    sketch: snB2,
    points: [
      [uBackRear, zSeatBot],
      [uBackFront, zSeatBot],
      [uBackFront, zFrontTop],
      [uBackRear, zRearTop],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: snB2, distance: backW, body_name: nBase });
  paint([nBase], fabricColor, 0.02, 0.88);
  bodies.push(nBase);

  // 4) Encosto único NURBS com gomos verticais e costura plana de 1.2 mm (sem cúspide aguda!)
  const orig0 = pt(uOrig, 0, seatH + 0.3);
  const bxDir = [-lft[0], -lft[1], 0];
  const byDir = [ca * c, ca * s, sa];
  const uz = [-sa * c, -sa * s, ca];
  const nBack = `${prefix}_Encosto`;
  const skRName = `Sk_${nBack}`;
  const skR = cmd("sketch.create", {
    plane: { origin: orig0, x_dir: bxDir, y_dir: byDir },
    name: skRName,
  });
  const snR = (skR && (skR.sketch || skR.name)) || skRName;
  const nRibs = Math.max(4, Math.min(12, Math.round(ribCount)));
  const pitch = backW / nRibs;
  const g = 0.6;
  for (let i = 0; i < nRibs; i++) {
    const u0 = -backW / 2 + i * pitch;
    const u1 = u0 + pitch;
    const um = (u0 + u1) / 2;
    if (i > 0) {
      cmd("sketch.line", { sketch: snR, points: [[u0 - g, 0], [u0 + g, 0]], closed: false });
    }
    const a0 = i === 0 ? u0 : u0 + g;
    const a1 = i === nRibs - 1 ? u1 : u1 - g;
    const rw = a1 - a0;
    cmd("sketch.spline.fit_point", {
      sketch: snR,
      points: [
        [a0, 0],
        [a0 + rw * 0.16, ribDepth * 0.62],
        [um, ribDepth],
        [a1 - rw * 0.16, ribDepth * 0.62],
        [a1, 0],
      ],
    });
  }
  cmd("sketch.line", {
    sketch: snR,
    points: [
      [backW / 2, 0],
      [backW / 2, -backCore],
      [-backW / 2, -backCore],
      [-backW / 2, 0],
    ],
    closed: false,
  });
  cmd("sketch.finish", {});

  const handleH = hasWoodHandle ? 18.0 : 0.0;
  const handleGap = hasWoodHandle ? 0.45 : 0.0;
  const zAtHandleFront = hasWoodHandle ? seatH + 0.3 - 10.0 * sa : seatH + 0.3 + ribDepth * sa;
  const backLen = Math.max(220, (chairH - zAtHandleFront) / ca - (handleH + handleGap));
  cmd("solid.extrude", { sketch: snR, distance: backLen, body_name: nBack });
  paint([nBack], fabricColor, 0.02, 0.88);
  bodies.push(nBack);

  // 5) Puxador superior maciço em madeira
  if (hasWoodHandle) {
    const nHandle = `${prefix}_Puxador`;
    const skHName = `Sk_${nHandle}`;
    const distH = backLen + handleGap;
    const origH = [
      orig0[0] + uz[0] * distH,
      orig0[1] + uz[1] * distH,
      orig0[2] + uz[2] * distH,
    ];
    const handleW = Math.max(120, backW - 36);
    const skH = cmd("sketch.create", {
      plane: { origin: origH, x_dir: bxDir, y_dir: byDir },
      name: skHName,
    });
    const snH = (skH && (skH.sketch || skH.name)) || skHName;
    cmd("sketch.line", {
      sketch: snH,
      points: [
        [-handleW / 2, -44],
        [handleW / 2, -44],
        [handleW / 2, -10],
        [-handleW / 2, -10],
      ],
      closed: true,
    });
    cmd("sketch.finish", {});
    cmd("solid.extrude", { sketch: snH, distance: handleH, body_name: nHandle });
    try {
      const topCenter = [
        origH[0] + uz[0] * handleH + byDir[0] * -27,
        origH[1] + uz[1] * handleH + byDir[1] * -27,
        origH[2] + uz[2] * handleH + byDir[2] * -27,
      ];
      cmd("solid.fillet", {
        body: nHandle,
        faces: [topCenter],
        radius: 2.5,
      });
    } catch (_e) {}
    paint([nHandle], woodColor, 0.05, 0.52);
    bodies.push(nHandle);
  }

  groupBodies(groupName || `Grupo_${prefix}`, bodies);
  return bodies;
}

function sculpturalDiningSet(
  tableL = 1600,
  tableW = 900,
  tableH = 778,
  topThick = 44,
  chairCount = 6,
  baseL = 0,
  baseW = 0,
  topCornerR = 45,
  baseStyle = "curva",
  ribCount = 8,
  chairPullOut = 125,
  woodColor = "#B47036",
  topMdfColor = "#DBD4C9",
  glassColor = "#F0ECE4",
  inlayColor = "#ECE7DF",
  fabricColor = "#DDD4C7",
  prefix = "Mesa"
) {
  const allBodies = sculpturalDiningTable(
    tableL, tableW, tableH, topThick, baseL, baseW, topCornerR, baseStyle,
    woodColor, topMdfColor, glassColor, inlayColor, prefix
  );
  const nChairs = Math.max(0, Math.min(14, Math.round(chairCount)));
  if (nChairs === 0) return allBodies;

  const L = Math.max(1000, Math.min(3200, tableL));
  const W = Math.max(700, Math.min(1400, tableW));
  const effBaseL = baseL > 0 ? baseL : Math.round(L * 0.5875);
  const effBaseW = baseW > 0 ? baseW : Math.round(W * 0.5333);
  const uSeatFront = Math.round(410 * 0.6585);
  const cySide = Math.max(W / 2 + chairPullOut, effBaseW / 2 + uSeatFront + 35);
  const cxHead = Math.max(L / 2 + chairPullOut, (effBaseL / 2) * 1.135 + uSeatFront + 45);
  const slots: Array<[number, number, number]> = [];

  if (nChairs === 2) {
    slots.push([0, cySide, -90], [0, -cySide, 90]);
  } else if (nChairs === 4) {
    const dx = Math.min(L * 0.24, Math.max(230, L / 2 - 260));
    slots.push([-dx, cySide, -90], [dx, cySide, -90], [-dx, -cySide, 90], [dx, -cySide, 90]);
  } else if (nChairs === 6) {
    const dx = Math.min(L * 0.24, Math.max(230, L / 2 - 260));
    slots.push(
      [-dx, cySide, -90],
      [dx, cySide, -90],
      [-dx, -cySide, 90],
      [dx, -cySide, 90],
      [-cxHead, 0, 0],
      [cxHead, 0, 180]
    );
  } else {
    const nPerSide = Math.ceil((nChairs - 2) / 2);
    const spanX = Math.max(320, L / 2 - 270);
    for (let i = 0; i < nPerSide; i++) {
      const fx = nPerSide === 1 ? 0 : -spanX + (2 * spanX * i) / (nPerSide - 1);
      slots.push([fx, cySide, -90]);
    }
    for (let i = 0; i < nPerSide && slots.length < nChairs - 2; i++) {
      const fx = nPerSide === 1 ? 0 : -spanX + (2 * spanX * i) / (nPerSide - 1);
      slots.push([fx, -cySide, 90]);
    }
    if (slots.length < nChairs) slots.push([-cxHead, 0, 0]);
    if (slots.length < nChairs) slots.push([cxHead, 0, 180]);
  }

  for (let i = 0; i < Math.min(nChairs, slots.length); i++) {
    const [cx, cy, yaw] = slots[i];
    const cPrefix = prefix === "Mesa" ? `Cad_${i + 1}` : `${prefix}_Cad_${i + 1}`;
    const cGroup = prefix === "Mesa" ? `Grupo_Cadeira_${i + 1}` : `Grupo_${cPrefix}`;
    const cBodies = upholsteredFlutedChair(
      cx, cy, yaw, 415, 410, 490, 1010, 420, 585, ribCount, 7.5, true,
      woodColor, fabricColor, cPrefix, cGroup
    );
    allBodies.push(...cBodies);
  }
  return allBodies;
}

// === ESTRUTURAS METÁLICAS: GALPÃO PARAMÉTRICO MULTI-MÓDULO (CHAPA METÁLICA + FRAME/SOLDAGEM + SÓLIDOS), 9 TRELIÇAS & PILAR TRELIÇADO ===
function _clipPolyHP(poly: number[][], a: number, b: number, c: number): number[][] {
  if (!poly || poly.length < 3) return [];
  const out: number[][] = [];
  const n = poly.length;
  for (let i = 0; i < n; i++) {
    const p1 = poly[i];
    const p2 = poly[(i + 1) % n];
    const d1 = a * p1[0] + b * p1[1] + c;
    const d2 = a * p2[0] + b * p2[1] + c;
    const in1 = d1 >= -1e-6;
    const in2 = d2 >= -1e-6;
    if (in1) out.push([p1[0], p1[1]]);
    if (in1 !== in2) {
      const den = d1 - d2;
      if (Math.abs(den) > 1e-12) {
        const t = d1 / den;
        out.push([p1[0] + (p2[0] - p1[0]) * t, p1[1] + (p2[1] - p1[1]) * t]);
      }
    }
  }
  const dedup: number[][] = [];
  for (const pt of out) {
    if (!dedup.length || Math.hypot(pt[0] - dedup[dedup.length - 1][0], pt[1] - dedup[dedup.length - 1][1]) > 0.05) {
      dedup.push(pt);
    }
  }
  if (dedup.length > 2 && Math.hypot(dedup[0][0] - dedup[dedup.length - 1][0], dedup[0][1] - dedup[dedup.length - 1][1]) <= 0.05) {
    dedup.pop();
  }
  return dedup.length >= 3 ? dedup : [];
}
function _polyArea(poly: number[][]): number {
  let s = 0;
  for (let i = 0; i < poly.length; i++) {
    const p = poly[i];
    const q = poly[(i + 1) % poly.length];
    s += p[0] * q[1] - q[0] * p[1];
  }
  return Math.abs(s) * 0.5;
}
function _barStrip(x1: number, z1: number, x2: number, z2: number, width: number, ext = 2500): number[][] {
  const dx = x2 - x1;
  const dz = z2 - z1;
  const len = Math.hypot(dx, dz) || 1;
  const ux = dx / len;
  const uz = dz / len;
  const nx = (-uz) * (width / 2);
  const nz = ux * (width / 2);
  const sx = x1 - ux * ext;
  const sz = z1 - uz * ext;
  const ex = x2 + ux * ext;
  const ez = z2 + uz * ext;
  return [
    [sx + nx, sz + nz],
    [ex + nx, ez + nz],
    [ex - nx, ez - nz],
    [sx - nx, sz - nz],
  ];
}
function _hpBelow(x1: number, z1: number, x2: number, z2: number, margin: number): number[] {
  const dx = x2 - x1;
  const dz = z2 - z1;
  const len = Math.hypot(dx, dz) || 1;
  const a = dz / len;
  const b = -dx / len;
  const c = -(a * x1 + b * z1) - margin;
  return [a, b, c];
}
function _hpAbove(x1: number, z1: number, x2: number, z2: number, margin: number): number[] {
  const dx = x2 - x1;
  const dz = z2 - z1;
  const len = Math.hypot(dx, dz) || 1;
  const a = -dz / len;
  const b = dx / len;
  const c = -(a * x1 + b * z1) - margin;
  return [a, b, c];
}
function _extrudePolysXZ(
  polys: number[][][],
  yCenter: number,
  depthY: number,
  skName: string,
  bodyNames: string[],
  hexColor: string,
  metallic = 0.72,
  roughness = 0.36
): string[] {
  const validPolys: number[][][] = [];
  const validNames: string[] = [];
  for (let i = 0; i < polys.length; i++) {
    if (polys[i] && polys[i].length >= 3 && _polyArea(polys[i]) >= 4.0) {
      validPolys.push(polys[i]);
      validNames.push(bodyNames[i]);
    }
  }
  if (!validPolys.length) return [];
  const sk = cmd("sketch.create", { plane: uprightXZ(yCenter + depthY / 2), name: skName });
  const sn = (sk && (sk.sketch || sk.name)) || skName;
  for (const poly of validPolys) {
    cmd("sketch.line", { sketch: sn, points: poly, closed: true });
  }
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sn, distance: depthY, body_names: validNames });
  paint(validNames, hexColor, metallic, roughness);
  return validNames;
}
function _steelPalette(colorMode = "engenharia") {
  const m = String(colorMode || "engenharia").toLowerCase();
  if (m === "galvanizado" || m === "cinza") {
    return {
      chord: "#8E99A8", vert: "#7A8696", diag: "#A0AAB8",
      purlin: "#64748B", gutter: "#CBD5E1", brace: "#94A3B8",
      plate: "#475569", concrete: "#BDB2A6",
    };
  }
  if (m === "pintado" || m === "azul") {
    return {
      chord: "#1E3A5F", vert: "#2B547E", diag: "#3B6E9C",
      purlin: "#64748B", gutter: "#CBD5E1", brace: "#94A3B8",
      plate: "#334155", concrete: "#C2A68C",
    };
  }
  return {
    chord: "#C81E1E", vert: "#1D4ED8", diag: "#EAB308",
    purlin: "#475569", gutter: "#CBD5E1", brace: "#94A3B8",
    plate: "#334155", concrete: "#C2A68C",
  };
}

function steelLatticeColumn(
  xCol = 0,
  yCol = 0,
  zBot = 824,
  zTop = 6498,
  colW = 500,
  chordX = 90,
  chordY = 100,
  webY = 76,
  panelPitch = 630,
  colorMode = "engenharia",
  prefix = "Pilar_1"
) {
  const pal = _steelPalette(colorMode);
  const bodies: string[] = [];
  const gap = 2.0;
  const hBar = 54;
  const dBar = 50;

  // Chapa de base (Z = zBot-22 .. zBot-2)
  const nPlate = `${prefix}_ChapaBase`;
  boxAt([xCol, yCol, zBot - 12], colW + 140, 260, 20, nPlate);
  paint([nPlate], pal.plate, 0.85, 0.32);
  bodies.push(nPlate);

  // 2 banzos verticais contínuos (vermelho)
  const xL0 = xCol - colW / 2;
  const xL1 = xL0 + chordX;
  const xR1 = xCol + colW / 2;
  const xR0 = xR1 - chordX;
  bodies.push(..._extrudePolysXZ(
    [
      [[xL0, zBot], [xL1, zBot], [xL1, zTop], [xL0, zTop]],
      [[xR0, zBot], [xR1, zBot], [xR1, zTop], [xR0, zTop]],
    ],
    yCol, chordY, `Sk_${prefix}_Banzos`,
    [`${prefix}_Banzo_E`, `${prefix}_Banzo_D`],
    pal.chord, 0.65, 0.36
  ));

  // Pontaletes horizontais (azul) + diagonais alternadas (amarelo)
  const nPanels = Math.max(4, Math.min(15, Math.round((zTop - zBot) / Math.max(350, panelPitch))));
  const dz = (zTop - zBot) / nPanels;
  const xInL = xL1 + gap;
  const xInR = xR0 - gap;
  const hPolys: number[][][] = [];
  const hNames: string[] = [];
  const zRowBot: number[] = [];
  const zRowTop: number[] = [];
  for (let i = 0; i <= nPanels; i++) {
    const zc = i === 0 ? zBot + hBar / 2 + 2 : i === nPanels ? zTop - hBar / 2 - 2 : zBot + i * dz;
    const zb = zc - hBar / 2;
    const zt = zc + hBar / 2;
    zRowBot.push(zb);
    zRowTop.push(zt);
    hPolys.push([[xInL, zb], [xInR, zb], [xInR, zt], [xInL, zt]]);
    hNames.push(`${prefix}_Pont_${i + 1}`);
  }
  bodies.push(..._extrudePolysXZ(hPolys, yCol, webY, `Sk_${prefix}_Pont`, hNames, pal.vert, 0.65, 0.36));

  const dPolys: number[][][] = [];
  const dNames: string[] = [];
  for (let i = 0; i < nPanels; i++) {
    const zLo = zRowTop[i] + gap;
    const zHi = zRowBot[i + 1] - gap;
    if (zHi - zLo < 20) continue;
    let poly = i % 2 === 0
      ? _barStrip(xInL, zLo, xInR, zHi, dBar, 800)
      : _barStrip(xInR, zLo, xInL, zHi, dBar, 800);
    poly = _clipPolyHP(poly, 1, 0, -xInL);
    poly = _clipPolyHP(poly, -1, 0, xInR);
    poly = _clipPolyHP(poly, 0, 1, -zLo);
    poly = _clipPolyHP(poly, 0, -1, zHi);
    dPolys.push(poly);
    dNames.push(`${prefix}_Diag_${i + 1}`);
  }
  bodies.push(..._extrudePolysXZ(dPolys, yCol, webY, `Sk_${prefix}_Diag`, dNames, pal.diag, 0.60, 0.38));
  return bodies;
}

function steelTruss(
  xCenter = 0,
  yPos = 0,
  spanX = 18000,
  zBase = 6552,
  hEave = 500,
  riseH = 0,
  trussStyle = "tesoura_quebrada",
  panelsPerHalf = 8,
  chordH = 100,
  chordY = 90,
  webW = 58,
  webY = 70,
  colorMode = "engenharia",
  prefix = "Tes_1"
) {
  const pal = _steelPalette(colorMode);
  const style = String(trussStyle || "tesoura_quebrada").toLowerCase();
  const halfS = spanX / 2;
  const gap = 2.0;
  const effRise = riseH > 0 ? riseH : Math.round(halfS * 0.172);
  let topSegs: Array<{ x1: number; z1: number; x2: number; z2: number }> = [];
  let botSegs: Array<{ x1: number; z1: number; x2: number; z2: number }> = [];
  let xs: number[] = [];
  let zEaveTop = zBase + hEave;
  let zRidgeTop = zEaveTop + effRise;
  let effEave = hEave;

  if (style === "tesoura_quebrada") {
    effEave = Math.max(260, hEave);
    zEaveTop = zBase + effEave;
    zRidgeTop = zEaveTop + effRise;
    const shoeLen = Math.min(800, Math.round(halfS * 0.11));
    const flatHalf = Math.min(Math.round(halfS * 0.444), Math.max(1000, halfS - shoeLen - 500));
    const botLift = Math.max(220, Math.min(Math.round(effRise * 0.48), Math.round(spanX * 0.042)));
    topSegs = [
      { x1: -halfS, z1: zEaveTop, x2: 0, z2: zRidgeTop },
      { x1: 0, z1: zRidgeTop, x2: halfS, z2: zEaveTop },
    ];
    botSegs = [
      { x1: -halfS, z1: zBase, x2: -halfS + shoeLen, z2: zBase },
      { x1: -halfS + shoeLen, z1: zBase, x2: -flatHalf, z2: zBase + botLift },
      { x1: -flatHalf, z1: zBase + botLift, x2: flatHalf, z2: zBase + botLift },
      { x1: flatHalf, z1: zBase + botLift, x2: halfS - shoeLen, z2: zBase },
      { x1: halfS - shoeLen, z1: zBase, x2: halfS, z2: zBase },
    ];
    const nAng = Math.max(2, Math.round(panelsPerHalf * 0.45));
    const nFlt = Math.max(2, Math.round(panelsPerHalf * 0.45));
    const leftXs: number[] = [-halfS, -halfS + shoeLen];
    for (let i = 1; i <= nAng; i++) {
      leftXs.push(-halfS + shoeLen + ((-flatHalf) - (-halfS + shoeLen)) * (i / nAng));
    }
    for (let i = 1; i <= nFlt; i++) {
      leftXs.push(-flatHalf + flatHalf * (i / nFlt));
    }
    xs = [...leftXs];
    for (let i = leftXs.length - 2; i >= 0; i--) xs.push(-leftXs[i]);
  } else if (style.startsWith("uma_agua")) {
    effEave = Math.max(240, hEave);
    zEaveTop = zBase + effEave;
    zRidgeTop = zEaveTop + effRise;
    topSegs = [{ x1: -halfS, z1: zRidgeTop, x2: halfS, z2: zEaveTop }];
    botSegs = [{ x1: -halfS, z1: zBase, x2: halfS, z2: zBase }];
    const nPan = Math.max(6, Math.round(panelsPerHalf * 1.25));
    for (let i = 0; i <= nPan; i++) xs.push(-halfS + (spanX * i) / nPan);
  } else if (style.startsWith("plana")) {
    effEave = Math.max(550, hEave > 550 ? hEave : Math.round(spanX * 0.075));
    zEaveTop = zBase + effEave;
    zRidgeTop = zEaveTop;
    topSegs = [{ x1: -halfS, z1: zEaveTop, x2: halfS, z2: zEaveTop }];
    botSegs = [{ x1: -halfS, z1: zBase, x2: halfS, z2: zBase }];
    const nPan = Math.max(6, Math.round(panelsPerHalf) * 2);
    for (let i = 0; i <= nPan; i++) xs.push(-halfS + (spanX * i) / nPan);
  } else {
    effEave = style.includes("triangular") ? Math.max(150, Math.round(chordH * 1.5)) : Math.max(240, hEave);
    zEaveTop = zBase + effEave;
    zRidgeTop = zEaveTop + effRise;
    topSegs = [
      { x1: -halfS, z1: zEaveTop, x2: 0, z2: zRidgeTop },
      { x1: 0, z1: zRidgeTop, x2: halfS, z2: zEaveTop },
    ];
    botSegs = [
      { x1: -halfS, z1: zBase, x2: 0, z2: zBase },
      { x1: 0, z1: zBase, x2: halfS, z2: zBase },
    ];
    const nH = Math.max(3, Math.round(panelsPerHalf));
    for (let i = 0; i <= nH * 2; i++) xs.push(-halfS + (spanX * i) / (nH * 2));
  }

  const bodies: string[] = [];

  // 1) Banzos (vermelho) com emenda vertical limpa em cada dobra e cumeeira
  const cPolys: number[][][] = [];
  const cNames: string[] = [];
  topSegs.forEach((sg, idx) => {
    let poly = _barStrip(xCenter + sg.x1, sg.z1, xCenter + sg.x2, sg.z2, chordH, 800);
    poly = _clipPolyHP(poly, 1, 0, -(xCenter + sg.x1 + gap / 2));
    poly = _clipPolyHP(poly, -1, 0, xCenter + sg.x2 - gap / 2);
    cPolys.push(poly);
    cNames.push(`${prefix}_BanzoSup_${idx + 1}`);
  });
  botSegs.forEach((sg, idx) => {
    let poly = _barStrip(xCenter + sg.x1, sg.z1, xCenter + sg.x2, sg.z2, chordH, 800);
    poly = _clipPolyHP(poly, 1, 0, -(xCenter + sg.x1 + gap / 2));
    poly = _clipPolyHP(poly, -1, 0, xCenter + sg.x2 - gap / 2);
    cPolys.push(poly);
    cNames.push(`${prefix}_BanzoInf_${idx + 1}`);
  });
  bodies.push(..._extrudePolysXZ(cPolys, yPos, chordY, `Sk_${prefix}_Banzos`, cNames, pal.chord, 0.65, 0.36));

  // 2) Pontaletes verticais (azul)
  const hasVert: boolean[] = [];
  const vPolys: number[][][] = [];
  const vNames: string[] = [];
  const includeEnds = effEave >= chordH * 1.9;
  for (let i = 0; i < xs.length; i++) {
    const x = xs[i];
    const isEnd = i === 0 || i === xs.length - 1;
    if (style === "plana_warren" && !isEnd) {
      hasVert.push(false);
      continue;
    }
    if (isEnd && !includeEnds) {
      hasVert.push(false);
      continue;
    }
    const xl = Math.max(xCenter - halfS + gap, xCenter + x - webW / 2);
    const xr = Math.min(xCenter + halfS - gap, xCenter + x + webW / 2);
    if (xr - xl < 12) {
      hasVert.push(false);
      continue;
    }
    let poly: number[][] = [
      [xl, zBase - 500], [xr, zBase - 500], [xr, zRidgeTop + 500], [xl, zRidgeTop + 500],
    ];
    for (const sg of topSegs) {
      if (x >= sg.x1 - webW && x <= sg.x2 + webW) {
        const hp = _hpBelow(xCenter + sg.x1, sg.z1, xCenter + sg.x2, sg.z2, chordH / 2 + gap);
        poly = _clipPolyHP(poly, hp[0], hp[1], hp[2]);
      }
    }
    for (const sg of botSegs) {
      if (x >= sg.x1 - webW && x <= sg.x2 + webW) {
        const hp = _hpAbove(xCenter + sg.x1, sg.z1, xCenter + sg.x2, sg.z2, chordH / 2 + gap);
        poly = _clipPolyHP(poly, hp[0], hp[1], hp[2]);
      }
    }
    if (poly.length >= 3 && _polyArea(poly) >= 120) {
      hasVert.push(true);
      vPolys.push(poly);
      vNames.push(`${prefix}_Pont_${i + 1}`);
    } else {
      hasVert.push(false);
    }
  }
  bodies.push(..._extrudePolysXZ(vPolys, yPos, webY, `Sk_${prefix}_Pont`, vNames, pal.vert, 0.65, 0.36));

  // 3) Diagonais (amarelo) cortadas exatamente pelos 4 semi-planos
  function _evalSeg(segs: Array<{ x1: number; z1: number; x2: number; z2: number }>, xMid: number) {
    for (const sg of segs) {
      if (xMid >= sg.x1 - 1e-4 && xMid <= sg.x2 + 1e-4) return sg;
    }
    return segs[0];
  }
  function _zOnSeg(sg: { x1: number; z1: number; x2: number; z2: number }, x: number): number {
    const t = Math.abs(sg.x2 - sg.x1) > 1e-6 ? (x - sg.x1) / (sg.x2 - sg.x1) : 0;
    return sg.z1 + (sg.z2 - sg.z1) * t;
  }

  const dPolys: number[][][] = [];
  const dNames: string[] = [];
  for (let i = 0; i < xs.length - 1; i++) {
    const xa = xs[i];
    const xb = xs[i + 1];
    const xMid = (xa + xb) / 2;
    const tSeg = _evalSeg(topSegs, xMid);
    const bSeg = _evalSeg(botSegs, xMid);
    const zTa = _zOnSeg(tSeg, xa), zTb = _zOnSeg(tSeg, xb);
    const zBa = _zOnSeg(bSeg, xa), zBb = _zOnSeg(bSeg, xb);
    let goUpRight = true;
    if (style === "plana_warren") {
      goUpRight = i % 2 === 0;
    } else if (style.startsWith("uma_agua")) {
      goUpRight = style.includes("howe");
    } else if (style.includes("howe")) {
      goUpRight = xMid < 0;
    } else {
      goUpRight = xMid >= 0;
    }
    let poly = goUpRight
      ? _barStrip(xCenter + xa, zBa, xCenter + xb, zTb, webW, 1200)
      : _barStrip(xCenter + xa, zTa, xCenter + xb, zBb, webW, 1200);
    const xLeftBound = xCenter + xa + (hasVert[i] ? webW / 2 : 0) + gap;
    const xRightBound = xCenter + xb - (hasVert[i + 1] ? webW / 2 : 0) - gap;
    if (xRightBound - xLeftBound < 25) continue;
    poly = _clipPolyHP(poly, 1, 0, -xLeftBound);
    poly = _clipPolyHP(poly, -1, 0, xRightBound);
    const hpT = _hpBelow(xCenter + tSeg.x1, tSeg.z1, xCenter + tSeg.x2, tSeg.z2, chordH / 2 + gap);
    const hpB = _hpAbove(xCenter + bSeg.x1, bSeg.z1, xCenter + bSeg.x2, bSeg.z2, chordH / 2 + gap);
    poly = _clipPolyHP(poly, hpT[0], hpT[1], hpT[2]);
    poly = _clipPolyHP(poly, hpB[0], hpB[1], hpB[2]);
    if (poly.length >= 3 && _polyArea(poly) >= 180) {
      dPolys.push(poly);
      dNames.push(`${prefix}_Diag_${i + 1}`);
    }
  }
  bodies.push(..._extrudePolysXZ(dPolys, yPos, webY, `Sk_${prefix}_Diag`, dNames, pal.diag, 0.60, 0.38));

  return { bodies, topSegs, botSegs, zEaveTop, zRidgeTop };
}

function steelGutter(
  kind = "lateral",
  xPos = 9018,
  zBot = 6887,
  yStart = -12650,
  yEnd = 12650,
  thick = 2.0,
  flipX = false,
  color = "#CBD5E1",
  name = "Calha_1"
) {
  const ruleName = `Calha_Galv_${String(thick).replace(".", "_")}mm`;
  try {
    cmd("sheet.manage_rules", {
      name: ruleName,
      thickness: thick,
      bend_radius: Math.max(2.0, thick * 1.5),
      k_factor: 0.42,
      active: true,
    });
  } catch (_e) {}
  let pts: number[][] = [];
  if (kind === "central") {
    pts = [
      [xPos - 190, zBot + 122],
      [xPos - 150, zBot + 122],
      [xPos - 150, zBot + 22],
      [xPos, zBot],
      [xPos + 150, zBot + 22],
      [xPos + 150, zBot + 122],
      [xPos + 170, zBot + 122],
    ];
  } else {
    const s = flipX ? -1 : 1;
    pts = [
      [xPos, zBot + 189],
      [xPos, zBot],
      [xPos + s * 250, zBot],
      [xPos + s * 250, zBot + 100],
      [xPos + s * 180, zBot + 170],
      [xPos + s * 200, zBot + 170],
    ];
  }
  const skName = `Sk_${name}`;
  const sk = cmd("sketch.create", { plane: uprightXZ(yEnd), name: skName });
  const sn = (sk && (sk.sketch || sk.name)) || skName;
  const lr = cmd("sketch.line", { sketch: sn, points: pts, closed: false });
  const curves = (lr && (lr.curves || lr.lines || lr.created)) || pts.slice(0, -1).map((_: any, i: number) => `l${i + 1}`);
  cmd("sketch.finish", {});
  cmd("sheet.flange", {
    type: "contour",
    sketch: sn,
    curves,
    distance: yEnd - yStart,
    rule: ruleName,
    body_name: name,
  });
  paint([name], color, 0.85, 0.25);
  return name;
}

function steelWarehouse(
  spanX = 18000,
  lengthY = 25000,
  eaveH = 6500,
  bayCount = 0,
  naves = 1,
  trussStyle = "tesoura_quebrada",
  hEave = 500,
  riseH = 0,
  colW = 500,
  includeFoundations = true,
  includeGutters = true,
  includeBracing = true,
  gableFlatTruss = false,
  colorMode = "engenharia",
  prefix = "Galpao"
) {
  const pal = _steelPalette(colorMode);
  const nNaves = Math.max(1, Math.min(3, Math.round(naves)));
  const totalW = spanX * nNaves;
  const nBays = bayCount > 0 ? Math.max(1, Math.min(12, Math.round(bayCount))) : Math.max(2, Math.min(10, Math.round(lengthY / 5000)));
  const bayLen = lengthY / nBays;
  const yFrames: number[] = [];
  for (let k = 0; k <= nBays; k++) yFrames.push(-lengthY / 2 + k * bayLen);

  const pedestalH = includeFoundations ? 800 : 0;
  const zColBot = pedestalH + 24;
  const zColTop = eaveH - 2;
  const zTrussBase = eaveH + 52;
  const chordH = 100;
  const navSpan = nNaves > 1 ? spanX - 10 : spanX;
  const panelsPerHalf = Math.max(4, Math.min(10, Math.round(navSpan / 2250)));

  const colXs: number[] = [];
  for (let r = 0; r <= nNaves; r++) {
    if (r === 0) colXs.push(-totalW / 2 + colW / 2);
    else if (r === nNaves) colXs.push(totalW / 2 - colW / 2);
    else colXs.push(-totalW / 2 + r * spanX);
  }

  const grpFound: string[] = [];
  const grpCols: string[] = [];
  const grpTrusses: string[] = [];
  const grpPurlins: string[] = [];
  const grpGutters: string[] = [];
  const grpBrace: string[] = [];

  // 1) Fundações (blocos/arranques + vigas baldrame)
  if (includeFoundations) {
    colXs.forEach((xc, r) => {
      yFrames.forEach((yf, k) => {
        const nPed = `${prefix}_Bloco_E${r + 1}_P${k + 1}`;
        boxAt([xc, yf, pedestalH / 2], colW + 240, 520, pedestalH, nPed);
        paint([nPed], pal.concrete, 0.02, 0.85);
        grpFound.push(nPed);
      });
      for (let k = 0; k < nBays; k++) {
        const ym = (yFrames[k] + yFrames[k + 1]) / 2;
        const nBald = `${prefix}_Baldrame_E${r + 1}_V${k + 1}`;
        boxAt([xc, ym, pedestalH - 190], 260, Math.max(100, bayLen - 526), 380, nBald);
        paint([nBald], pal.concrete, 0.02, 0.85);
        grpFound.push(nBald);
      }
    });
  }

  // 2) Pilares metálicos treliçados
  colXs.forEach((xc, r) => {
    yFrames.forEach((yf, k) => {
      grpCols.push(...steelLatticeColumn(
        xc, yf, zColBot, zColTop, colW, 90, 100, 76, 630, colorMode,
        `${prefix}_Pilar_E${r + 1}_P${k + 1}`
      ));
    });
  });

  // 3) Tesouras e oitões
  let refTrussInfo: any = null;
  for (let n = 0; n < nNaves; n++) {
    const xNav = -totalW / 2 + (n + 0.5) * spanX;
    for (let k = 0; k <= nBays; k++) {
      const kStyle = gableFlatTruss && (k === 0 || k === nBays) && trussStyle === "tesoura_quebrada"
        ? "duas_aguas_pratt_beiral"
        : trussStyle;
      const tInfo = steelTruss(
        xNav, yFrames[k], navSpan, zTrussBase, hEave, riseH, kStyle, panelsPerHalf,
        chordH, 90, 58, 70, colorMode,
        `${prefix}_Tes_N${n + 1}_P${k + 1}`
      );
      grpTrusses.push(...tInfo.bodies);
      if (k === Math.floor(nBays / 2) || !refTrussInfo) refTrussInfo = tInfo;
    }
  }

  // 4) Terças de cobertura — MÓDULO SOLDAGEM & PERFIS (frame.member channel 100x50x3x4)
  const yOverStart = -lengthY / 2 - 150;
  const yOverEnd = lengthY / 2 + 150;
  for (let n = 0; n < nNaves; n++) {
    const xNav = -totalW / 2 + (n + 0.5) * spanX;
    refTrussInfo.topSegs.forEach((sg: any, si: number) => {
      const dx = sg.x2 - sg.x1;
      const dz = sg.z2 - sg.z1;
      const slopeLen = Math.hypot(dx, dz) || 1;
      const slopeDeg = (Math.atan2(dz, dx) * 180) / Math.PI;
      const nOutX = -dz / slopeLen;
      const nOutZ = dx / slopeLen;
      const nPurlins = Math.max(4, Math.min(8, Math.round(slopeLen / 1500)));
      const t0 = Math.min(0.15, 280 / slopeLen);
      const t1 = Math.max(0.85, 1 - 280 / slopeLen);
      for (let pi = 0; pi < nPurlins; pi++) {
        const t = nPurlins === 1 ? 0.5 : t0 + (t1 - t0) * (pi / (nPurlins - 1));
        const px = xNav + sg.x1 + dx * t + nOutX * (chordH / 2 + 64);
        const pz = sg.z1 + dz * t + nOutZ * (chordH / 2 + 64);
        const pName = `${prefix}_Terca_N${n + 1}_A${si + 1}_${pi + 1}`;
        const skPName = `Sk_${pName}`;
        const skP = cmd("sketch.create", { plane: { origin: [0, 0, pz], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: skPName });
        const snP = (skP && (skP.sketch || skP.name)) || skPName;
        cmd("sketch.line", { sketch: snP, points: [[px, yOverStart], [px, yOverEnd]], closed: false });
        cmd("sketch.finish", {});
        cmd("frame.member", {
          sketch: snP,
          profile: { kind: "channel", height: 100, width: 50, web: 3, flange: 4 },
          corner: "butt",
          anchor: "center",
          angle: -slopeDeg,
          body_name: pName,
        });
        paint([pName], pal.purlin, 0.65, 0.40);
        grpPurlins.push(pName);
      }
    });
  }

  // 5) Calhas dobradas — MÓDULO CHAPA METÁLICA (sheet.flange contour)
  if (includeGutters && refTrussInfo) {
    const zEaveTop = refTrussInfo.zEaveTop;
    const gL = steelGutter("lateral", -totalW / 2 - 18, zEaveTop - 165, yOverStart, yOverEnd, 2.0, true, pal.gutter, `${prefix}_Calha_Lat_E`);
    const gR = steelGutter("lateral", totalW / 2 + 18, zEaveTop - 165, yOverStart, yOverEnd, 2.0, false, pal.gutter, `${prefix}_Calha_Lat_D`);
    grpGutters.push(gL, gR);
    if (nNaves >= 2) {
      const s0 = refTrussInfo.topSegs[0];
      const valleySlope = Math.abs(s0.z2 - s0.z1) / Math.max(1, Math.abs(s0.x2 - s0.x1));
      const zBotCen = Math.max(zEaveTop + 62, zEaveTop + chordH / 2 + 155 * valleySlope + 10 - 22);
      for (let r = 1; r < nNaves; r++) {
        const xSeam = -totalW / 2 + r * spanX;
        grpGutters.push(steelGutter("central", xSeam, zBotCen, yOverStart, yOverEnd, 2.0, false, pal.gutter, `${prefix}_Calha_Central_${r}`));
      }
    }
  }

  // 6) Vigas de beiral (frame.member rect_tube 80x80x3) + Contraventamentos em X (Ø22 mm)
  if (includeBracing) {
    colXs.forEach((xc, r) => {
      for (let k = 0; k < nBays; k++) {
        const vName = `${prefix}_VigaBeiral_E${r + 1}_V${k + 1}`;
        const skVName = `Sk_${vName}`;
        const skV = cmd("sketch.create", { plane: { origin: [0, 0, eaveH - 85], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: skVName });
        const snV = (skV && (skV.sketch || skV.name)) || skVName;
        cmd("sketch.line", { sketch: snV, points: [[xc, yFrames[k] + 58], [xc, yFrames[k + 1] - 58]], closed: false });
        cmd("sketch.finish", {});
        cmd("frame.member", {
          sketch: snV,
          profile: { kind: "rect_tube", width: 80, height: 80, wall: 3 },
          corner: "butt",
          anchor: "center",
          body_name: vName,
        });
        paint([vName], pal.brace, 0.78, 0.30);
        grpBrace.push(vName);
      }
    });

    const braceBays = nBays >= 2 ? [0, nBays - 1] : [0];
    for (const bk of braceBays) {
      const ya = yFrames[bk] + 95;
      const yb = yFrames[bk + 1] - 95;
      for (let n = 0; n < nNaves; n++) {
        const xNav = -totalW / 2 + (n + 0.5) * spanX;
        refTrussInfo.topSegs.forEach((sg: any, si: number) => {
          const dx = sg.x2 - sg.x1;
          const dz = sg.z2 - sg.z1;
          const sl = Math.hypot(dx, dz) || 1;
          const nOutX = -dz / sl;
          const nOutZ = dx / sl;
          const xa = xNav + sg.x1 + dx * 0.2;
          const za = sg.z1 + dz * 0.2;
          const xb = xNav + sg.x1 + dx * 0.8;
          const zb = sg.z1 + dz * 0.8;
          const rA = `${prefix}_ContraX_N${n + 1}_V${bk + 1}_A${si + 1}_1`;
          const rB = `${prefix}_ContraX_N${n + 1}_V${bk + 1}_A${si + 1}_2`;
          tube([xa + nOutX * 16, ya, za + nOutZ * 16], [xb + nOutX * 16, yb, zb + nOutZ * 16], 22, rA);
          tube([xa - nOutX * 16, yb, za - nOutZ * 16], [xb - nOutX * 16, ya, zb - nOutZ * 16], 22, rB);
          paint([rA, rB], pal.brace, 0.86, 0.28);
          grpBrace.push(rA, rB);
        });
      }
    }
  }

  groupBodies("Grupo_Fundacoes", grpFound);
  groupBodies("Grupo_Pilares", grpCols);
  groupBodies("Grupo_Tesouras", grpTrusses);
  groupBodies("Grupo_Tercas_Cobertura", grpPurlins);
  groupBodies("Grupo_Calhas_Chapa", grpGutters);
  groupBodies("Grupo_Contraventamentos", grpBrace);
  try {
    cmd("browser.visibility", { visible: false, folder: "sketches" });
  } catch (_e) {}
  return [...grpFound, ...grpCols, ...grpTrusses, ...grpPurlins, ...grpGutters, ...grpBrace];
}

// === SUPERFÍCIES AUTOMOTIVAS CLASSE-A (surface.loft / surface.revolve / surface.thicken) & 4x4 CLÁSSICO (SCOUT 800A MOAB) ===
function surfaceLoftThicken(
  sections: Array<{ plane: any; points: number[][]; skName: string }>,
  thickness: number,
  bodyName: string,
  hexColor: string,
  metallic = 0.22,
  roughness = 0.14
): string {
  const loftSecs: Array<{ sketch: string; curves?: string[] }> = [];
  for (const sec of sections) {
    const sk = cmd("sketch.create", { plane: sec.plane, name: sec.skName });
    const sn = (sk && (sk.sketch || sk.name)) || sec.skName;
    const sp = cmd("sketch.spline.fit_point", { sketch: sn, points: sec.points });
    cmd("sketch.finish", {});
    const curves = (sp && (sp.curves || sp.created || (sp.id ? [sp.id] : null))) || undefined;
    const entry: any = { sketch: sn };
    if (curves) entry.curves = curves;
    loftSecs.push(entry);
  }
  const tmpName = `TmpSurf_${bodyName}`;
  cmd("surface.loft", { sections: loftSecs, body_name: tmpName });
  cmd("surface.thicken", { bodies: [tmpName], thickness, operation: "new", body_name: bodyName });
  try { cmd("solid.remove", { bodies: [tmpName] }); } catch (_e) {}
  paint([bodyName], hexColor, metallic, roughness);
  return bodyName;
}

function surfaceRevolveThicken(
  plane: any,
  pts2d: number[][],
  axis: string,
  angleDeg: number,
  thickness: number,
  bodyName: string,
  hexColor: string,
  metallic = 0.90,
  roughness = 0.12
): string {
  const skName = `Sk_${bodyName}`;
  const sk = cmd("sketch.create", { plane, name: skName });
  const sn = (sk && (sk.sketch || sk.name)) || skName;
  const sp = cmd("sketch.spline.fit_point", { sketch: sn, points: pts2d });
  cmd("sketch.finish", {});
  const curves = (sp && (sp.curves || sp.created || (sp.id ? [sp.id] : null))) || ["s1"];
  const tmpName = `TmpRev_${bodyName}`;
  cmd("surface.revolve", { sketch: sn, curves, axis, angle: angleDeg, body_name: tmpName });
  cmd("surface.thicken", { bodies: [tmpName], thickness, operation: "new", body_name: bodyName });
  try { cmd("solid.remove", { bodies: [tmpName] }); } catch (_e) {}
  paint([bodyName], hexColor, metallic, roughness);
  return bodyName;
}

function classicOffroad4x4(
  carL = 3920,
  carW = 1740,
  wheelbase = 2440,
  tireD = 780,
  liftMm = 0,
  roofStyle = "aberto",
  bodyColor = "#0E95A8",
  interiorColor = "#6B3E26",
  trimColor = "#1A1E24",
  chromeColor = "#DCE3EC",
  prefix = "Scout"
) {
  const S = Math.max(0.85, Math.min(1.25, carL / 3920));
  const halfW = Math.max(780, Math.min(1000, carW / 2));
  const tireR = Math.max(330, Math.min(480, tireD / 2));
  const zLift = Math.max(-40, Math.min(200, liftMm + (tireD - 780) * 0.5));
  const xF = Math.round(wheelbase * 0.516);
  const xR = xF - wheelbase;
  const xNose = Math.round(carL * 0.476);
  const xTail = -xNose;
  const roof = String(roofStyle || "aberto").toLowerCase();

  const grpBody: string[] = [];
  const grpSheet: string[] = [];
  const grpFace: string[] = [];
  const grpChassis: string[] = [];
  const grpInterior: string[] = [];
  const grpWheels: string[] = [];

  // ── 1) MONOBLOCO ESTANQUE ZERO-GAP (solid.loft 8 seções NURBS + 7 recortes cirúrgicos) + CAPÔ CLASSE-A ──
  function _makeClosedBodySec(skName: string, xPos: number, ySill: number, yMid: number, yTop: number, zSill: number, zTop: number) {
    const sk = cmd("sketch.create", {
      plane: { origin: [xPos, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
      name: skName,
    });
    const sn = (sk && (sk.sketch || sk.name)) || skName;
    cmd("sketch.spline.fit_point", {
      sketch: sn,
      points: [
        [ySill, zSill],
        [yMid, zSill + (zTop - zSill) * 0.48],
        [yMid - 4, zSill + (zTop - zSill) * 0.84],
        [yTop, zTop],
      ],
    });
    cmd("sketch.spline.fit_point", {
      sketch: sn,
      points: [
        [yTop, zTop],
        [yTop * 0.5, zTop + 14],
        [0, zTop + 20],
        [-yTop * 0.5, zTop + 14],
        [-yTop, zTop],
      ],
    });
    cmd("sketch.spline.fit_point", {
      sketch: sn,
      points: [
        [-yTop, zTop],
        [-(yMid - 4), zSill + (zTop - zSill) * 0.84],
        [-yMid, zSill + (zTop - zSill) * 0.48],
        [-ySill, zSill],
      ],
    });
    cmd("sketch.line", { sketch: sn, points: [[-ySill, zSill], [ySill, zSill]], closed: false });
    cmd("sketch.finish", {});
    return { sketch: sn };
  }

  const monoName = `${prefix}_Monobloco`;
  const secDefs = [
    [xNose,              halfW - 70, halfW - 40, halfW - 80, 560, 1118],
    [xNose - 80,         halfW - 38, halfW,      halfW - 42, 535, 1136],
    [xF,                 halfW - 35, halfW + 2,  halfW - 38, 532, 1158],
    [Math.round(620*S),  halfW - 35, halfW + 2,  halfW - 38, 532, 1174],
    [Math.round(-400*S), halfW - 35, halfW + 2,  halfW - 38, 532, 1175],
    [xR,                 halfW - 35, halfW + 2,  halfW - 38, 532, 1175],
    [xTail + 80,         halfW - 38, halfW,      halfW - 42, 534, 1173],
    [xTail,              halfW - 65, halfW - 34, halfW - 74, 558, 1168],
  ];
  const bSecs = secDefs.map((sd, idx) =>
    _makeClosedBodySec(`Sk_${prefix}_B${idx + 1}`, sd[0], sd[1], sd[2], sd[3], sd[4] + zLift, sd[5] + zLift)
  );
  cmd("solid.loft", { sections: bSecs, body_name: monoName });

  function _cutBox(center: number[], l: number, w: number, h: number, name: string) {
    boxAt(center, l, w, h, name);
    cmd("solid.combine", { target: monoName, tools: [name], operation: "cut", keep_tools: false });
  }

  // Cut 1: cabine aberta (piso integral Z<=568, parede corta-fogo integral X>=560*S!)
  const cabX0 = xR + 465;
  const cabX1 = Math.round(560 * S);
  const cabW = (halfW - 130) * 2;
  _cutBox([(cabX0 + cabX1) / 2, 0, 974 + zLift], cabX1 - cabX0, cabW, 812, `${prefix}_CutCab`);

  // Cut 2: piso da caçamba entre caixas de roda traseiras integrais
  const bedX0 = xTail + 75;
  const bedX1 = xR + 470;
  _cutBox([(bedX0 + bedX1) / 2, 0, 974 + zLift], bedX1 - bedX0, 1124, 812, `${prefix}_CutBedLow`);

  // Cut 3: espaço superior da caçamba acima das caixas de roda integrais
  const zBedTubTop = Math.max(918 + zLift * 0.5, tireD + 138);
  _cutBox([(bedX0 + bedX1) / 2, 0, (zBedTubTop + 1380 + zLift) / 2], bedX1 - bedX0, cabW, (1380 + zLift) - zBedTubTop, `${prefix}_CutBedUp`);

  // Cut 4: alojamento recuado da tampa traseira
  _cutBox([xTail + 22, 0, 946 + zLift], 116, 1212, 668, `${prefix}_CutTail`);

  // Cut 5: bolso fundo da grade cromada e faróis
  _cutBox([xNose - 1, 0, 896 + zLift], 112, 1490, 296, `${prefix}_CutGrille`);

  // Cut 6: bolso do capô (bordas contínuas nos 4 lados — ZERO frestas!)
  const hX0 = Math.round(625 * S);
  const hX1 = xNose - 80;
  _cutBox([(hX0 + hX1) / 2, 0, 1226 + zLift], hX1 - hX0, 1312, 228, `${prefix}_CutHood`);

  // Cut 7: 4 arcos de roda nos flancos externos (preservando paredes internas 20 mm!)
  function _cutArchMono(xWheel: number, side: number, name: string) {
    const halfOpen = tireR + 88;
    const archTopZ = tireD + 108 + zLift * 0.5;
    const yStart = side > 0 ? halfW + 180 : -582;
    const sk = cmd("sketch.create", { plane: uprightXZ(yStart), name: `Sk_${name}` });
    const sn = (sk && (sk.sketch || sk.name)) || `Sk_${name}`;
    cmd("sketch.line", {
      sketch: sn,
      points: [
        [xWheel - halfOpen, 420 + zLift * 0.4],
        [xWheel + halfOpen, 420 + zLift * 0.4],
        [xWheel + halfOpen - 40, archTopZ - 140],
        [xWheel + halfOpen - 175, archTopZ],
        [xWheel - halfOpen + 175, archTopZ],
        [xWheel - halfOpen + 40, archTopZ - 140],
      ],
      closed: true,
    });
    cmd("sketch.finish", {});
    cmd("solid.extrude", { sketch: sn, distance: 480, body_name: name });
    cmd("solid.combine", { target: monoName, tools: [name], operation: "cut", keep_tools: false });
  }
  _cutArchMono(xF, 1, `${prefix}_CutAF_E`);
  _cutArchMono(xF, -1, `${prefix}_CutAF_D`);
  _cutArchMono(xR, 1, `${prefix}_CutAR_E`);
  _cutArchMono(xR, -1, `${prefix}_CutAR_D`);
  paint([monoName], bodyColor, 0.22, 0.14);
  grpBody.push(monoName);

  // Capô esculpido Classe-A (surface.loft + surface.thicken) encaixado no bolso com shutline uniforme de 3 mm!
  const hoodXs = [xNose - 83, Math.round(xNose * 0.76), Math.round(xNose * 0.55), Math.round(628 * S)];
  const hoodZEs = [1138, 1152, 1166, 1178];
  const hoodZCs = [1168, 1185, 1200, 1212];
  const hoodBs = [22, 25, 26, 20];
  const hoodSecs = hoodXs.map((xp, i) => {
    const hw = 653, ze = hoodZEs[i] + zLift, zc = hoodZCs[i] + zLift, bg = hoodBs[i];
    return {
      plane: { origin: [xp, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
      skName: `Sk_${prefix}_Capo_${i + 1}`,
      points: [
        [-hw, ze], [-hw * 0.88, zc - 8], [-hw * 0.48, zc], [-hw * 0.22, zc + 5],
        [0, zc + bg], [hw * 0.22, zc + 5], [hw * 0.48, zc], [hw * 0.88, zc - 8], [hw, ze],
      ],
    };
  });
  grpBody.push(surfaceLoftThicken(hoodSecs, 22, `${prefix}_Capo`, bodyColor, 0.22, 0.14));

  // Emblema cromado frontal assentado no topo da travessa frontal (à frente do capô)
  const nOrn = `${prefix}_Emblema_Capo`;
  boxAt([xNose - 40, 0, 1168 + zLift], 20, 26, 22, nOrn);
  paint([nOrn], chromeColor, 0.94, 0.12);
  grpBody.push(nOrn);

  // Variação de teto / capota
  if (roof === "santo_antonio") {
    const yRb = halfW - 180;
    const nRbL = `${prefix}_SantoAnt_E`, nRbR = `${prefix}_SantoAnt_D`, nRbT = `${prefix}_SantoAnt_Top`;
    const nRbK1 = `${prefix}_SantoAnt_Escora_E`, nRbK2 = `${prefix}_SantoAnt_Escora_D`;
    hollowTube([-320 * S, yRb, 572 + zLift], [-320 * S, yRb, 1650 + zLift], 54, 4, nRbL);
    hollowTube([-320 * S, -yRb, 572 + zLift], [-320 * S, -yRb, 1650 + zLift], 54, 4, nRbR);
    hollowTube([-320 * S, -yRb + 28, 1650 + zLift], [-320 * S, yRb - 28, 1650 + zLift], 54, 4, nRbT);
    hollowTube([-348 * S, yRb, 1580 + zLift], [xR + 120, yRb, zBedTubTop + 8], 48, 4, nRbK1);
    hollowTube([-348 * S, -yRb, 1580 + zLift], [xR + 120, -yRb, zBedTubTop + 8], 48, 4, nRbK2);
    copeTube(nRbK1, [nRbL], 0.3);
    copeTube(nRbK2, [nRbR], 0.3);
    paint([nRbL, nRbR, nRbT, nRbK1, nRbK2], trimColor, 0.45, 0.42);
    grpBody.push(nRbL, nRbR, nRbT, nRbK1, nRbK2);
  } else if (roof === "capota_rigida") {
    const hWhite = "#F2EFE9";
    const rtX = [Math.round(365 * S), Math.round(-720 * S), xTail + 10];
    const rtW = halfW - 100;
    const rtSecs = rtX.map((xp, i) => ({
      plane: { origin: [xp, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
      skName: `Sk_${prefix}_Teto_${i + 1}`,
      points: [
        [-rtW, 1662 + zLift],
        [-rtW * 0.65, 1702 + zLift],
        [0, 1716 + zLift],
        [rtW * 0.65, 1702 + zLift],
        [rtW, 1662 + zLift],
      ],
    }));
    grpBody.push(surfaceLoftThicken(rtSecs, 22, `${prefix}_Capota_Rigida`, hWhite, 0.14, 0.24));
    for (const side of [1, -1]) {
      const tag = side > 0 ? "E" : "D";
      const pMid = `${prefix}_Coluna_B_${tag}`;
      const pRear = `${prefix}_Coluna_C_${tag}`;
      boxAt([-420 * S, side * (halfW - 102), 1412 + zLift], 72, 42, 448, pMid);
      boxAt([xTail + 42, side * (halfW - 102), 1412 + zLift], 95, 42, 448, pRear);
      paint([pMid, pRear], hWhite, 0.14, 0.24);
      grpBody.push(pMid, pRear);
    }
  }

  // ── 2) PARACHOQUES & TAMPA TRASEIRA EM CHAPA METÁLICA (sheet.flange contour) ──
  const smRule = `${prefix}_Aco_4mm`;
  try {
    cmd("sheet.manage_rules", { name: smRule, thickness: 4.0, bend_radius: 6.0, k_factor: 0.44, active: true });
  } catch (_e) {}

  function _sheetCProfile(ptsXZ: number[][], yLen: number, name: string, color: string, met = 0.45, rough = 0.42) {
    const skN = `Sk_${name}`;
    const sk = cmd("sketch.create", { plane: uprightXZ(yLen / 2), name: skN });
    const sn = (sk && (sk.sketch || sk.name)) || skN;
    const lr = cmd("sketch.line", { sketch: sn, points: ptsXZ, closed: false });
    const curves = (lr && (lr.curves || lr.lines || lr.created)) || ptsXZ.slice(0, -1).map((_: any, i: number) => `l${i + 1}`);
    cmd("sketch.finish", {});
    cmd("sheet.flange", { type: "contour", sketch: sn, curves, distance: yLen, rule: smRule, body_name: name });
    paint([name], color, met, rough);
    return name;
  }

  const bmpW = (halfW + 30) * 2;
  grpSheet.push(_sheetCProfile(
    [[xNose + 70, 469 + zLift], [xNose + 138, 469 + zLift], [xNose + 138, 584 + zLift], [xNose + 70, 584 + zLift]],
    bmpW, `${prefix}_Parachoque_Diant`, trimColor, 0.42, 0.46
  ));
  grpSheet.push(_sheetCProfile(
    [[xTail - 70, 469 + zLift], [xTail - 138, 469 + zLift], [xTail - 138, 584 + zLift], [xTail - 70, 584 + zLift]],
    bmpW, `${prefix}_Parachoque_Tras`, trimColor, 0.42, 0.46
  ));
  for (const side of [1, -1]) {
    const tag = side > 0 ? "E" : "D";
    const bf = `${prefix}_Sup_BmpF_${tag}`, br = `${prefix}_Sup_BmpT_${tag}`;
    boxAt([xNose + 62, side * 415, 480 + zLift], 12, 54, 48, bf);
    boxAt([xTail - 62, side * 415, 480 + zLift], 12, 54, 48, br);
    paint([bf, br], trimColor, 0.45, 0.45);
    grpSheet.push(bf, br);
  }

  // Tampa traseira dobrada em chapa metálica encaixada no nicho Cut 4 (shutline 4 mm!) + nervuras + barra INTERNATIONAL
  grpSheet.push(_sheetCProfile(
    [[xTail + 44, 618 + zLift], [xTail + 14, 618 + zLift], [xTail + 14, 1154 + zLift], [xTail + 44, 1154 + zLift]],
    1204, `${prefix}_Tampa_Traseira`, bodyColor, 0.22, 0.14
  ));
  for (let i = 0; i < 4; i++) {
    const ry = -400 + i * 266.6;
    const rn = `${prefix}_Nervura_Tras_${i + 1}`;
    boxAt([xTail + 5, ry, 845 + zLift], 8, 24, 410, rn);
    paint([rn], bodyColor, 0.24, 0.16);
    grpSheet.push(rn);
  }
  const nEmb = `${prefix}_Faixa_Intl_Tras`;
  boxAt([xTail + 5, 0, 1100 + zLift], 8, 920, 48, nEmb);
  paint([nEmb], bodyColor, 0.24, 0.16);
  grpSheet.push(nEmb);

  // ── 3) GRADE CROMADA RECUADA, FARÓIS, LANTERNAS RUBI, PLACAS IOWA & BOCAL ──
  const nRad = `${prefix}_Radiador_Fundo`;
  boxAt([xNose - 53, 0, 896 + zLift], 4, 1482, 288, nRad);
  paint([nRad], trimColor, 0.25, 0.65);
  grpFace.push(nRad);

  const gTop = `${prefix}_Grade_Sup`, gBot = `${prefix}_Grade_Inf`, gE = `${prefix}_Grade_E`, gD = `${prefix}_Grade_D`;
  boxAt([xNose - 34, 0, 1018 + zLift], 24, 876, 18, gTop);
  boxAt([xNose - 34, 0, 774 + zLift], 24, 876, 18, gBot);
  boxAt([xNose - 34, 429, 896 + zLift], 24, 18, 224, gE);
  boxAt([xNose - 34, -429, 896 + zLift], 24, 18, 224, gD);
  const gChrome = [gTop, gBot, gE, gD];
  for (let i = 0; i < 5; i++) {
    const zB = 816 + i * 40 + zLift;
    const nm = `${prefix}_Grade_H_${i + 1}`;
    boxAt([xNose - 40, 0, zB], 6, 836, 7, nm);
    gChrome.push(nm);
  }
  for (let i = 0; i < 9; i++) {
    const yB = -360 + i * 90;
    const nm = `${prefix}_Grade_V_${i + 1}`;
    boxAt([xNose - 31, yB, 896 + zLift], 6, 7, 220, nm);
    gChrome.push(nm);
  }
  paint(gChrome, chromeColor, 0.94, 0.14);
  grpFace.push(...gChrome);

  const nBadge = `${prefix}_Badge_Intl`;
  boxAt([xNose - 22, -260, 822 + zLift], 6, 150, 26, nBadge);
  paint([nBadge], "#C1121F", 0.25, 0.28);
  grpFace.push(nBadge);

  for (const side of [1, -1]) {
    const tag = side > 0 ? "E" : "D";
    const hy = side * 612;
    const bez = `${prefix}_Farol_Mold_${tag}`;
    const ring = `${prefix}_Farol_Aro_${tag}`;
    boxAt([xNose - 36, hy, 896 + zLift], 26, 224, 212, bez);
    hollowTube([xNose - 22, hy, 896 + zLift], [xNose - 10, hy, 896 + zLift], 184, 14, ring);
    paint([bez], trimColor, 0.25, 0.55);
    paint([ring], chromeColor, 0.95, 0.12);
    grpFace.push(bez, ring);
    const lens = surfaceRevolveThicken(
      { origin: [xNose - 15, hy, 896 + zLift], x_dir: [0, 1, 0], y_dir: [1, 0, 0] },
      [[0.5, 22], [35, 19], [66, 10], [77, 0]],
      "y", 360, 4, `${prefix}_Farol_Lente_${tag}`, "#EEF4FA", 0.20, 0.06
    );
    grpFace.push(lens);

    const sig = `${prefix}_Pisca_F_${tag}`;
    boxAt([xNose + 11, hy, 668 + zLift], 16, 138, 46, sig);
    paint([sig], "#D9481E", 0.12, 0.22);
    grpFace.push(sig);

    const ry = side * 704;
    const rBez = `${prefix}_Lant_Aro_${tag}`;
    hollowTube([xTail - 16, ry, 982 + zLift], [xTail - 3, ry, 982 + zLift], 144, 14, rBez);
    paint([rBez], chromeColor, 0.95, 0.12);
    grpFace.push(rBez);
    const rLens = surfaceRevolveThicken(
      { origin: [xTail - 14, ry, 982 + zLift], x_dir: [0, 1, 0], y_dir: [-1, 0, 0] },
      [[0.5, 18], [28, 15], [49, 8], [57, 0]],
      "y", 360, 4, `${prefix}_Lant_Lente_${tag}`, "#C1121F", 0.12, 0.16
    );
    grpFace.push(rLens);

    const revRing = `${prefix}_Re_Aro_${tag}`;
    const revLens = `${prefix}_Re_Lente_${tag}`;
    hollowTube([xTail - 14, ry, 675 + zLift], [xTail - 4, ry, 675 + zLift], 72, 9, revRing);
    cylAt([xTail - 16, ry, 675 + zLift], "X", 50, 4, revLens);
    paint([revRing], chromeColor, 0.94, 0.14);
    paint([revLens], "#E6EDF5", 0.15, 0.10);
    grpFace.push(revRing, revLens);

    const mkF = `${prefix}_Mark_F_${tag}`, mkR = `${prefix}_Mark_R_${tag}`;
    boxAt([xF + 260, side * (halfW + 49), 750 + zLift], 88, 10, 34, mkF);
    boxAt([xR - 270, side * (halfW + 49), 760 + zLift], 88, 10, 34, mkR);
    paint([mkF], "#D97706", 0.10, 0.25);
    paint([mkR], "#B91C1C", 0.10, 0.25);
    grpFace.push(mkF, mkR);
  }

  const plF = `${prefix}_Placa_Diant`, plR = `${prefix}_Placa_Tras`;
  boxAt([xNose + 148, 0, 526 + zLift], 6, 304, 152, plF);
  boxAt([xTail - 16, 704, 800 + zLift], 6, 260, 140, plR);
  paint([plF, plR], "#F3EFE9", 0.08, 0.32);
  grpFace.push(plF, plR);

  const cap = `${prefix}_Tampa_Tanque`;
  cylAt([Math.round(-780 * S), -(halfW + 60), 962 + zLift], "Y", 78, 14, cap);
  paint([cap], chromeColor, 0.95, 0.12);
  grpFace.push(cap);

  // ── 4) CHASSI ESCADA (Soldagem & Perfis frame.member) + PARA-BRISA & RETROVISORES ──
  for (const side of [1, -1]) {
    const tag = side > 0 ? "E" : "D";
    const rName = `${prefix}_Longarina_${tag}`;
    const skR = cmd("sketch.create", { plane: { origin: [0, 0, 474 + zLift], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: `Sk_${rName}` });
    const snR = (skR && (skR.sketch || skR.name)) || `Sk_${rName}`;
    cmd("sketch.line", { sketch: snR, points: [[xTail - 55, side * 415], [xNose + 55, side * 415]], closed: false });
    cmd("sketch.finish", {});
    cmd("frame.member", {
      sketch: snR,
      profile: { kind: "rect_tube", width: 65, height: 60, wall: 4 },
      corner: "butt", anchor: "center", body_name: rName,
    });
    paint([rName], trimColor, 0.50, 0.44);
    grpChassis.push(rName);
  }
  [xTail + 240, -680 * S, 420 * S, xNose - 220].forEach((tx, idx) => {
    const tmName = `${prefix}_Travessa_${idx + 1}`;
    const skT = cmd("sketch.create", { plane: { origin: [0, 0, 474 + zLift], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: `Sk_${tmName}` });
    const snT = (skT && (skT.sketch || skT.name)) || `Sk_${tmName}`;
    cmd("sketch.line", { sketch: snT, points: [[tx, -378], [tx, 378]], closed: false });
    cmd("sketch.finish", {});
    cmd("frame.member", {
      sketch: snT,
      profile: { kind: "rect_tube", width: 56, height: 56, wall: 4 },
      corner: "butt", anchor: "center", body_name: tmName,
    });
    paint([tmName], trimColor, 0.50, 0.44);
    grpChassis.push(tmName);
  });

  // Moldura do para-brisa inclinada 14° (assentada sobre o cowl do monobloco) + vidro + retrovisores + antena
  const wsAng = (14 * Math.PI) / 180;
  const wsX0 = Math.round(500 * S), wsZ0 = 1196 + zLift;
  const wsLen = 465;
  const wsDX = -Math.sin(wsAng) * wsLen;
  const wsDZ = Math.cos(wsAng) * wsLen;
  const wsHalf = halfW - 118;
  const wsTopP = [wsX0 + wsDX, 0, wsZ0 + wsDZ];
  const nWsBot = `${prefix}_PB_Inf`, nWsTop = `${prefix}_PB_Sup`, nWsE = `${prefix}_PB_E`, nWsD = `${prefix}_PB_D`;
  tube([wsX0, -wsHalf + 24, wsZ0 + 20], [wsX0, wsHalf - 24, wsZ0 + 20], 40, nWsBot);
  tube([wsTopP[0], -wsHalf + 24, wsTopP[2] - 20], [wsTopP[0], wsHalf - 24, wsTopP[2] - 20], 40, nWsTop);
  tube([wsX0, wsHalf, wsZ0 + 20], [wsTopP[0], wsHalf, wsTopP[2] - 20], 42, nWsE);
  tube([wsX0, -wsHalf, wsZ0 + 20], [wsTopP[0], -wsHalf, wsTopP[2] - 20], 42, nWsD);
  paint([nWsBot, nWsTop, nWsE, nWsD], bodyColor, 0.22, 0.14);
  grpChassis.push(nWsBot, nWsTop, nWsE, nWsD);

  const wsPane = `${prefix}_PB_Vidro`;
  const skWs = cmd("sketch.create", {
    plane: { origin: [wsX0, 0, wsZ0], x_dir: [0, 1, 0], y_dir: [-Math.sin(wsAng), 0, Math.cos(wsAng)] },
    name: `Sk_${wsPane}`,
  });
  const snWs = (skWs && (skWs.sketch || skWs.name)) || `Sk_${wsPane}`;
  cmd("sketch.line", {
    sketch: snWs,
    points: [
      [-wsHalf + 26, 44],
      [wsHalf - 26, 44],
      [wsHalf - 26, wsLen - 44],
      [-wsHalf + 26, wsLen - 44],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: snWs, distance: 10, body_name: wsPane });
  paint([wsPane], "#B7D6E4", 0.25, 0.06);
  grpChassis.push(wsPane);

  const rvIn = `${prefix}_Retrov_Int`;
  boxAt([wsTopP[0] - 42, 0, wsTopP[2] - 72], 22, 150, 42, rvIn);
  paint([rvIn], trimColor, 0.35, 0.45);
  grpChassis.push(rvIn);
  for (const side of [1, -1]) {
    const tag = side > 0 ? "E" : "D";
    const arm = `${prefix}_Retrov_Haste_${tag}`, head = `${prefix}_Retrov_Cab_${tag}`;
    tube([Math.round(455 * S), side * (halfW - 18), 1196 + zLift], [Math.round(445 * S), side * (halfW + 32), 1219 + zLift], 12, arm);
    cylAt([Math.round(445 * S), side * (halfW + 32), 1278 + zLift], "X", 102, 18, head);
    paint([arm, head], chromeColor, 0.94, 0.14);
    grpChassis.push(arm, head);
  }
  const ant = `${prefix}_Antena`;
  tube([Math.round(540 * S), -(halfW - 4), 1200 + zLift], [Math.round(540 * S), -(halfW - 4), 2020 + zLift], 7, ant);
  paint([ant], chromeColor, 0.95, 0.14);
  grpChassis.push(ant);

  // ── 5) INTERIOR COURO MARROM (#6B3E26) — PAINEL, VOLANTE, BANCOS & ALAVANCAS ──
  const dashTop = `${prefix}_Painel_Couro`;
  const dashBot = `${prefix}_Painel_Metal`;
  boxAt([478 * S, 0, 1124 + zLift], 138, (halfW - 140) * 2, 38, dashTop);
  boxAt([512 * S, 0, 1014 + zLift], 72, (halfW - 140) * 2, 170, dashBot);
  paint([dashTop], interiorColor, 0.04, 0.65);
  paint([dashBot], bodyColor, 0.22, 0.16);
  grpInterior.push(dashTop, dashBot);

  [240, 380, 515].forEach((gy, i) => {
    const gz = `${prefix}_Relogio_${i + 1}`;
    cylAt([456 * S, gy, 1028 + zLift], "X", 72, 16, gz);
    paint([gz], chromeColor, 0.92, 0.18);
    grpInterior.push(gz);
  });

  // Coluna + Volante 3 raios (lado esquerdo +Y = motorista, livre do vidro e do painel!)
  const stCol = `${prefix}_Coluna_Dir`;
  const stRim = `${prefix}_Volante_Aro`;
  const stHub = `${prefix}_Volante_Cubo`;
  const stCtr = [148 * S, 380, 1168 + zLift];
  const stAng = Math.atan2(138, 300 * S);
  const stAngDeg = (stAng * 180) / Math.PI;
  tube([448 * S, 380, 1030 + zLift], [186 * S, 380, 1152 + zLift], 28, stCol);
  torusAt(stCtr, 180, 13, "X", stRim);
  cmd("solid.move", { bodies: [stRim], axis: [0, 1, 0], angle: stAngDeg, origin: stCtr });
  sphereAt(stCtr, 68, stHub);
  const stParts = [stCol, stRim, stHub];
  const stUP = [Math.sin(stAng), 0, Math.cos(stAng)];
  [-20, 200, 270].forEach((deg, idx) => {
    const ar = (deg * Math.PI) / 180;
    const dx = Math.sin(ar) * stUP[0];
    const dy = Math.cos(ar);
    const dz = Math.sin(ar) * stUP[2];
    const spName = `${prefix}_Volante_Raio_${idx + 1}`;
    tube(
      [stCtr[0] + dx * 37, stCtr[1] + dy * 37, stCtr[2] + dz * 37],
      [stCtr[0] + dx * 154, stCtr[1] + dy * 154, stCtr[2] + dz * 154],
      15,
      spName
    );
    stParts.push(spName);
  });
  paint(stParts, trimColor, 0.25, 0.55);
  grpInterior.push(...stParts);

  // 2 bancos dianteiros em couro marrom + banco traseiro + alavancas 4x4 (assentados no piso integral Z=568!)
  for (const side of [1, -1]) {
    const tag = side > 0 ? "E" : "D";
    const sy = side * 370;
    const ped = `${prefix}_BancoF_Base_${tag}`;
    const seat = `${prefix}_BancoF_Ass_${tag}`;
    const back = `${prefix}_BancoF_Enc_${tag}`;
    boxAt([-55 * S, sy, 618 + zLift], 340, 340, 96, ped);
    boxAt([-55 * S, sy, 720 + zLift], 470, 440, 102, seat);
    boxAt([-250 * S, sy, 1004 + zLift], 106, 440, 460, back);
    try { cmd("solid.fillet", { body: seat, faces: [[-55 * S, sy, 771 + zLift]], radius: 16 }); } catch (_e) {}
    try { cmd("solid.fillet", { body: back, faces: [[-250 * S, sy, 1234 + zLift]], radius: 22 }); } catch (_e) {}
    paint([ped], trimColor, 0.40, 0.48);
    paint([seat, back], interiorColor, 0.04, 0.65);
    grpInterior.push(ped, seat, back);
  }
  const rPed = `${prefix}_BancoT_Base`, rSeat = `${prefix}_BancoT_Ass`, rBack = `${prefix}_BancoT_Enc`;
  boxAt([xR + 300, 0, 618 + zLift], 340, 960, 96, rPed);
  boxAt([xR + 300, 0, 720 + zLift], 450, 1060, 102, rSeat);
  boxAt([xR + 95, 0, 992 + zLift], 104, 1060, 434, rBack);
  try { cmd("solid.fillet", { body: rSeat, faces: [[xR + 300, 0, 771 + zLift]], radius: 16 }); } catch (_e) {}
  try { cmd("solid.fillet", { body: rBack, faces: [[xR + 95, 0, 1209 + zLift]], radius: 22 }); } catch (_e) {}
  paint([rPed], trimColor, 0.40, 0.48);
  paint([rSeat, rBack], interiorColor, 0.04, 0.65);
  grpInterior.push(rPed, rSeat, rBack);

  const sh1 = `${prefix}_Alavanca_Cambio`, sh2 = `${prefix}_Alavanca_4x4`;
  tube([295 * S, 60, 572 + zLift], [220 * S, 60, 880 + zLift], 16, sh1);
  tube([310 * S, -45, 572 + zLift], [260 * S, -45, 790 + zLift], 14, sh2);
  paint([sh1, sh2], trimColor, 0.45, 0.40);
  grpInterior.push(sh1, sh2);

  // ── 6) RODAS OFF-ROAD, CALOTAS CROMADAS (surface.revolve), EIXOS & FEIXES DE MOLA ──
  const yWheel = halfW - 130;
  const rRim = Math.round(tireR * 0.56);
  const wHalf = 132;
  for (const [xTag, wx] of [["F", xF], ["T", xR]] as Array<[string, number]>) {
    for (const side of [1, -1]) {
      const yTag = side > 0 ? "E" : "D";
      const wy = side * yWheel;
      const tName = `${prefix}_Pneu_${xTag}${yTag}`;
      const skW = cmd("sketch.create", {
        plane: { origin: [wx, wy, tireR], x_dir: [1, 0, 0], y_dir: [0, 1, 0] },
        name: `Sk_${tName}`,
      });
      const snW = (skW && (skW.sketch || skW.name)) || `Sk_${tName}`;
      cmd("sketch.line", {
        sketch: snW,
        points: [
          [rRim, -wHalf + 26], [tireR - 50, -wHalf], [tireR - 10, -wHalf + 18], [tireR, -wHalf + 48],
          [tireR, wHalf - 48], [tireR - 10, wHalf - 18], [tireR - 50, wHalf], [rRim, wHalf - 26],
        ],
        closed: true,
      });
      cmd("sketch.finish", {});
      cmd("solid.revolve", { sketch: snW, axis: "y", angle: 360, body_name: tName });
      paint([tName], "#14171C", 0.04, 0.86);
      grpWheels.push(tName);

      const rimName = `${prefix}_Aro_${xTag}${yTag}`;
      hollowTube([wx, wy - (wHalf - 34), tireR], [wx, wy + (wHalf - 34), tireR], rRim * 2 - 4, 24, rimName);
      const discName = `${prefix}_Disco_${xTag}${yTag}`;
      cylAt([wx, wy - 14, tireR], "Y", rRim * 2 - 58, 28, discName);
      paint([rimName, discName], trimColor, 0.40, 0.44);
      grpWheels.push(rimName, discName);

      const hub = surfaceRevolveThicken(
        { origin: [wx, wy + side * 78, tireR], x_dir: [1, 0, 0], y_dir: [0, side, 0] },
        [[0.5, 42], [48, 38], [94, 22], [118, 0]],
        "y", 360, 4, `${prefix}_Calota_${xTag}${yTag}`, chromeColor, 0.96, 0.10
      );
      grpWheels.push(hub);
    }

    const axL = `${prefix}_Eixo_${xTag}_E`;
    const axR = `${prefix}_Eixo_${xTag}_D`;
    const diffName = `${prefix}_Dif_${xTag}`;
    tube([wx, 108, tireR], [wx, yWheel - wHalf - 14, tireR], 72, axL);
    tube([wx, -(yWheel - wHalf - 14), tireR], [wx, -108, tireR], 72, axR);
    sphereAt([wx, 0, tireR], 208, diffName);
    paint([axL, axR, diffName], trimColor, 0.45, 0.48);
    grpWheels.push(axL, axR, diffName);
    for (const side of [1, -1]) {
      const lf = `${prefix}_Mola_${xTag}_${side > 0 ? "E" : "D"}`;
      boxAt([wx, side * 415, tireR + 44], 920, 56, 12, lf);
      paint([lf], "#262C36", 0.55, 0.46);
      grpWheels.push(lf);
    }
  }

  groupBodies("Grupo_Carroceria_Superficie", grpBody);
  groupBodies("Grupo_Chapa_Cacamba_Parachoques", grpSheet);
  groupBodies("Grupo_Frente_Grade_Farois", grpFace);
  groupBodies("Grupo_Chassi_Parabrisa", grpChassis);
  groupBodies("Grupo_Interior_Couro", grpInterior);
  groupBodies("Grupo_Rodas_Eixos", grpWheels);
  try {
    cmd("browser.visibility", { visible: false, folder: "sketches" });
  } catch (_e) {}
  return [...grpBody, ...grpSheet, ...grpFace, ...grpChassis, ...grpInterior, ...grpWheels];
}

// =====================================================================
// SHEET METAL ENCLOSURES, TEMPERED GLASS, SWEEP HOSES & GAMING PC CASE
// =====================================================================
function sweepTubeSpline(
  pathPlane: { origin: number[]; x_dir: number[]; y_dir: number[] },
  pts2d: number[][],
  profPlane: { origin: number[]; x_dir: number[]; y_dir: number[] },
  radius: number,
  bodyName: string,
  color = "#1B1F27",
  metallic = 0.14,
  roughness = 0.72
) {
  const skP = cmd("sketch.create", { plane: pathPlane, name: `SkPath_${bodyName}` });
  const sP = (skP && (skP.sketch || skP.name)) || `SkPath_${bodyName}`;
  const spRes = cmd("sketch.spline.fit_point", { sketch: sP, points: pts2d });
  const pCurves = (spRes && (spRes.curves || (spRes.created && spRes.created.curves))) || ["s1"];
  cmd("sketch.finish", {});

  const skC = cmd("sketch.create", { plane: profPlane, name: `SkProf_${bodyName}` });
  const sC = (skC && (skC.sketch || skC.name)) || `SkProf_${bodyName}`;
  cmd("sketch.circle.center", { sketch: sC, center: [0, 0], radius });
  cmd("sketch.finish", {});

  cmd("solid.sweep", { sketch: sC, path_sketch: sP, path: pCurves, body_name: bodyName });
  paint([bodyName], color, metallic, roughness);
  return bodyName;
}

function sheetPanelWithCutouts(
  plane: { origin: number[]; x_dir: number[]; y_dir: number[] },
  pts2d: number[][],
  ruleName: string,
  bodyName: string,
  edgeSpec?: Array<{ point: number[]; angle: string; height?: number }>,
  defaultFlangeH = 10,
  cutBoxes?: Array<{ center: number[]; l: number; w: number; h: number }>,
  cutCyls?: Array<{ base: number[]; axis: "X" | "Y" | "Z" | number[]; d: number; h: number }>,
  beads?: Array<{ plane: { origin: number[]; x_dir: number[]; y_dir: number[] }; p1: number[]; p2: number[]; depth: number; width: number }>
) {
  const sk = cmd("sketch.create", { plane, name: `Sk_${bodyName}` });
  const sName = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", { sketch: sName, points: pts2d, closed: true });
  cmd("sketch.finish", {});
  cmd("sheet.flange", { type: "base", sketch: sName, rule: ruleName, body_name: bodyName });
  if (edgeSpec && edgeSpec.length) {
    try {
      cmd("sheet.flange", {
        type: "edge",
        body: bodyName,
        height: defaultFlangeH,
        edges: edgeSpec.map((e) => ({ point: e.point, angle: e.angle, height: e.height || defaultFlangeH })),
      });
    } catch (_e) {}
  }
  if (beads && beads.length) {
    for (let i = 0; i < beads.length; i++) {
      const bd = beads[i];
      try {
        const skB = cmd("sketch.create", { plane: bd.plane, name: `SkBead_${bodyName}_${i}` });
        const sB = (skB && (skB.sketch || skB.name)) || `SkBead_${bodyName}_${i}`;
        const bl = cmd("sketch.line", { sketch: sB, points: [bd.p1, bd.p2], closed: false });
        const bc = (bl && (bl.curves || bl.lines)) || ["l1"];
        cmd("sketch.finish", {});
        cmd("sheet.bead", { body: bodyName, sketch: sB, curves: bc, depth: bd.depth, width: bd.width });
      } catch (_e) {}
    }
  }
  const cutters: string[] = [];
  if (cutBoxes && cutBoxes.length) {
    for (let i = 0; i < cutBoxes.length; i++) {
      const c = cutBoxes[i];
      const cn = `_CutB_${bodyName}_${i}`;
      boxAt(c.center, c.l, c.w, c.h, cn);
      cutters.push(cn);
    }
  }
  if (cutCyls && cutCyls.length) {
    for (let i = 0; i < cutCyls.length; i++) {
      const c = cutCyls[i];
      const cn = `_CutC_${bodyName}_${i}`;
      cylAt(c.base, c.axis, c.d, c.h, cn);
      cutters.push(cn);
    }
  }
  if (cutters.length) {
    try {
      cmd("solid.combine", { target: bodyName, tools: cutters, operation: "cut" });
    } catch (_e) {
      for (const cn of cutters) {
        try { cmd("solid.combine", { target: bodyName, tools: [cn], operation: "cut" }); } catch (_e2) {}
      }
    }
    for (const cn of cutters) {
      try { cmd("solid.remove", { bodies: [cn] }); } catch (_e3) {}
    }
  }
  return bodyName;
}

function argbFanUnit(
  center: number[],
  axis: "X" | "Y" | "Z",
  size = 120,
  thick = 24,
  frameColor = "#171A21",
  ringColor = "#00F0FF",
  bladeColor = "#242A35",
  prefix = "Fan"
) {
  // 3-solid low-overhead 0-clash ARGB fan: chamfered frame w/ bore & 4 screw holes + glowing ring + hub/7-blade rotor
  const ax = (axis || "Z").toUpperCase();
  const hs = size / 2;
  const ch = Math.max(5, size * 0.068);
  const rBore = size * 0.445;
  const rHole = Math.max(2.0, size * 0.019);
  const holeOff = hs - Math.max(6.5, size * 0.062);
  const halfT = thick / 2;

  let plane: { origin: number[]; x_dir: number[]; y_dir: number[] };
  if (ax === "Z") {
    plane = { origin: [center[0], center[1], center[2] - halfT], x_dir: [1, 0, 0], y_dir: [0, 1, 0] };
  } else if (ax === "Y") {
    plane = { origin: [center[0], center[1] - halfT, center[2]], x_dir: [1, 0, 0], y_dir: [0, 0, 1] };
    // normal of (x=[1,0,0], y=[0,0,1]) is [0,-1,0], so start at +halfT and extrude +thick -> reaches -halfT
    plane = { origin: [center[0], center[1] + halfT, center[2]], x_dir: [1, 0, 0], y_dir: [0, 0, 1] };
  } else {
    // X axis: normal of (x=[0,1,0], y=[0,0,1]) is [1,0,0]
    plane = { origin: [center[0] - halfT, center[1], center[2]], x_dir: [0, 1, 0], y_dir: [0, 0, 1] };
  }

  // 1) Chamfered square frame with circular bore + 4 corner screw holes
  const fName = `${prefix}_Frame`;
  const skF = cmd("sketch.create", { plane, name: `Sk_${fName}` });
  const sF = (skF && (skF.sketch || skF.name)) || `Sk_${fName}`;
  cmd("sketch.line", {
    sketch: sF,
    points: [
      [-hs + ch, -hs], [hs - ch, -hs], [hs, -hs + ch], [hs, hs - ch],
      [hs - ch, hs], [-hs + ch, hs], [-hs, hs - ch], [-hs, -hs + ch],
    ],
    closed: true,
  });
  cmd("sketch.circle.center", { sketch: sF, center: [0, 0], radius: rBore });
  for (const sx of [-1, 1]) {
    for (const sy of [-1, 1]) {
      cmd("sketch.circle.center", { sketch: sF, center: [sx * holeOff, sy * holeOff], radius: rHole });
    }
  }
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sF, distance: thick, operation: "new", body_name: fName });
  paint([fName], frameColor, 0.35, 0.42);

  // 2) Glowing ARGB inner diffuser ring (strictly clear inside rBore!)
  const rName = `${prefix}_Ring`;
  const rOutRing = rBore - 0.8;
  const rInRing = rBore - 3.6;
  const ringThick = Math.max(4, thick - 6);
  const ringPlane = {
    origin: ax === "Z"
      ? [center[0], center[1], center[2] - ringThick / 2]
      : ax === "Y"
        ? [center[0], center[1] + ringThick / 2, center[2]]
        : [center[0] - ringThick / 2, center[1], center[2]],
    x_dir: plane.x_dir,
    y_dir: plane.y_dir,
  };
  const skR = cmd("sketch.create", { plane: ringPlane, name: `Sk_${rName}` });
  const sR = (skR && (skR.sketch || skR.name)) || `Sk_${rName}`;
  cmd("sketch.circle.center", { sketch: sR, center: [0, 0], radius: rOutRing });
  cmd("sketch.circle.center", { sketch: sR, center: [0, 0], radius: rInRing });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sR, distance: ringThick, operation: "new", body_name: rName });
  paint([rName], ringColor, 0.08, 0.16);

  // 3) Single closed rotor solid: central hub + 7 curved/swept profile blades in ONE closed silhouette
  const rotName = `${prefix}_Rotor`;
  const rHub = size * 0.155;
  const rTip = rInRing - 2.0;
  const bladeN = 7;
  const rotThick = Math.max(6, thick - 11);
  const rotPlane = {
    origin: ax === "Z"
      ? [center[0], center[1], center[2] - rotThick / 2]
      : ax === "Y"
        ? [center[0], center[1] + rotThick / 2, center[2]]
        : [center[0] - rotThick / 2, center[1], center[2]],
    x_dir: plane.x_dir,
    y_dir: plane.y_dir,
  };
  const starPts: number[][] = [];
  for (let i = 0; i < bladeN; i++) {
    const a0 = (i * 2 * Math.PI) / bladeN;
    const step = (2 * Math.PI) / bladeN;
    // Root leading, tip leading (swept), tip trailing, root trailing
    starPts.push([rHub * Math.cos(a0), rHub * Math.sin(a0)]);
    starPts.push([rTip * Math.cos(a0 + step * 0.24), rTip * Math.sin(a0 + step * 0.24)]);
    starPts.push([rTip * Math.cos(a0 + step * 0.62), rTip * Math.sin(a0 + step * 0.62)]);
    starPts.push([rHub * Math.cos(a0 + step * 0.34), rHub * Math.sin(a0 + step * 0.34)]);
  }
  const skRot = cmd("sketch.create", { plane: rotPlane, name: `Sk_${rotName}` });
  const sRot = (skRot && (skRot.sketch || skRot.name)) || `Sk_${rotName}`;
  cmd("sketch.line", { sketch: sRot, points: starPts, closed: true });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sRot, distance: rotThick, operation: "new", body_name: rotName });
  paint([rotName], bladeColor, 0.22, 0.34);

  return [fName, rName, rotName];
}

function gamingPcCase(
  caseL = 465,
  caseW = 295,
  caseH = 535,
  caseStyle = "aquario",
  includeHardware = true,
  fanCount = 10,
  radiatorSize = 360,
  glassOpacity = 0.16,
  explodedGap = 0,
  bodyColor = "#171A21",
  accentColor = "#00E5FF",
  rgbColor = "#00F0FF",
  interiorColor = "#1D212A",
  prefix = "Case"
) {
  // Multi-workbench Panoramic Gaming PC Case:
  // - Sheet Metal (sheet.manage_rules + sheet.flange base/edge/contour + sheet.bead + Boolean cutouts)
  // - Transparent Tempered Glass (appearance.assign opacity without pbr!)
  // - Curved Braided AIO Coolant Hoses (solid.sweep along sketch.spline.fit_point)
  // - Solids for ATX/mATX hardware, RTX triple-fan GPU, LCD telemetry bezel & 3 rotary knobs, 120mm ARGB fans
  // - Assembly Browser Groups (6 surgical groups)
  const st = (caseStyle || "aquario").toLowerCase();
  const isMini = st === "mini_cubo";
  const isTower = st === "torre_atx";

  const L = Math.max(330, Math.min(620, caseL));
  const W = Math.max(230, Math.min(360, caseW));
  const H = Math.max(340, Math.min(650, caseH));
  const hL = L / 2, hW = W / 2;
  const ex = Math.max(0, Math.min(260, explodedGap));

  const t = 1.2;
  cmd("sheet.manage_rules", { name: "SPCC_1_2", thickness: t, bend_radius: 1.5, k_factor: 0.42, active: true });

  const footH = isMini ? 20 : 22;
  const shroudH = isMini ? 36 : 92;
  const zShroud = footH + shroudH;
  const cableW = isMini ? Math.max(72, Math.round(W * 0.28)) : Math.max(60, Math.round(W * 0.215));
  const yTray = hW - cableW; // internal motherboard tray plane (front face facing -Y)
  const yLeftGlassIn = -hW + 4.0;
  const xFrontGlassIn = hL - 4.0;
  const yShowMid = (yLeftGlassIn + yTray) / 2; // showcase chamber center Y
  const zTopOuter = H;
  const zTopPanel = H - t;
  const zTopInner = H - 15.0; // beneath top steel edge flange

  // Track bodies by surgical Browser Group
  const grpChassis: string[] = [];
  const grpGlass: string[] = [];
  const grpUI: string[] = [];
  const grpCool: string[] = [];
  const grpHW: string[] = [];
  const grpFeet: string[] = [];

  // =========================================================
  // 1) FEET & MAGNETIC DUST FILTERS (Z_min == 0.0 EXACT!)
  // =========================================================
  const footInsetX = Math.max(32, L * 0.12);
  const footInsetY = Math.max(26, W * 0.12);
  const fPts = [
    [-hL + footInsetX, -hW + footInsetY],
    [ hL - footInsetX, -hW + footInsetY],
    [ hL - footInsetX,  hW - footInsetY],
    [-hL + footInsetX,  hW - footInsetY],
  ];
  const fTags = ["TE", "FE", "FD", "TD"];
  for (let i = 0; i < 4; i++) {
    const [fx, fy] = fPts[i];
    const pad = `${prefix}_Pe_Borracha_${fTags[i]}`;
    const col = `${prefix}_Pe_Colar_${fTags[i]}`;
    cylAt([fx, fy, 0], "Z", isMini ? 42 : 48, 4.0, pad);
    cylAt([fx, fy, 4.2], "Z", isMini ? 46 : 52, footH - 4.8, col);
    paint([pad], "#121418", 0.05, 0.90);
    paint([col], bodyColor, 0.55, 0.34);
    grpFeet.push(pad, col);
  }

  // Bottom magnetic dust filter (strictly between the 4 corner foot collars!)
  const botFilterZ = footH - 3.0 - ex * 0.65;
  const bfName = `${prefix}_Filtro_Inferior`;
  const bfL = Math.max(120, L - 2 * footInsetX - 68);
  const bfW = Math.max(80, Math.min((yTray - yLeftGlassIn) - 46, W - 2 * footInsetY - 68));
  const bfY = Math.max(-hW + footInsetY + 34 + bfW / 2, Math.min(hW - footInsetY - 34 - bfW / 2, yShowMid - 12));
  boxAt([0, bfY, botFilterZ], bfL, bfW, 2.0, bfName);
  paint([bfName], "#252932", 0.25, 0.65);
  grpFeet.push(bfName);

  // Top magnetic dust filter (flush recessed above top vent cutout)
  const radLen = radiatorSize >= 360 && L >= 435 ? 360 : (radiatorSize > 0 ? 240 : 0);
  const topVentL = radLen > 0 ? Math.min(L - 65, radLen + 8) : Math.min(L - 90, 260);
  const topVentW = Math.min(130, (yTray - yLeftGlassIn) - 42);
  const topVentY = Math.max(yLeftGlassIn + 20 + topVentW / 2, Math.min(yTray - 32 - topVentW / 2, yShowMid - 18));
  const topFilterZ = zTopOuter + 1.0 + ex * 0.72;
  const tfName = `${prefix}_Filtro_Superior`;
  boxAt([-10, topVentY, topFilterZ], topVentL + 14, topVentW + 14, 1.8, tfName);
  paint([tfName], "#262B34", 0.30, 0.62);
  grpFeet.push(tfName);

  // =========================================================
  // 2) SHEET METAL CHASSIS (REAL sheet.* WORKBENCH!)
  // =========================================================
  // 2a) Bottom Folded Steel Pan (base at Z = footH -> top Z = footH + 1.2)
  const botPan = `${prefix}_Chapa_Base_Inferior`;
  const bX = hL - 2.6, bY = hW - 2.6;
  const botCutBoxes = [
    { center: [0, bfY, footH + 0.6], l: bfL - 12, w: bfW - 12, h: 12 },
  ];
  sheetPanelWithCutouts(
    { origin: [0, 0, footH], x_dir: [1, 0, 0], y_dir: [0, 1, 0] },
    [[-bX, -bY], [bX, -bY], [bX, bY], [-bX, bY]],
    "SPCC_1_2",
    botPan,
    [
      { point: [0, -bY, footH + t / 2], angle: "90 deg" },
      { point: [0,  bY, footH + t / 2], angle: "90 deg" },
    ],
    10,
    botCutBoxes,
    [],
    [
      {
        plane: { origin: [0, 0, footH + t], x_dir: [1, 0, 0], y_dir: [0, 1, 0] },
        p1: [-bX + 24, yTray + 14], p2: [bX - 24, yTray + 14],
        depth: 2.0, width: 9.0,
      },
    ]
  );
  paint([botPan], bodyColor, 0.52, 0.36);
  grpChassis.push(botPan);

  // 2b) Top Folded Steel Roof (base at Z = H - 1.2, downward edge flanges on left/right!)
  const topPan = `${prefix}_Chapa_Teto_Superior`;
  const topCutBoxes = [
    { center: [-10, topVentY, zTopPanel + 0.6], l: topVentL, w: topVentW, h: 14 },
  ];
  sheetPanelWithCutouts(
    { origin: [0, 0, zTopPanel], x_dir: [1, 0, 0], y_dir: [0, 1, 0] },
    [[-bX, -bY], [bX, -bY], [bX, bY], [-bX, bY]],
    "SPCC_1_2",
    topPan,
    [
      { point: [0, -bY, zTopPanel + t / 2], angle: "-90 deg" },
      { point: [0,  bY, zTopPanel + t / 2], angle: "-90 deg" },
    ],
    11,
    topCutBoxes
  );
  paint([topPan], bodyColor, 0.50, 0.34);
  grpChassis.push(topPan);

  // 2c) Rear Folded ATX Steel Wall (base on YZ plane at X = -hL + 1.0, inward flanges!)
  // Cutouts: Rear I/O, 120mm exhaust fan, 7 (or 4) PCIe slots, PSU bay!
  const rearWall = `${prefix}_Chapa_Traseira_ATX`;
  const rearZ0 = footH + 13.0;
  const rearZ1 = zTopPanel - 0.8;
  const rearY0 = -hW + 2.8;
  const rearY1 = hW - 2.8;
  const rearX = -hL + 2.8;

  // Fan & I/O coordinates on rear wall
  const rearFanZ = Math.min(rearZ1 - 68, isMini ? 224 : 386);
  const rearFanY = topVentY;
  const rearCutCyls = [
    { base: [rearX - 8, rearFanY, rearFanZ], axis: "X" as const, d: isMini ? 104 : 112, h: 20 },
  ];
  const ioW = 44, ioH = isMini ? 128 : 156;
  const ioY = yTray - 28;
  const ioZ = Math.min(rearZ1 - ioH / 2 - 14, isMini ? 210 : 352);
  const rearCutBoxes: Array<{ center: number[]; l: number; w: number; h: number }> = [
    { center: [rearX, ioY, ioZ], l: 22, w: ioW, h: ioH },
  ];
  // PCIe slots
  const pcieCount = isMini ? 4 : 7;
  const pcieSlotZ0 = isMini ? 82 : 162;
  const pcieY = yShowMid - 14;
  for (let s = 0; s < pcieCount; s++) {
    const sz = pcieSlotZ0 + s * 20;
    if (sz + 8 < ioZ - ioH / 2 - 8) {
      rearCutBoxes.push({ center: [rearX, pcieY, sz], l: 22, w: 112, h: 12 });
    }
  }
  // PSU bay cutout (strictly BELOW lower shroud deck Z <= zShroud - 3!)
  const psuCutW = isMini ? 62 : 148;
  const psuCutH = isMini ? 122 : 74;
  const psuCutY = isMini ? (yTray + hW) / 2 + 1 : -16;
  const psuCutZ = isMini ? rearZ0 + psuCutH / 2 + 16 : footH + 14 + psuCutH / 2;
  rearCutBoxes.push({ center: [rearX, psuCutY, psuCutZ], l: 22, w: psuCutW, h: psuCutH });

  sheetPanelWithCutouts(
    { origin: [rearX, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
    [[rearY0, rearZ0], [rearY1, rearZ0], [rearY1, rearZ1], [rearY0, rearZ1]],
    "SPCC_1_2",
    rearWall,
    [
      { point: [rearX + t / 2, rearY0, (rearZ0 + rearZ1) / 2], angle: "-90 deg" },
      { point: [rearX + t / 2, rearY1, (rearZ0 + rearZ1) / 2], angle: "-90 deg" },
    ],
    9,
    rearCutBoxes,
    rearCutCyls
  );
  paint([rearWall], interiorColor, 0.45, 0.40);
  grpChassis.push(rearWall);

  // Ventilated PCIe Slot Covers seated neatly inside each slot with clearance
  for (let s = 0; s < pcieCount; s++) {
    const sz = pcieSlotZ0 + s * 20;
    if (sz + 8 < ioZ - ioH / 2 - 8) {
      const brk = `${prefix}_PCIe_Tampa_${s + 1}`;
      boxAt([rearX + 0.6, pcieY, sz], 1.2, 108, 8.5, brk);
      paint([brk], "#2D333E", 0.72, 0.34);
      grpChassis.push(brk);
    }
  }

  // 2d) Folded Internal Motherboard Tray (base on XZ at Y = yTray + t)
  // Cutouts: CPU backplate window + 3 vertical cable grommet slots + side intake fan openings!
  const mbTray = `${prefix}_Chapa_Bandeja_MB`;
  const trayX0 = -hL + 14;
  const trayX1 = hL - 16;
  const trayZ0 = zShroud + 2.0;
  const trayZ1 = zTopInner - 2.0;
  const mbMinX = trayX0 + 26;
  const sideFanX = trayX1 - 64;
  const mbW_actual = isMini
    ? Math.max(150, Math.min(180, (sideFanX - 60 - 8.0) - mbMinX))
    : 244;
  const mbMaxX = mbMinX + mbW_actual;
  const sideFanCount = isMini ? (fanCount >= 5 ? 2 : 0) : (fanCount >= 7 ? 3 : (fanCount >= 5 ? 2 : 0));
  const sideFanPitch = 122;
  const sideFanZ0 = isMini ? zShroud + 74 : zShroud + 68;

  const trayCutBoxes: Array<{ center: number[]; l: number; w: number; h: number }> = [
    // CPU backplate service window
    { center: [mbMinX + (isMini ? 78 : 88), yTray + 0.6, isMini ? zShroud + 150 : zShroud + 248], l: isMini ? 110 : 136, w: 18, h: isMini ? 110 : 132 },
  ];
  // Cable-routing grommet slots
  const gromX = mbMaxX + 14;
  if (gromX + 18 < sideFanX - 66) {
    for (let g = 0; g < (isMini ? 2 : 3); g++) {
      const gz = zShroud + 64 + g * (isMini ? 92 : 108);
      if (gz + 36 < trayZ1 - 14) {
        trayCutBoxes.push({ center: [gromX, yTray + 0.6, gz], l: 22, w: 18, h: 66 });
      }
    }
  }
  const trayCutCyls: Array<{ base: number[]; axis: "X" | "Y" | "Z" | number[]; d: number; h: number }> = [];
  for (let i = 0; i < sideFanCount; i++) {
    const fz = sideFanZ0 + i * sideFanPitch;
    if (fz + 56 < trayZ1 - 6) {
      trayCutCyls.push({ base: [sideFanX, yTray - 6, fz], axis: "Y", d: 108, h: 16 });
    }
  }
  sheetPanelWithCutouts(
    { origin: [0, yTray + t, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
    [[trayX0, trayZ0], [trayX1, trayZ0], [trayX1, trayZ1], [trayX0, trayZ1]],
    "SPCC_1_2",
    mbTray,
    [],
    0,
    trayCutBoxes,
    trayCutCyls
  );
  paint([mbTray], interiorColor, 0.45, 0.42);
  grpChassis.push(mbTray);

  // 2x Folded Steel 2.5" SSD Sleds in right cable chamber (Y = yTray + 6 .. yTray + 14)
  for (let i = 0; i < 2; i++) {
    const sx = mbMinX + 42 + i * 116;
    const sz = zShroud + 56 + i * 12;
    if (!isMini && sx + 45 < trayX1 - 30) {
      const sled = `${prefix}_Chapa_SSD_${i + 1}`;
      boxAt([sx, yTray + 9.0, sz], 74, 9.0, 102, sled);
      paint([sled], "#262B35", 0.58, 0.36);
      grpChassis.push(sled);
    }
  }

  // 2e) Folded Chamfered Lower PSU Shroud + Lower Fascia Skins (ZERO gaps, ZERO overlap!)
  // Real sheet.flange type: "contour" already creates the chamfered lip + left wall + deck!
  const shroudName = `${prefix}_Chapa_Shroud_PSU`;
  const shroudTopZ = zShroud - 1.2;
  const shroudDeckY = yTray - 2.0;
  const chamferDrop = isMini ? 8 : 16;
  const skSh = cmd("sketch.create", { plane: { origin: [0, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] }, name: `Sk_${shroudName}` });
  const sSh = (skSh && (skSh.sketch || skSh.name)) || `Sk_${shroudName}`;
  const shPts = [
    [-hW + 4.0, footH + 14.0],
    [-hW + 4.0, shroudTopZ - chamferDrop],
    [-hW + 4.0 + chamferDrop, shroudTopZ],
    [shroudDeckY, shroudTopZ],
  ];
  const shLRes = cmd("sketch.line", { sketch: sSh, points: shPts, closed: false });
  const shCurves = (shLRes && (shLRes.curves || shLRes.lines)) || ["l1", "l2", "l3"];
  cmd("sketch.finish", {});
  const shSpan = L - 8.0;
  try {
    cmd("sheet.flange", {
      type: "contour",
      sketch: sSh,
      curves: shCurves,
      distance: shSpan,
      rule: "SPCC_1_2",
      body_name: shroudName,
    });
    cmd("solid.move", { bodies: [shroudName], translate: [-hL + 4.0, 0, 0] });
  } catch (_e) {
    boxAt([0, (-hW + 4 + shroudDeckY) / 2, shroudTopZ + 0.6], shSpan, shroudDeckY - (-hW + 4), 1.5, shroudName);
  }
  paint([shroudName], bodyColor, 0.50, 0.36);
  grpChassis.push(shroudName);

  // Lower Front, Left & Right Steel Fascia Skins closing lower chamber cleanly with ZERO gaps!
  const fasciaZ0 = footH + 13.0;
  const fasciaZ1 = zShroud - (isMini ? 9.0 : 18.0);
  const fasciaH = Math.max(12, fasciaZ1 - fasciaZ0);
  const fasciaCZ = (fasciaZ0 + fasciaZ1) / 2;
  const fasciaFullZ1 = zShroud + 0.5;
  const fasciaFullH = Math.max(12, fasciaFullZ1 - fasciaZ0);
  const fasciaFullCZ = (fasciaZ0 + fasciaFullZ1) / 2;
  const lfSk = `${prefix}_Chapa_Saia_Esq`;
  boxAt([0, -hW + 1.5, fasciaCZ], L - 10.0, 2.0, fasciaH, lfSk);
  const ffSk = `${prefix}_Chapa_Saia_Frente`;
  boxAt([hL - 1.5, 0, fasciaFullCZ], 2.0, W - 6.0, fasciaFullH, ffSk);
  const rfSk = `${prefix}_Chapa_Saia_Dir`;
  boxAt([0, hW - 1.5, fasciaFullCZ], L - 10.0, 2.0, fasciaFullH, rfSk);
  paint([lfSk, ffSk, rfSk], bodyColor, 0.48, 0.36);
  grpChassis.push(lfSk, ffSk, rfSk);

  // 2f) Front-Right Structural Sheet-Metal Corner Column (ZERO gap between front glass/mesh and right panel!)
  const frCol = `${prefix}_Chapa_Coluna_FD`;
  const colZ0 = zShroud + 0.8;
  const colZ1 = zTopInner - 0.5;
  boxAt([hL - 5.5, hW - 5.5, (colZ0 + colZ1) / 2], 10.0, 10.0, colZ1 - colZ0, frCol);
  paint([frCol], bodyColor, 0.52, 0.35);
  grpChassis.push(frCol);

  // Top perimeter rails framing the showcase opening (no corner post at +X,-Y!)
  const railLeftTop = `${prefix}_Chapa_Trilho_Sup_Esq`;
  boxAt([0.5, -hW + 2.5, zTopInner + 6.5], L - 11.0, 4.0, 12.0, railLeftTop);
  const railFrontTop = `${prefix}_Chapa_Trilho_Sup_Fr`;
  boxAt([hL - 2.5, 0.5, zTopInner + 6.5], 4.0, W - 12.0, 12.0, railFrontTop);
  paint([railLeftTop, railFrontTop], bodyColor, 0.52, 0.34);
  grpChassis.push(railLeftTop, railFrontTop);

  // 2g) Right Perforated Steel Side Panel (base at Y = hW - t, shifted +ex in Y when exploded!)
  const rightPanel = `${prefix}_Chapa_Lateral_Direita`;
  const rpY = hW - t + ex;
  const rpX0 = -hL + 8.0;
  const rpX1 = hL - 12.0;
  const rpZ0 = zShroud + 1.0;
  const rpZ1 = zTopPanel - 0.8;
  const rpCutBoxes: Array<{ center: number[]; l: number; w: number; h: number }> = [];
  if (sideFanCount > 0) {
    const slotCount = isMini ? 10 : 16;
    const zSpan = Math.min(320, (sideFanCount * sideFanPitch) - 24);
    const szStart = sideFanZ0 - 44;
    for (let s = 0; s < slotCount; s++) {
      const sz = szStart + (s * zSpan) / Math.max(1, slotCount - 1);
      if (sz > rpZ0 + 18 && sz < rpZ1 - 18) {
        rpCutBoxes.push({ center: [sideFanX, rpY + 0.6, sz], l: 96, w: 18, h: 6.5 });
      }
    }
  }
  sheetPanelWithCutouts(
    { origin: [0, rpY + t, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
    [[rpX0, rpZ0], [rpX1, rpZ0], [rpX1, rpZ1], [rpX0, rpZ1]],
    "SPCC_1_2",
    rightPanel,
    [],
    0,
    rpCutBoxes,
    [],
    [
      {
        plane: { origin: [0, rpY + t, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
        p1: [rpX0 + 26, rpZ0 + 36], p2: [rpX0 + 26, rpZ1 - 36],
        depth: 2.0, width: 9.0,
      },
    ]
  );
  paint([rightPanel], bodyColor, 0.50, 0.35);
  grpChassis.push(rightPanel);

  // =========================================================
  // 3) TEMPERED GLASS PANELS (TRANSPARENT opacity < 1, NO pbr!)
  // =========================================================
  const glassZ0 = zShroud + 1.0;
  const glassZ1 = zTopInner - 0.5;
  const glassH = glassZ1 - glassZ0;
  const glassCZ = (glassZ0 + glassZ1) / 2;

  // 3a) Left Frameless Tempered Glass (shifted -ex in Y when exploded!)
  const leftGlass = `${prefix}_Vidro_Lateral_Esq`;
  const lgX0 = -hL + 11.5;
  const lgX1 = hL - 4.5;
  const lgY = -hW + 2.0 - ex;
  boxAt([(lgX0 + lgX1) / 2, lgY, glassCZ], lgX1 - lgX0, 3.8, glassH, leftGlass);
  paint([leftGlass], "#B8DCE8", 0.1, 0.06, glassOpacity);
  grpGlass.push(leftGlass);

  // Slim matte-black ceramic frit border strips on top/bottom/rear of left glass (no front pillar!)
  const lgBotFrit = `${prefix}_Frit_Esq_Inf`;
  const lgTopFrit = `${prefix}_Frit_Esq_Sup`;
  const lgRearFrit = `${prefix}_Frit_Esq_Tras`;
  boxAt([(lgX0 + lgX1) / 2, lgY + 2.6, glassZ0 + 4.5], lgX1 - lgX0 - 2.0, 1.0, 8.0, lgBotFrit);
  boxAt([(lgX0 + lgX1) / 2, lgY + 2.6, glassZ1 - 4.5], lgX1 - lgX0 - 2.0, 1.0, 8.0, lgTopFrit);
  boxAt([lgX0 + 4.5, lgY + 2.6, glassCZ], 8.0, 1.0, glassH - 18.0, lgRearFrit);
  paint([lgBotFrit, lgTopFrit, lgRearFrit], "#101216", 0.12, 0.60);
  grpGlass.push(lgBotFrit, lgTopFrit, lgRearFrit);

  // 3b) Front Frameless Tempered Glass (Aquario & Mini Cubo) OR Folded Mesh Panel (Torre ATX)
  if (!isTower) {
    const frontGlass = `${prefix}_Vidro_Frontal`;
    const fgY0 = -hW + 4.6;
    const fgY1 = hW - 11.2;
    const fgX = hL - 2.0 + ex;
    boxAt([fgX, (fgY0 + fgY1) / 2, glassCZ], 3.8, fgY1 - fgY0, glassH, frontGlass);
    paint([frontGlass], "#B8DCE8", 0.1, 0.06, glassOpacity);
    grpGlass.push(frontGlass);
    const fgBotFrit = `${prefix}_Frit_Fr_Inf`;
    const fgTopFrit = `${prefix}_Frit_Fr_Sup`;
    boxAt([fgX - 2.6, (fgY0 + fgY1) / 2, glassZ0 + 4.5], 1.0, fgY1 - fgY0 - 2.0, 8.0, fgBotFrit);
    boxAt([fgX - 2.6, (fgY0 + fgY1) / 2, glassZ1 - 4.5], 1.0, fgY1 - fgY0 - 2.0, 8.0, fgTopFrit);
    paint([fgBotFrit, fgTopFrit], "#101216", 0.12, 0.60);
    grpGlass.push(fgBotFrit, fgTopFrit);
  } else {
    const frontMesh = `${prefix}_Chapa_Painel_Frontal_Mesh`;
    const fmX = hL - 1.5 + ex;
    const fmY0 = -hW + 8.0;
    const fmY1 = hW - 11.5;
    const fmCuts: Array<{ center: number[]; l: number; w: number; h: number }> = [];
    const nSl = 18;
    for (let s = 0; s < nSl; s++) {
      const sz = glassZ0 + 26 + (s * (glassH - 52)) / (nSl - 1);
      fmCuts.push({ center: [fmX, (fmY0 + fmY1) / 2, sz], l: 18, w: fmY1 - fmY0 - 38, h: 7.0 });
    }
    sheetPanelWithCutouts(
      { origin: [fmX, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
      [[fmY0, glassZ0], [fmY1, glassZ0], [fmY1, glassZ1], [fmY0, glassZ1]],
      "SPCC_1_2",
      frontMesh,
      [],
      0,
      fmCuts
    );
    paint([frontMesh], bodyColor, 0.52, 0.36);
    grpChassis.push(frontMesh);
  }

  // =========================================================
  // 4) FRONT LCD TELEMETRY, 3 ROTARY KNOBS, CYAN STRIP & TOP I/O
  // =========================================================
  // Glowing continuous L-shaped lower LED skirt bar (strictly outside fascia!)
  const ledLeft = `${prefix}_LED_Saia_Esq`;
  const ledFront = `${prefix}_LED_Saia_Fr`;
  boxAt([0, -hW - 0.1, footH + 10.5], L - 14.0, 1.4, 3.6, ledLeft);
  boxAt([hL + 0.1, 0, footH + 10.5], 1.4, W - 8.0, 3.6, ledFront);
  paint([ledLeft, ledFront], accentColor, 0.05, 0.14);
  grpUI.push(ledLeft, ledFront);

  // Subtle shroud chamfer accent bar strictly outside left fascia!
  const ledShroud = `${prefix}_LED_Shroud`;
  boxAt([-8, -hW - 0.3, zShroud - (isMini ? 7.5 : 16.5)], L - 36.0, 1.4, 2.8, ledShroud);
  paint([ledShroud], accentColor, 0.05, 0.14);
  grpUI.push(ledShroud);

  // Front Telemetry LCD Display + 3 Knurled Rotary Knobs (strictly clear of fascia!)
  if (shroudH >= 65) {
    const lcdY = Math.max(-hW + 104, yShowMid - 6);
    const lcdZ = fasciaCZ + 2.0;
    const lcdBezel = `${prefix}_LCD_Moldura`;
    const lcdGlass = `${prefix}_LCD_Tela`;
    boxAt([hL + 1.2, lcdY - 30, lcdZ], 2.8, 128, 44, lcdBezel);
    boxAt([hL + 3.2, lcdY - 30, lcdZ], 0.8, 118, 34, lcdGlass);
    paint([lcdBezel], "#101318", 0.65, 0.30);
    paint([lcdGlass], "#07141C", 0.15, 0.10);
    grpUI.push(lcdBezel, lcdGlass);

    // Telemetry indicator bars glowing on LCD
    const segColors = [accentColor, accentColor, "#34D399", accentColor, accentColor];
    const segH = [18, 22, 14, 24, 16];
    for (let i = 0; i < 5; i++) {
      const sn = `${prefix}_LCD_Bar_${i + 1}`;
      boxAt([hL + 4.1, lcdY - 72 + i * 20, lcdZ - (24 - segH[i]) / 2], 0.6, 10, segH[i], sn);
      paint([sn], segColors[i], 0.05, 0.15);
      grpUI.push(sn);
    }

    // 3 machined knurled rotary knobs beside LCD
    for (let k = 0; k < 3; k++) {
      const ky = lcdY + 52 + k * 24;
      const kBase = `${prefix}_Knob_Anel_${k + 1}`;
      const kBody = `${prefix}_Knob_Corpo_${k + 1}`;
      cylAt([hL - 0.1, ky, lcdZ], "X", 17.0, 2.2, kBase);
      cylAt([hL + 2.3, ky, lcdZ], "X", 14.0, 7.0, kBody);
      paint([kBase], accentColor, 0.10, 0.18);
      paint([kBody], "#252B36", 0.85, 0.28);
      grpUI.push(kBase, kBody);
    }
  } else {
    // Compact slim telemetry strip on Mini Cubo
    const lcdBar = `${prefix}_Mini_LCD_Bar`;
    boxAt([hL + 0.8, yShowMid - 8, fasciaCZ], 1.6, 86, 11, lcdBar);
    paint([lcdBar], accentColor, 0.05, 0.16);
    grpUI.push(lcdBar);
  }

  // Top-Front I/O Control Panel (strictly ABOVE top sheet Z = zTopOuter + 0.2!)
  const ioStrip = `${prefix}_Painel_IO_Sup`;
  const ioTopX = hL - 26;
  const ioTopY = hW - 48;
  boxAt([ioTopX, ioTopY, zTopOuter + 1.1], 28, 82, 1.6, ioStrip);
  paint([ioStrip], "#12151B", 0.55, 0.34);
  grpUI.push(ioStrip);
  const pwrRing = `${prefix}_IO_Power_Ring`;
  const pwrBtn = `${prefix}_IO_Power_Btn`;
  cylAt([ioTopX, ioTopY - 26, zTopOuter + 2.1], "Z", 12.5, 0.9, pwrRing);
  cylAt([ioTopX, ioTopY - 26, zTopOuter + 3.1], "Z", 8.5, 0.9, pwrBtn);
  paint([pwrRing], accentColor, 0.05, 0.15);
  paint([pwrBtn], "#1D222C", 0.72, 0.26);
  const usb1 = `${prefix}_IO_USB3_1`, usb2 = `${prefix}_IO_USB3_2`, usbc = `${prefix}_IO_USBC`, aud = `${prefix}_IO_Audio`;
  boxAt([ioTopX, ioTopY - 6, zTopOuter + 2.7], 7.0, 14.0, 1.1, usb1);
  boxAt([ioTopX, ioTopY + 12, zTopOuter + 2.7], 7.0, 14.0, 1.1, usb2);
  boxAt([ioTopX, ioTopY + 26, zTopOuter + 2.7], 4.0, 9.0, 1.1, usbc);
  cylAt([ioTopX, ioTopY + 35, zTopOuter + 2.1], "Z", 4.5, 1.1, aud);
  paint([usb1, usb2], "#1E78D8", 0.25, 0.30);
  paint([usbc, aud], "#9AA4B2", 0.85, 0.22);
  grpUI.push(pwrRing, pwrBtn, usb1, usb2, usbc, aud);

  // =========================================================
  // 5) AIO LIQUID COOLER (360mm/240mm) + ARGB FANS (UP TO 10!)
  // =========================================================
  const topFanCount = radLen === 360 ? 3 : (radLen === 240 ? 2 : Math.min(3, Math.floor(fanCount / 3)));
  const fanSize = 120;
  const fanThick = isMini ? 18 : 24;
  const radThick = 25;
  const zRadBot = zTopInner - 2.0 - radThick;
  const zTopFanMid = zRadBot - 1.5 - fanThick / 2;

  let radTankX = 0;
  if (radLen > 0) {
    const radCoreL = topFanCount * 120 + (topFanCount - 1) * 2;
    const radXStart = -hL + 54;
    const radCoreCX = radXStart + radCoreL / 2;
    radTankX = radXStart + radCoreL + 13; // 24mm front end-tank where hoses enter cleanly!
    const radCore = `${prefix}_AIO_Radiador_Core`;
    const radTank = `${prefix}_AIO_Radiador_Tanque`;
    boxAt([radCoreCX, topVentY, zRadBot + radThick / 2], radCoreL, 120, radThick, radCore);
    boxAt([radTankX, topVentY, zRadBot + radThick / 2], 24, 120, radThick, radTank);
    paint([radCore], "#20252E", 0.72, 0.44);
    paint([radTank], "#171B22", 0.58, 0.32);
    grpCool.push(radCore, radTank);

    for (let i = 0; i < topFanCount; i++) {
      const fx = radXStart + 60 + i * 122;
      grpCool.push(...argbFanUnit([fx, topVentY, zTopFanMid], "Z", fanSize, fanThick, bodyColor, rgbColor, "#242A35", `${prefix}_Fan_Sup_${i + 1}`));
    }
  }

  // Vertical side intake fans (facing -Y into showcase chamber)
  for (let i = 0; i < sideFanCount; i++) {
    const fz = sideFanZ0 + i * sideFanPitch;
    if (fz + 56 < trayZ1 - 6) {
      grpCool.push(...argbFanUnit([sideFanX, yTray - fanThick / 2 - 1.2, fz], "Y", fanSize, fanThick, bodyColor, rgbColor, "#242A35", `${prefix}_Fan_Lat_${i + 1}`));
    }
  }

  // Bottom intake fans (atop shroud deck, strictly clear of rear/side/GPU!)
  const botFanCount = isMini ? (fanCount >= 6 ? 2 : 1) : (fanCount >= 9 ? 3 : (fanCount >= 6 ? 2 : 0));
  const zBotFanMid = zShroud + 1.8 + fanThick / 2;
  const botFanX0 = -hL + 54;
  for (let i = 0; i < botFanCount; i++) {
    const fx = botFanX0 + 60 + i * 122;
    if (fx + 60 < hL - 12) {
      grpCool.push(...argbFanUnit([fx, topVentY, zBotFanMid], "Z", fanSize, fanThick, bodyColor, rgbColor, "#242A35", `${prefix}_Fan_Inf_${i + 1}`));
    }
  }

  // Rear 120mm exhaust fan aligned dead-center with rear Ø112mm cutout
  if (fanCount >= 1) {
    const rearFanSize = isMini ? 110 : 120;
    grpCool.push(...argbFanUnit([rearX + 12.5 + fanThick / 2, rearFanY, rearFanZ], "X", rearFanSize, fanThick, bodyColor, rgbColor, "#242A35", `${prefix}_Fan_Tras`));
  }

  // =========================================================
  // 6) INTERNAL GAMING HARDWARE (ATX/mATX MB, VRM, RAM, GPU, AIO HOSES, PSU)
  // =========================================================
  if (includeHardware) {
    const zBotFanTop = zShroud + 1.8 + fanThick;
    const zTopFanBot = zTopFanMid - fanThick / 2;
    const availH = zTopFanBot - zBotFanTop;

    const mbH = isMini ? Math.min(204, availH - 18) : Math.min(305, availH - 18);
    const mbZ0 = zBotFanTop + Math.max(9, (availH - mbH) / 2);
    const mbZ1 = mbZ0 + mbH;
    const mbCZ = (mbZ0 + mbZ1) / 2;
    const mbCX = mbMinX + mbW_actual / 2;
    const mbPcbY = yTray - 7.5; // PCB center (2.4mm thick: yTray-8.7 .. yTray-6.3)

    // Brass standoffs (6x)
    const soX = [mbMinX + 16, mbCX, mbMaxX - 16];
    const soZ = [mbZ0 + 18, mbZ1 - 18];
    let soIdx = 1;
    for (const x of soX) {
      for (const z of soZ) {
        const sn = `${prefix}_Standoff_${soIdx++}`;
        cylAt([x, yTray - 6.0, z], "Y", 6.0, 5.5, sn);
        paint([sn], "#C8A44E", 0.90, 0.28);
        grpHW.push(sn);
      }
    }

    // Motherboard PCB
    const mbName = `${prefix}_PlacaMae_PCB`;
    boxAt([mbCX, mbPcbY, mbCZ], mbW_actual, 2.4, mbH, mbName);
    paint([mbName], "#181C23", 0.18, 0.56);
    grpHW.push(mbName);

    // 4x RGB DDR5 RAM Sticks (computed first so M.2 shield clears RAM cleanly!)
    const ramX0 = mbMinX + (isMini ? Math.max(96, mbW_actual - 54) : 148);
    const ramH = Math.min(120, mbH * 0.40);
    const ramZ = mbZ1 - ramH / 2 - 26;
    const ramZBot = ramZ - ramH / 2;
    for (let r = 0; r < 4; r++) {
      const rx = ramX0 + r * 10;
      if (rx + 5 < mbMaxX - 8) {
        const rb = `${prefix}_RAM_${r + 1}`;
        const rr = `${prefix}_RAM_RGB_${r + 1}`;
        boxAt([rx, mbPcbY - 21.0, ramZ], 5.6, 38.0, ramH, rb);
        boxAt([rx, mbPcbY - 41.2, ramZ], 5.2, 2.2, ramH - 4, rr);
        paint([rb], "#1D222B", 0.62, 0.34);
        paint([rr], rgbColor, 0.05, 0.14);
        grpHW.push(rb, rr);
      }
    }

    // VRM Heatsinks (Left & Top) + M.2 Armor (clear of RAM!) + Chipset Heatsink (low-profile clear of GPU!)
    const vrmL = `${prefix}_MB_VRM_Esq`;
    const vrmT = `${prefix}_MB_VRM_Sup`;
    const m2Shield = `${prefix}_MB_M2_Shield`;
    const chipset = `${prefix}_MB_Chipset`;
    const vrmLH = Math.min(115, mbH * 0.40);
    boxAt([mbMinX + (isMini ? 14 : 20), mbPcbY - 12.0, mbZ1 - vrmLH / 2 - 12], isMini ? 18 : 32, 20, vrmLH, vrmL);
    boxAt([mbMinX + (isMini ? 62 : 94), mbPcbY - 11.0, mbZ1 - 18], isMini ? 56 : 96, 18, 26, vrmT);
    boxAt([mbMinX + (isMini ? 54 : 110), mbPcbY - 4.0, Math.min(ramZBot - 22, mbZ0 + mbH * 0.40)], isMini ? 58 : 112, 4.5, 20, m2Shield);
    boxAt([mbMaxX - (isMini ? 30 : 42), mbPcbY - 3.6, mbZ0 + 48], isMini ? 48 : 66, 4.2, isMini ? 54 : 68, chipset);
    paint([vrmL, vrmT, m2Shield, chipset], "#2B313C", 0.78, 0.28);
    grpHW.push(vrmL, vrmT, m2Shield, chipset);

    // Circular ARGB LCD CPU Water-Pump Block
    const pumpX = mbMinX + (isMini ? Math.max(58, Math.round(mbW_actual * 0.36)) : 90);
    const pumpZ = mbZ1 - (isMini ? 76 : 86);
    const pumpD = isMini ? 56 : 72;
    const pumpBody = `${prefix}_AIO_Pump_Corpo`;
    const pumpRing = `${prefix}_AIO_Pump_RGB`;
    const pumpScreen = `${prefix}_AIO_Pump_Tela`;
    cylAt([pumpX, mbPcbY - 36.0, pumpZ], "Y", pumpD, 34.0, pumpBody);
    cylAt([pumpX, mbPcbY - 38.0, pumpZ], "Y", pumpD - 6.0, 1.8, pumpRing);
    cylAt([pumpX, mbPcbY - 39.2, pumpZ], "Y", pumpD - 14.0, 1.0, pumpScreen);
    paint([pumpBody], "#171A21", 0.68, 0.28);
    paint([pumpRing], rgbColor, 0.05, 0.12);
    paint([pumpScreen], "#081822", 0.15, 0.10);
    grpHW.push(pumpBody, pumpRing, pumpScreen);

    // 2x Curved Braided AIO Coolant Hoses via REAL solid.sweep!
    // Routed cleanly in front of top fans (X >= radTankX - 4) straight up into radiator end-tank!
    if (radLen > 0 && radTankX > 0) {
      const hoseR = isMini ? 5.2 : 6.0;
      const hoseSpecs = [
        {
          y: mbPcbY - 56,
          start: [pumpX + 18, pumpZ - 8],
          pts: [
            [pumpX + 18, pumpZ - 8],
            [pumpX + 115, pumpZ - 16],
            [radTankX - 6, pumpZ + 20],
            [radTankX + 2, zRadBot - 2.2],
          ],
          tag: "1",
        },
        {
          y: mbPcbY - 76,
          start: [pumpX + 4, pumpZ + 12],
          pts: [
            [pumpX + 4, pumpZ + 12],
            [pumpX + 108, pumpZ + 6],
            [radTankX - 4, pumpZ + 44],
            [radTankX + 2, zRadBot - 2.2],
          ],
          tag: "2",
        },
      ];
      for (const hsSpec of hoseSpecs) {
        try {
          // Brass/anodized elbow fitting stopping cleanly 0.6mm short of hose outer surface
          const fit = `${prefix}_AIO_Fitting_${hsSpec.tag}`;
          const fitStart = hsSpec.y + hoseR + 0.6;
          const fitLen = (mbPcbY - 39.6) - fitStart;
          if (fitLen > 4) {
            cylAt([hsSpec.start[0], fitStart, hsSpec.start[1]], "Y", hoseR * 1.9, fitLen, fit);
            paint([fit], "#252C38", 0.85, 0.28);
            grpHW.push(fit);
          }

          const hName = `${prefix}_AIO_Mangueira_${hsSpec.tag}`;
          sweepTubeSpline(
            { origin: [0, hsSpec.y, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
            hsSpec.pts,
            { origin: [hsSpec.start[0], hsSpec.y, hsSpec.start[1]], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
            hoseR,
            hName,
            "#1E222A",
            0.12,
            0.78
          );
          grpHW.push(hName);
        } catch (_e) {}
      }
    }

    // Flagship Triple-Fan RTX GPU (strictly clear of Side Fans, Chipset, M.2, glass, and pump!)
    const gpuX0 = rearX + 18;
    const maxGpuLenSide = sideFanCount > 0 ? (sideFanX - 60 - 8.0 - gpuX0) : (L - 140);
    const gpuL = isMini
      ? Math.max(150, Math.min(250, maxGpuLenSide))
      : Math.max(210, Math.min(300, maxGpuLenSide));
    const gpuW = isMini ? 110 : 124;
    const gpuH = isMini ? 48 : 56;
    const gpuCX = gpuX0 + gpuL / 2;
    const gpuY1 = mbPcbY - 7.5; // strictly clear of Chipset (minY = mbPcbY - 5.7) and PCB!
    const gpuY0 = gpuY1 - gpuW;
    const gpuCY = (gpuY0 + gpuY1) / 2;
    const gpuZ0 = Math.max(zBotFanTop + 28, mbZ0 + (isMini ? 32 : 58));
    const gpuCZ = gpuZ0 + gpuH / 2;

    const gpuBody = `${prefix}_GPU_RTX_Corpo`;
    const gpuBack = `${prefix}_GPU_RTX_Backplate`;
    const gpuBar = `${prefix}_GPU_RTX_RGB`;
    const gpuTrim1 = `${prefix}_GPU_RTX_Trim_1`;
    const gpuTrim2 = `${prefix}_GPU_RTX_Trim_2`;
    boxAt([gpuCX, gpuCY, gpuCZ], gpuL, gpuW, gpuH - 6.0, gpuBody);
    boxAt([gpuCX, gpuCY, gpuZ0 + gpuH - 1.5], gpuL, gpuW, 2.5, gpuBack);
    boxAt([gpuCX + 12, gpuY0 - 1.2, gpuCZ + 8], gpuL * 0.54, 2.0, 6.5, gpuBar);
    boxAt([gpuCX - gpuL * 0.24, gpuCY, gpuZ0 + gpuH + 0.6], gpuL * 0.30, gpuW - 24, 1.0, gpuTrim1);
    boxAt([gpuCX + gpuL * 0.22, gpuCY, gpuZ0 + gpuH + 0.6], gpuL * 0.30, gpuW - 24, 1.0, gpuTrim2);
    paint([gpuBody], "#222732", 0.58, 0.34);
    paint([gpuBack], "#3A4250", 0.85, 0.24);
    paint([gpuTrim1, gpuTrim2], "#1D222B", 0.72, 0.32);
    paint([gpuBar], rgbColor, 0.05, 0.14);
    grpHW.push(gpuBody, gpuBack, gpuBar, gpuTrim1, gpuTrim2);

    // 3 subtle GPU fan discs on bottom face
    for (let f = 0; f < 3; f++) {
      const fx = gpuX0 + (gpuL * (f + 0.5)) / 3;
      const gf = `${prefix}_GPU_Fan_${f + 1}`;
      cylAt([fx, gpuCY, gpuZ0 + 0.5], "Z", Math.min(82, gpuL / 3.4), 2.0, gf);
      paint([gf], "#14171D", 0.35, 0.45);
      grpHW.push(gf);
    }

    // MB-Tray-mounted horizontal GPU anti-sag support bracket (strictly clear of Chipset & PCB!)
    const sagBrk = `${prefix}_GPU_Suporte_AntiSag`;
    const sagX = Math.min(mbMaxX - 10, gpuX0 + gpuL - 18);
    const sagYStart = gpuY0 + 36;
    const sagYEnd = mbPcbY - 6.8;
    if (sagYEnd > sagYStart + 20) {
      boxAt([sagX, (sagYStart + sagYEnd) / 2, gpuZ0 - 5.5], 16, sagYEnd - sagYStart, 6.0, sagBrk);
      paint([sagBrk], "#2D3440", 0.82, 0.28);
      grpHW.push(sagBrk);
    }

    // ATX / SFX Power Supply Unit (strictly BELOW lower shroud deck & ABOVE bottom pan!)
    const psuName = `${prefix}_Fonte_PSU`;
    const psuL = isMini ? 100 : 148;
    const psuW = isMini ? Math.max(54, cableW - 14) : 144;
    const psuH = isMini ? 118 : 72;
    const psuCX = rearX + 10 + psuL / 2;
    boxAt([psuCX, psuCutY, psuCutZ], psuL, psuW, psuH, psuName);
    paint([psuName], "#161920", 0.52, 0.38);
    grpHW.push(psuName);
  }

  groupBodies("Grupo_Chapa_Chassi", grpChassis);
  groupBodies("Grupo_Vidros_Temperados", grpGlass);
  groupBodies("Grupo_Painel_LCD_IO_RGB", grpUI);
  groupBodies("Grupo_WaterCooler_Fans_RGB", grpCool);
  groupBodies("Grupo_Hardware_ATX_GPU", grpHW);
  groupBodies("Grupo_Filtros_Pes", grpFeet);
  try {
    cmd("browser.visibility", { visible: false, folder: "sketches" });
  } catch (_e) {}
  return [...grpChassis, ...grpGlass, ...grpUI, ...grpCool, ...grpHW, ...grpFeet];
}

// =====================================================================
// AEROSPACE ATA-25 AIRCRAFT GALLEY MONUMENT (ATLAS / ARINC)
// =====================================================================
function nestedGroup(groupName: string, bodies: string[], parentId?: number | null): number | null {
  try {
    const p: any = { folder: "bodies", name: groupName, items: bodies || [] };
    if (parentId !== undefined && parentId !== null) p.parent = parentId;
    const r = cmd("browser.group", p);
    return (r && typeof r.group === "number") ? r.group : null;
  } catch (_e) {
    return null;
  }
}

function atlasCasterWheelAssembly(
  wx: number,
  wy: number,
  wheelD = 66,
  prefix = "Caster"
) {
  // Real multi-part ATLAS swivel caster grounded EXACTLY at Z = 0.0 (zero B-Rep clash!):
  // Tire (hollow rubber) + Aluminum hub + 2 teardrop pierced fork legs (Ø11.8 bore) + bridge +
  // swivel raceway turret + bolted top plate + 4 hex bolts + through-axle bolt + end nuts!
  const out: string[] = [];
  const rW = wheelD / 2;
  const tire = `${prefix}_Pneu`;
  const hub = `${prefix}_Cubo`;
  hollowTube([wx - 12, wy, rW], [wx + 12, wy, rW], wheelD, 9.5, tire);
  hollowTube([wx - 11, wy, rW], [wx + 11, wy, rW], wheelD - 19.8, 17.0, hub);
  paint([tire], "#191D23", 0.06, 0.88);
  paint([hub], "#C6CFD9", 0.86, 0.24);
  out.push(tire, hub);

  // Teardrop pierced fork legs in YZ plane (normal +X), 1.5mm clear of tire sides!
  for (const [tag, x0] of [["E", wx - 17.7], ["D", wx + 13.5]] as Array<[string, number]>) {
    const leg = `${prefix}_Garfo_${tag}`;
    const sk = cmd("sketch.create", {
      plane: { origin: [x0, wy, rW], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
      name: `Sk_${leg}`,
    });
    const sN = (sk && (sk.sketch || sk.name)) || `Sk_${leg}`;
    cmd("sketch.line", {
      sketch: sN,
      points: [
        [-11, -2], [-9, -9], [-4, -12], [4, -12], [9, -9], [11, -2],
        [17, rW + 1.2], [-13, rW + 1.2],
      ],
      closed: true,
    });
    cmd("sketch.circle.center", { sketch: sN, center: [0, 0], radius: 5.9 });
    cmd("sketch.finish", {});
    cmd("solid.extrude", { sketch: sN, distance: 4.2, operation: "new", body_name: leg });
    paint([leg], "#9AA4B2", 0.82, 0.28);
    out.push(leg);
  }

  // Top fork bridge, swivel turret raceway & bolted mounting plate
  const bridge = `${prefix}_Ponte`;
  const turret = `${prefix}_Giro`;
  const plate = `${prefix}_Placa`;
  boxAt([wx, wy + 2, wheelD + 3.7], 35.4, 38.0, 4.2, bridge);
  cylAt([wx, wy + 2, wheelD + 6.2], "Z", 32.0, 6.2, turret);
  boxAt([wx, wy + 2, wheelD + 15.2], 50.0, 56.0, 4.8, plate);
  paint([bridge, turret, plate], "#9AA4B2", 0.84, 0.26);
  out.push(bridge, turret, plate);

  // 4 mounting socket bolts strictly clear of turret (r=16) and bridge
  let bIdx = 1;
  for (const bx of [-18, 18]) {
    for (const by of [-20, 20]) {
      const bn = `${prefix}_Paraf_${bIdx++}`;
      cylAt([wx + bx, wy + 2 + by, wheelD + 9.6], "Z", 5.6, 2.9, bn);
      paint([bn], "#525C68", 0.88, 0.26);
      out.push(bn);
    }
  }

  // Horizontal through-axle bolt + end retaining nut caps (0.3mm clear of fork faces!)
  const axle = `${prefix}_Eixo`;
  const nutL = `${prefix}_Porca_E`;
  const nutR = `${prefix}_Porca_D`;
  cylAt([wx - 19.5, wy, rW], "X", 10.4, 39.0, axle);
  cylAt([wx - 22.8, wy, rW], "X", 14.0, 3.0, nutL);
  cylAt([wx + 19.8, wy, rW], "X", 14.0, 3.0, nutR);
  paint([axle, nutL, nutR], "#5E6A78", 0.88, 0.24);
  out.push(axle, nutL, nutR);

  return out;
}

function atlasTrolleyUnit(
  cx: number,
  frontY: number,
  trolleyW = 294,
  trolleyD = 756,
  trolleyH = 1016,
  hasWasteFlap = false,
  bodyColor = "#E6EAEF",
  accentRed = "#D62828",
  prefix = "Trolley_1"
) {
  const out: string[] = [];
  const cy = frontY + trolleyD / 2;
  const wheelD = 66;
  const bodyZ0 = 92.4;
  const bodyZ1 = trolleyH - 14;
  const bodyH = bodyZ1 - bodyZ0;
  const bodyCZ = (bodyZ0 + bodyZ1) / 2;

  // 4 real multi-part swivel casters grounded EXACTLY at Z = 0.0
  const wxOff = trolleyW / 2 - 42;
  const wyOff = trolleyD / 2 - 92;
  const wTags = ["FE", "FD", "TE", "TD"];
  let idx = 0;
  for (const sy of [-1, 1]) {
    for (const sx of [-1, 1]) {
      const wx = cx + sx * wxOff;
      const wy = cy + sy * wyOff;
      out.push(...atlasCasterWheelAssembly(wx, wy, wheelD, `${prefix}_Roda_${wTags[idx]}`));
      idx++;
    }
  }

  // Dual longitudinal aluminum caster subframe rails (Z = 84.0..92.0)
  const subL = `${prefix}_Longarina_E`;
  const subR = `${prefix}_Longarina_D`;
  boxAt([cx - wxOff, cy, 88.0], 56, trolleyD - 24, 8.0, subL);
  boxAt([cx + wxOff, cy, 88.0], 56, trolleyD - 24, 8.0, subR);
  paint([subL, subR], "#AEB7C2", 0.80, 0.28);
  out.push(subL, subR);

  // Dual Red (LOCK) / Green (RELEASE) Foot Brake Mechanism on front underside!
  const brkL = `${prefix}_Freio_Sup_E`;
  const brkR = `${prefix}_Freio_Sup_D`;
  const brkShaft = `${prefix}_Freio_Eixo`;
  boxAt([cx - 62, frontY + 34, 66.9], 8.0, 16.0, 49.8, brkL);
  boxAt([cx + 62, frontY + 34, 66.9], 8.0, 16.0, 49.8, brkR);
  cylAt([cx - 57, frontY + 34, 48.0], "X", 9.0, 114.0, brkShaft);
  paint([brkL, brkR], "#8C95A2", 0.82, 0.28);
  paint([brkShaft], "#5E6A78", 0.88, 0.24);

  const armRed = `${prefix}_Freio_Braco_Red`;
  const pedRed = `${prefix}_Pedal_Freio_Red`;
  const armGrn = `${prefix}_Freio_Braco_Green`;
  const pedGrn = `${prefix}_Pedal_Freio_Green`;
  boxAt([cx - 34, frontY + 24.0, 43.0], 10.0, 10.0, 18.0, armRed);
  boxAt([cx - 34, frontY + 10.0, 34.0], 42.0, 16.0, 10.0, pedRed);
  boxAt([cx + 34, frontY + 24.0, 43.0], 10.0, 10.0, 18.0, armGrn);
  boxAt([cx + 34, frontY + 10.0, 34.0], 42.0, 16.0, 10.0, pedGrn);
  paint([armRed, armGrn], "#64748B", 0.82, 0.30);
  paint([pedRed], accentRed, 0.18, 0.32);
  paint([pedGrn], "#16A34A", 0.18, 0.32);
  out.push(brkL, brkR, brkShaft, armRed, pedRed, armGrn, pedGrn);

  // Main aluminum trolley cabin + top raised service rim
  const cabin = `${prefix}_Corpo`;
  boxAt([cx, cy, bodyCZ], trolleyW, trolleyD, bodyH, cabin);
  paint([cabin], bodyColor, 0.42, 0.32);
  out.push(cabin);

  const topRim = `${prefix}_Borda_Sup`;
  boxAt([cx, cy, bodyZ1 + 7.5], trolleyW - 4, trolleyD - 4, 13.0, topRim);
  paint([topRim], "#C3CCD6", 0.72, 0.28);
  out.push(topRim);

  // 4-rail picture-frame molded perimeter door bezel (0.4mm clear of cabin front!)
  const bzTop = `${prefix}_Moldura_Sup`;
  const bzBot = `${prefix}_Moldura_Inf`;
  const bzL = `${prefix}_Moldura_E`;
  const bzR = `${prefix}_Moldura_D`;
  const bzW = 16;
  const bzOutW = trolleyW - 16;
  const bzZ0 = bodyZ0 + 10;
  const bzZ1 = bodyZ1 - 10;
  boxAt([cx, frontY - 2.0, bzZ1 - bzW / 2], bzOutW, 3.2, bzW, bzTop);
  boxAt([cx, frontY - 2.0, bzZ0 + bzW / 2], bzOutW, 3.2, bzW, bzBot);
  boxAt([cx - bzOutW / 2 + bzW / 2, frontY - 2.0, (bzZ0 + bzZ1) / 2], bzW, 3.2, (bzZ1 - bzZ0) - bzW * 2 - 0.8, bzL);
  boxAt([cx + bzOutW / 2 - bzW / 2, frontY - 2.0, (bzZ0 + bzZ1) / 2], bzW, 3.2, (bzZ1 - bzZ0) - bzW * 2 - 0.8, bzR);
  paint([bzTop, bzBot, bzL, bzR], "#CFD6DF", 0.65, 0.30);
  out.push(bzTop, bzBot, bzL, bzR);

  // Front bumper rub-strip, bottom kick-plate, recessed handle pocket, identifier badge & optional waste flap
  const rub = `${prefix}_Friso_Meio`;
  boxAt([cx, frontY - 2.4, bodyZ0 + bodyH * 0.56], 240, 3.6, 16, rub);
  const kick = `${prefix}_Rodape_Fr`;
  boxAt([cx, frontY - 2.0, bodyZ0 + 42], 236, 2.8, 28, kick);
  paint([rub, kick], "#AEB7C2", 0.75, 0.30);
  out.push(rub, kick);

  const latch = `${prefix}_Trinco_Porta`;
  boxAt([cx + 80, frontY - 2.6, bodyZ0 + bodyH * 0.74], 32, 4.0, 86, latch);
  paint([latch], "#343B46", 0.65, 0.34);
  out.push(latch);

  const badge = `${prefix}_Visor_ID`;
  boxAt([cx - 46, frontY - 2.2, bodyZ0 + bodyH * 0.74], 86, 3.0, 66, badge);
  paint([badge], "#CBD3DC", 0.48, 0.38);
  out.push(badge);

  if (hasWasteFlap) {
    const flap = `${prefix}_Portinhola_Lixo`;
    boxAt([cx, frontY - 3.0, bodyZ0 + bodyH * 0.28], 178, 4.8, 214, flap);
    paint([flap], "#1B1F27", 0.28, 0.52);
    out.push(flap);
  }
  return out;
}

function arincCoffeeMakerUnit(
  cx: number,
  frontY: number,
  baseZ: number,
  unitW = 216,
  unitD = 410,
  unitH = 352,
  bodyColor = "#2A303B",
  steelColor = "#C4CCD6",
  prefix = "CoffeeMaker_1"
) {
  const out: string[] = [];
  const cy = frontY + unitD / 2;

  // Rear boiler tower + bottom base plate
  const basePlate = `${prefix}_Base`;
  boxAt([cx, cy, baseZ + 6.0], unitW, unitD, 12.0, basePlate);
  paint([basePlate], "#1C212A", 0.58, 0.36);
  out.push(basePlate);

  const boiler = `${prefix}_Chassi_Boiler`;
  const boilerD = unitD * 0.46;
  const boilerCY = frontY + unitD - boilerD / 2;
  boxAt([cx, boilerCY, baseZ + 12.5 + (unitH - 12.5) / 2], unitW - 4, boilerD, unitH - 12.5, boiler);
  paint([boiler], steelColor, 0.78, 0.28);
  out.push(boiler);

  // Overhanging upper brew head
  const headH = 122;
  const headD = unitD * 0.52;
  const headCY = frontY + headD / 2;
  const headZ0 = baseZ + unitH - headH;
  const head = `${prefix}_Cabecote`;
  boxAt([cx, headCY, headZ0 + headH / 2], unitW - 4, headD - 4, headH, head);
  paint([head], bodyColor, 0.52, 0.32);
  out.push(head);

  // Front illuminated control strip (Ready green, Brew amber, Hot Water red)
  const bezel = `${prefix}_Painel_Frontal`;
  boxAt([cx, frontY - 3.0, headZ0 + headH * 0.56], unitW - 22, 4.0, 62, bezel);
  paint([bezel], "#141820", 0.45, 0.36);
  out.push(bezel);
  const ledCols = ["#22C55E", "#F59E0B", "#EF4444"];
  for (let i = 0; i < 3; i++) {
    const ln = `${prefix}_LED_${i + 1}`;
    boxAt([cx - 46 + i * 46, frontY - 6.0, headZ0 + headH * 0.56], 20, 1.8, 12, ln);
    paint([ln], ledCols[i], 0.05, 0.14);
    out.push(ln);
  }

  // Warming plate beneath glass carafe + stainless perforated drip grate
  const warm = `${prefix}_Placa_Aquec`;
  const grate = `${prefix}_Grade_Gotej`;
  const potY = frontY + 98;
  cylAt([cx, potY, baseZ + 12.5], "Z", 136, 9.0, warm);
  boxAt([cx, frontY + 18, baseZ + 14.0], unitW - 28, 20, 2.2, grate);
  paint([warm], "#181C22", 0.65, 0.30);
  paint([grate], "#DCE3EC", 0.90, 0.22);
  out.push(warm, grate);

  // Hollow transparent glass carafe (real 3.5mm glass wall!) + brewed coffee strictly inside cavity!
  const carafe = `${prefix}_Jarra_Vidro`;
  const carafeBase = `${prefix}_Jarra_Fundo`;
  const coffee = `${prefix}_Cafe_Liquido`;
  const lid = `${prefix}_Jarra_Tampa`;
  const handle = `${prefix}_Jarra_Alca`;
  cylAt([cx, potY, baseZ + 22.5], "Z", 126, 3.0, carafeBase);
  hollowTube([cx, potY, baseZ + 26.0], [cx, potY, baseZ + 168.5], 126, 3.5, carafe);
  cylAt([cx, potY, baseZ + 27.5], "Z", 112, 92, coffee);
  cylAt([cx, potY, baseZ + 169.5], "Z", 124, 14, lid);
  boxAt([cx, potY - 74, baseZ + 104], 18, 20, 88, handle);
  paint([carafe, carafeBase], "#CFE7F0", 0.1, 0.06, 0.28);
  paint([coffee], "#2E1A12", 0.08, 0.22);
  paint([lid, handle], "#171B22", 0.25, 0.50);
  out.push(carafe, carafeBase, coffee, lid, handle);

  return out;
}

function atlasOvenUnit(
  cx: number,
  frontY: number,
  baseZ: number,
  unitW = 298,
  unitD = 500,
  unitH = 340,
  steelColor = "#BCC5D0",
  prefix = "Forno_1"
) {
  const out: string[] = [];
  const cy = frontY + unitD / 2;

  // Main brushed stainless convection oven body
  const body = `${prefix}_Corpo`;
  boxAt([cx, cy, baseZ + unitH / 2], unitW, unitD, unitH, body);
  paint([body], steelColor, 0.78, 0.26);
  out.push(body);

  // Front insulated door frame (strictly clear of body front by 1mm!)
  const door = `${prefix}_Porta`;
  boxAt([cx, frontY - 8.0, baseZ + unitH * 0.43], unitW - 14, 14.0, unitH * 0.72, door);
  paint([door], "#323A46", 0.62, 0.30);
  out.push(door);

  // Smoked transparent viewing window + tubular stainless handle on standoffs
  const win = `${prefix}_Visor_Vidro`;
  boxAt([cx, frontY - 16.5, baseZ + unitH * 0.45], unitW - 74, 2.0, unitH * 0.40, win);
  paint([win], "#7890A4", 0.1, 0.06, 0.28);
  out.push(win);

  const stL = `${prefix}_Puxador_E`;
  const stR = `${prefix}_Puxador_D`;
  const bar = `${prefix}_Puxador_Barra`;
  const hZ = baseZ + unitH * 0.71;
  cylAt([cx - unitW * 0.30, frontY - 30.0, hZ], "Y", 14, 14, stL);
  cylAt([cx + unitW * 0.30, frontY - 30.0, hZ], "Y", 14, 14, stR);
  cylAt([cx - unitW * 0.35, frontY - 40.0, hZ], "X", 16, unitW * 0.70, bar);
  paint([stL, stR, bar], "#DCE3EC", 0.90, 0.18);
  out.push(stL, stR, bar);

  // Top digital control strip + red LED temperature readout + dual rotary knobs + side louvres
  const ctrl = `${prefix}_Painel_Digital`;
  const led = `${prefix}_Display_Temp`;
  const k1 = `${prefix}_Knob_Temp`;
  const k2 = `${prefix}_Knob_Timer`;
  boxAt([cx, frontY - 7.5, baseZ + unitH * 0.90], unitW - 22, 12.0, 44, ctrl);
  boxAt([cx - 56, frontY - 14.8, baseZ + unitH * 0.90], 72, 1.8, 18, led);
  cylAt([cx + 42, frontY - 22.0, baseZ + unitH * 0.90], "Y", 18, 7.6, k1);
  cylAt([cx + 82, frontY - 22.0, baseZ + unitH * 0.90], "Y", 18, 7.6, k2);
  paint([ctrl], "#161B23", 0.42, 0.38);
  paint([led], "#FF3B30", 0.05, 0.14);
  paint([k1, k2], "#C8D0DA", 0.88, 0.22);
  out.push(ctrl, led, k1, k2);
  for (let l = 0; l < 3; l++) {
    const lv = `${prefix}_Aleta_${l + 1}`;
    boxAt([cx - unitW / 2 - 2.0, frontY + 110 + l * 80, baseZ + unitH * 0.72], 2.2, 54, 8, lv);
    paint([lv], "#232832", 0.68, 0.36);
    out.push(lv);
  }

  return out;
}

// =====================================================================
// AEROSPACE HONEYCOMB SANDWICH, DADO EXTRUSIONS, LATCHES, HINGES, RAILS & ATA-38 PLUMBING
// =====================================================================
function pottedHoneycombInsert(
  xOuterFace: number,
  wy: number,
  wz: number,
  coreDepth = 18,
  prefix = "Ins_NAS1834"
) {
  // Real Shur-Lok SL600 / NAS1834 Potted Honeycomb Panel Insert + EA 9309.2 Potting Epoxy + MS24693 Screw!
  // Zero clashes: core cavity Ø28.0 > epoxy Ø26.8/Ø18.0 > NAS1834 flange Ø17.2/Ø10.2 > MS24693 head Ø9.6!
  const epoxy = `${prefix}_Epoxy_EA9309`;
  const insert = `${prefix}_NAS1834_Inserto`;
  const screw = `${prefix}_MS24693_Parafuso`;
  const xCoreBack = xOuterFace - coreDepth - 1.5;
  hollowTube([xCoreBack, wy, wz], [xOuterFace - 3.2, wy, wz], 26.8, 4.4, epoxy);
  hollowTube([xCoreBack + 1.5, wy, wz], [xOuterFace - 0.1, wy, wz], 17.2, 3.5, insert);
  cylAt([xOuterFace - 2.9, wy, wz], "X", 9.6, 2.8, screw);
  paint([epoxy], "#E0CFA6", 0.08, 0.58);
  paint([insert], "#E4EBF2", 0.92, 0.20);
  paint([screw], "#5E6A78", 0.88, 0.26);
  return [epoxy, insert, screw];
}

function honeycombSandwichPanel(
  xCenter: number,
  yCenter: number,
  zBot: number,
  thick = 24,
  spanY = 860,
  spanZ = 934,
  cellPitch = 52,
  coreColor = "#A9680E",
  skinColor = "#E3A426",
  skinOpacity = 0.54,
  prefix = "HC_Panel",
  insertSpots?: Array<[number, number]>
) {
  const out: string[] = [];
  const potted: string[] = [];
  const coreT = Math.max(8, thick - 6);
  const coreX0 = xCenter - coreT / 2;
  const spots = insertSpots || [];

  // 1) Single watertight hexagonal Nomex honeycomb core solid w/ machined Ø28mm potting cavities!
  const coreName = `${prefix}_Nomex_Core`;
  const sk = cmd("sketch.create", {
    plane: { origin: [coreX0, yCenter, zBot], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
    name: `Sk_${coreName}`,
  });
  const sName = (sk && (sk.sketch || sk.name)) || `Sk_${coreName}`;
  cmd("sketch.line", {
    sketch: sName,
    points: [[-spanY / 2, 0], [spanY / 2, 0], [spanY / 2, spanZ], [-spanY / 2, spanZ]],
    closed: true,
  });
  const R = cellPitch * 0.42;
  const dy = cellPitch * 0.866;
  const border = 24;
  const maxRows = Math.floor((spanZ - border * 2) / dy) + 1;
  const maxCols = Math.ceil((spanY - border * 2) / cellPitch);
  for (let row = 0; row < maxRows; row++) {
    const cz = border + R + row * dy;
    if (cz + R + border * 0.6 > spanZ) break;
    const yShift = (row % 2 === 1) ? cellPitch / 2 : 0;
    for (let col = -maxCols; col <= maxCols; col++) {
      const cy = col * cellPitch + yShift;
      if (cy - R < -spanY / 2 + border || cy + R > spanY / 2 - border) continue;
      // Keep solid potting zone around every NAS1834 insert cavity!
      let nearSpot = false;
      for (const [sy, sz] of spots) {
        if (Math.hypot(cy - sy, cz - sz) < R + 19.0) {
          nearSpot = true;
          break;
        }
      }
      if (nearSpot) continue;
      const pts: number[][] = [];
      for (let k = 0; k < 6; k++) {
        const a = (k * Math.PI) / 3 + Math.PI / 6;
        pts.push([cy + R * Math.cos(a), cz + R * Math.sin(a)]);
      }
      cmd("sketch.line", { sketch: sName, points: pts, closed: true });
    }
  }
  for (const [sy, sz] of spots) {
    cmd("sketch.circle.center", { sketch: sName, center: [sy, sz], radius: 14.0 });
  }
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sName, distance: coreT, operation: "new", body_name: coreName });
  paint([coreName], coreColor, 0.08, 0.62);
  out.push(coreName);

  // 2) Inner unbroken translucent phenolic skin + Outer skin w/ flush Ø18mm insert bores (0.6mm clear of core!)
  const skinIn = `${prefix}_Skin_In`;
  boxAt([xCenter - thick / 2 + 1.0, yCenter, zBot + spanZ / 2], 2.0, spanY, spanZ, skinIn);
  paint([skinIn], skinColor, 0.1, 0.4, skinOpacity);
  out.push(skinIn);

  const skinOut = `${prefix}_Skin_Out`;
  if (spots.length) {
    const skO = cmd("sketch.create", {
      plane: { origin: [xCenter + thick / 2 - 2.0, yCenter, zBot], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
      name: `Sk_${skinOut}`,
    });
    const sO = (skO && (skO.sketch || skO.name)) || `Sk_${skinOut}`;
    cmd("sketch.line", {
      sketch: sO,
      points: [[-spanY / 2, 0], [spanY / 2, 0], [spanY / 2, spanZ], [-spanY / 2, spanZ]],
      closed: true,
    });
    for (const [sy, sz] of spots) {
      cmd("sketch.circle.center", { sketch: sO, center: [sy, sz], radius: 9.0 });
    }
    cmd("sketch.finish", {});
    cmd("solid.extrude", { sketch: sO, distance: 2.0, operation: "new", body_name: skinOut });
  } else {
    boxAt([xCenter + thick / 2 - 1.0, yCenter, zBot + spanZ / 2], 2.0, spanY, spanZ, skinOut);
  }
  paint([skinOut], skinColor, 0.1, 0.4, skinOpacity);
  out.push(skinOut);

  // 3) Install real bonded Shur-Lok SL600 / NAS1834 Potted Inserts + EA 9309.2 Epoxy + MS24693 Screws!
  for (let i = 0; i < spots.length; i++) {
    const [sy, sz] = spots[i];
    potted.push(...pottedHoneycombInsert(xCenter + thick / 2, yCenter + sy, zBot + sz, coreT, `${prefix}_Ins_${i + 1}`));
  }
  return { panel: out, inserts: potted };
}

function dadoCornerExtrusion(
  cornerX: number,
  cornerY: number,
  z0: number,
  z1: number,
  legX = 24,
  legY = 24,
  wall = 3.2,
  signX = -1,
  signY = 1,
  color = "#D4DCE4",
  bodyName = "Dado_Canto"
) {
  const sk = cmd("sketch.create", { plane: { origin: [cornerX, cornerY, z0], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: `Sk_${bodyName}` });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", {
    sketch: sN,
    points: [
      [0, 0],
      [signX * legX, 0],
      [signX * legX, signY * wall],
      [signX * wall, signY * wall],
      [signX * wall, signY * legY],
      [0, signY * legY],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: z1 - z0, operation: "new", body_name: bodyName });
  paint([bodyName], color, 0.78, 0.28);
  return bodyName;
}

function hexcelSquareCornerExtrusion(
  cornerPos: number[],
  uDir: number[],
  vDir: number[],
  extrudeLen: number,
  pocketU = 24.8,
  pocketV = 24.8,
  wall = 3.0,
  lip = 20.0,
  color = "#D4DCE4",
  bodyName = "Hexcel_Canto_Duplo"
) {
  // Real Hexcel LTU 018 (p. 6 bottom-right) dual-pocket square-corner extrusion (14-vertex closed solid)!
  const u1 = wall;
  const u2 = wall + pocketV;
  const u3 = u2 + wall;
  const u4 = u3 + lip;
  const v1 = wall;
  const v2 = wall + pocketU;
  const v3 = v2 + wall;
  const v4 = v3 + lip;
  const sk = cmd("sketch.create", {
    plane: { origin: cornerPos, x_dir: uDir, y_dir: vDir },
    name: `Sk_${bodyName}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", {
    sketch: sN,
    points: [
      [0, 0], [u4, 0], [u4, v1], [u1, v1], [u1, v2], [u4, v2], [u4, v3],
      [u3, v3], [u3, v4], [u2, v4], [u2, v3], [u1, v3], [u1, v4], [0, v4],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: extrudeLen, operation: "new", body_name: bodyName });
  paint([bodyName], color, 0.80, 0.26);
  return bodyName;
}

function hexcelHSectionExtrusion(
  xCenter: number,
  y0: number,
  y1: number,
  zWeb: number,
  panelThick = 24.8,
  wall = 3.0,
  pocketDepth = 19.0,
  color = "#C6CFD8",
  bodyName = "Hexcel_Perfil_H"
) {
  // Real Hexcel LTU 018 (p. 5 middle-right) bonded H-section butt-joint extrusion!
  const hp = panelThick / 2;
  const ho = hp + wall;
  const hw = wall / 2;
  const hz = hw + pocketDepth;
  const sk = cmd("sketch.create", {
    plane: { origin: [xCenter, y1, zWeb], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
    name: `Sk_${bodyName}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", {
    sketch: sN,
    points: [
      [-ho, -hz], [-hp, -hz], [-hp, -hw], [hp, -hw], [hp, -hz], [ho, -hz],
      [ho, hz], [hp, hz], [hp, hw], [-hp, hw], [-hp, hz], [-ho, hz],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: y1 - y0, operation: "new", body_name: bodyName });
  paint([bodyName], color, 0.84, 0.24);
  return bodyName;
}

function hexcelTJointExtrusion(
  xCenter: number,
  y0: number,
  y1: number,
  zBase: number,
  dirZ: 1 | -1 = 1,
  panelThick = 20.8,
  wall = 3.0,
  flangeW = 8.0,
  pocketH = 20.0,
  color = "#CFD7E0",
  bodyName = "Hexcel_Junta_T"
) {
  // Real Hexcel LTU 018 (p. 7 top-right) flanged _|_ T-joint extrusion cradling divider panels!
  const hp = panelThick / 2;
  const ho = hp + wall;
  const hb = ho + flangeW;
  const ht = wall + pocketH;
  const d = dirZ;
  const sk = cmd("sketch.create", {
    plane: { origin: [xCenter, y1, zBase], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
    name: `Sk_${bodyName}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", {
    sketch: sN,
    points: [
      [-hb, 0], [hb, 0], [hb, d * wall], [ho, d * wall], [ho, d * ht], [hp, d * ht],
      [hp, d * wall], [-hp, d * wall], [-hp, d * ht], [-ho, d * ht], [-ho, d * wall], [-hb, d * wall],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: y1 - y0, operation: "new", body_name: bodyName });
  paint([bodyName], color, 0.82, 0.26);
  return bodyName;
}

function hexcelUEdgeClosure(
  origin: number[],
  uDir: number[],
  vDir: number[],
  extrudeLen: number,
  panelThick = 24.8,
  wall = 2.6,
  legDepth = 18.0,
  color = "#D4DCE4",
  bodyName = "Hexcel_Borda_U"
) {
  // Real Hexcel LTU 018 (p. 8 middle-left) bonded U-section edge closure!
  const u1 = wall;
  const u2 = wall + panelThick;
  const u3 = u2 + wall;
  const v1 = wall;
  const v2 = wall + legDepth;
  const sk = cmd("sketch.create", {
    plane: { origin, x_dir: uDir, y_dir: vDir },
    name: `Sk_${bodyName}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", {
    sketch: sN,
    points: [
      [0, 0], [u3, 0], [u3, v2], [u2, v2], [u2, v1], [u1, v1], [u1, v2], [0, v2],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: extrudeLen, operation: "new", body_name: bodyName });
  paint([bodyName], color, 0.82, 0.26);
  return bodyName;
}

function hexcelVerticalRearTJoint(
  xCenter: number,
  yWallFace: number,
  z0: number,
  z1: number,
  panelThick = 20.8,
  wall = 3.0,
  flangeW = 8.0,
  pocketD = 20.0,
  color = "#CFD7E0",
  bodyName = "Hexcel_T_Tras"
) {
  // Vertical flanged _|_ T-joint bonding mullion/divider rear edge to rear bulkhead!
  const hp = panelThick / 2;
  const ho = hp + wall;
  const hb = ho + flangeW;
  const ht = wall + pocketD;
  const sk = cmd("sketch.create", {
    plane: { origin: [xCenter, yWallFace, z0], x_dir: [-1, 0, 0], y_dir: [0, -1, 0] },
    name: `Sk_${bodyName}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", {
    sketch: sN,
    points: [
      [-hb, 0], [hb, 0], [hb, wall], [ho, wall], [ho, ht], [hp, ht],
      [hp, wall], [-hp, wall], [-hp, ht], [-ho, ht], [-ho, wall], [-hb, wall],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: z1 - z0, operation: "new", body_name: bodyName });
  paint([bodyName], color, 0.82, 0.26);
  return bodyName;
}

function interiorCornerLTrim(
  origin: number[],
  uDir: number[],
  vDir: number[],
  extrudeLen: number,
  leg = 11.0,
  wall = 2.2,
  color = "#CFD7E0",
  bodyName = "Trim_L_Int"
) {
  if (extrudeLen < 4) return null;
  const sk = cmd("sketch.create", {
    plane: { origin, x_dir: uDir, y_dir: vDir },
    name: `Sk_${bodyName}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", {
    sketch: sN,
    points: [[0, 0], [leg, 0], [leg, wall], [wall, wall], [wall, leg], [0, leg]],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: extrudeLen, operation: "new", body_name: bodyName });
  paint([bodyName], color, 0.80, 0.26);
  return bodyName;
}

function lShapedEndCap(
  origin: number[],
  uDir: number[],
  vDir: number[],
  thick = 2.6,
  outer = 50.8,
  arm = 30.8,
  color = "#D4DCE4",
  bodyName = "Tampa_Canto"
) {
  const sk = cmd("sketch.create", {
    plane: { origin, x_dir: uDir, y_dir: vDir },
    name: `Sk_${bodyName}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", {
    sketch: sN,
    points: [[0, 0], [outer, 0], [outer, arm], [arm, arm], [arm, outer], [0, outer]],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: thick, operation: "new", body_name: bodyName });
  paint([bodyName], color, 0.82, 0.26);
  return bodyName;
}

function atlasPrimaryLatch(
  cx: number,
  frontY: number,
  zBase: number,
  latchColor = "#D62828",
  plateColor = "#CFD6DF",
  prefix = "Trava_Prim",
  leverDrop = 46,
  unlockAngleDeg = 0
) {
  // Real bolted quarter-turn cam latch: escutcheon + 2 rivets + contoured red lever + stainless pivot pin cap
  const plate = `${prefix}_Base`;
  const rivL = `${prefix}_Reb_E`;
  const rivR = `${prefix}_Reb_D`;
  const pinCap = `${prefix}_Pino`;
  boxAt([cx, frontY - 1.9, zBase], 32, 3.0, 22, plate);
  cylAt([cx - 11.5, frontY - 4.4, zBase], "Y", 4.4, 0.9, rivL);
  cylAt([cx + 11.5, frontY - 4.4, zBase], "Y", 4.4, 0.9, rivR);
  paint([plate], plateColor, 0.82, 0.28);
  paint([rivL, rivR], "#94A3B8", 0.90, 0.22);

  const lever = `${prefix}_Alavanca`;
  const sk = cmd("sketch.create", {
    plane: { origin: [cx, frontY - 4.8, zBase], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
    name: `Sk_${lever}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${lever}`;
  const midDrop = Math.round(leverDrop * 0.45);
  cmd("sketch.line", {
    sketch: sN,
    points: [
      [-6.5, 9.5], [0, 11.5], [6.5, 9.5], [8.5, 2.0], [7.2, -midDrop], [5.4, -(leverDrop - 2)],
      [0, -leverDrop], [-5.4, -(leverDrop - 2)], [-7.2, -midDrop], [-8.5, 2.0],
    ],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: 6.4, operation: "new", body_name: lever });
  cylAt([cx, frontY - 12.3, zBase], "Y", 6.0, 0.9, pinCap);
  paint([lever], latchColor, 0.16, 0.26);
  paint([pinCap], "#DCE3EC", 0.92, 0.18);
  if (Math.abs(unlockAngleDeg) > 0.1) {
    cmd("solid.move", {
      bodies: [lever, pinCap],
      axis: [0, 1, 0],
      angle: unlockAngleDeg,
      origin: [cx, frontY - 8.0, zBase],
    });
  }
  return [plate, rivL, rivR, lever, pinCap];
}

function atlasSecondaryLatch(
  cx: number,
  frontY: number,
  zMid: number,
  latchColor = "#D62828",
  prefix = "Trava_Sec"
) {
  // Real bolted horizontal aerospace secondary paddle: mounting strip + 2 rivets + sculpted wedge paddle!
  const strip = `${prefix}_Base`;
  const rivL = `${prefix}_Reb_E`;
  const rivR = `${prefix}_Reb_D`;
  const paddle = `${prefix}_Palheta`;
  boxAt([cx, frontY - 1.8, zMid], 58, 2.8, 13, strip);
  cylAt([cx - 24, frontY - 4.2, zMid], "Y", 4.0, 0.9, rivL);
  cylAt([cx + 24, frontY - 4.2, zMid], "Y", 4.0, 0.9, rivR);
  paint([strip], "#CFD6DF", 0.82, 0.28);
  paint([rivL, rivR], "#94A3B8", 0.90, 0.22);

  const sk = cmd("sketch.create", {
    plane: { origin: [cx, frontY - 4.6, zMid], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
    name: `Sk_${paddle}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${paddle}`;
  cmd("sketch.line", {
    sketch: sN,
    points: [[-20, 5.2], [4, 5.6], [24, 3.0], [26, 0], [24, -3.0], [4, -5.6], [-20, -5.2], [-22, 0]],
    closed: true,
  });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: 6.2, operation: "new", body_name: paddle });
  paint([paddle], latchColor, 0.16, 0.26);
  return [strip, rivL, rivR, paddle];
}

function flushPaddleLatch(
  cx: number,
  cy: number,
  cz: number,
  face: "-Y" | "+X" = "-Y",
  prefix = "Fecho_Embutido"
) {
  const cup = `${prefix}_Moldura`;
  const pocket = `${prefix}_Cavidade`;
  const pad = `${prefix}_Gatilho`;
  if (face === "-Y") {
    boxAt([cx, cy - 2.2, cz], 36, 3.6, 54, cup);
    boxAt([cx, cy - 4.6, cz], 26, 0.8, 42, pocket);
    boxAt([cx, cy - 6.3, cz], 18, 2.0, 26, pad);
  } else {
    boxAt([cx + 2.2, cy, cz], 3.6, 36, 54, cup);
    boxAt([cx + 4.6, cy, cz], 0.8, 26, 42, pocket);
    boxAt([cx + 6.3, cy, cz], 2.0, 18, 26, pad);
  }
  paint([cup], "#E4E9EE", 0.65, 0.30);
  paint([pocket], "#232832", 0.35, 0.56);
  paint([pad], "#E24426", 0.18, 0.28);
  return [cup, pocket, pad];
}

function pianoHinge(
  hx: number,
  hy: number,
  z0: number,
  z1: number,
  barrelD = 8.4,
  knuckleCount = 14,
  color = "#B8C2CC",
  prefix = "Dobradica_Piano"
) {
  // Single watertight segmented-knuckle continuous piano hinge solid (zero internal clash!)
  const h = z1 - z0;
  const pitch = h / knuckleCount;
  const hw = barrelD / 2;
  const hn = hw * 0.58;
  const pts: number[][] = [[-hn, 0]];
  for (let i = 0; i < knuckleCount; i++) {
    const za = i * pitch + pitch * 0.14;
    const zb = (i + 1) * pitch - pitch * 0.14;
    pts.push([-hn, za], [-hw, za], [-hw, zb], [-hn, zb]);
  }
  pts.push([-hn, h], [hn, h]);
  for (let i = knuckleCount - 1; i >= 0; i--) {
    const za = i * pitch + pitch * 0.14;
    const zb = (i + 1) * pitch - pitch * 0.14;
    pts.push([hn, zb], [hw, zb], [hw, za], [hn, za]);
  }
  pts.push([hn, 0]);
  const hName = `${prefix}_Coluna`;
  const sk = cmd("sketch.create", {
    plane: { origin: [hx, hy + barrelD / 2, z0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
    name: `Sk_${hName}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${hName}`;
  cmd("sketch.line", { sketch: sN, points: pts, closed: true });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: barrelD * 0.85, operation: "new", body_name: hName });
  paint([hName], color, 0.86, 0.24);
  return [hName];
}

function aerospaceLeafHinge(
  hx: number,
  hy: number,
  cz: number,
  barrelD = 8.4,
  height = 30,
  axis: "-Y" | "+X" = "-Y",
  color = "#B8C2CC",
  prefix = "Dobradica_Folha"
) {
  // Real 3-knuckle hollow-barrel hinge + continuous stainless hinge pin + bolted frame leaf!
  const out: string[] = [];
  const pin = `${prefix}_Pino`;
  const wallK = Math.max(1.2, (barrelD - 5.4) / 2);
  cylAt([hx, hy, cz - height / 2 - 1.5], "Z", 4.6, height + 3.0, pin);
  paint([pin], "#6B7785", 0.90, 0.22);
  out.push(pin);

  const kHeights: Array<[number, number]> = [[-height / 2, -height / 2 + 9.0], [-5.0, 5.0], [height / 2 - 9.0, height / 2]];
  for (let i = 0; i < kHeights.length; i++) {
    const [za, zb] = kHeights[i];
    const kn = `${prefix}_Gomo_${i + 1}`;
    hollowTube([hx, hy, cz + za], [hx, hy, cz + zb], barrelD, wallK, kn);
    paint([kn], color, 0.86, 0.24);
    out.push(kn);
  }

  const lName = `${prefix}_Aba`;
  const s1 = `${prefix}_Paraf_1`;
  const s2 = `${prefix}_Paraf_2`;
  const gap = barrelD / 2 + 0.9;
  if (axis === "-Y") {
    boxAt([hx + gap + 6.5, hy, cz], 13.0, 2.8, height - 2, lName);
    cylAt([hx + gap + 8.5, hy - 2.6, cz - 8], "Y", 4.2, 0.9, s1);
    cylAt([hx + gap + 8.5, hy - 2.6, cz + 8], "Y", 4.2, 0.9, s2);
  } else {
    boxAt([hx, hy - gap - 6.5, cz], 2.8, 13.0, height - 2, lName);
    cylAt([hx + 1.7, hy - gap - 8.5, cz - 8], "X", 4.2, 0.9, s1);
    cylAt([hx + 1.7, hy - gap - 8.5, cz + 8], "X", 4.2, 0.9, s2);
  }
  paint([lName], color, 0.86, 0.24);
  paint([s1, s2], "#5E6A78", 0.90, 0.24);
  out.push(lName, s1, s2);
  return out;
}

function equipmentSlideRail(
  xRail: number,
  yFront: number,
  yBack: number,
  zBase: number,
  railW = 12,
  railH = 16,
  isCeiling = false,
  color = "#232832",
  bodyName = "Trilho_Equip"
) {
  // True extruded dark-anodized C-channel slide track along Y
  const hw = railW / 2;
  const wT = 2.6;
  const pts = isCeiling
    ? [[-hw, railH], [hw, railH], [hw, railH - wT], [wT * 0.5, railH - wT], [wT * 0.5, wT], [hw, wT], [hw, 0], [-hw, 0], [-hw, wT], [-wT * 0.5, wT], [-wT * 0.5, railH - wT], [-hw, railH - wT]]
    : [[-hw, 0], [hw, 0], [hw, wT], [wT * 0.5, wT], [wT * 0.5, railH - wT], [hw, railH - wT], [hw, railH], [-hw, railH], [-hw, railH - wT], [-wT * 0.5, railH - wT], [-wT * 0.5, wT], [-hw, wT]];
  // plane x_dir=[1,0,0], y_dir=[0,0,1] has normal [0,-1,0]; start at yBack and extrude (yBack - yFront) toward -Y!
  const sk = cmd("sketch.create", {
    plane: { origin: [xRail, yBack, zBase], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
    name: `Sk_${bodyName}`,
  });
  const sN = (sk && (sk.sketch || sk.name)) || `Sk_${bodyName}`;
  cmd("sketch.line", { sketch: sN, points: pts, closed: true });
  cmd("sketch.finish", {});
  cmd("solid.extrude", { sketch: sN, distance: yBack - yFront, operation: "new", body_name: bodyName });
  paint([bodyName], color, 0.72, 0.34);
  return bodyName;
}

function rearQuickDisconnect(
  cx: number,
  backY: number,
  cz: number,
  prefix = "Conector_ARINC"
) {
  const plate = `${prefix}_Base`;
  const boss1 = `${prefix}_Bico_Agua`;
  const boss2 = `${prefix}_Bico_Energia`;
  boxAt([cx, backY - 6, cz], 72, 10, 44, plate);
  cylAt([cx - 18, backY - 26, cz], "Y", 15, 14, boss1);
  cylAt([cx + 18, backY - 26, cz], "Y", 18, 14, boss2);
  paint([plate], "#232832", 0.72, 0.36);
  paint([boss1], "#C8A44E", 0.90, 0.24);
  paint([boss2], "#C8D0DA", 0.88, 0.22);
  return [plate, boss1, boss2];
}

function galleyPlumbingATA38(
  hW: number,
  hD: number,
  wallT: number,
  utilW: number,
  includeSink: boolean,
  zDeckBot: number,
  zDeckTop: number,
  cofXs: number[],
  dpEndX: number,
  prefix = "Galley"
) {
  // Real ATA-38 Potable Water Supply + Gray-Water Drain Plumbing inside rear chase & under-sink bay!
  // Zero clashes: risers terminate cleanly above/below deckBeam (1068..1104) with bulkhead flange grommets!
  const potable: string[] = [];
  const drain: string[] = [];
  const backInnerY = hD - 19; // rear bulkhead inner face
  const yPotable = backInnerY - 34; // potable manifold chase (+377)
  const yDrain = backInnerY - 68; // gray-water drain chase (+343)
  const utilX = includeSink ? (-hW + wallT + utilW / 2) : (-hW + wallT + 140);
  const riserPX = utilX - 88;
  const riserDX = utilX + 78;

  if (includeSink) {
    // 1) POTABLE WATER SUPPLY: Floor flange -> lower riser -> shutoff valve -> boiler -> bulkhead collar -> upper riser -> filter!
    const pFlange = `${prefix}_Flange_Agua_Piso`;
    const pLow = `${prefix}_Riser_Agua_Inf`;
    cylAt([riserPX, yPotable, 0], "Z", 44, 12, pFlange);
    cylAt([riserPX, yPotable, 13], "Z", 16, zDeckBot - 22, pLow);
    paint([pFlange], "#3B82F6", 0.55, 0.30);
    paint([pLow], "#B8C8DC", 0.88, 0.22);
    potable.push(pFlange, pLow);

    // Master quarter-turn shutoff valve (brass body + red lever handle, strictly clear!)
    const vBody = `${prefix}_Valvula_Shutoff_Corpo`;
    const vHandle = `${prefix}_Valvula_Shutoff_Alav`;
    cylAt([riserPX, yPotable - 26, 910], "Y", 28, 16, vBody);
    boxAt([riserPX + 24, yPotable - 31, 910], 34, 6.0, 9.0, vHandle);
    paint([vBody], "#C8A44E", 0.90, 0.24);
    paint([vHandle], "#D62828", 0.20, 0.32);
    potable.push(vBody, vHandle);

    // Under-counter hot water heater / boiler (strictly inside sink lower bay!)
    const boiler = `${prefix}_Aquecedor_Agua_Pia`;
    const boilerBand = `${prefix}_Aquecedor_Faixa`;
    cylAt([utilX - 10, backInnerY - 92, 620], "Z", 92, 178, boiler);
    cylAt([utilX - 10, backInnerY - 92, 800], "Z", 96, 14, boilerBand);
    paint([boiler], "#C8D0DA", 0.86, 0.24);
    paint([boilerBand], "#D62828", 0.25, 0.32);
    potable.push(boiler, boilerBand);

    // Bulkhead pass-through collars above/below deckBeam
    const pColB = `${prefix}_Colar_Agua_Inf`;
    const pColT = `${prefix}_Colar_Agua_Sup`;
    cylAt([riserPX, yPotable, zDeckBot - 7], "Z", 32, 6, pColB);
    cylAt([riserPX, yPotable, zDeckTop + 2], "Z", 32, 6, pColT);
    paint([pColB, pColT], "#232832", 0.65, 0.36);
    potable.push(pColB, pColT);

    // Upper potable riser + inline water filter cartridge with blue collar & saddle clamp
    const pUp = `${prefix}_Riser_Agua_Sup`;
    cylAt([riserPX, yPotable, zDeckTop + 9], "Z", 16, 1480 - (zDeckTop + 9), pUp);
    paint([pUp], "#B8C8DC", 0.88, 0.22);
    potable.push(pUp);

    const flt = `${prefix}_Filtro_Agua_Potavel`;
    const fltCap = `${prefix}_Filtro_Agua_Tampa`;
    const fltBrk = `${prefix}_Filtro_Agua_Suporte`;
    cylAt([utilX + 6, yPotable - 42, 1148], "Z", 58, 184, flt);
    cylAt([utilX + 6, yPotable - 42, 1334], "Z", 62, 22, fltCap);
    boxAt([utilX + 6, backInnerY - 14.5, 1265], 68, 18, 16, fltBrk);
    paint([flt], "#EDF2F7", 0.22, 0.36);
    paint([fltCap], "#1E78D8", 0.38, 0.30);
    paint([fltBrk], "#232832", 0.72, 0.34);
    potable.push(flt, fltCap, fltBrk);

    // 2) GRAY-WATER DRAIN: Sink tailpiece + curved P-Trap (solid.sweep!) + Check Valve + Split Floor Riser!
    const dFlange = `${prefix}_Flange_Dreno_Piso`;
    const dLowA = `${prefix}_Riser_Dreno_Inf_A`;
    const dLowB = `${prefix}_Riser_Dreno_Inf_B`;
    cylAt([riserDX, yDrain, 0], "Z", 56, 12, dFlange);
    cylAt([riserDX, yDrain, 13], "Z", 28, 818 - 13, dLowA);
    cylAt([riserDX, yDrain, 856], "Z", 28, (zDeckBot - 9) - 856, dLowB);
    paint([dFlange], "#4B5563", 0.72, 0.36);
    paint([dLowA, dLowB], "#2D333D", 0.35, 0.50);
    drain.push(dFlange, dLowA, dLowB);

    // Brass inline check valve cleanly seated BETWEEN Riser_Dreno_Inf_A and B!
    const chk = `${prefix}_Valvula_Retencao_Dreno`;
    cylAt([riserDX, yDrain, 820], "Z", 42, 34, chk);
    paint([chk], "#C8A44E", 0.90, 0.24);
    drain.push(chk);

    // Curved P-Trap strictly below deckBeam (Z = 930..1055) via REAL solid.sweep!
    try {
      const trap = `${prefix}_Sifao_Pia_Sweep`;
      sweepTubeSpline(
        { origin: [utilX, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
        [[-80, 1054], [-80, 946], [56, 946], [130, 1020], [yDrain - 20, 1020]],
        { origin: [utilX, -80, 1054], x_dir: [1, 0, 0], y_dir: [0, 1, 0] },
        14, trap, "#2D333D", 0.35, 0.48
      );
      drain.push(trap);
    } catch (_e) {}

    // Upper drain pass-through collar + drip-tray collector drain line
    const dColB = `${prefix}_Colar_Dreno_Inf`;
    const dColT = `${prefix}_Colar_Dreno_Sup`;
    cylAt([riserDX, yDrain, zDeckBot - 7], "Z", 42, 6, dColB);
    cylAt([riserDX, yDrain, zDeckTop + 2], "Z", 42, 6, dColT);
    paint([dColB, dColT], "#232832", 0.65, 0.36);
    drain.push(dColB, dColT);

    if (dpEndX > riserDX + 30) {
      const dLine = `${prefix}_Dreno_Bandeja_Cafe`;
      cylAt([riserDX + 24, yDrain, zDeckTop + 18], "X", 16, dpEndX - (riserDX + 24), dLine);
      paint([dLine], "#2D333D", 0.35, 0.50);
      drain.push(dLine);
    }
  }

  // 3) HORIZONTAL POTABLE DISTRIBUTION MANIFOLD behind ALL coffee makers + Brass Hex Union + Pressure Gauge + Adel P-clamps!
  const manX0 = includeSink ? riserPX : (cofXs[0] - 40);
  const manX1 = (cofXs.length ? cofXs[cofXs.length - 1] : 0) + 45;
  const manZ = 1496;
  const man = `${prefix}_Manifold_Agua_Potavel`;
  cylAt([manX0, yPotable, manZ], "X", 16, manX1 - manX0, man);
  paint([man], "#B8C8DC", 0.90, 0.20);
  potable.push(man);

  // Brass hex union fitting + pressure gauge near sink riser end of manifold
  if (includeSink) {
    const unionB = `${prefix}_Uniao_Sextavada_Manifold`;
    const gauge = `${prefix}_Manometro_Corpo`;
    const gaugeFace = `${prefix}_Manometro_Visor`;
    hollowTube([riserPX + 36, yPotable, manZ], [riserPX + 54, yPotable, manZ], 26, 4.6, unionB);
    cylAt([riserPX + 45, yPotable - 34, manZ], "Y", 36, 14, gauge);
    cylAt([riserPX + 45, yPotable - 36.2, manZ], "Y", 30, 1.8, gaugeFace);
    paint([unionB], "#C8A44E", 0.90, 0.24);
    paint([gauge], "#323A46", 0.72, 0.30);
    paint([gaugeFace], "#F8FAFC", 0.12, 0.22);
    potable.push(unionB, gauge, gaugeFace);
  }

  for (let i = 0; i < cofXs.length; i++) {
    const cx = cofXs[i];
    // Black cushioned Adel P-clamp securing manifold to rear wall
    const cl = `${prefix}_Abracadeira_Adel_${i + 1}`;
    boxAt([cx - 32, backInnerY - 12, manZ], 12, 22, 22, cl);
    paint([cl], "#1C212A", 0.45, 0.52);
    potable.push(cl);

    // Swept flexible braided potable feed hose dropping from manifold to rear quick-disconnect!
    try {
      const fh = `${prefix}_Mangueira_Agua_Cafe_${i + 1}`;
      sweepTubeSpline(
        { origin: [cx - 18, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
        [[yPotable - 9, manZ - 10], [yPotable - 42, 1410], [yPotable - 40, 1320], [backInnerY - 40, 1280]],
        { origin: [cx - 18, yPotable - 9, manZ - 10], x_dir: [1, 0, 0], y_dir: [0, 1, 0] },
        6.5, fh, "#2563EB", 0.18, 0.62
      );
      potable.push(fh);
    } catch (_e) {}
  }

  return { potable, drain };
}

function aircraftGalley(
  trolleyCount = 4,
  coffeeMakerCount = 3,
  ovenCount = 1,
  galleyStyle = "reto",
  includeSink = true,
  pullOutTrolley = 4,
  openDoor = true,
  galleyD = 860,
  galleyH = 2080,
  panelColor = "#D69A24",
  frameColor = "#D8DEE6",
  deckColor = "#B8C2CC",
  latchColor = "#D62828",
  prefix = "Galley"
) {
  // Multi-workbench Aerospace ATA-25/38 Galley Monument:
  // - Real Hexagonal Nomex Honeycomb Sandwich Panels + Translucent Amber Skins + Potted Hardpoint Inserts
  // - Dado L-Corner Extrusions + Bolted Horizontal Splice Straps
  // - Real Primary Quarter-Turn Red Latches + Secondary Horizontal Red Slide Latches + Flush Paddle Slam Latches
  // - Full-Height Piano Hinges + 3-Leaf Barrel Hinges
  // - Extruded Dark-Anodized C-Channel Equipment Slide Rails (Floor & Ceiling) + Rear ARINC Quick-Disconnects
  // - Real ATA-38 Potable Water & Gray-Water Drain Plumbing (Manifold, Filter, Shutoff Valve, Heater, P-Trap, Check Valve, Adel Clamps, Swept Hoses)
  // - 3-level Nested Browser Tree (browser.group { parent }) + 11 live document parameters (parameters.add)
  const st = (galleyStyle || "reto").toLowerCase();
  const isCurved = st === "fuselagem_curva";
  const isOpenMaint = st === "aberto_manutencao";

  const nTr = Math.max(2, Math.min(5, Math.round(trolleyCount)));
  const nCof = Math.max(2, Math.min(4, Math.round(coffeeMakerCount)));
  const nOv = Math.max(0, Math.min(2, Math.round(ovenCount)));
  const pullIdx = isOpenMaint ? 0 : (pullOutTrolley >= 1 && pullOutTrolley <= nTr ? Math.round(pullOutTrolley) : 0);
  const pullDist = pullIdx > 0 ? 260 : 0;

  const wallT = 24;
  const mullionW = 20;
  const utilW = includeSink ? 330 : 0;
  const curveInset = isCurved ? 150 : 0;
  const cellPitch = 48;

  // Ensure mid-tier ALWAYS fits nCof coffee makers (226mm each) AND upper-tier fits nOv ovens + SU locker!
  let trolleyBayW = 324;
  const minCofSpan = nCof * 238 + (nCof + 1) * 18;
  const minOvSpan = nOv * 316 + 220 + curveInset;
  const reqServiceSpan = Math.max(minCofSpan, minOvSpan);
  if (nTr * trolleyBayW + (nTr - 1) * mullionW < reqServiceSpan) {
    trolleyBayW = Math.ceil((reqServiceSpan - (nTr - 1) * mullionW) / nTr);
  }
  const serviceW = nTr * trolleyBayW + (nTr - 1) * mullionW;
  const totalW = wallT * 2 + (includeSink ? utilW + mullionW : 0) + serviceW;
  const totalD = Math.max(780, Math.min(980, galleyD));
  const totalH = Math.max(1980, Math.min(2200, galleyH));
  const hW = totalW / 2;
  const hD = totalD / 2;

  const zDeckBot = 1068;
  const zDeckTop = 1104;
  const zMidTop = 1570;
  const zCrownBot = 1594;
  const zCrownTop = totalH - 27.8; // bottom of Teto_Coroa inside Hexcel top square corner is totalH - 27.4!
  const xServiceStart = -hW + wallT + (includeSink ? utilW + mullionW : 0);
  const xServiceEnd = hW - wallT;

  // 1) Register 14 REAL Document Parameters in SolidCraft Navegador
  const userParams: Array<[string, string, string, string, boolean]> = [
    ["Trolley_Count", `${nTr}`, "", "Quantidade de trolleys ATLAS (2 a 5)", true],
    ["CoffeeMaker_Count", `${nCof}`, "", "Quantidade de cafeteiras ARINC (2 a 4)", true],
    ["Oven_Count", `${nOv}`, "", "Quantidade de fornos ATLAS (0 a 2)", true],
    ["Galley_Width", `${Math.round(totalW)} mm`, "mm", "Largura total da galley", true],
    ["Galley_Depth", `${Math.round(totalD)} mm`, "mm", "Profundidade total da galley", false],
    ["Galley_Height", `${Math.round(totalH)} mm`, "mm", "Altura total da galley", false],
    ["Workdeck_Z", `${zDeckTop} mm`, "mm", "Altura da bancada de servico", false],
    ["Trolley_Bay_Width", `${Math.round(trolleyBayW)} mm`, "mm", "Largura livre por baia ATLAS", false],
    ["PullOut_Trolley_MM", `${pullDist} mm`, "mm", "Deslocamento frontal do trolley aberto", false],
    ["Honeycomb_Cell_Pitch", `${cellPitch} mm`, "mm", "Passo da colmeia hexagonal Nomex", true],
    ["Dado_Channel_Depth", "16 mm", "mm", "Profundidade dos canais Dado de uniao", false],
    ["Potted_Insert_OD", "17.2 mm", "mm", "Diametro externo inserto Shur-Lok SL600 / NAS1834", true],
    ["Caster_Wheel_OD", "66 mm", "mm", "Diametro das rodas giratorias ATLAS com garfo", true],
    ["Hexcel_Extrusion_Wall", "3.0 mm", "mm", "Espessura de parede dos perfis Hexcel LTU 018", false],
  ];
  for (const [pn, expr, unit, comment, fav] of userParams) {
    try {
      cmd("parameters.add", { name: pn, expression: expr, unit, comment, favorite: fav });
    } catch (_e) {}
  }

  // 2) Active Aerospace Aluminum Sheet Metal Rule
  cmd("sheet.manage_rules", { name: "AL_2024_1_5", thickness: 1.5, bend_radius: 2.0, k_factor: 0.42, active: true });

  // Track bodies by nested ATA-25/38 Browser Tree bucket
  const gFrame: string[] = [];
  const gHoneycomb: string[] = [];
  const gInserts: string[] = [];
  const gSheet: string[] = [];
  const gDeckSink: string[] = [];
  const gPlumbPotable: string[] = [];
  const gPlumbDrain: string[] = [];
  const gTrolleySubs: Array<{ name: string; items: string[] }> = [];
  const gTrolleyRails: string[] = [];
  const gCoffeeSubs: Array<{ name: string; items: string[] }> = [];
  const gOvenSubs: Array<{ name: string; items: string[] }> = [];
  const gEquipRails: string[] = [];
  const gSU: string[] = [];
  const gHinges: string[] = [];
  const gLatches: string[] = [];
  const gGCP: string[] = [];

  paintBatchStart();
  try {
  // =========================================================
  // A) HEXCEL LTU 018 EXTRUSIONS, REAL HONEYCOMB SIDEWALLS & 14 POTTED NAS1834 INSERTS
  // =========================================================
  const sideSpanY = totalD - 23.2;          // Y in [-hD + 0.4 .. hD - 22.8]
  const sideCenterY = -11.2;
  const sideTopZ = totalH - 31.2;           // 0.4mm clear under top square corner web!
  const wallL = `${prefix}_Parede_Esq`;
  boxAt([-hW + wallT / 2, sideCenterY, sideTopZ / 2], wallT, sideSpanY, sideTopZ, wallL);
  paint([wallL], frameColor, 0.55, 0.32);
  gFrame.push(wallL);

  // Hexcel LTU 018 p.6 Dual-Pocket Square-Corner Extrusions (Top Roof + Rear Vertical Corners + Top-Rear!)
  const roofX0 = -hW + 27.8;
  const roofX1 = isCurved ? (hW - curveInset - wallT - 1.0) : (hW - 27.8);
  const topTrasX1 = isCurved ? roofX1 : (hW - 47.8);
  gFrame.push(
    hexcelSquareCornerExtrusion([-hW - 3.4, -hD - 3.0, totalH], [1, 0, 0], [0, 0, -1], totalD + 5.8, 24.8, 24.8, 3.0, 20.0, "#D4DCE4", `${prefix}_Hexcel_Canto_Topo_E`),
    hexcelSquareCornerExtrusion([-hW - 3.4, hD + 2.8, totalH - 51.4], [1, 0, 0], [0, -1, 0], totalH - 51.4, 19.2, 24.8, 3.0, 20.0, "#D4DCE4", `${prefix}_Hexcel_Canto_Tras_E`),
    hexcelSquareCornerExtrusion([hW + 3.4, hD + 2.8, 0], [-1, 0, 0], [0, -1, 0], isCurved ? 1590.0 : (totalH - 51.4), 19.2, 24.8, 3.0, 20.0, "#D4DCE4", `${prefix}_Hexcel_Canto_Tras_D`),
    hexcelSquareCornerExtrusion([-hW + 47.8, hD + 2.8, totalH], [0, -1, 0], [0, 0, -1], topTrasX1 - (-hW + 47.8), 24.8, 19.2, 3.0, 20.0, "#D4DCE4", `${prefix}_Hexcel_Canto_Topo_Tras`),
    lShapedEndCap([-hW - 3.4, -hD - 6.0, totalH], [1, 0, 0], [0, 0, -1], 2.6, 50.8, 30.8, "#D4DCE4", `${prefix}_Tampa_Canto_FE`),
    lShapedEndCap([-hW - 3.4, hD + 3.2, totalH], [1, 0, 0], [0, 0, -1], 2.6, 50.8, 30.8, "#D4DCE4", `${prefix}_Tampa_Canto_TE`)
  );
  if (!isCurved) {
    const nL = `${prefix}_Tampa_Nicho_Tras_E`;
    const nR = `${prefix}_Tampa_Nicho_Tras_D`;
    boxAt([-hW + 37.6, hD + 1.3, totalH - 41.0], 19.6, 3.0, 19.6, nL);
    boxAt([hW - 37.6, hD + 1.3, totalH - 41.0], 19.6, 3.0, 19.6, nR);
    paint([nL, nR], "#D4DCE4", 0.82, 0.26);
    gFrame.push(
      hexcelSquareCornerExtrusion([hW + 3.4, hD + 2.8, totalH], [-1, 0, 0], [0, 0, -1], totalD + 5.8, 24.8, 24.8, 3.0, 20.0, "#D4DCE4", `${prefix}_Hexcel_Canto_Topo_D`),
      lShapedEndCap([hW + 3.4, -hD - 3.4, totalH], [-1, 0, 0], [0, 0, -1], 2.6, 50.8, 30.8, "#D4DCE4", `${prefix}_Tampa_Canto_FD`),
      lShapedEndCap([hW + 3.4, hD + 5.8, totalH], [-1, 0, 0], [0, 0, -1], 2.6, 50.8, 30.8, "#D4DCE4", `${prefix}_Tampa_Canto_TD`),
      nL, nR
    );
  }

  // 2x Overhead Rear Tie-Down Attachment Brackets (matching real galley back photo!)
  for (const [tag, bx] of [["E", -hW * 0.42], ["D", hW * 0.42]] as Array<[string, number]>) {
    const bp = `${prefix}_Fixacao_Teto_Base_${tag}`;
    const bl = `${prefix}_Fixacao_Teto_Olhal_${tag}`;
    boxAt([bx, hD - 32, totalH + 2.4], 120, 48, 4.0, bp);
    boxAt([bx, hD - 32, totalH + 15.2], 24, 30, 20.8, bl);
    paint([bp, bl], "#D4DCE4", 0.84, 0.24);
    gFrame.push(bp, bl);
  }

  // Hexcel LTU 018 p.8 Bonded U-Edge Closure on Front Left Wall
  gFrame.push(
    hexcelUEdgeClosure([-hW - 3.0, -hD - 3.0, 0], [1, 0, 0], [0, 1, 0], totalH - 51.4, 24.8, 2.6, 18.0, "#D4DCE4", `${prefix}_Borda_U_Esq_Fr`)
  );

  // Right exterior honeycomb sidewalls split cleanly at H-section web Z = zDeckBot (1068)!
  const lowZ0 = 128;
  const lowSpanZ = zDeckBot - 1.9 - lowZ0; // top = 1066.1 (0.4mm clear of H-section web 1066.5!)
  const lowSpots: Array<[number, number]> = [
    [-280, 160], [0, 160], [280, 160],
    [-280, 460], [280, 460],
    [-280, 760], [0, 760], [280, 760],
  ];
  const hcLow = honeycombSandwichPanel(
    hW - wallT / 2, sideCenterY, lowZ0, wallT, sideSpanY, lowSpanZ,
    cellPitch, "#A9680E", "#E3A426", 0.54, `${prefix}_HC_Dir_Inf`, lowSpots
  );
  gHoneycomb.push(...hcLow.panel);
  gInserts.push(...hcLow.inserts);
  gFrame.push(
    hexcelUEdgeClosure([hW - 27.0, -hD - 3.0, lowZ0], [1, 0, 0], [0, 1, 0], 1046.9 - lowZ0, 24.8, 2.6, 18.0, "#D4DCE4", `${prefix}_Borda_U_Dir_Inf`)
  );

  // Hexcel LTU 018 p.5 Bonded H-Section Butt-Joint Splice at Z = zDeckBot (1068) + 12 Staggered Rivets!
  gFrame.push(
    hexcelHSectionExtrusion(hW - wallT / 2, -hD + 0.4, hD - 43.0, zDeckBot, 24.8, 3.0, 19.0, "#C6CFD8", `${prefix}_Hexcel_H_Emenda_Dir`)
  );
  for (let r = 0; r < 6; r++) {
    const ryLo = -330 + r * 124;
    const ryHi = -295 + r * 124;
    const rLo = `${prefix}_Reb_H_Inf_${r + 1}`;
    const rHi = `${prefix}_Reb_H_Sup_${r + 1}`;
    cylAt([hW + 3.6, ryLo, zDeckBot - 11], "X", 6.2, 1.4, rLo);
    cylAt([hW + 3.6, ryHi, zDeckBot + 11], "X", 6.2, 1.4, rHi);
    paint([rLo, rHi], "#5E6A78", 0.88, 0.24);
    gFrame.push(rLo, rHi);
  }

  const upZ0 = zDeckBot + 1.9; // 1069.9 (0.4mm clear of H-section web 1069.5!)
  const upZ1 = isCurved ? 1590.0 : sideTopZ;
  const upSpanZ = upZ1 - upZ0;
  const upSpots: Array<[number, number]> = isCurved
    ? [[230, 120], [230, 380], [-280, 440], [280, 250]]
    : [[-280, 140], [0, 140], [280, 140], [-280, 460], [230, 460], [230, 760]];
  const hcUp = honeycombSandwichPanel(
    hW - wallT / 2, sideCenterY, upZ0, wallT, sideSpanY, upSpanZ,
    cellPitch, "#A9680E", "#E3A426", 0.54, `${prefix}_HC_Dir_Sup`, upSpots
  );
  gHoneycomb.push(...hcUp.panel);
  gInserts.push(...hcUp.inserts);
  gFrame.push(
    hexcelUEdgeClosure([hW - 27.0, -hD - 3.0, 1089.1], [1, 0, 0], [0, 1, 0], (isCurved ? 1590.0 : (totalH - 51.4)) - 1089.1, 24.8, 2.6, 18.0, "#D4DCE4", `${prefix}_Borda_U_Dir_Sup`)
  );

  if (isCurved) {
    // Smooth curved fuselage cheek fairing above 1594
    const fName = `${prefix}_Fuselagem_Curva_Dir`;
    const skF = cmd("sketch.create", { plane: { origin: [0, hD - 22.8, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] }, name: `Sk_${fName}` });
    const sF = (skF && (skF.sketch || skF.name)) || `Sk_${fName}`;
    cmd("sketch.line", {
      sketch: sF,
      points: [
        [hW - wallT, 1594],
        [hW, 1594],
        [hW - 22, 1730],
        [hW - 72, 1905],
        [hW - curveInset, totalH - 3.4],
        [hW - curveInset - wallT, totalH - 3.4],
        [hW - 72 - wallT, 1905],
        [hW - 22 - wallT, 1730],
      ],
      closed: true,
    });
    cmd("sketch.finish", {});
    cmd("solid.extrude", { sketch: sF, distance: sideSpanY, operation: "new", body_name: fName });
    paint([fName], panelColor, 0.14, 0.46);
    gHoneycomb.push(fName);
  }

  // Lower right exterior aluminum kick rub-strip (0.6mm clear of U-edge & rear square corner!)
  const kickR = `${prefix}_Rodape_Lat_Dir`;
  boxAt([hW + 2.0, -12.4, 62], 3.2, totalD - 61.2, 120, kickR);
  paint([kickR], "#BFC8D2", 0.82, 0.28);
  gFrame.push(kickR);

  // Rear composite bulkhead wall (strictly inside rear square corner pockets & horizontal splice trims!)
  const backW = totalW - 55.6;
  const backWallLow = `${prefix}_Fundo_Inf`;
  boxAt([0, hD - 10, 1066.0 / 2], backW, 18, 1066.0, backWallLow);
  const backWallMid = `${prefix}_Fundo_Meio`;
  boxAt([0, hD - 10, (1106.0 + 1568.0) / 2], backW, 18, 1568.0 - 1106.0, backWallMid);
  const backUpX0 = -hW + 27.8;
  const backUpX1 = isCurved ? (hW - curveInset - wallT - 1.0) : (hW - 27.8);
  const backWallUp = `${prefix}_Fundo_Sup`;
  boxAt([(backUpX0 + backUpX1) / 2, hD - 10, (1596.0 + sideTopZ) / 2], backUpX1 - backUpX0, 18, sideTopZ - 1596.0, backWallUp);
  paint([backWallLow, backWallMid, backWallUp], panelColor, 0.12, 0.50);
  gHoneycomb.push(backWallLow, backWallMid, backWallUp);

  // Rear Horizontal Splice Fascia Beams & Floor Base Trim (sealing back seams cleanly!)
  const rearSplW = totalW - 95.6;
  const rtBench = `${prefix}_Trim_Tras_Bancada`;
  const rtShelf = `${prefix}_Trim_Tras_Prateleira`;
  const rtBase = `${prefix}_Trim_Base_Tras`;
  boxAt([0, hD - 9.8, 1086.0], rearSplW, 18.4, 39.0, rtBench);
  boxAt([0, hD - 9.8, 1582.0], rearSplW, 18.4, 27.0, rtShelf);
  boxAt([0, hD + 1.0, 21.0], rearSplW, 3.0, 42.0, rtBase);
  paint([rtBench, rtShelf, rtBase], "#C6CFD8", 0.84, 0.24);
  gFrame.push(rtBench, rtShelf, rtBase);

  // Top crown composite roof panel strictly inside top square corner pockets (Z = totalH - 27.4 .. totalH - 3.4!)
  const roof = `${prefix}_Teto_Coroa`;
  boxAt([(roofX0 + roofX1) / 2, sideCenterY, totalH - 15.4], roofX1 - roofX0, sideSpanY, 24.0, roof);
  paint([roof], frameColor, 0.58, 0.30);
  gFrame.push(roof);

  // Brushed stainless steel workdeck + extruded aluminum front workdeck beam (|X| <= hW - 28.0!)
  const deckW = totalW - 56.0;
  const deckBeam = `${prefix}_Viga_Bancada_Fr`;
  boxAt([0, sideCenterY, zDeckBot + 13], deckW, sideSpanY, 26, deckBeam);
  const deckTop = `${prefix}_Bancada_Inox`;
  boxAt([0, sideCenterY, zDeckBot + 31.2], deckW, sideSpanY, 9.5, deckTop);
  paint([deckBeam], frameColor, 0.65, 0.28);
  paint([deckTop], deckColor, 0.85, 0.22);
  gDeckSink.push(deckTop);
  gFrame.push(deckBeam);

  // Upper horizontal shelf beam pulled forward flush with deckBeam (Z = 1570..1594!)
  const shelfW = totalW - 56.0;
  const midBeam = `${prefix}_Prateleira_Sup`;
  boxAt([0, sideCenterY, zMidTop + 12], shelfW, sideSpanY, 24, midBeam);
  paint([midBeam], frameColor, 0.62, 0.30);
  gFrame.push(midBeam);

  // 3 Full-Width Front Aluminum U-Edge Trims wrapping Workdeck, Mid-Shelf & Roof Crown!
  gFrame.push(
    hexcelUEdgeClosure([-hW + 27.6, -hD - 3.0, zDeckTop + 3.0], [0, 0, -1], [0, 1, 0], totalW - 55.2, 36.8, 2.6, 15.0, "#D4DCE4", `${prefix}_Trim_Fr_Bancada`),
    hexcelUEdgeClosure([-hW + 27.6, -hD - 3.0, zCrownBot + 3.0], [0, 0, -1], [0, 1, 0], totalW - 55.2, 24.8, 2.6, 15.0, "#D4DCE4", `${prefix}_Trim_Fr_Prateleira`),
    hexcelUEdgeClosure([-hW + 47.8, -hD - 3.0, totalH - 0.4], [0, 0, -1], [0, 1, 0], topTrasX1 - (-hW + 47.8), 24.8, 2.6, 15.0, "#D4DCE4", `${prefix}_Trim_Fr_Teto`)
  );

  // Interior Sidewall-to-Shelf & Sidewall-to-Workdeck Bonded Aluminum Corner L-Trims (ZERO open seams!)
  const lMidBL = interiorCornerLTrim([-hW + 24.4, -hD + 22, zMidTop - 0.3], [1, 0, 0], [0, 0, -1], totalD - 67, 11.0, 2.2, "#CFD7E0", `${prefix}_Trim_L_Meio_Inf_E`);
  const lMidTL = interiorCornerLTrim([-hW + 24.4, hD - 45, zCrownBot + 0.3], [1, 0, 0], [0, 0, 1], totalD - 67, 11.0, 2.2, "#CFD7E0", `${prefix}_Trim_L_Meio_Sup_E`);
  const lDeckL = interiorCornerLTrim([-hW + 24.4, -hD + 22, zDeckBot - 0.3], [1, 0, 0], [0, 0, -1], totalD - 67, 11.0, 2.2, "#CFD7E0", `${prefix}_Trim_L_Deck_E`);
  const lMidBR = interiorCornerLTrim([hW - 24.4, hD - 45, zMidTop - 0.3], [-1, 0, 0], [0, 0, -1], totalD - 67, 11.0, 2.2, "#CFD7E0", `${prefix}_Trim_L_Meio_Inf_D`);
  const lMidTR = !isCurved ? interiorCornerLTrim([hW - 24.4, -hD + 22, zCrownBot + 0.3], [-1, 0, 0], [0, 0, 1], totalD - 67, 11.0, 2.2, "#CFD7E0", `${prefix}_Trim_L_Meio_Sup_D`) : null;
  for (const lt of [lMidBL, lMidTL, lDeckL, lMidBR, lMidTR]) {
    if (lt) gFrame.push(lt);
  }

  // Compute upper SU divider X list upfront so we can rout Tongue-and-Groove slots directly into Prateleira_Sup!
  const xUpperEnd = xServiceEnd - (isCurved ? curveInset : 0);
  let preUpX = xServiceStart + 18;
  for (let i = 0; i < nOv; i++) {
    if (preUpX + 300 <= xUpperEnd - 8) preUpX += 322;
  }
  const remUpW = xUpperEnd - preUpX - 6;
  const suCount = remUpW >= 620 ? 2 : (remUpW >= 200 ? 1 : 0);
  const suBayW = suCount > 0 ? (remUpW - (suCount - 1) * mullionW) / suCount : 0;
  const sinkDivX = includeSink ? (-hW + wallT + utilW + mullionW / 2) : null;
  const tgDividerXs: number[] = [];
  if (sinkDivX !== null) tgDividerXs.push(sinkDivX);
  for (let s = 1; s < suCount; s++) {
    tgDividerXs.push(preUpX + s * (suBayW + mullionW) - mullionW / 2);
  }
  // Cut REAL routed Tongue-and-Groove slots (12.6 x 14.0 mm) into top of Prateleira_Sup!
  for (let gi = 0; gi < tgDividerXs.length; gi++) {
    const gx = tgDividerXs[gi];
    const gCut = `_Cut_Groove_Sup_${gi + 1}`;
    boxAt([gx, 5.0, 1587.25], 12.6, totalD - 62.0, 14.5, gCut);
    try {
      cmd("solid.combine", { target: midBeam, tools: [gCut], operation: "cut" });
    } catch (_e) {}
    try { cmd("solid.remove", { bodies: [gCut] }); } catch (_e) {}
  }

  // Vertical mullions + Hexcel T-Joints (_| |_) + Rear Vertical T-Joints + Continuous Piano Hinges!
  const divXs: number[] = [];
  if (sinkDivX !== null) divXs.push(sinkDivX);
  for (let i = 1; i < nTr; i++) {
    divXs.push(xServiceStart + i * trolleyBayW + (i - 0.5) * mullionW);
  }
  for (let i = 0; i < divXs.length; i++) {
    const mx = divXs[i];
    const mLow = `${prefix}_Montante_Inf_${i + 1}`;
    const mLowTop = zDeckBot - 3.7;
    boxAt([mx, 1.65, mLowTop / 2], mullionW, totalD - 48.7, mLowTop, mLow);
    paint([mLow], frameColor, 0.55, 0.32);
    gFrame.push(mLow);

    // Real Hexcel p.7 Flanged T-Joint cradling top & REAR edge of every lower mullion!
    gFrame.push(
      hexcelTJointExtrusion(mx, -hD + 26, hD - 43.0, zDeckBot - 0.3, -1, 20.8, 3.0, 8.0, 20.0, "#CFD7E0", `${prefix}_Hexcel_T_Inf_${i + 1}`),
      hexcelVerticalRearTJoint(mx, hD - 19.3, 22.0, zDeckBot - 24.0, 20.8, 3.0, 8.0, 20.0, "#CFD7E0", `${prefix}_Hexcel_T_Tras_Inf_${i + 1}`)
    );

    // Continuous segmented-knuckle Piano Hinge on lower front mullion face!
    gHinges.push(...pianoHinge(mx, -hD + 4, 24, zDeckBot - 26, 8.2, 16, "#B8C2CC", `${prefix}_Piano_${i + 1}`));

    // Utility bay mid & upper divider with T-joints and Tongue-and-Groove!
    if (includeSink && i === 0) {
      const mMid = `${prefix}_Montante_Pia_Meio`;
      const mMidZ0 = zDeckTop + 3.7;
      const mMidZ1 = zMidTop - 3.7;
      boxAt([mx, -56, (mMidZ0 + mMidZ1) / 2], mullionW, totalD - 148, mMidZ1 - mMidZ0, mMid);
      paint([mMid], frameColor, 0.55, 0.32);
      gFrame.push(mMid);

      // Flanged Hexcel T-joints at bottom & top of mid divider (clear behind front trims!)
      gFrame.push(
        hexcelTJointExtrusion(mx, -hD + 18.0, hD - 130, zDeckTop + 0.3, 1, 20.8, 3.0, 6.5, 20.0, "#CFD7E0", `${prefix}_Hexcel_T_Pia_Inf`),
        hexcelTJointExtrusion(mx, -hD + 18.0, hD - 130, zMidTop - 0.3, -1, 20.8, 3.0, 7.5, 20.0, "#CFD7E0", `${prefix}_Hexcel_T_Pia_Sup`)
      );

      // Real Self-Jigging Utility Bay Honeycomb Shelf (Z=1380..1398, Y=-140..+270) w/ routed Tongue-and-Groove!
      const gcL = `_Cut_Groove_Util_L`;
      const gcR = `_Cut_Groove_Util_R`;
      boxAt([-hW + 21.0, 65, 1389.0], 7.0, 402.0, 10.8, gcL);
      boxAt([mx - 7.0, 65, 1389.0], 7.0, 402.0, 10.8, gcR);
      try { cmd("solid.combine", { target: wallL, tools: [gcL], operation: "cut" }); } catch (_e) {}
      try { cmd("solid.combine", { target: mMid, tools: [gcR], operation: "cut" }); } catch (_e) {}
      try { cmd("solid.remove", { bodies: [gcL, gcR] }); } catch (_e) {}

      const uShelf = `${prefix}_Prateleira_Pia_TG`;
      const xL0 = -hW + 24.4;
      const xR0 = mx - 10.4;
      const skUS = cmd("sketch.create", { plane: { origin: [0, 266, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] }, name: `Sk_${uShelf}` });
      const sUS = (skUS && (skUS.sketch || skUS.name)) || `Sk_${uShelf}`;
      cmd("sketch.line", {
        sketch: sUS,
        points: [
          [xL0 - 6.5, 1384.0], [xL0, 1384.0], [xL0, 1380.0], [xR0, 1380.0], [xR0, 1384.0],
          [xR0 + 6.5, 1384.0], [xR0 + 6.5, 1394.0], [xR0, 1394.0], [xR0, 1398.0],
          [xL0, 1398.0], [xL0, 1394.0], [xL0 - 6.5, 1394.0],
        ],
        closed: true,
      });
      cmd("sketch.finish", {});
      cmd("solid.extrude", { sketch: sUS, distance: 402.0, operation: "new", body_name: uShelf });
      paint([uShelf], panelColor, 0.14, 0.46);
      gHoneycomb.push(uShelf);

      // Single watertight stepped-tongue upper divider seated inside Prateleira_Sup groove & Rear Vertical T-Joint!
      const mUp = `${prefix}_Montante_Pia_Sup_TG`;
      const mUpTop = zCrownTop - 3.7;
      const skMU = cmd("sketch.create", { plane: { origin: [mx, hD - 26.4, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] }, name: `Sk_${mUp}` });
      const sMU = (skMU && (skMU.sketch || skMU.name)) || `Sk_${mUp}`;
      cmd("sketch.line", {
        sketch: sMU,
        points: [
          [-5.9, 1580.6], [5.9, 1580.6], [5.9, 1594.4], [10.0, 1594.4], [10.0, mUpTop],
          [-10.0, mUpTop], [-10.0, 1594.4], [-5.9, 1594.4],
        ],
        closed: true,
      });
      cmd("sketch.finish", {});
      cmd("solid.extrude", { sketch: sMU, distance: totalD - 66.4, operation: "new", body_name: mUp });
      paint([mUp], frameColor, 0.55, 0.32);
      gFrame.push(mUp);
      gFrame.push(
        hexcelTJointExtrusion(mx, -hD + 44, hD - 43.0, zCrownTop - 0.3, -1, 20.8, 3.0, 8.0, 20.0, "#CFD7E0", `${prefix}_Hexcel_T_Pia_Topo`),
        hexcelVerticalRearTJoint(mx, hD - 19.3, zCrownBot + 16.0, zCrownTop - 24.0, 20.8, 3.0, 8.0, 20.0, "#CFD7E0", `${prefix}_Hexcel_T_Tras_Pia_Sup`)
      );
    }
  }

  // Galley Control Panel (GCP / Circuit Breaker Box) + 3-Knuckle Hinges + Flush Paddle Latch!
  const gcpBox = `${prefix}_GCP_Moldura`;
  const gcpFace = `${prefix}_GCP_Frente`;
  const gcpY = -120;
  const gcpZ = isCurved ? 1310 : 1785;
  const gcpH = isCurved ? 240 : 340;
  const gcpD = 320;
  boxAt([hW + 10.5, gcpY, gcpZ], 18, gcpD, gcpH, gcpBox);
  boxAt([hW + 21.0, gcpY, gcpZ], 2.0, gcpD - 28, gcpH - 28, gcpFace);
  paint([gcpBox], "#E6EBF0", 0.52, 0.32);
  paint([gcpFace], "#CBD3DD", 0.45, 0.36);
  gGCP.push(gcpBox, gcpFace);
  const gcpMaster = `${prefix}_GCP_Chave_Master`;
  boxAt([hW + 25.0, gcpY - 82, gcpZ + gcpH * 0.22], 5.0, 28, 36, gcpMaster);
  paint([gcpMaster], latchColor, 0.18, 0.30);
  gGCP.push(gcpMaster);
  for (let b = 0; b < 4; b++) {
    const bn = `${prefix}_GCP_Disjuntor_${b + 1}`;
    const brkZ = isCurved ? (gcpZ - gcpH * 0.24) : (gcpZ - gcpH * 0.16);
    cylAt([hW + 22.8, gcpY - 60 + b * 48, brkZ], "X", 18, 6.0, bn);
    paint([bn], b === 0 ? "#22C55E" : "#1F242D", b === 0 ? 0.08 : 0.42, b === 0 ? 0.16 : 0.40);
    gGCP.push(bn);
  }
  const gcpLatchY = isCurved ? (gcpY + 112) : (gcpY + 95);
  gGCP.push(...flushPaddleLatch(hW + 22.6, gcpLatchY, gcpZ - 10, "+X", `${prefix}_Fecho_GCP`));
  gHinges.push(
    ...aerospaceLeafHinge(hW + 22.5, gcpY + gcpD / 2 + 8.5, gcpZ - 85, 8.4, 30, "+X", "#B8C2CC", `${prefix}_Dob_GCP_1`),
    ...aerospaceLeafHinge(hW + 22.5, gcpY + gcpD / 2 + 8.5, gcpZ + 85, 8.4, 30, "+X", "#B8C2CC", `${prefix}_Dob_GCP_2`)
  );

  // =========================================================
  // B) LEFT UTILITY BAY: WASTE DOOR + SINK + BACKSPLASH + STRAINER + GOOSENECK + HOOD + PLACARD
  // =========================================================
  if (includeSink) {
    const sinkCX = -hW + wallT + utilW / 2;

    // B1) Lower Waste/Utility Door (top Z=1058, positively locked by 46mm latches at Z=1084 -> 1038!)
    const uItems: string[] = [];
    if (!isOpenMaint) {
      const wDoor = `${prefix}_Porta_Residuos`;
      boxAt([sinkCX, -hD + 16, 533.0], utilW - 28, 18, 1050.0, wDoor);
      const wFlap = `${prefix}_Flap_Residuos`;
      boxAt([sinkCX, -hD + 2.0, 560], utilW * 0.56, 6.0, 220, wFlap);
      paint([wDoor], "#E6EAEF", 0.42, 0.32);
      paint([wFlap], "#1B1F27", 0.28, 0.50);
      uItems.push(wDoor, wFlap, ...flushPaddleLatch(sinkCX + 58, -hD + 6.0, 820, "-Y", `${prefix}_Fecho_Residuos`));
      gLatches.push(...atlasPrimaryLatch(sinkCX - 54, -hD - 3.0, 1084, latchColor, "#CFD6DF", `${prefix}_TravaP_Res_E`, 46, 0));
      gLatches.push(...atlasPrimaryLatch(sinkCX + 54, -hD - 3.0, 1084, latchColor, "#CFD6DF", `${prefix}_TravaP_Res_D`, 46, 0));
      gLatches.push(...atlasSecondaryLatch(sinkCX, -hD - 3.0, 1084, latchColor, `${prefix}_TravaS_Res`));
    }
    gTrolleySubs.push({ name: "Baia_Residuos_Esq", items: uItems });

    // B2) Stainless Sink Basin + Drain Strainer Basket + Backsplash + Gooseneck Faucet + Water Valves
    const basin = `${prefix}_Pia_Cuba`;
    boxAt([sinkCX, -80, zDeckTop + 42], utilW - 38, 390, 82, basin);
    const basinVoid = `_Cut_Pia_Cuba`;
    boxAt([sinkCX, -80, zDeckTop + 62], utilW - 62, 356, 68, basinVoid);
    try { cmd("solid.combine", { target: basin, tools: [basinVoid], operation: "cut" }); } catch (_e) {}
    try { cmd("solid.remove", { bodies: [basinVoid] }); } catch (_e) {}
    paint([basin], "#CFD7E0", 0.88, 0.20);
    gDeckSink.push(basin);

    const strainer = `${prefix}_Ralo_Pia`;
    const splash = `${prefix}_Frontao_Pia_Inox`;
    cylAt([sinkCX, -80, zDeckTop + 28.5], "Z", 52, 2.6, strainer);
    boxAt([sinkCX + 12, hD - 20.6, zDeckTop + 128], utilW - 52, 2.2, 240, splash);
    paint([strainer], "#64748B", 0.90, 0.24);
    paint([splash], "#CBD4DE", 0.86, 0.22);
    gDeckSink.push(strainer, splash);

    // Bay identification placard (511 style, User Image 2!)
    const pUtil = `${prefix}_Placa_ID_511`;
    boxAt([-hW + 28.5, -180, 1495], 1.4, 48, 34, pUtil);
    paint([pUtil], "#F1F5F9", 0.14, 0.36);
    gFrame.push(pUtil);

    try {
      const fBase = `${prefix}_Torneira_Base`;
      cylAt([sinkCX, 134, zDeckTop + 1.5], "Z", 36, 22, fBase);
      paint([fBase], "#DCE3EC", 0.92, 0.16);
      gDeckSink.push(fBase);

      const fNeck = `${prefix}_Torneira_Pescoco`;
      sweepTubeSpline(
        { origin: [sinkCX, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
        [[134, zDeckTop + 26], [134, zDeckTop + 150], [42, zDeckTop + 225], [-42, zDeckTop + 160]],
        { origin: [sinkCX, 134, zDeckTop + 26], x_dir: [1, 0, 0], y_dir: [0, 1, 0] },
        10.5, fNeck, "#DCE3EC", 0.94, 0.14
      );
      gDeckSink.push(fNeck);
    } catch (_e) {}

    for (const [tag, dx, col] of [["Quente", -68, "#D62828"], ["Fria", 68, "#1E78D8"]] as Array<[string, number, string]>) {
      const vn = `${prefix}_Registro_${tag}`;
      cylAt([sinkCX + dx, hD - 39.0, zDeckTop + 180], "Y", 28, 16, vn);
      paint([vn], col, 0.28, 0.34);
      gDeckSink.push(vn);
    }

    // B3) Upper Sloped Exhaust Hood (REAL Sheet Metal sheet.flange type='contour'!)
    const hoodName = `${prefix}_Chapa_Coifa_Exaustao`;
    try {
      const skH = cmd("sketch.create", { plane: { origin: [0, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] }, name: `Sk_${hoodName}` });
      const sH = (skH && (skH.sketch || skH.name)) || `Sk_${hoodName}`;
      const hLRes = cmd("sketch.line", {
        sketch: sH,
        points: [
          [-hD + 40, zCrownTop - 165],
          [-hD + 22, zCrownTop - 95],
          [hD - 60, zCrownTop - 25],
          [hD - 60, zCrownTop - 12],
        ],
        closed: false,
      });
      const hCurves = (hLRes && (hLRes.curves || hLRes.lines)) || ["l1", "l2", "l3"];
      cmd("sketch.finish", {});
      cmd("sheet.flange", {
        type: "contour",
        sketch: sH,
        curves: hCurves,
        distance: utilW - 30,
        rule: "AL_2024_1_5",
        body_name: hoodName,
      });
      cmd("solid.move", { bodies: [hoodName], translate: [sinkCX - (utilW - 30) / 2, 0, 0] });
    } catch (_e) {
      boxAt([sinkCX, -40, zCrownTop - 88], utilW - 30, totalD - 140, 14, hoodName);
    }
    paint([hoodName], "#C8D0DA", 0.78, 0.26);
    gSheet.push(hoodName);
  }

  // =========================================================
  // C) LOWER TROLLEY BAYS (2..5 ATLAS TROLLEYS w/ REAL CASTERS & DUAL BRAKES + RAILS + LATCHES)
  // =========================================================
  for (let i = 0; i < nTr; i++) {
    const bayX0 = xServiceStart + i * (trolleyBayW + mullionW);
    const bayCX = bayX0 + trolleyBayW / 2;

    const railL = `${prefix}_Guia_Piso_${i + 1}_E`;
    const railR = `${prefix}_Guia_Piso_${i + 1}_D`;
    const stop = `${prefix}_Batente_Trolley_${i + 1}`;
    boxAt([bayX0 + 6, 16, 7.0], 8, totalD - 130, 14.0, railL);
    boxAt([bayX0 + trolleyBayW - 6, 16, 7.0], 8, totalD - 130, 14.0, railR);
    boxAt([bayCX, hD - 54, 140], 110, 18, 36, stop);
    paint([railL, railR], "#8C96A4", 0.80, 0.30);
    paint([stop], "#1B1F27", 0.08, 0.88);
    gTrolleyRails.push(railL, railR, stop);

    const plenum = `${prefix}_Chapa_Plenum_${i + 1}`;
    if (i === pullIdx - 1 || isOpenMaint) {
      try {
        const skPl = cmd("sketch.create", { plane: { origin: [0, 0, 0], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: `Sk_${plenum}` });
        const sPl = (skPl && (skPl.sketch || skPl.name)) || `Sk_${plenum}`;
        const plPts = [[bayCX - 118, hD - 58], [bayCX + 118, hD - 58], [bayCX + 118, hD - 28], [bayCX - 118, hD - 28]];
        cmd("sketch.line", { sketch: sPl, points: plPts, closed: true });
        cmd("sketch.finish", {});
        cmd("sheet.flange", { type: "base", sketch: sPl, rule: "AL_2024_1_5", body_name: plenum });
        cmd("solid.move", { bodies: [plenum], translate: [0, 0, 560] });
      } catch (_e) {
        boxAt([bayCX, hD - 40, 560], 220, 26, 120, plenum);
      }
      paint([plenum], "#BFC8D2", 0.72, 0.34);
      gSheet.push(plenum);

      try {
        const chHose = `${prefix}_Mangueira_Chiller_Inf_${i + 1}`;
        sweepTubeSpline(
          { origin: [bayCX - 28, 0, 0], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
          [[hD - 68, 980], [hD - 185, 760], [hD - 235, 420], [hD - 90, 180]],
          { origin: [bayCX - 28, hD - 68, 980], x_dir: [1, 0, 0], y_dir: [0, 1, 0] },
          15, chHose, "#1B2028", 0.12, 0.78
        );
        gPlumbDrain.push(chHose);
      } catch (_e) {}
    }

    // Interior Rear-to-Workdeck & Rear-Floor Bonded L-Trims per bay (clear of T-joints & plumbing!)
    const rbL = interiorCornerLTrim([bayX0 + 25, hD - 19.4, zDeckBot - 0.3], [0, -1, 0], [0, 0, -1], trolleyBayW - 50, 11.0, 2.2, "#CFD7E0", `${prefix}_Trim_L_Tras_Deck_${i + 1}`);
    const rbF = interiorCornerLTrim([bayX0 + 25, hD - 19.4, 0.3], [0, 0, 1], [0, -1, 0], trolleyBayW - 50, 11.0, 2.2, "#CFD7E0", `${prefix}_Trim_L_Tras_Piso_${i + 1}`);
    if (rbL) gFrame.push(rbL);
    if (rbF) gFrame.push(rbF);

    if (!isOpenMaint) {
      const tFrontY = (i === pullIdx - 1) ? (-hD - pullDist) : (-hD + 16);
      const tBodies = atlasTrolleyUnit(
        bayCX, tFrontY, 294, 756, 1056,
        i === 0 && !includeSink,
        "#E6EAEF", latchColor,
        `${prefix}_Trolley_${i + 1}`
      );
      gTrolleySubs.push({ name: `Trolley_${i + 1}${i === pullIdx - 1 ? "_Aberto" : ""}`, items: tBodies });
    }

    const isPulled = (i === pullIdx - 1);
    gLatches.push(...atlasPrimaryLatch(bayCX - 66, -hD - 3.0, 1084, latchColor, "#CFD6DF", `${prefix}_TravaP_Trolley_${i + 1}_E`, 46, isPulled ? 90 : 0));
    gLatches.push(...atlasPrimaryLatch(bayCX + 66, -hD - 3.0, 1084, latchColor, "#CFD6DF", `${prefix}_TravaP_Trolley_${i + 1}_D`, 46, isPulled ? -90 : 0));
    gLatches.push(...atlasSecondaryLatch(bayCX, -hD - 3.0, 1084, latchColor, `${prefix}_TravaS_Trolley_${i + 1}`));
  }

  // =========================================================
  // D) MID-TIER: DRIP PAN + 2..4 ARINC COFFEE MAKERS + C-CHANNEL SLIDE RAILS + ARINC QDs
  // =========================================================
  const dripPan = `${prefix}_Chapa_Bandeja_Gotejamento`;
  const dpW = Math.min(serviceW - 24, nCof * 252 + 40);
  const dpCX = xServiceStart + dpW / 2 + 12;
  try {
    const skDp = cmd("sketch.create", { plane: { origin: [0, 0, zDeckTop + 1.5], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: `Sk_${dripPan}` });
    const sDp = (skDp && (skDp.sketch || skDp.name)) || `Sk_${dripPan}`;
    const hdx = dpW / 2, hdy = 225;
    cmd("sketch.line", { sketch: sDp, points: [[dpCX - hdx, -hD + 22], [dpCX + hdx, -hD + 22], [dpCX + hdx, -hD + 22 + hdy * 2], [dpCX - hdx, -hD + 22 + hdy * 2]], closed: true });
    cmd("sketch.finish", {});
    cmd("sheet.flange", { type: "base", sketch: sDp, rule: "AL_2024_1_5", body_name: dripPan });
    const skBd = cmd("sketch.create", { plane: { origin: [0, 0, zDeckTop + 3.0], x_dir: [1, 0, 0], y_dir: [0, 1, 0] }, name: `SkBead_${dripPan}` });
    const sBd = (skBd && (skBd.sketch || skBd.name)) || `SkBead_${dripPan}`;
    const bl = cmd("sketch.line", { sketch: sBd, points: [[dpCX - hdx + 24, -hD + 48], [dpCX + hdx - 24, -hD + 48]], closed: false });
    cmd("sketch.finish", {});
    cmd("sheet.bead", { body: dripPan, sketch: sBd, curves: (bl && (bl.curves || bl.lines)) || ["l1"], depth: 2.0, width: 9.0 });
  } catch (_e) {
    boxAt([dpCX, -hD + 247, zDeckTop + 2.5], dpW, 450, 2.0, dripPan);
  }
  paint([dripPan], "#C8D0DA", 0.85, 0.24);
  gSheet.push(dripPan);

  const cofGap = Math.min(36, Math.max(18, (dpW - nCof * 216) / (nCof + 1)));
  const cofStartX = dpCX - (nCof * 216 + (nCof - 1) * cofGap) / 2 + 108;
  const cofXs: number[] = [];
  const railW_cof = Math.min(12, Math.max(8, cofGap - 6));
  for (let i = 0; i < nCof; i++) {
    const cx = cofStartX + i * (216 + cofGap);
    cofXs.push(cx);
    const cItems = arincCoffeeMakerUnit(cx, -hD + 22, zDeckTop + 6.5, 216, 410, 440, "#2A303B", "#C4CCD6", `${prefix}_CoffeeMaker_${i + 1}`);
    gCoffeeSubs.push({ name: `CoffeeMaker_${i + 1}`, items: cItems });

    gEquipRails.push(
      equipmentSlideRail(cx - 88, -hD + 32, hD - 115, zMidTop - 17, 12, 14, true, "#232832", `${prefix}_Trilho_Sup_Cafe_${i + 1}_E`),
      equipmentSlideRail(cx + 88, -hD + 32, hD - 115, zMidTop - 17, 12, 14, true, "#232832", `${prefix}_Trilho_Sup_Cafe_${i + 1}_D`)
    );
    const rLeftX = cx - 108 - cofGap / 2;
    gEquipRails.push(
      equipmentSlideRail(rLeftX, -hD + 32, -hD + 440, zDeckTop + 6.5, railW_cof, 14, false, "#232832", `${prefix}_Trilho_Inf_Cafe_${i + 1}`)
    );
    if (i === nCof - 1) {
      gEquipRails.push(
        equipmentSlideRail(cx + 108 + cofGap / 2, -hD + 32, -hD + 440, zDeckTop + 6.5, railW_cof, 14, false, "#232832", `${prefix}_Trilho_Inf_Cafe_Fim`)
      );
    }

    gEquipRails.push(...rearQuickDisconnect(cx, hD - 20, 1280, `${prefix}_Conector_Cafe_${i + 1}`));
    gLatches.push(...atlasPrimaryLatch(cx - 56, -hD - 3.0, 1582, latchColor, "#CFD6DF", `${prefix}_TravaP_Cafe_${i + 1}`, 48, 0));
    gLatches.push(...atlasSecondaryLatch(cx + 30, -hD - 3.0, 1582, latchColor, `${prefix}_TravaS_Cafe_${i + 1}`));
  }

  // Iconic Mid-Tier Black Flexible Service Hose Loop + Bulkhead Flange Collars
  const rightSpareW = xServiceEnd - (dpCX + dpW / 2);
  if (rightSpareW >= 150) {
    const loopX = (dpCX + dpW / 2 + xServiceEnd) / 2;
    try {
      const mH1 = `${prefix}_Mangueira_Servico_1`;
      const mH2 = `${prefix}_Mangueira_Servico_2`;
      sweepTubeSpline(
        { origin: [0, -60, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
        [[loopX - 38, zMidTop - 16], [loopX - 58, zDeckTop + 185], [loopX + 18, zDeckTop + 72], [loopX + 68, zDeckTop + 215]],
        { origin: [loopX - 38, -60, zMidTop - 16], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
        15, mH1, "#191E26", 0.12, 0.78
      );
      sweepTubeSpline(
        { origin: [0, -108, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
        [[loopX - 24, zMidTop - 16], [loopX - 42, zDeckTop + 215], [loopX + 34, zDeckTop + 102], [loopX + 74, zDeckTop + 245]],
        { origin: [loopX - 24, -108, zMidTop - 16], x_dir: [0, 1, 0], y_dir: [0, 0, 1] },
        13, mH2, "#202630", 0.12, 0.76
      );
      const fl1 = `${prefix}_Flange_Mangueira_1`;
      const fl2 = `${prefix}_Flange_Mangueira_2`;
      hollowTube([loopX - 38, -60, zMidTop - 12], [loopX - 38, -60, zMidTop - 3], 44, 5.5, fl1);
      hollowTube([loopX - 24, -108, zMidTop - 12], [loopX - 24, -108, zMidTop - 3], 40, 5.5, fl2);
      paint([fl1, fl2], "#8C96A4", 0.85, 0.26);
      gPlumbDrain.push(mH1, mH2, fl1, fl2);
    } catch (_e) {}
  }

  // =========================================================
  // D2) REAL ATA-38 POTABLE WATER & GRAY-WATER DRAIN PLUMBING SYSTEM
  // =========================================================
  const plumb = galleyPlumbingATA38(
    hW, hD, wallT, utilW, includeSink,
    zDeckBot, zDeckTop, cofXs,
    dpCX + dpW / 2 - 20, prefix
  );
  gPlumbPotable.push(...plumb.potable);
  gPlumbDrain.push(...plumb.drain);

  // =========================================================
  // E) UPPER TIER: 0..2 ATLAS OVENS + SLIDE RAILS + SU LOCKERS (TONGUE & GROOVE + HONEYCOMB U-DOOR!)
  // =========================================================
  let curUpX = xServiceStart + 18;
  for (let i = 0; i < nOv; i++) {
    const ovCX = curUpX + 149;
    if (curUpX + 300 <= xUpperEnd - 8) {
      const ovItems = atlasOvenUnit(ovCX, -hD + 28, zCrownBot + 3.0, 298, 500, 436, "#BCC5D0", `${prefix}_Forno_${i + 1}`);
      gOvenSubs.push({ name: `Forno_ATLAS_${i + 1}`, items: ovItems });
      gEquipRails.push(
        equipmentSlideRail(ovCX - 110, -hD + 30, hD - 60, zCrownTop - 17, 12, 14, true, "#232832", `${prefix}_Trilho_Sup_Forno_${i + 1}_E`),
        equipmentSlideRail(ovCX + 110, -hD + 30, hD - 60, zCrownTop - 17, 12, 14, true, "#232832", `${prefix}_Trilho_Sup_Forno_${i + 1}_D`)
      );
      // Tie-down knurled thumbscrew retainer under top edge (User Image 2!)
      const knb = `${prefix}_Thumb_Forno_${i + 1}`;
      cylAt([ovCX, -hD + 22, zCrownTop - 8.4], "Z", 12, 8.0, knb);
      paint([knb], "#232832", 0.65, 0.40);
      gEquipRails.push(knb);
      gLatches.push(...atlasPrimaryLatch(ovCX - 54, -hD - 3.0, totalH - 16, latchColor, "#CFD6DF", `${prefix}_TravaP_Forno_${i + 1}`, 52, 0));
      gLatches.push(...atlasSecondaryLatch(ovCX + 30, -hD - 3.0, totalH - 16, latchColor, `${prefix}_TravaS_Forno_${i + 1}`));
      curUpX += 322;
    }
  }

  if (suCount > 0) {
    for (let s = 0; s < suCount; s++) {
      const sx0 = curUpX + s * (suBayW + mullionW);
      const sx1 = sx0 + suBayW;
      const scx = (sx0 + sx1) / 2;
      const suZ0 = zCrownBot + 3.0;
      const suZ1 = zCrownTop - 3.5;
      const suH = suZ1 - suZ0;
      const suCZ = (suZ0 + suZ1) / 2;

      if (s > 0) {
        // Real Hexcel p.7 Self-Jigging Tongue-and-Groove upper divider + inverted T-joint + Rear Vertical T-Joint!
        const divX = sx0 - mullionW / 2;
        const div = `${prefix}_SU_Div_TG_${s}`;
        const divTop = zCrownTop - 3.7;
        const skD = cmd("sketch.create", { plane: { origin: [divX, hD - 26.4, 0], x_dir: [1, 0, 0], y_dir: [0, 0, 1] }, name: `Sk_${div}` });
        const sD = (skD && (skD.sketch || skD.name)) || `Sk_${div}`;
        cmd("sketch.line", {
          sketch: sD,
          points: [
            [-5.9, 1580.6], [5.9, 1580.6], [5.9, 1594.4], [10.0, 1594.4], [10.0, divTop],
            [-10.0, divTop], [-10.0, 1594.4], [-5.9, 1594.4],
          ],
          closed: true,
        });
        cmd("sketch.finish", {});
        cmd("solid.extrude", { sketch: sD, distance: totalD - 66.4, operation: "new", body_name: div });
        paint([div], frameColor, 0.55, 0.32);
        gFrame.push(div);
        gFrame.push(
          hexcelTJointExtrusion(divX, -hD + 44, hD - 43.0, zCrownTop - 0.3, -1, 20.8, 3.0, 8.0, 20.0, "#CFD7E0", `${prefix}_Hexcel_T_SU_Topo_${s}`),
          hexcelVerticalRearTJoint(divX, hD - 19.3, zCrownBot + 16.0, zCrownTop - 24.0, 20.8, 3.0, 8.0, 20.0, "#CFD7E0", `${prefix}_Hexcel_T_Tras_SU_${s}`)
        );
      }

      // Equipment bay ID placards inside SU compartment (503/553, 515/565 style, User Image 2!)
      const plq = `${prefix}_Placa_ID_SU_${s + 1}`;
      boxAt([scx - suBayW * 0.25, hD - 21.0, suZ1 - 60], 68, 1.4, 34, plq);
      paint([plq], "#F1F5F9", 0.14, 0.36);
      gFrame.push(plq);

      gEquipRails.push(
        equipmentSlideRail(scx - suBayW * 0.32, -hD + 30, hD - 60, zCrownTop - 17, 12, 14, true, "#232832", `${prefix}_Trilho_SU_${s + 1}_E`),
        equipmentSlideRail(scx + suBayW * 0.32, -hD + 30, hD - 60, zCrownTop - 17, 12, 14, true, "#232832", `${prefix}_Trilho_SU_${s + 1}_D`)
      );

      const rbSU = interiorCornerLTrim([sx0 + 25, hD - 19.4, zCrownBot + 0.3], [0, 0, 1], [0, -1, 0], Math.max(20, suBayW - 50), 11.0, 2.2, "#CFD7E0", `${prefix}_Trim_L_Tras_SU_${s + 1}`);
      if (rbSU) gFrame.push(rbSU);

      const isOpenSU = openDoor && !isCurved && (s === suCount - 1);
      const dName = `${prefix}_SU_Porta_${s + 1}`;
      const doorW = Math.max(120, suBayW - 20);
      const doorH = isOpenSU ? (suH - 12) : (suH - 6);
      if (isOpenSU) {
        // Real U-framed Nomex Honeycomb Open Door + 3 Door Leaves rotating TOGETHER by +108 deg!
        const openHingeX = sx1 - 6;
        const openHingeY = -hD - 22.0;
        const dx0 = openHingeX - doorW;
        const dz0 = suCZ - doorH / 2;
        const coreN = `${dName}_Nomex_Core`;
        const skDC = cmd("sketch.create", {
          plane: { origin: [dx0 + 2.4, openHingeY + 5.0, dz0 + 2.4], x_dir: [1, 0, 0], y_dir: [0, 0, 1] },
          name: `Sk_${coreN}`,
        });
        const sDC = (skDC && (skDC.sketch || skDC.name)) || `Sk_${coreN}`;
        const dCW = doorW - 4.8;
        const dCH = doorH - 4.8;
        cmd("sketch.line", { sketch: sDC, points: [[0, 0], [dCW, 0], [dCW, dCH], [0, dCH]], closed: true });
        const dR = cellPitch * 0.40;
        const dDy = cellPitch * 0.866;
        for (let r = 0; r < Math.floor((dCH - 36) / dDy) + 1; r++) {
          const czh = 22 + dR + r * dDy;
          if (czh + dR + 18 > dCH) break;
          const xSh = (r % 2 === 1) ? cellPitch / 2 : 0;
          for (let c = 0; c < Math.ceil(dCW / cellPitch) + 1; c++) {
            const cxh = 22 + dR + c * cellPitch + xSh;
            if (cxh + dR + 18 > dCW) continue;
            const pts: number[][] = [];
            for (let k = 0; k < 6; k++) {
              const a = (k * Math.PI) / 3 + Math.PI / 6;
              pts.push([cxh + dR * Math.cos(a), czh + dR * Math.sin(a)]);
            }
            cmd("sketch.line", { sketch: sDC, points: pts, closed: true });
          }
        }
        cmd("sketch.finish", {});
        cmd("solid.extrude", { sketch: sDC, distance: 10.0, operation: "new", body_name: coreN });
        paint([coreN], "#A9680E", 0.08, 0.62);

        const sIn = `${dName}_Skin_In`;
        const sOut = `${dName}_Skin_Out`;
        boxAt([dx0 + doorW / 2, openHingeY + 6.8, suCZ], dCW, 2.0, dCH, sIn);
        boxAt([dx0 + doorW / 2, openHingeY - 6.8, suCZ], dCW, 2.0, dCH, sOut);
        paint([sIn, sOut], "#E3A426", 0.1, 0.4, 0.54);

        // 4-sided aluminum U-edge closure framing the open honeycomb door!
        const uTop = hexcelUEdgeClosure([dx0 - 2.6, openHingeY + 10.4, dz0 + doorH + 2.6], [0, -1, 0], [0, 0, -1], doorW + 5.2, 16.0, 2.4, 10.0, "#D4DCE4", `${dName}_U_Sup`);
        const uBot = hexcelUEdgeClosure([dx0 + doorW + 2.6, openHingeY + 10.4, dz0 - 2.6], [0, -1, 0], [0, 0, 1], doorW + 5.2, 16.0, 2.4, 10.0, "#D4DCE4", `${dName}_U_Inf`);
        const uL = hexcelUEdgeClosure([dx0 - 2.6, openHingeY + 10.4, dz0 + 13.0], [0, -1, 0], [1, 0, 0], doorH - 26.0, 16.0, 2.4, 10.0, "#D4DCE4", `${dName}_U_Esq`);
        const uR = hexcelUEdgeClosure([dx0 + doorW + 2.6, openHingeY - 10.4, dz0 + 13.0], [0, 1, 0], [-1, 0, 0], doorH - 26.0, 16.0, 2.4, 10.0, "#D4DCE4", `${dName}_U_Dir`);

        const fOpen = flushPaddleLatch(openHingeX - doorW + 46, openHingeY - 8.4, suCZ, "-Y", `${prefix}_Fecho_SU_${s + 1}`);
        const dLeaves: string[] = [];
        for (const hz of [suZ0 + 78, suCZ, suZ1 - 78]) {
          const dl = `${prefix}_Dob_SU_${s + 1}_${Math.round(hz)}_AbaPorta`;
          const ds1 = `${prefix}_Dob_SU_${s + 1}_${Math.round(hz)}_PS1`;
          const ds2 = `${prefix}_Dob_SU_${s + 1}_${Math.round(hz)}_PS2`;
          boxAt([openHingeX - 9.0, openHingeY + 11.8, hz], 13.0, 2.4, 28, dl);
          cylAt([openHingeX - 11.0, openHingeY + 14.3, hz - 7], "Y", 4.0, 0.9, ds1);
          cylAt([openHingeX - 11.0, openHingeY + 14.3, hz + 7], "Y", 4.0, 0.9, ds2);
          paint([dl], "#B8C2CC", 0.86, 0.24);
          paint([ds1, ds2], "#5E6A78", 0.90, 0.24);
          dLeaves.push(dl, ds1, ds2);
        }
        const rotSet = [coreN, sIn, sOut, uTop, uBot, uL, uR, ...fOpen, ...dLeaves];
        cmd("solid.move", { bodies: rotSet, axis: [0, 0, 1], angle: 108, origin: [openHingeX, openHingeY, suCZ] });
        gSU.push(...rotSet);

        // 3 heavy-duty 3-knuckle frame hinges cleanly outside rotated door + U-edge!
        for (const hz of [suZ0 + 78, suCZ, suZ1 - 78]) {
          gHinges.push(...aerospaceLeafHinge(sx1 + 4.5, -hD - 9.0, hz, 8.4, 30, "-Y", "#B8C2CC", `${prefix}_Dob_SU_${s + 1}_${Math.round(hz)}`));
        }
      } else {
        boxAt([scx, -hD + 12, suCZ], doorW, 18, doorH, dName);
        const fClosed = flushPaddleLatch(scx - doorW * 0.28, -hD + 2.0, suCZ - 10, "-Y", `${prefix}_Fecho_SU_${s + 1}`);
        paint([dName], "#E8ECF0", 0.42, 0.32);
        gSU.push(dName, ...fClosed);
        for (const hz of [suZ0 + 78, suCZ, suZ1 - 78]) {
          gHinges.push(...aerospaceLeafHinge(sx0 - 1.5, -hD - 6.0, hz, 8.4, 30, "-Y", "#B8C2CC", `${prefix}_Dob_SU_${s + 1}_${Math.round(hz)}`));
        }
      }

      gLatches.push(...atlasPrimaryLatch(scx - 42, -hD - 3.0, totalH - 16, latchColor, "#CFD6DF", `${prefix}_TravaP_SU_${s + 1}`, 52, isOpenSU ? 90 : 0));
      gLatches.push(...atlasSecondaryLatch(scx + 30, -hD - 3.0, totalH - 16, latchColor, `${prefix}_TravaS_SU_${s + 1}`));
    }
  }

  } finally {
    paintBatchFlush();
  }

  // =========================================================
  // F) BUILD TRUE 3-LEVEL NESTED ATA-25/38 BROWSER TREE!
  // =========================================================
  const idRoot = nestedGroup("ATA25_Galley_Monument", []);
  nestedGroup("01_Estrutura_Aluminio_Hexcel", gFrame, idRoot);

  const idHC = nestedGroup("02_Paineis_Honeycomb_Chapa", [], idRoot);
  nestedGroup("Paineis_Honeycomb_Nomex", gHoneycomb, idHC);
  if (gInserts.length) nestedGroup("Insertos_Potted_NAS1834_Parafusos", gInserts, idHC);
  if (gSheet.length) nestedGroup("Chapa_Metalica_Aeronautica", gSheet, idHC);

  const idPl = nestedGroup("03_Bancada_Pia_Plumbing_ATA38", [], idRoot);
  nestedGroup("Bancada_e_Pia_Inox", gDeckSink, idPl);
  if (gPlumbPotable.length) nestedGroup("Agua_Potavel_Manifold_Filtro", gPlumbPotable, idPl);
  if (gPlumbDrain.length) nestedGroup("Dreno_Cinza_Sifao_Chiller", gPlumbDrain, idPl);

  const idTrolleys = nestedGroup("04_Trolleys_ATLAS", [], idRoot);
  for (const sub of gTrolleySubs) {
    nestedGroup(sub.name, sub.items, idTrolleys);
  }
  if (gTrolleyRails.length) nestedGroup("Trilhos_Guias_Batentes_Piso", gTrolleyRails, idTrolleys);

  const idApp = nestedGroup("05_Cafeteiras_Fornos_Trilhos", [], idRoot);
  for (const sub of gCoffeeSubs) {
    nestedGroup(sub.name, sub.items, idApp);
  }
  for (const sub of gOvenSubs) {
    nestedGroup(sub.name, sub.items, idApp);
  }
  if (gEquipRails.length) nestedGroup("Trilhos_Equipamentos_ARINC", gEquipRails, idApp);

  const idUpper = nestedGroup("06_Portas_Dobradicas_Travas_GCP", [], idRoot);
  if (gSU.length) nestedGroup("Armarios_SU_Superiores", gSU, idUpper);
  if (gHinges.length) nestedGroup("Dobradicas_Aeronauticas", gHinges, idUpper);
  if (gLatches.length) nestedGroup("Travas_Reais_ATLAS", gLatches, idUpper);
  if (gGCP.length) nestedGroup("Painel_Eletrico_GCP", gGCP, idUpper);

  try {
    cmd("browser.visibility", { visible: false, folder: "sketches" });
  } catch (_e) {}

  return [
    ...gFrame, ...gHoneycomb, ...gInserts, ...gSheet, ...gDeckSink, ...gPlumbPotable, ...gPlumbDrain,
    ...gTrolleySubs.flatMap((s) => s.items), ...gTrolleyRails,
    ...gCoffeeSubs.flatMap((s) => s.items), ...gOvenSubs.flatMap((s) => s.items), ...gEquipRails,
    ...gSU, ...gHinges, ...gLatches, ...gGCP,
  ];
}
// === END TOOLKIT ===
"""


def find_solidcraft_bins() -> tuple[Path | None, Path | None]:
    """Localiza solidcraft.exe e solidcraft-cli.exe em G:\\Ollama Local\\SolidCraft."""
    app_exe = None
    cli_exe = None
    if SOLIDCRAFT_ROOT.exists():
        for p in sorted(SOLIDCRAFT_ROOT.rglob("solidcraft-cli.exe"), reverse=True):
            cli_exe = p
            break
        for p in sorted(SOLIDCRAFT_ROOT.rglob("solidcraft.exe"), reverse=True):
            app_exe = p
            break
    return app_exe, cli_exe


def detect_live_port() -> int | None:
    """Verifica se o app desktop SolidCraft está escutando na porta 7878 ou na porta padrão 27878."""
    candidates = [DEFAULT_CONTROL_PORT, 27878]
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        pf = Path(local_app) / "SolidCraft" / "control" / "current.port"
        if pf.is_file():
            try:
                pnum = int(pf.read_text(encoding="utf-8").strip())
                if pnum not in candidates:
                    candidates.insert(0, pnum)
            except Exception:
                pass
    for port in candidates:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return port
        except OSError:
            continue
    return None


def get_version(cli_exe: Path | None = None) -> str:
    global _CACHED_VERSION
    if _CACHED_VERSION:
        return _CACHED_VERSION
    _, cli = (None, cli_exe) if cli_exe else find_solidcraft_bins()
    if not cli or not cli.is_file():
        return "não instalado"
    try:
        out = subprocess.check_output(
            [str(cli), "--version"],
            text=True,
            stderr=subprocess.STDOUT,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()
        ver = out.replace("solidcraft-cli", "").strip() or out
        _CACHED_VERSION = ver
        return ver
    except Exception:
        return "instalado"


def count_solidcraft_skills() -> int:
    if not ECC_SKILLS_DIR.is_dir():
        return 0
    return sum(1 for d in ECC_SKILLS_DIR.glob("solidcraft-*") if d.is_dir() and (d / "SKILL.md").is_file())


def _format_entry_params(entry_obj: dict[str, Any], limit: int = 8) -> list[str]:
    schema = entry_obj.get("input_schema") or {}
    props = schema.get("properties") or {}
    req = set(schema.get("required") or [])
    out: list[str] = []
    for k in list(props.keys())[:limit]:
        out.append(f"{k}{'*' if k in req else ''}")
    return out


def _scan_installed_plugins_fs() -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    roots = [
        Path(os.environ.get("APPDATA", "")) / "SolidCraft" / "plugins",
        Path(os.environ.get("LOCALAPPDATA", "")) / "SolidCraft" / "plugins",
    ]
    for r in roots:
        if not r.is_dir():
            continue
        for d in sorted(r.iterdir()):
            mf = d / "plugin.json"
            if d.is_dir() and mf.is_file():
                try:
                    j = json.loads(mf.read_text(encoding="utf-8"))
                    pid = str(j.get("id") or d.name)
                    raw_entries = [e for e in (j.get("runtime") or {}).get("entries", []) if isinstance(e, dict) and e.get("name")]
                    found[pid] = {
                        "id": pid,
                        "name": str(j.get("name") or pid),
                        "version": str(j.get("version") or ""),
                        "description": str(j.get("description") or "")[:180],
                        "path": str(d),
                        "entries": [str(e["name"]) for e in raw_entries],
                        "entry_params": {str(e["name"]): _format_entry_params(e) for e in raw_entries},
                    }
                except Exception:
                    continue
    return list(found.values())


def get_plugin_schema_summary(plugin_id: str) -> dict[str, Any]:
    """Retorna esquema resumido (entries, params obrigatórios/opcionais e se exige cena ativa)."""
    pdir = _find_plugin_install_dir(plugin_id)
    if not pdir:
        return {"ok": False, "error": f"Plugin '{plugin_id}' não encontrado."}
    mf = pdir / "plugin.json"
    try:
        j = json.loads(mf.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"ok": False, "error": f"Falha ao ler plugin.json de '{plugin_id}': {exc}"}
    entries_out: dict[str, dict[str, Any]] = {}
    for e in (j.get("runtime") or {}).get("entries", []):
        if not isinstance(e, dict) or not e.get("name"):
            continue
        en = str(e["name"])
        schema = e.get("input_schema") or {}
        props = schema.get("properties") or {}
        req = list(schema.get("required") or [])
        needs_scene = (
            en in _SCENE_DEPENDENT_ENTRIES
            or bool(set(props.keys()) & _SCENE_DEPENDENT_KEYS)
        )
        entries_out[en] = {
            "params": list(props.keys()),
            "required": req,
            "needs_scene": needs_scene,
        }
    return {
        "ok": True,
        "id": str(j.get("id") or pdir.name),
        "version": str(j.get("version") or ""),
        "path": str(pdir),
        "entries": entries_out,
    }


def search_addons_catalog(query: str, limit: int = 12) -> dict[str, Any]:
    """Busca modelos paramétricos em solidcraft-modeling-agent/library/CATALOG.md e ferragens CAD Blum/Häfele/ABI."""
    q = (query or "").strip().lower()
    terms = [t for t in re.split(r"[\s,;/]+", q) if t]
    catalog_hits: list[str] = []
    vendor_hits: list[str] = []

    cat_md = ADDONS_DIR / "solidcraft-modeling-agent" / "library" / "CATALOG.md"
    if cat_md.is_file():
        try:
            for line in cat_md.read_text(encoding="utf-8", errors="replace").splitlines():
                ls = line.strip()
                if not ls.startswith("|") or ls.startswith("| ---") or ls.startswith("| Model "):
                    continue
                low = ls.lower()
                if not terms or all(t in low for t in terms):
                    catalog_hits.append(ls[:220])
                    if len(catalog_hits) >= limit:
                        break
        except Exception:
            pass

    vendor_dir = ADDONS_DIR / "CabinetForSolidcraft" / "vendor-cad"
    if vendor_dir.is_dir():
        try:
            for p in vendor_dir.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in (".step", ".stp", ".stl"):
                    continue
                rel = str(p.relative_to(vendor_dir))
                low = rel.lower()
                if not terms or all(t in low for t in terms):
                    vendor_hits.append(rel)
                    if len(vendor_hits) >= limit:
                        break
        except Exception:
            pass

    return {
        "ok": True,
        "query": query,
        "modeling_agent_catalog": catalog_hits,
        "vendor_cad_files": vendor_hits,
    }


def get_status() -> dict:
    app_exe, cli_exe = find_solidcraft_bins()
    live_port = detect_live_port()
    recent = []
    if SOLIDCRAFT_PROJECTS.exists():
        files = [
            f for f in sorted(SOLIDCRAFT_PROJECTS.glob("*.*"), key=lambda x: x.stat().st_mtime, reverse=True)
            if not f.name.startswith("_")
        ]
        recent = [f.name for f in files[:8]]
    last = load_last_state()
    wasm_plugins = _scan_installed_plugins_fs()
    addons = {
        "perf": (ADDONS_DIR / "solidcraft-perf").is_dir(),
        "main_ref": (ADDONS_DIR / "solidcraft-main-ref").is_dir(),
        "rover_showcase": SHOWCASE_ROVER_FILE.is_file(),
        "modeling_agent": (ADDONS_DIR / "solidcraft-modeling-agent").is_dir(),
        "fusion_migrator": (ADDONS_DIR / "fusion-to-solidcraft").is_dir(),
        "cabinet_vendor_cad": (ADDONS_DIR / "CabinetForSolidcraft" / "vendor-cad").is_dir(),
        "packages_dir": str(ADDONS_DIR / "packages"),
    }
    return {
        "installed": bool(cli_exe and cli_exe.is_file()),
        "version": get_version(cli_exe),
        "app_exe": str(app_exe) if app_exe else "",
        "cli_exe": str(cli_exe) if cli_exe else "",
        "live_running": live_port is not None,
        "live_port": live_port,
        "projects_dir": str(SOLIDCRAFT_PROJECTS),
        "recent_files": recent,
        "last_part": last.get("slug", ""),
        "last_template": last.get("template", ""),
        "wasm_plugins": wasm_plugins,
        "wasm_plugin_count": len(wasm_plugins),
        "skills_count": count_solidcraft_skills(),
        "addons": addons,
    }


def launch_app(port: int = DEFAULT_CONTROL_PORT, wait_seconds: float = 10.0) -> str:
    app_exe, _ = find_solidcraft_bins()
    if not app_exe or not app_exe.is_file():
        return "SolidCraft desktop não encontrado em G:\\Ollama Local\\SolidCraft."
    live = detect_live_port()
    if live:
        return f"SolidCraft já está aberto e conectado na porta {live}."
    creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [str(app_exe), "--control", str(port)],
        cwd=str(app_exe.parent),
        creationflags=creationflags,
        close_fds=True,
    )
    # Wait for control port so immediate subsequent build calls connect LIVE instead of falling back to headless!
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        found = detect_live_port()
        if found:
            return f"SolidCraft aberto e pronto em modo de controle ao vivo (127.0.0.1:{found})."
        time.sleep(0.35)
    return f"SolidCraft iniciado (aguardando porta 127.0.0.1:{port})."


def close_app() -> str:
    res = subprocess.run(
        ["taskkill", "/F", "/IM", "solidcraft.exe"],
        capture_output=True,
        text=True,
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if res.returncode == 0:
        return "SolidCraft encerrado com sucesso."
    return "SolidCraft não estava em execução."


def safe_slug(name: str, default: str = "peca_solidcraft") -> str:
    s = re.sub(r"[^A-Za-z0-9_\-]+", "_", (name or "").strip()).strip("_")
    return s[:48] or default


def _extract_mcp_text(res: Any) -> str:
    content = getattr(res, "content", None) or []
    parts = []
    for item in content:
        txt = getattr(item, "text", None)
        if txt is not None:
            parts.append(str(txt))
    return "\n".join(parts).strip()


async def _mcp_call_sequence(
    calls: list[tuple[str, dict]],
    force_headless: bool = False,
    input_file: Path | None = None,
) -> list[dict]:
    return run_mcp(calls, force_headless=force_headless, input_file=input_file)


def run_mcp(calls: list[tuple[str, dict]], force_headless: bool = False, input_file: Path | None = None) -> list[dict]:
    """Executa sequência MCP via transporte stdio JSON-RPC 2.0 direto (sem TaskGroup/BrokenResourceError)."""
    results: list[dict] = []
    with _StdioMcpSession(force_headless=force_headless, input_file=input_file) as sess:
        for tool_name, arguments in calls:
            results.append(sess.call_tool(tool_name, arguments, timeout=150.0))
    return results


def get_live_scene_summary() -> str:
    """Lê os corpos e bounding boxes presentes na cena ao vivo (usado quando keep_existing=True)."""
    if not detect_live_port():
        return ""
    try:
        res = run_mcp([("measure", {"summary": True})], force_headless=False)
        data = res[0].get("json") or {}
        bodies = data.get("bodies") or []
        if not bodies:
            return ""
        lines = []
        for b in bodies[:24]:
            bb = b.get("bbox") or {}
            lines.append(f"- {b.get('name')}: min={bb.get('min')} max={bb.get('max')}")
        return "\n".join(lines)
    except Exception:
        return ""


def _pick_float(p: dict, keys: tuple[str, ...], default: float) -> float:
    for k in keys:
        if k in p and p[k] is not None and str(p[k]).strip() != "":
            try:
                return float(str(p[k]).replace(",", "."))
            except Exception:
                continue
    return float(default)


def _pick_int(p: dict, keys: tuple[str, ...], default: int) -> int:
    for k in keys:
        if k in p and p[k] is not None and str(p[k]).strip() != "":
            try:
                return int(round(float(str(p[k]).replace(",", "."))))
            except Exception:
                continue
    return int(default)


def _nearest_metric(target_d: float) -> int:
    cands = [m for m in _ISO_METRIC_SIZES if m <= target_d + 0.25]
    if not cands:
        return _ISO_METRIC_SIZES[0]
    return min(cands, key=lambda m: abs(m - target_d))


# ── Complex Multi-Part 3D Parametric Assemblies (TypeScript Scripts) ─────────

def build_bicycle_script(params: dict | None = None) -> tuple[str, str]:
    """
    Gera script TypeScript de uma BICICLETA 3D COMPLETA (geometria real de MTB/Speed):
    - Rodas dianteira e traseira com pneus (torus), aros metálicos, cubos com flanges, eixos passantes com porcas,
      discos de freio e 16 raios cada
    - Quadro tubular diamante completo (caixa de direção, tubo superior, inferior, tubo do selim, movimento central,
      chainstays e seatstays duplos + gancheiras)
    - Garfo dianteiro duplo com coroa e arco de suspensão
    - Mesa, guidão elevado com manoplas, canote e selim ergonômico com trilhos
    - Relação completa: eixo central, coroa dianteira, pedivelas opostos a 180°, pedais, cassete traseiro e corrente!
    """
    p = params or {}
    wheel_d = max(350.0, min(850.0, _pick_float(p, ("wheel_diameter", "outer_diameter", "diameter", "aro_mm"), 660.0)))
    scale = wheel_d / 660.0
    frame_color = str(p.get("color") or "#D62828")
    spokes = max(8, min(24, _pick_int(p, ("spokes", "raios"), 16)))

    slug = f"bicicleta_3d_aro{int(round(wheel_d))}"
    body_code = f"""
// === BICICLETA 3D COMPLETA PARAMÉTRICA (Escala {scale:.3f}, Roda Ø{wheel_d:.0f} mm) ===
const S = {scale:.4f};
const R_WHEEL = 330 * S;
const TIRE_R = 26 * S;
const WB = 1040 * S; // Entre-eixos

// 1) Rodas completas (traseira + dianteira) com pneus, aros, cubos, EIXOS, porcas, discos de freio e raios
spokedWheel(0, 0, R_WHEEL, R_WHEEL, TIRE_R, 112 * S, {spokes}, "RodaTras", true);
spokedWheel(WB, 0, R_WHEEL, R_WHEEL, TIRE_R, 100 * S, {spokes}, "RodaDiant", true);

// 2) Nós geométricos do quadro diamante (em mm)
const R_AX = [0, 0, R_WHEEL];
const F_AX = [WB, 0, R_WHEEL];
const BB = [430 * S, 0, 290 * S];
const ST_TOP = [295 * S, 0, 745 * S];
const HT_BOT = [902 * S, 0, 682 * S];
const HT_TOP = [855 * S, 0, 825 * S];
const FC = [918 * S, 0, 636 * S];

// 3) Movimento central (caixa + eixo/spindle do pedivela)
cylAt([BB[0], -38 * S, BB[2]], "Y", 48 * S, 76 * S, "Quadro_MovCentral");
cylAt([BB[0], -68 * S, BB[2]], "Y", 20 * S, 136 * S, "Transmissao_EixoCentral");
paint(["Transmissao_EixoCentral"], "#4A5568", 0.9, 0.28);

// 4) Quadro tubular diamante (triângulo principal + triângulo traseiro duplo)
tube(HT_BOT, HT_TOP, 44 * S, "Quadro_CaixaDirecao");
tube(BB, ST_TOP, 34 * S, "Quadro_TuboSelim");
tube([ST_TOP[0] + 6 * S, 0, ST_TOP[2] - 24 * S], [HT_TOP[0] + 6 * S, 0, HT_TOP[2] - 20 * S], 32 * S, "Quadro_TuboSuperior");
tube(BB, [HT_BOT[0] - 8 * S, 0, HT_BOT[2] + 24 * S], 40 * S, "Quadro_TuboInferior");

// Chainstays (inferiores traseiros) & Seatstays (superiores traseiros) contornando o pneu
tube([BB[0], -22 * S, BB[2]], [R_AX[0], -56 * S, R_AX[2]], 20 * S, "Quadro_Chainstay_E");
tube([BB[0],  22 * S, BB[2]], [R_AX[0],  56 * S, R_AX[2]], 20 * S, "Quadro_Chainstay_D");
tube([ST_TOP[0], -15 * S, ST_TOP[2] - 34 * S], [R_AX[0], -56 * S, R_AX[2] + 12 * S], 17 * S, "Quadro_Seatstay_E");
tube([ST_TOP[0],  15 * S, ST_TOP[2] - 34 * S], [R_AX[0],  56 * S, R_AX[2] + 12 * S], 17 * S, "Quadro_Seatstay_D");

// Gancheiras traseiras (dropouts)
boxAt([R_AX[0], -58 * S, R_AX[2] + 4 * S], 42 * S, 10 * S, 36 * S, "Quadro_Gancheira_E");
boxAt([R_AX[0],  58 * S, R_AX[2] + 4 * S], 42 * S, 10 * S, 36 * S, "Quadro_Gancheira_D");

paint([
  "Quadro_MovCentral", "Quadro_CaixaDirecao", "Quadro_TuboSelim", "Quadro_TuboSuperior",
  "Quadro_TuboInferior", "Quadro_Chainstay_E", "Quadro_Chainstay_D",
  "Quadro_Seatstay_E", "Quadro_Seatstay_D", "Quadro_Gancheira_E", "Quadro_Gancheira_D"
], "{frame_color}", 0.72, 0.28);

// 5) Garfo dianteiro duplo + coroa + arco
tube(FC, HT_BOT, 34 * S, "Garfo_EspigaInf");
boxAt([FC[0], 0, FC[2]], 38 * S, 128 * S, 26 * S, "Garfo_Coroa");
tube([FC[0], -54 * S, FC[2]], [F_AX[0], -54 * S, F_AX[2]], 30 * S, "Garfo_Perna_E");
tube([FC[0],  54 * S, FC[2]], [F_AX[0],  54 * S, F_AX[2]], 30 * S, "Garfo_Perna_D");
// Arco do garfo acima do pneu dianteiro
boxAt([(FC[0] + F_AX[0]) * 0.56, 0, R_WHEEL + R_WHEEL * 0.58], 24 * S, 114 * S, 18 * S, "Garfo_Arco");
paint(["Garfo_EspigaInf", "Garfo_Coroa", "Garfo_Perna_E", "Garfo_Perna_D", "Garfo_Arco"], "#222730", 0.55, 0.38);

// 6) Cockpit: Mesa + Guidão elevado + Manoplas
const STEM_BASE = [836 * S, 0, 882 * S];
const BAR_CTR = [898 * S, 0, 904 * S];
tube(HT_TOP, STEM_BASE, 30 * S, "Mesa_Espiga");
tube([842 * S, 0, 874 * S], BAR_CTR, 30 * S, "Mesa_Avanco");
tube(BAR_CTR, [866 * S, -275 * S, 926 * S], 23 * S, "Guidao_E");
tube(BAR_CTR, [866 * S,  275 * S, 926 * S], 23 * S, "Guidao_D");
tube([873 * S, -225 * S, 921 * S], [860 * S, -325 * S, 930 * S], 32 * S, "Manopla_E");
tube([873 * S,  225 * S, 921 * S], [860 * S,  325 * S, 930 * S], 32 * S, "Manopla_D");
paint(["Mesa_Espiga", "Mesa_Avanco", "Guidao_E", "Guidao_D"], "#2C333F", 0.8, 0.3);
paint(["Manopla_E", "Manopla_D"], "#16181D", 0.05, 0.88);

// 7) Canote + Selim ergonômico
const SEAT_TOP = [246 * S, 0, 896 * S];
tube(ST_TOP, SEAT_TOP, 27 * S, "Canote_Selim");
cylAt([ST_TOP[0], 0, ST_TOP[2] - 8 * S], [ST_TOP[0] - BB[0], 0, ST_TOP[2] - BB[2]], 40 * S, 18 * S, "Abracadeira_Selim");
boxAt([SEAT_TOP[0] - 8 * S, 0, SEAT_TOP[2] + 18 * S], 185 * S, 92 * S, 24 * S, "Selim_Corpo");
coneBetween([SEAT_TOP[0] + 40 * S, 0, SEAT_TOP[2] + 18 * S], [SEAT_TOP[0] + 145 * S, 0, SEAT_TOP[2] + 16 * S], 58 * S, 24 * S, "Selim_Ponta");
boxAt([SEAT_TOP[0] - 85 * S, 0, SEAT_TOP[2] + 22 * S], 66 * S, 146 * S, 26 * S, "Selim_Base");
paint(["Canote_Selim", "Abracadeira_Selim"], "#303846", 0.82, 0.28);
paint(["Selim_Corpo", "Selim_Ponta", "Selim_Base"], "#1A1D23", 0.08, 0.82);

// 8) Transmissão: Coroa dianteira, pedivelas (180° opostos), pedais, cassete traseiro e corrente
cylAt([BB[0], 44 * S, BB[2]], "Y", 174 * S, 6 * S, "Transmissao_Coroa");
paint(["Transmissao_Coroa"], "#C8D1DC", 0.9, 0.25);

// Pedivela direito (para frente/baixo) + pedal
const PED_R = [BB[0] + 145 * S, 68 * S, BB[2] - 75 * S];
tube([BB[0], 62 * S, BB[2]], PED_R, 20 * S, "Pedivela_Dir");
cylAt([PED_R[0], PED_R[1], PED_R[2]], "Y", 12 * S, 76 * S, "Pedal_Eixo_Dir");
boxAt([PED_R[0], PED_R[1] + 44 * S, PED_R[2]], 92 * S, 76 * S, 18 * S, "Pedal_Dir");

// Pedivela esquerdo (oposto 180° para trás/cima) + pedal
const PED_L = [BB[0] - 145 * S, -68 * S, BB[2] + 75 * S];
tube([BB[0], -62 * S, BB[2]], PED_L, 20 * S, "Pedivela_Esq");
cylAt([PED_L[0], PED_L[1] - 76 * S, PED_L[2]], "Y", 12 * S, 76 * S, "Pedal_Eixo_Esq");
boxAt([PED_L[0], PED_L[1] - 44 * S, PED_L[2]], 92 * S, 76 * S, 18 * S, "Pedal_Esq");

paint(["Pedivela_Dir", "Pedivela_Esq", "Pedal_Eixo_Dir", "Pedal_Eixo_Esq"], "#2B313B", 0.85, 0.3);
paint(["Pedal_Dir", "Pedal_Esq"], "#1D2229", 0.25, 0.72);

// Cassete traseiro (3 pinhões escalonados) + Corrente (superior e inferior)
cylAt([0, 38 * S, R_WHEEL], "Y", 98 * S, 5 * S, "Cassete_1");
cylAt([0, 44 * S, R_WHEEL], "Y", 76 * S, 5 * S, "Cassete_2");
cylAt([0, 50 * S, R_WHEEL], "Y", 54 * S, 5 * S, "Cassete_3");
tube([0, 46 * S, R_WHEEL + 40 * S], [BB[0], 47 * S, BB[2] + 82 * S], 8 * S, "Corrente_Superior");
tube([0, 46 * S, R_WHEEL - 40 * S], [BB[0], 47 * S, BB[2] - 82 * S], 8 * S, "Corrente_Inferior");
paint(["Cassete_1", "Cassete_2", "Cassete_3", "Corrente_Superior", "Corrente_Inferior"], "#7B8694", 0.9, 0.32);

"Bicicleta 3D completa gerada com sucesso";
"""
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_wheel_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript de uma RODA RAIADA 3D com pneu, aro, cubo, eixo passante, disco de freio e raios."""
    p = params or {}
    wheel_d = max(120.0, min(900.0, _pick_float(p, ("outer_diameter", "diameter", "wheel_diameter"), 660.0)))
    r = wheel_d / 2.0
    tire_r = max(10.0, r * 0.08)
    hub_w = max(30.0, r * 0.32)
    spokes = max(8, min(32, _pick_int(p, ("spokes", "raios"), 16)))
    slug = f"roda_raiada_D{int(round(wheel_d))}"
    code = (
        SOLIDCRAFT_TS_TOOLKIT
        + f"\nspokedWheel(0, 0, {r:.2f}, {r:.2f}, {tire_r:.2f}, {hub_w:.2f}, {spokes}, 'Roda', true);\n"
        + "'Roda raiada 3D com eixo gerada';\n"
    )
    return slug, code


def build_drone_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript de um DRONE QUADRICÓPTERO 3D completo com chassis, 4 braços, motores, hélices e gimbal."""
    p = params or {}
    span = max(180.0, min(1200.0, _pick_float(p, ("length", "width", "diameter", "outer_diameter"), 420.0)))
    s = span / 420.0
    slug = f"drone_quad_{int(round(span))}mm"
    body_code = f"""
const S = {s:.4f};
const ARM_R = 200 * S;
// Chassis central + tampa superior + bateria
boxAt([0, 0, 55 * S], 130 * S, 92 * S, 36 * S, "Chassis_Corpo");
boxAt([0, 0, 76 * S], 104 * S, 72 * S, 16 * S, "Chassis_Tampa");
boxAt([-8 * S, 0, 32 * S], 96 * S, 54 * S, 24 * S, "Bateria_LiPo");
paint(["Chassis_Corpo", "Chassis_Tampa"], "#222936", 0.35, 0.55);
paint(["Bateria_LiPo"], "#D62828", 0.15, 0.65);

// Câmera frontal + gimbal
boxAt([78 * S, 0, 44 * S], 28 * S, 32 * S, 26 * S, "Gimbal_Camera");
cylAt([92 * S, 0, 44 * S], "X", 20 * S, 14 * S, "Camera_Lente");
paint(["Gimbal_Camera"], "#2B3240", 0.6, 0.35);
paint(["Camera_Lente"], "#0F172A", 0.9, 0.15);

// Trem de pouso (skids)
tube([-45 * S, -52 * S, 38 * S], [-55 * S, -64 * S, 6 * S], 10 * S, "Trem_Perna_TE");
tube([ 45 * S, -52 * S, 38 * S], [ 55 * S, -64 * S, 6 * S], 10 * S, "Trem_Perna_DE");
tube([-45 * S,  52 * S, 38 * S], [-55 * S,  64 * S, 6 * S], 10 * S, "Trem_Perna_TD");
tube([ 45 * S,  52 * S, 38 * S], [ 55 * S,  64 * S, 6 * S], 10 * S, "Trem_Perna_DD");
tube([-90 * S, -64 * S, 6 * S], [90 * S, -64 * S, 6 * S], 12 * S, "Trem_Skid_E");
tube([-90 * S,  64 * S, 6 * S], [90 * S,  64 * S, 6 * S], 12 * S, "Trem_Skid_D");
paint(["Trem_Perna_TE","Trem_Perna_DE","Trem_Perna_TD","Trem_Perna_DD","Trem_Skid_E","Trem_Skid_D"], "#1B1E24", 0.25, 0.72);

// 4 braços em X + 4 motores brushless + 4 hélices de 2 pás
for (let i = 0; i < 4; i++) {{
  const ang = (Math.PI / 4) + i * (Math.PI / 2);
  const mx = ARM_R * Math.cos(ang);
  const my = ARM_R * Math.sin(ang);
  const bName = `Braco_${{i + 1}}`;
  const mName = `Motor_${{i + 1}}`;
  const hName = `Helice_Cubo_${{i + 1}}`;
  const p1 = `Helice_PaA_${{i + 1}}`;
  const p2 = `Helice_PaB_${{i + 1}}`;
  tube([0, 0, 56 * S], [mx, my, 64 * S], 16 * S, bName);
  cylAt([mx, my, 56 * S], "Z", 32 * S, 26 * S, mName);
  cylAt([mx, my, 82 * S], "Z", 14 * S, 12 * S, hName);
  boxAt([mx, my, 88 * S], 160 * S, 18 * S, 3.5 * S, p1);
  cmd("solid.move", {{ bodies: [p1], axis: [0, 0, 1], angle: (i % 2 === 0 ? 35 : -35), origin: [mx, my, 88 * S] }});
  boxAt([mx, my, 88 * S], 18 * S, 160 * S, 3.5 * S, p2);
  cmd("solid.move", {{ bodies: [p2], axis: [0, 0, 1], angle: (i % 2 === 0 ? 35 : -35), origin: [mx, my, 88 * S] }});
  paint([bName], "#334155", 0.5, 0.45);
  paint([mName], "#B9C4D0", 0.88, 0.25);
  paint([hName, p1, p2], i < 2 ? "#00D4FF" : "#FF6B00", 0.35, 0.42);
}}
"Drone quadricóptero 3D gerado";
"""
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_template_steps(template: str, params: dict) -> tuple[str, list[dict]]:
    """Retorna (nome_base, lista_de_passos_batch) para peças mecânicas B-Rep 3D paramétricas com aliases completos."""
    t = (template or "plate_holes").strip().lower()
    p = params or {}

    # ── 1) EIXO / AXLE / SHAFT (Sólido escalonado com ressaltos, chanfros e rosca 3D ISO real) ──
    if t in ("shaft", "axle", "eixo", "bicycle_axle", "eixo_bicicleta", "spindle"):
        od = max(6.0, _pick_float(p, ("outer_diameter", "diameter", "od", "diametro", "d"), 30.0))
        length = max(20.0, _pick_float(p, ("length", "comprimento", "height", "h", "l"), 300.0))
        bore = max(0.0, _pick_float(p, ("bore_diameter", "bore", "inner_diameter", "id", "furo"), 0.0))
        has_thread = bool(p.get("thread", p.get("rosca", True)))
        detailed = bool(p.get("details", p.get("detalhes", True)))
        req_thread_d = _pick_float(p, ("thread_diameter", "rosca_d", "metric_size"), 0.0)

        if detailed and length >= 60.0 and od >= 10.0:
            d_thread = _nearest_metric(req_thread_d if req_thread_d >= 4.0 else od * 0.68)
            if d_thread >= od - 2.0:
                d_thread = _nearest_metric(max(4.0, od * 0.7))
            d_shoulder = round(min(od - 1.5, max(d_thread + 2.0, od * 0.85)), 2)
            t_len = round(min(max(12.0, length * 0.14), 48.0), 2)
            s_len = round(min(max(10.0, length * 0.10), 36.0), 2)
            center_start = t_len + s_len
            center_end = length - t_len - s_len
            center_len = center_end - center_start

            if center_len < 15.0:
                t_len = round(length * 0.18, 2)
                s_len = round(length * 0.10, 2)
                center_start = t_len + s_len
                center_end = length - t_len - s_len
                center_len = max(10.0, center_end - center_start)

            steps: list[dict] = [
                {
                    "id": "solid.cylinder",
                    "params": {"diameter": float(d_thread), "height": t_len, "base": [0.0, 0.0, 0.0], "body_name": "Eixo"},
                },
                {
                    "id": "solid.cylinder",
                    "params": {
                        "diameter": d_shoulder,
                        "height": s_len,
                        "base": [0.0, 0.0, t_len],
                        "operation": "join",
                        "targets": ["Eixo"],
                    },
                },
            ]

            if center_len >= 60.0:
                collar_len = round(center_len * 0.28, 2)
                waist_len = round(center_len - 2.0 * collar_len, 2)
                d_waist = round(max(d_shoulder + 0.5, od * 0.90), 2)
                steps.extend([
                    {
                        "id": "solid.cylinder",
                        "params": {
                            "diameter": od,
                            "height": collar_len,
                            "base": [0.0, 0.0, center_start],
                            "operation": "join",
                            "targets": ["Eixo"],
                        },
                    },
                    {
                        "id": "solid.cylinder",
                        "params": {
                            "diameter": d_waist,
                            "height": waist_len,
                            "base": [0.0, 0.0, center_start + collar_len],
                            "operation": "join",
                            "targets": ["Eixo"],
                        },
                    },
                    {
                        "id": "solid.cylinder",
                        "params": {
                            "diameter": od,
                            "height": collar_len,
                            "base": [0.0, 0.0, center_start + collar_len + waist_len],
                            "operation": "join",
                            "targets": ["Eixo"],
                        },
                    },
                ])
            else:
                steps.append({
                    "id": "solid.cylinder",
                    "params": {
                        "diameter": od,
                        "height": center_len,
                        "base": [0.0, 0.0, center_start],
                        "operation": "join",
                        "targets": ["Eixo"],
                    },
                })

            steps.extend([
                {
                    "id": "solid.cylinder",
                    "params": {
                        "diameter": d_shoulder,
                        "height": s_len,
                        "base": [0.0, 0.0, center_end],
                        "operation": "join",
                        "targets": ["Eixo"],
                    },
                },
                {
                    "id": "solid.cylinder",
                    "params": {
                        "diameter": float(d_thread),
                        "height": round(length - (center_end + s_len), 2),
                        "base": [0.0, 0.0, center_end + s_len],
                        "operation": "join",
                        "targets": ["Eixo"],
                    },
                },
            ])

            ch_dist = round(min(1.5, max(0.5, (od - d_shoulder) * 0.35)), 2)
            steps.append({
                "id": "solid.chamfer",
                "params": {
                    "body": "Eixo",
                    "edges": [
                        [round(od / 2.0, 4), 0.0, center_start],
                        [round(od / 2.0, 4), 0.0, center_end],
                    ],
                    "distance": ch_dist,
                },
            })

            if has_thread and t_len >= 10.0:
                th_r = round(d_thread / 2.0, 4)
                th_len = round(max(6.0, t_len - 3.0), 2)
                steps.append({
                    "id": "solid.thread",
                    "params": {
                        "face": [th_r, 0.0, round(t_len * 0.25, 3)],
                        "from": [th_r, 0.0, 0.0],
                        "series": "iso_metric_coarse",
                        "designation": f"M{d_thread}",
                        "length": th_len,
                        "modeled": True,
                        "tip": "start",
                        "ease_out": "short",
                    },
                })
                steps.append({
                    "id": "solid.thread",
                    "params": {
                        "face": [th_r, 0.0, round(length - t_len * 0.25, 3)],
                        "from": [th_r, 0.0, length],
                        "series": "iso_metric_coarse",
                        "designation": f"M{d_thread}",
                        "length": th_len,
                        "modeled": True,
                        "tip": "start",
                        "ease_out": "short",
                    },
                })
        else:
            steps = [
                {"id": "solid.cylinder", "params": {"diameter": od, "height": length, "body_name": "Eixo"}},
            ]
            if has_thread and length >= 14.0:
                d_iso = _nearest_metric(req_thread_d if req_thread_d >= 4.0 else od)
                th_len = round(min(length * 0.35, 40.0), 2)
                steps.append({
                    "id": "solid.thread",
                    "params": {
                        "face": [round(od / 2.0, 4), 0.0, round(length - th_len * 0.3, 3)],
                        "from": [round(od / 2.0, 4), 0.0, length],
                        "series": "iso_metric_coarse",
                        "designation": f"M{d_iso}",
                        "length": th_len,
                        "modeled": True,
                        "tip": "start",
                        "ease_out": "short",
                    },
                })

        if bore > 0.0 and bore < (od * 0.85):
            steps.append({
                "id": "solid.hole",
                "params": {"position": [0.0, 0.0, length], "diameter": bore},
            })

        tag = f"eixo_D{int(round(od))}x{int(round(length))}" + ("_rosca" if has_thread else "")
        return tag, steps

    # ── 2) ENGRENAGEM / GEAR ──
    if t in ("gear", "engrenagem", "spur_gear", "pinhao"):
        mod = max(0.5, _pick_float(p, ("module", "modulo", "m"), 3.0))
        teeth = max(6, min(200, _pick_int(p, ("teeth", "dentes", "z"), 20)))
        width = max(3.0, _pick_float(p, ("face_width", "width", "height", "thickness", "espessura", "largura", "h"), 15.0))
        bore = max(0.0, _pick_float(p, ("bore_diameter", "bore", "furo"), round(mod * teeth * 0.25, 1)))
        helix = _pick_float(p, ("helix_angle", "helice"), 0.0)
        g_params: dict[str, Any] = {
            "module": mod,
            "teeth": teeth,
            "face_width": width,
            "pressure_angle": _pick_float(p, ("pressure_angle",), 20.0),
            "name": f"Engrenagem_M{mod:g}_Z{teeth}",
        }
        if bore > 0.0 and bore < (mod * teeth * 0.72):
            g_params["bore_diameter"] = bore
        if abs(helix) > 0.1:
            g_params["helix_angle"] = max(-45.0, min(45.0, helix))
        return f"engrenagem_M{str(mod).replace('.', '_')}Z{teeth}", [
            {"id": "gear.insert", "params": g_params},
        ]

    # ── 3) PARAFUSO / BOLT ──
    if t in ("bolt", "parafuso", "screw"):
        d_nom = _nearest_metric(_pick_float(p, ("diameter", "outer_diameter", "od", "metric_size", "d"), 10.0))
        length = max(10.0, _pick_float(p, ("length", "comprimento", "height", "h"), 40.0))
        head_d = round(d_nom * 1.75, 2)
        head_h = round(max(4.0, d_nom * 0.7), 2)
        th_len = round(min(length - 2.0, max(length * 0.72, 8.0)), 2)
        steps = [
            {"id": "solid.cylinder", "params": {"diameter": head_d, "height": head_h, "base": [0.0, 0.0, 0.0], "body_name": "Parafuso"}},
            {
                "id": "solid.cylinder",
                "params": {
                    "diameter": float(d_nom),
                    "height": length,
                    "base": [0.0, 0.0, head_h],
                    "operation": "join",
                    "targets": ["Parafuso"],
                },
            },
            {
                "id": "solid.thread",
                "params": {
                    "face": [round(d_nom / 2.0, 4), 0.0, round(head_h + length - th_len * 0.3, 3)],
                    "from": [round(d_nom / 2.0, 4), 0.0, round(head_h + length, 3)],
                    "series": "iso_metric_coarse",
                    "designation": f"M{d_nom}",
                    "length": th_len,
                    "modeled": True,
                    "tip": "start",
                    "ease_out": "short",
                },
            },
        ]
        return f"parafuso_M{d_nom}x{int(round(length))}", steps

    # ── 4) CHAPA / PLACA FURADA ──
    if t in ("plate", "plate_holes", "chapa", "placa"):
        w = max(10.0, _pick_float(p, ("length", "width", "w", "comprimento", "largura"), 120.0))
        d = max(10.0, _pick_float(p, ("depth", "width2", "d", "profundidade"), _pick_float(p, ("width",), 80.0) if "length" in p else 80.0))
        h = max(1.0, _pick_float(p, ("height", "thickness", "espessura", "h"), 10.0))
        hole_d = max(0.0, _pick_float(p, ("hole_diameter", "hole_d", "furo"), 10.0))
        margin = _pick_float(p, ("margin",), min(15.0, min(w, d) * 0.18))
        steps = [
            {"id": "solid.box", "params": {"length": w, "width": d, "height": h, "body_name": "ChapaBase"}},
        ]
        if hole_d > 0.0 and min(w, d) > hole_d * 2.5:
            steps.extend([
                {"id": "solid.hole", "params": {"position": [margin, margin, h], "diameter": hole_d}},
                {"id": "solid.hole", "params": {"position": [w - margin, margin, h], "diameter": hole_d}},
                {"id": "solid.hole", "params": {"position": [w - margin, d - margin, h], "diameter": hole_d}},
                {"id": "solid.hole", "params": {"position": [margin, d - margin, h], "diameter": hole_d}},
            ])
        if p.get("center_bore"):
            steps.append({"id": "solid.hole", "params": {"position": [w / 2.0, d / 2.0, h], "diameter": float(p["center_bore"])}})
        return f"chapa_{int(round(w))}x{int(round(d))}x{int(round(h))}", steps

    # ── 5) FLANGE CIRCULAR ──
    if t in ("flange", "flange_circular", "disco", "polia"):
        od = max(15.0, _pick_float(p, ("outer_diameter", "diameter", "od", "diametro", "d"), 120.0))
        bore = max(0.0, _pick_float(p, ("bore_diameter", "bore", "inner_diameter", "furo"), round(od * 0.28, 1)))
        h = max(2.0, _pick_float(p, ("height", "thickness", "espessura", "length", "h"), 14.0))
        pcd = _pick_float(p, ("pcd",), (od + max(bore, od * 0.25)) / 2.0)
        bolts = max(0, min(24, _pick_int(p, ("bolts", "holes", "furos"), 6)))
        bolt_d = max(2.0, _pick_float(p, ("bolt_diameter", "hole_diameter", "hole_d"), round(max(4.0, od * 0.075), 1)))
        steps = [
            {"id": "solid.cylinder", "params": {"diameter": od, "height": h, "body_name": "Flange"}},
        ]
        if bore > 0.0 and bore < od * 0.85:
            steps.append({"id": "solid.hole", "params": {"position": [0.0, 0.0, h], "diameter": bore}})
        for i in range(bolts):
            ang = 2.0 * math.pi * i / bolts
            bx = round((pcd / 2.0) * math.cos(ang), 4)
            by = round((pcd / 2.0) * math.sin(ang), 4)
            steps.append({"id": "solid.hole", "params": {"position": [bx, by, h], "diameter": bolt_d}})
        return f"flange_D{int(round(od))}_{bolts}f", steps

    # ── 6) CAIXA / ENCLOSURE (Shell) ──
    if t in ("enclosure", "box", "caixa", "painel", "gabinete", "case"):
        w = max(15.0, _pick_float(p, ("length", "w", "comprimento"), 120.0))
        d = max(15.0, _pick_float(p, ("width", "depth", "d", "largura", "profundidade"), 80.0))
        h = max(10.0, _pick_float(p, ("height", "h", "altura"), 45.0))
        wall = max(1.0, min(min(w, d, h) * 0.25, _pick_float(p, ("wall", "thickness", "espessura"), 3.0)))
        steps = [
            {"id": "solid.box", "params": {"length": w, "width": d, "height": h, "body_name": "Caixa"}},
            {"id": "solid.shell", "params": {"body": "Caixa", "faces": ["F1:+z"], "thickness": wall}},
        ]
        return f"caixa_{int(round(w))}x{int(round(d))}x{int(round(h))}", steps

    # ── 7) BUCHA / CILINDRO / TUBO ──
    if t in ("cylinder", "cylinder_bore", "bucha", "tubo", "anel"):
        od = max(4.0, _pick_float(p, ("outer_diameter", "diameter", "od", "diametro", "d"), 60.0))
        h = max(2.0, _pick_float(p, ("height", "length", "comprimento", "altura", "h"), 40.0))
        default_bore = 0.0 if t == "cylinder" else round(od * 0.35, 1)
        bore = max(0.0, _pick_float(p, ("bore_diameter", "bore", "inner_diameter", "id", "furo"), default_bore))
        body_nm = "Cilindro" if bore <= 0 else "Bucha"
        steps = [
            {"id": "solid.cylinder", "params": {"diameter": od, "height": h, "body_name": body_nm}},
        ]
        if bore > 0.0 and bore < od * 0.9:
            steps.append({"id": "solid.hole", "params": {"position": [0.0, 0.0, h], "diameter": bore}})
        prefix = "cilindro" if bore <= 0 else "bucha"
        return f"{prefix}_D{int(round(od))}x{int(round(h))}", steps

    # ── 8) SUPORTE EM L / BRACKET (furos nas DUAS abas: horizontal em Z + vertical em X!) ──
    if t in ("bracket", "suporte", "l_bracket", "cantoneira"):
        w = max(15.0, _pick_float(p, ("length", "width1", "w", "comprimento"), 90.0))
        d = max(15.0, _pick_float(p, ("width", "width2", "depth", "d", "largura"), 50.0))
        h = max(15.0, _pick_float(p, ("height", "h", "altura"), 60.0))
        th = max(1.0, _pick_float(p, ("thickness", "espessura", "th"), 8.0))
        hole_d = max(0.0, _pick_float(p, ("hole_diameter", "hole_d", "furo"), 6.0))
        bolts_req = _pick_int(p, ("bolts", "holes", "furos"), 4)
        steps = [
            {"id": "solid.box", "params": {"length": w, "width": d, "height": th, "body_name": "BaseL"}},
            {"id": "solid.box", "params": {"length": th, "width": d, "height": h, "body_name": "AbaVertical"}},
            {"id": "solid.combine", "params": {"target": "BaseL", "tools": ["AbaVertical"], "operation": "join"}},
        ]
        if hole_d > 0.0:
            y1 = round(max(hole_d * 1.4, d * 0.25), 2)
            y2 = round(min(d - hole_d * 1.4, d * 0.75), 2)
            # 2 vertical holes near end of horizontal flange (along -Z)
            if w > th + hole_d * 2.2:
                hx = round(w - min(15.0, (w - th) * 0.3), 2)
                if bolts_req == 1:
                    steps.append({"id": "solid.hole", "params": {"body": "BaseL", "position": [hx, round(d / 2.0, 2), th], "diameter": hole_d, "depth": th + 4.0, "direction": [0.0, 0.0, -1.0]}})
                else:
                    steps.append({"id": "solid.hole", "params": {"body": "BaseL", "position": [hx, y1, th], "diameter": hole_d, "depth": th + 4.0, "direction": [0.0, 0.0, -1.0]}})
                    steps.append({"id": "solid.hole", "params": {"body": "BaseL", "position": [hx, y2, th], "diameter": hole_d, "depth": th + 4.0, "direction": [0.0, 0.0, -1.0]}})
            # 2 horizontal holes near top end of vertical flange (along -X) when bolts_req >= 3 (default 4!)
            if bolts_req >= 3 and h > th + hole_d * 2.2:
                vz = round(h - min(15.0, (h - th) * 0.3), 2)
                steps.append({"id": "solid.hole", "params": {"body": "BaseL", "position": [th, y1, vz], "diameter": hole_d, "depth": th + 4.0, "direction": [-1.0, 0.0, 0.0]}})
                if bolts_req >= 4:
                    steps.append({"id": "solid.hole", "params": {"body": "BaseL", "position": [th, y2, vz], "diameter": hole_d, "depth": th + 4.0, "direction": [-1.0, 0.0, 0.0]}})
        return f"suporte_L_{int(round(w))}x{int(round(d))}x{int(round(h))}", steps

    w = max(5.0, _pick_float(p, ("length", "w", "comprimento"), 80.0))
    d = max(5.0, _pick_float(p, ("width", "depth", "d", "largura"), 60.0))
    h = max(2.0, _pick_float(p, ("height", "thickness", "h", "altura"), 20.0))
    return f"bloco_{int(round(w))}x{int(round(d))}x{int(round(h))}", [
        {"id": "solid.box", "params": {"length": w, "width": d, "height": h, "body_name": "Peca3D"}}
    ]


def build_skateboard_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript de um SKATE STREET COMPLETO (ref. popsicle SPIN: shape curvo 7 lâminas + lixa + trucks alumínio + buchas vermelhas + rodas pretas + rolamentos)."""
    p = params or {}
    deck_l = max(650.0, min(1150.0, _pick_float(p, ("length", "deck_length", "comprimento"), 800.0)))
    deck_w = max(175.0, min(260.0, _pick_float(p, ("width", "deck_width", "largura"), 208.0)))
    wheel_d = max(48.0, min(75.0, _pick_float(p, ("wheel_diameter", "outer_diameter"), 54.0)))
    deck_color = str(p.get("color") or "#12151C")
    slug = f"skate_street_{int(round(deck_l))}x{int(round(deck_w))}"
    body_code = (
        f'\nskateboardComplete({deck_l:.1f}, {deck_w:.1f}, 10.5, {wheel_d:.1f}, 32.0, 55.0, 20.5, '
        f'"{deck_color}", "#1C1F24", "#17191E", "#A4161A", "#CFD6DE", "Skate");\n'
        '"Skate street completo gerado com sucesso";\n'
    )
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_sculptural_dining_set_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript de MESA DE JANTAR ESCULTURAL (base curva NURBS + revestimento interno off-white + tampo chanfrado bicamada) + cadeiras estofadas com gomos verticais."""
    p = params or {}
    raw_chairs = p.get("chair_count", p.get("chairs", p.get("lugares", 6)))
    try:
        chair_count = max(0, min(14, int(round(float(raw_chairs)))))
    except Exception:
        chair_count = 6
    explicit_len = any(p.get(k) not in (None, "", 0) for k in ("length", "table_length", "comprimento"))
    explicit_wid = any(p.get(k) not in (None, "", 0) for k in ("width", "table_width", "largura"))
    if explicit_len:
        table_l = _pick_float(p, ("length", "table_length", "comprimento"), 1600.0)
    elif chair_count >= 10:
        table_l = 2600.0
    elif chair_count >= 8:
        table_l = 2200.0
    elif chair_count == 4:
        table_l = 1400.0
    else:
        table_l = 1600.0
    if explicit_wid:
        table_w = _pick_float(p, ("width", "table_width", "largura"), 900.0)
    elif chair_count >= 10:
        table_w = 1050.0
    elif chair_count >= 8:
        table_w = 1000.0
    elif chair_count == 4:
        table_w = 850.0
    else:
        table_w = 900.0
    table_l = max(1000.0, min(3200.0, table_l))
    table_w = max(700.0, min(1400.0, table_w))
    table_h = max(680.0, min(920.0, _pick_float(p, ("height", "table_height", "altura"), 778.0)))
    top_thick = max(28.0, min(70.0, _pick_float(p, ("top_thickness", "thickness", "espessura"), 44.0)))
    base_l = max(0.0, _pick_float(p, ("base_length", "base_l"), 0.0))
    base_w = max(0.0, _pick_float(p, ("base_width", "base_w"), 0.0))
    corner_r = max(5.0, min(120.0, _pick_float(p, ("corner_radius", "top_corner_r"), 45.0)))
    base_style = str(p.get("base_style") or "curva").strip().lower()
    if base_style not in ("curva", "curva_dupla", "trapezio"):
        base_style = "curva"
    try:
        rib_count = max(4, min(12, int(round(float(p.get("rib_count", p.get("gomos", 8)))))))
    except Exception:
        rib_count = 8
    pull_out = max(60.0, min(400.0, _pick_float(p, ("chair_pull_out",), 125.0)))
    wood_color = str(p.get("wood_color") or "#B47036")
    top_mdf_color = str(p.get("top_color") or p.get("top_mdf_color") or "#DBD4C9")
    glass_color = str(p.get("glass_color") or "#F0ECE4")
    inlay_color = str(p.get("inlay_color") or "#ECE7DF")
    fabric_color = str(p.get("fabric_color") or "#DDD4C7")
    slug = f"mesa_escultural_{int(round(table_l))}x{int(round(table_w))}_{chair_count}cad"
    body_code = (
        f'\nsculpturalDiningSet({table_l:.1f}, {table_w:.1f}, {table_h:.1f}, {top_thick:.1f}, {chair_count}, '
        f'{base_l:.1f}, {base_w:.1f}, {corner_r:.1f}, "{base_style}", {rib_count}, {pull_out:.1f}, '
        f'"{wood_color}", "{top_mdf_color}", "{glass_color}", "{inlay_color}", "{fabric_color}", "Mesa");\n'
        '"Mesa escultural com cadeiras estofadas gerada com sucesso";\n'
    )
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_upholstered_chair_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript de CADEIRA ESTOFADA COM GOMOS VERTICAIS (4 pés cônicos via loft + encosto NURBS + puxador maciço)."""
    p = params or {}
    seat_w = max(360.0, min(560.0, _pick_float(p, ("seat_width", "width", "largura"), 415.0)))
    seat_d = max(360.0, min(520.0, _pick_float(p, ("seat_depth", "depth", "profundidade"), 410.0)))
    seat_h = max(420.0, min(540.0, _pick_float(p, ("seat_height",), 490.0)))
    chair_h = max(820.0, min(1150.0, _pick_float(p, ("height", "chair_height", "altura"), 1010.0)))
    back_w = max(360.0, min(560.0, _pick_float(p, ("back_width",), 420.0)))
    chair_d = max(480.0, min(680.0, _pick_float(p, ("chair_depth",), 585.0)))
    try:
        rib_count = max(4, min(12, int(round(float(p.get("rib_count", p.get("gomos", 8)))))))
    except Exception:
        rib_count = 8
    recline = max(2.0, min(16.0, _pick_float(p, ("recline_deg",), 7.5)))
    has_handle = bool(p.get("has_wood_handle", True))
    wood_color = str(p.get("wood_color") or "#B47036")
    fabric_color = str(p.get("fabric_color") or "#DDD4C7")
    slug = f"cadeira_estofada_{rib_count}gomos"
    body_code = (
        f'\nupholsteredFlutedChair(0, 0, 0, {seat_w:.1f}, {seat_d:.1f}, {seat_h:.1f}, {chair_h:.1f}, '
        f'{back_w:.1f}, {chair_d:.1f}, {rib_count}, {recline:.1f}, {"true" if has_handle else "false"}, '
        f'"{wood_color}", "{fabric_color}", "Cad_1", "Grupo_Cadeira_1");\n'
        '"Cadeira estofada com gomos verticais gerada com sucesso";\n'
    )
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def _norm_steel_dim(val: float, max_m: float = 120.0) -> float:
    return val * 1000.0 if 0 < val <= max_m else val


def build_steel_warehouse_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript multi-módulo (Chapa Metálica + Frame/Soldagem + Sólidos) de GALPÃO METÁLICO paramétrico."""
    p = params or {}
    span = _norm_steel_dim(_pick_float(p, ("span", "span_x", "vao", "width", "largura"), 18000.0), 120.0)
    length = _norm_steel_dim(_pick_float(p, ("length", "length_y", "comprimento"), 25000.0), 200.0)
    eave_h = _norm_steel_dim(_pick_float(p, ("eave_height", "eave_h", "pe_direito", "height", "altura"), 6500.0), 30.0)
    span = max(6000.0, min(40000.0, span))
    length = max(8000.0, min(80000.0, length))
    eave_h = max(3500.0, min(15000.0, eave_h))
    try:
        bay_count = max(0, min(12, int(round(float(p.get("bay_count", 0) or 0)))))
    except Exception:
        bay_count = 0
    try:
        naves = max(1, min(3, int(round(float(p.get("naves", 1) or 1)))))
    except Exception:
        naves = 1
    truss_style = str(p.get("truss_style") or "tesoura_quebrada").strip().lower()
    h_eave = max(150.0, min(1800.0, _pick_float(p, ("h_eave",), 500.0)))
    rise_h = max(0.0, min(6000.0, _pick_float(p, ("rise_h",), 0.0)))
    col_w = max(250.0, min(900.0, _pick_float(p, ("col_width", "col_w"), 500.0)))
    inc_found = bool(p.get("include_foundations", True))
    inc_gutters = bool(p.get("include_gutters", True))
    inc_bracing = bool(p.get("include_bracing", True))
    gable_flat = bool(p.get("gable_flat_truss", False))
    color_mode = str(p.get("color_mode") or "engenharia").strip().lower()
    slug = f"galpao_metalico_{int(round(span * naves / 1000))}x{int(round(length / 1000))}m"
    body_code = (
        f'\nsteelWarehouse({span:.1f}, {length:.1f}, {eave_h:.1f}, {bay_count}, {naves}, '
        f'"{truss_style}", {h_eave:.1f}, {rise_h:.1f}, {col_w:.1f}, '
        f'{"true" if inc_found else "false"}, {"true" if inc_gutters else "false"}, '
        f'{"true" if inc_bracing else "false"}, {"true" if gable_flat else "false"}, '
        f'"{color_mode}", "Galpao");\n'
        '"Galpao metalico multi-modulo gerado com sucesso";\n'
    )
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_steel_truss_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript de TESOURA / TRELIÇA METÁLICA (9 topologias paramétricas)."""
    p = params or {}
    span = _norm_steel_dim(_pick_float(p, ("span", "span_x", "vao", "length", "comprimento"), 12000.0), 80.0)
    span = max(3000.0, min(36000.0, span))
    truss_style = str(p.get("truss_style") or "tesoura_quebrada").strip().lower()
    h_eave = max(150.0, min(1800.0, _pick_float(p, ("h_eave",), 500.0)))
    rise_h = max(0.0, min(6000.0, _pick_float(p, ("rise_h",), 0.0)))
    color_mode = str(p.get("color_mode") or "engenharia").strip().lower()
    panels = max(4, min(14, int(round(span / 2250))))
    slug = f"trelica_{truss_style}_{int(round(span / 1000))}m"
    body_code = (
        f'\nconst _tr = steelTruss(0, 0, {span:.1f}, 0, {h_eave:.1f}, {rise_h:.1f}, "{truss_style}", '
        f'{panels}, 100, 90, 58, 70, "{color_mode}", "Tes_1");\n'
        'groupBodies("Grupo_Tesoura", _tr.bodies);\n'
        'try { cmd("browser.visibility", { visible: false, folder: "sketches" }); } catch (_e) {}\n'
        '"Trelica metalica gerada com sucesso";\n'
    )
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_lattice_column_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript de PILAR METÁLICO TRELIÇADO com chapa de base."""
    p = params or {}
    h = _norm_steel_dim(_pick_float(p, ("height", "altura", "length", "comprimento"), 7500.0), 30.0)
    h = max(2500.0, min(15000.0, h))
    col_w = max(250.0, min(900.0, _pick_float(p, ("col_width", "col_w", "width", "largura"), 500.0)))
    color_mode = str(p.get("color_mode") or "engenharia").strip().lower()
    slug = f"pilar_trelicado_{int(round(h / 1000))}m"
    body_code = (
        f'\nconst _pc = steelLatticeColumn(0, 0, 22, {h:.1f}, {col_w:.1f}, 90, 100, 76, 630, "{color_mode}", "Pilar_1");\n'
        'groupBodies("Grupo_Pilar", _pc);\n'
        'try { cmd("browser.visibility", { visible: false, folder: "sketches" }); } catch (_e) {}\n'
        '"Pilar metalico trelicado gerado com sucesso";\n'
    )
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_classic_offroad_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript multi-módulo (Superfície Classe-A + Chapa Metálica + Frame + Sólidos) de 4x4 clássico (Scout 800A Moab)."""
    p = params or {}
    car_l = max(3400.0, min(4900.0, _pick_float(p, ("length", "car_length", "comprimento"), 3920.0)))
    car_w = max(1550.0, min(2000.0, _pick_float(p, ("width", "car_width", "largura"), 1740.0)))
    wb = max(2100.0, min(3100.0, _pick_float(p, ("wheelbase", "entre_eixos"), 2440.0)))
    tire_d = max(660.0, min(960.0, _pick_float(p, ("tire_diameter", "pneu"), 780.0)))
    lift = max(-40.0, min(180.0, _pick_float(p, ("lift_mm", "lift"), 0.0)))
    roof_style = str(p.get("roof_style") or "aberto").strip().lower()
    if roof_style not in ("aberto", "santo_antonio", "capota_rigida"):
        roof_style = "aberto"
    body_color = str(p.get("body_color") or p.get("color") or "#0E95A8")
    interior_color = str(p.get("interior_color") or "#6B3E26")
    trim_color = str(p.get("trim_color") or "#1A1E24")
    chrome_color = str(p.get("chrome_color") or "#DCE3EC")
    slug = f"scout_4x4_{roof_style}_{int(round(car_l))}x{int(round(car_w))}"
    body_code = (
        f'\nclassicOffroad4x4({car_l:.1f}, {car_w:.1f}, {wb:.1f}, {tire_d:.1f}, {lift:.1f}, '
        f'"{roof_style}", "{body_color}", "{interior_color}", "{trim_color}", "{chrome_color}", "Scout");\n'
        '"4x4 classico com superficies Classe-A gerado com sucesso";\n'
    )
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_gaming_pc_case_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript multi-módulo (Chapa Metálica real + Vidro Temperado transparente + Sweep AIO + Hardware ATX/GPU) de Gabinete Gamer Aquário."""
    p = params or {}
    case_style = str(p.get("case_style") or p.get("style") or "aquario").strip().lower()
    if case_style not in ("aquario", "mini_cubo", "torre_atx"):
        case_style = "aquario"
    def_l, def_w, def_h = (357.0, 275.0, 360.0) if case_style == "mini_cubo" else (465.0, 295.0, 535.0)
    def_rad = 240 if case_style == "mini_cubo" else 360
    def_fans = 6 if case_style == "mini_cubo" else 10
    case_l = max(330.0, min(620.0, _pick_float(p, ("length", "case_length", "comprimento", "depth"), def_l)))
    case_w = max(230.0, min(360.0, _pick_float(p, ("width", "case_width", "largura"), def_w)))
    case_h = max(340.0, min(650.0, _pick_float(p, ("height", "case_height", "altura"), def_h)))
    include_hw = bool(p.get("include_hardware", True))
    fan_count = max(0, min(10, _pick_int(p, ("fan_count", "fans", "ventoinhas"), def_fans)))
    radiator_size = int(round(_pick_float(p, ("radiator_size", "radiador"), float(def_rad))))
    if radiator_size not in (0, 240, 360):
        radiator_size = 240 if radiator_size >= 180 and radiator_size < 300 else (360 if radiator_size >= 300 else 0)
    glass_opacity = max(0.08, min(0.85, _pick_float(p, ("glass_opacity", "opacity"), 0.16)))
    exploded_gap = max(0.0, min(260.0, _pick_float(p, ("exploded_gap", "explodido"), 0.0)))
    body_color = str(p.get("body_color") or p.get("color") or ("#ECEEF2" if case_style == "mini_cubo" else "#171A21"))
    accent_color = str(p.get("accent_color") or "#00E5FF")
    rgb_color = str(p.get("rgb_color") or accent_color)
    interior_color = str(p.get("interior_color") or ("#DFE4EC" if case_style == "mini_cubo" else "#1D212A"))
    slug = f"gabinete_gamer_{case_style}_{int(round(case_l))}x{int(round(case_w))}x{int(round(case_h))}"
    if exploded_gap > 1.0:
        slug += "_explodido"
    if not include_hw:
        slug += "_chassi"
    body_code = (
        f'\ngamingPcCase({case_l:.1f}, {case_w:.1f}, {case_h:.1f}, "{case_style}", '
        f'{"true" if include_hw else "false"}, {fan_count}, {radiator_size}, '
        f'{glass_opacity:.2f}, {exploded_gap:.1f}, "{body_color}", "{accent_color}", '
        f'"{rgb_color}", "{interior_color}", "Case");\n'
        '"Gabinete gamer multi-modulo gerado com sucesso";\n'
    )
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_aircraft_galley_script(params: dict | None = None) -> tuple[str, str]:
    """Gera script TypeScript multi-módulo ATA-25 de GALLEY AERONÁUTICA (árvore aninhada + 9 parâmetros + 2..5 trolleys + 2..4 cafeteiras + 0..2 fornos)."""
    p = params or {}
    trolley_count = max(2, min(5, _pick_int(p, ("trolley_count", "trolleys", "trolleis"), 4)))
    coffee_count = max(2, min(4, _pick_int(p, ("coffee_maker_count", "coffee_makers", "cafeteiras"), 3)))
    oven_count = max(0, min(2, _pick_int(p, ("oven_count", "ovens", "fornos"), 1)))
    galley_style = str(p.get("galley_style") or p.get("style") or "reto").strip().lower()
    if galley_style not in ("reto", "fuselagem_curva", "aberto_manutencao"):
        galley_style = "reto"
    include_sink = bool(p.get("include_sink", True))
    default_pull = 0 if galley_style in ("fuselagem_curva", "aberto_manutencao") else trolley_count
    pull_out = max(0, min(trolley_count, _pick_int(p, ("pull_out_trolley",), default_pull)))
    open_door = bool(p.get("open_door", galley_style != "fuselagem_curva"))
    galley_d = max(780.0, min(980.0, _pick_float(p, ("depth", "galley_depth", "profundidade"), 860.0)))
    galley_h = max(1980.0, min(2200.0, _pick_float(p, ("height", "galley_height", "altura"), 2080.0)))
    panel_color = str(p.get("panel_color") or p.get("color") or "#D69A24")
    frame_color = str(p.get("frame_color") or "#D8DEE6")
    deck_color = str(p.get("deck_color") or "#B8C2CC")
    latch_color = str(p.get("latch_color") or "#D62828")
    slug = f"galley_ata25_{trolley_count}t_{coffee_count}c_{oven_count}f"
    if galley_style != "reto":
        slug += f"_{galley_style}"
    body_code = (
        f'\naircraftGalley({trolley_count}, {coffee_count}, {oven_count}, "{galley_style}", '
        f'{"true" if include_sink else "false"}, {pull_out}, {"true" if open_door else "false"}, '
        f'{galley_d:.1f}, {galley_h:.1f}, "{panel_color}", "{frame_color}", '
        f'"{deck_color}", "{latch_color}", "Galley");\n'
        '"Galley aeronautica ATA-25 parametrica gerada com sucesso";\n'
    )
    return slug, SOLIDCRAFT_TS_TOOLKIT + "\n" + body_code


def build_and_export(
    template: str,
    params: dict | None = None,
    project_name: str | None = None,
    export_formats: list[str] | None = None,
    also_copy_to_cadcraft: bool = False,
    force_headless: bool = False,
    keep_existing: bool = False,
    original_prompt: str = "",
) -> dict:
    clean_params = dict(params or {})
    t_low = (template or "plate_holes").strip().lower()

    if t_low in ("aircraft_galley", "galley", "galley_aviao", "bordkueche", "cozinha_aviao", "galley_aeronave"):
        slug_def, ts_src = build_aircraft_galley_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="aircraft_galley",
            saved_params=clean_params,
            check_interference=False,
            deltas=False,
        )

    if t_low in ("gaming_case", "gabinete_gamer", "gabinete_pc", "pc_case", "gabinete_aquario", "aquario_pc"):
        slug_def, ts_src = build_gaming_pc_case_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="gaming_case",
            saved_params=clean_params,
            check_interference=True,
        )

    if t_low in ("offroad_4x4", "scout", "jipe", "jeep", "carro_offroad", "suv_classico", "carro_superficie"):
        slug_def, ts_src = build_classic_offroad_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="offroad_4x4",
            saved_params=clean_params,
            check_interference=True,
        )

    if t_low in ("warehouse", "galpao", "galpao_metalico", "steel_warehouse", "barracao", "hangar"):
        slug_def, ts_src = build_steel_warehouse_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="warehouse",
            saved_params=clean_params,
            check_interference=True,
        )

    if t_low in ("truss", "tesoura", "trelica", "steel_truss", "oitao"):
        slug_def, ts_src = build_steel_truss_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="truss",
            saved_params=clean_params,
            check_interference=True,
        )

    if t_low in ("lattice_column", "pilar_trelicado", "pilar_metalico"):
        slug_def, ts_src = build_lattice_column_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="lattice_column",
            saved_params=clean_params,
            check_interference=True,
        )

    if t_low in ("dining_set", "mesa_escultural", "mesa_jantar", "sculptural_dining_set", "sculptural_table"):
        slug_def, ts_src = build_sculptural_dining_set_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="dining_set",
            saved_params=clean_params,
            check_interference=True,
        )

    if t_low in ("dining_chair", "cadeira_estofada", "cadeira_gomos", "upholstered_chair"):
        slug_def, ts_src = build_upholstered_chair_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="dining_chair",
            saved_params=clean_params,
            check_interference=True,
        )

    if t_low in ("skateboard", "skate", "longboard"):
        slug_def, ts_src = build_skateboard_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="skateboard",
            saved_params=clean_params,
            check_interference=True,
        )

    # Complex multi-part assemblies route directly through run_script_and_export!
    if t_low in ("bicycle", "bicicleta", "bike"):
        slug_def, ts_src = build_bicycle_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="bicycle",
            saved_params=clean_params,
        )
    if t_low in ("wheel", "roda", "roda_bicicleta", "spoked_wheel"):
        slug_def, ts_src = build_wheel_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="wheel",
            saved_params=clean_params,
        )
    if t_low in ("drone", "quadcopter", "quadricoptero"):
        slug_def, ts_src = build_drone_script(clean_params)
        return run_script_and_export(
            source_code=ts_src,
            project_name=project_name or slug_def,
            export_formats=export_formats,
            also_copy_to_cadcraft=also_copy_to_cadcraft,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=original_prompt,
            template_label="drone",
            saved_params=clean_params,
        )

    default_name, steps = build_template_steps(template, clean_params)
    slug = safe_slug(project_name or default_name)
    fmts = export_formats or ["step", "stl"]
    live_active = (not force_headless) and (detect_live_port() is not None)

    sc_path = SOLIDCRAFT_PROJECTS / f"{slug}.sc"
    calls: list[tuple[str, dict]] = []
    if live_active and not keep_existing:
        calls.append(("call_command", {"id": "file.new", "params": {"name": slug}}))
    calls.extend([
        ("batch", {"commands": steps, "report": True}),
        ("measure", {"summary": True}),
    ])
    calls.append(("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}}))
    if live_active:
        calls.append(("call_command", {"id": "view.home", "params": {}}))
    calls.append(("call_command", {"id": "file.save", "params": {"path": str(sc_path)}}))

    exported_paths: dict[str, Path] = {"sc": sc_path}
    for fmt in fmts:
        ext = fmt.lower().lstrip(".")
        out_p = SOLIDCRAFT_PROJECTS / f"{slug}.{ext}"
        exported_paths[ext] = out_p
        calls.append(("call_command", {"id": "file.export", "params": {"path": str(out_p)}}))

    results = run_mcp(calls, force_headless=force_headless)

    batch_res = next((r for r in results if r["tool"] == "batch"), None)
    measure_res_obj = next((r for r in results if r["tool"] == "measure"), None)

    if batch_res and batch_res["is_error"]:
        core_steps = [s for s in steps if s["id"] not in ("solid.chamfer", "solid.fillet", "solid.shell")]
        if len(core_steps) < len(steps) and core_steps:
            retry_calls: list[tuple[str, dict]] = []
            if live_active and not keep_existing:
                retry_calls.append(("call_command", {"id": "file.new", "params": {"name": slug}}))
            retry_calls.extend([
                ("batch", {"commands": core_steps, "report": True}),
                ("measure", {"summary": True}),
            ])
            retry_calls.append(("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}}))
            if live_active:
                retry_calls.append(("call_command", {"id": "view.home", "params": {}}))
            retry_calls.append(("call_command", {"id": "file.save", "params": {"path": str(sc_path)}}))
            for ext, out_p in exported_paths.items():
                if ext != "sc":
                    retry_calls.append(("call_command", {"id": "file.export", "params": {"path": str(out_p)}}))
            results = run_mcp(retry_calls, force_headless=force_headless)
            batch_res = next((r for r in results if r["tool"] == "batch"), None)
            measure_res_obj = next((r for r in results if r["tool"] == "measure"), None)

    files_ok = {}
    for ext, p in exported_paths.items():
        if p.is_file():
            files_ok[ext] = {"path": str(p), "bytes": p.stat().st_size}
            if also_copy_to_cadcraft and ext in ("step", "stl", "dxf"):
                shutil.copy2(p, CADCRAFT_PROJECTS / p.name)

    measure_res = measure_res_obj["json"] if (measure_res_obj and measure_res_obj.get("json")) else {}
    ok = bool(files_ok.get("sc")) and not (batch_res and batch_res.get("is_error"))
    if ok:
        save_last_state({
            "slug": slug,
            "template": template,
            "params": clean_params,
            "prompt": original_prompt,
            "files": files_ok,
        })

    return {
        "ok": ok,
        "slug": slug,
        "template": template,
        "params": clean_params,
        "live_mode": live_active,
        "measure": measure_res,
        "files": files_ok,
        "raw_batch": (batch_res["text"][:600] if batch_res else ""),
    }


def _extract_script_error(script_res: dict | None) -> str:
    if not script_res:
        return "Sem resposta do run_script"
    if script_res.get("is_error"):
        return script_res.get("text", "Erro desconhecido no run_script")[:900]
    j = script_res.get("json")
    if isinstance(j, dict) and j.get("error"):
        err = j["error"]
        if isinstance(err, dict):
            msg = f"{err.get('type', 'Error')}: {err.get('message', '')}"
            if err.get("line"):
                msg += f" (linha {err['line']}: {err.get('source_line', '')})"
            return msg[:900]
        return str(err)[:900]
    return ""


def _parse_interference_result(inter_res: dict | None) -> dict[str, Any]:
    """Extrai de forma defensiva contagem e pares colidindo de inspect.interference."""
    if not inter_res:
        return {"checked": False, "count": 0, "pairs": [], "raw": ""}
    raw_txt = str(inter_res.get("text") or "")[:500]
    if inter_res.get("is_error"):
        return {"checked": False, "count": 0, "pairs": [], "raw": raw_txt}

    payload = inter_res.get("json")
    if payload is None and raw_txt.strip().startswith(("{", "[")):
        try:
            payload = json.loads(inter_res.get("text") or "")
        except Exception:
            payload = None

    items: list[Any] = []
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        for key in ("interferences", "pairs", "clashes", "results"):
            val = payload.get(key)
            if isinstance(val, list):
                items = val
                break
        if not items and isinstance(payload.get("count"), int) and payload["count"] == 0:
            return {"checked": True, "count": 0, "pairs": [], "raw": raw_txt}

    pairs: list[str] = []
    for it in items:
        if isinstance(it, dict):
            # Ignore entries explicitly marked as intended/touching without overlap volume
            intent = str(it.get("intent") or "").lower()
            if intent.startswith("intended"):
                continue
            a = str(it.get("a") or it.get("body_a") or it.get("first") or it.get("body1") or "").strip()
            b = str(it.get("b") or it.get("body_b") or it.get("second") or it.get("body2") or "").strip()
            if not a and isinstance(it.get("bodies"), list) and len(it["bodies"]) >= 2:
                a, b = str(it["bodies"][0]), str(it["bodies"][1])
            vol = it.get("volume_mm3") if "volume_mm3" in it else it.get("volume")
            if a or b:
                lbl = f"{a} ↔ {b}"
                if isinstance(vol, (int, float)):
                    lbl += f" (vol={vol:.1f} mm³)"
                pairs.append(lbl)
            else:
                pairs.append(str(it)[:120])
        elif isinstance(it, (list, tuple)) and len(it) >= 2:
            pairs.append(f"{it[0]} ↔ {it[1]}")
        elif it:
            pairs.append(str(it)[:120])

    count = len(pairs)
    if isinstance(payload, dict) and isinstance(payload.get("count"), int) and count == 0:
        count = max(0, int(payload["count"]))
    return {"checked": True, "count": count, "pairs": pairs[:12], "raw": raw_txt}


LIVE_STAGE_PATH = Path(__file__).resolve().parent.parent / "config" / "solidcraft_live_stage.json"
_STAGE_MARKER_RE = re.compile(
    r"^\s*//\s*(?:@etapa|@stage|===+\s*etapa|---\s*etapa|etapa\s+\d+\s*[:\-])\s*(.*)$",
    re.IGNORECASE,
)


def _write_live_stage_sidecar(
    *,
    stage: str,
    title: str,
    step_idx: int,
    total_steps: int,
    body_count: int = 0,
) -> None:
    try:
        LIVE_STAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "stage": str(stage),
            "title": str(title),
            "step_idx": int(step_idx),
            "total_steps": int(total_steps),
            "body_count": int(body_count),
            "ts_epoch": time.time(),
        }
        tmp = LIVE_STAGE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(LIVE_STAGE_PATH)
    except Exception:
        pass


def _split_script_stages(user_code: str) -> tuple[str, list[tuple[str, str]]]:
    """Splits a TS script on `// @etapa ...` / `// @stage ...` comments into (header, [(title, code), ...])."""
    lines = (user_code or "").splitlines()
    header_lines: list[str] = []
    stages: list[tuple[str, list[str]]] = []
    cur_title: str | None = None
    cur_lines: list[str] = []
    for ln in lines:
        m = _STAGE_MARKER_RE.match(ln)
        if m:
            if cur_title is not None:
                stages.append((cur_title, cur_lines))
            raw_t = (m.group(1) or "").strip()
            clean_t = re.sub(r"^\d+\s*[:\-–—]\s*", "", raw_t).strip()
            clean_t = re.sub(r"\s*[=\-]{2,}\s*$", "", clean_t).strip()
            cur_title = clean_t or f"Parte {len(stages) + 1}"
            cur_lines = []
        elif cur_title is None:
            header_lines.append(ln)
        else:
            cur_lines.append(ln)
    if cur_title is not None:
        stages.append((cur_title, cur_lines))
    non_empty = [(t, "\n".join(ls).strip()) for t, ls in stages if "\n".join(ls).strip()]
    if len(non_empty) < 2:
        return "", []
    return "\n".join(header_lines).strip(), non_empty


def _inject_live_frames_at_stages(user_code: str) -> str:
    """Injects `liveFrame(true);` right after each stage marker for single-script fallback."""
    out: list[str] = []
    for ln in (user_code or "").splitlines():
        out.append(ln)
        if _STAGE_MARKER_RE.match(ln):
            out.append("liveFrame(true);")
    return "\n".join(out)


def _translate_line_from_offset(err_txt: str, offset: int) -> int | None:
    if not offset or not err_txt:
        return None
    m_ln = re.search(r":(\d+):\d+", err_txt) or re.search(r"\bline\s+(\d+)\b", err_txt, re.I)
    if not m_ln:
        return None
    raw_ln = int(m_ln.group(1))
    return (raw_ln - offset) if raw_ln > offset else raw_ln


def run_script_staged_live(
    *,
    toolkit: str,
    header: str,
    stages: list[tuple[str, str]],
    full_user_code: str,
    slug: str,
    fmts: list[str],
    also_copy_to_cadcraft: bool,
    force_headless: bool,
    keep_existing: bool,
    original_prompt: str,
    template_label: str,
    saved_params: dict | None,
    check_interference: bool,
    deltas: bool,
    stage_pause_s: float,
    live_active: bool,
) -> dict[str, Any]:
    """Runs multi-stage TS script in ONE persistent MCP session, framing the live viewport after each stage."""
    sc_path = SOLIDCRAFT_PROJECTS / f"{slug}.sc"
    exported_paths: dict[str, Path] = {"sc": sc_path}
    for fmt in fmts:
        ext = fmt.lower().lstrip(".")
        exported_paths[ext] = SOLIDCRAFT_PROJECTS / f"{slug}.{ext}"

    total_n = len(stages)
    stages_executed: list[dict[str, Any]] = []
    stage_fallback = ""
    failed_stage = ""
    err_msg = ""
    last_script_res: dict[str, Any] = {}
    measure_res: dict[str, Any] = {}
    inter_res_obj: dict[str, Any] | None = None
    user_code_line: int | None = None
    auto_frame_stmt = f"_SC_LIVE_AUTO_FRAME = {'true' if live_active else 'false'};"
    tk_prefix = (toolkit + "\n\n") if toolkit else ""

    with _StdioMcpSession(force_headless=force_headless) as sess:
        if live_active and not keep_existing:
            sess.call_tool("call_command", {"id": "file.new", "params": {"name": slug}}, timeout=30.0)
            try:
                sess.call_tool("call_command", {"id": "view.home", "params": {}}, timeout=10.0)
            except Exception:
                pass

        for idx, (title, stage_code) in enumerate(stages, start=1):
            label = f"Etapa {idx}/{total_n}: {title}"
            if live_active:
                _write_live_stage_sidecar(stage=f"{label}...", title=title, step_idx=idx, total_steps=total_n, body_count=0)
            parts = []
            header_offset = 0
            if tk_prefix:
                parts.append(tk_prefix)
                parts.append(auto_frame_stmt)
                header_offset = tk_prefix.count("\n") + 1
            if header:
                parts.append(header)
                header_offset += header.count("\n") + 1
            parts.append(stage_code)
            src = "\n".join(parts)
            s_args: dict[str, Any] = {"source": src}
            if not deltas:
                s_args["deltas"] = False
            s_res = sess.call_tool("run_script", s_args, timeout=150.0)
            last_script_res = s_res
            s_err = _extract_script_error(s_res)
            if s_err:
                # Bulletproof cross-stage ReferenceError recovery on the same MCP session
                if idx >= 2 and "ReferenceError" in s_err:
                    stage_fallback = "single_with_live_frames"
                    if not keep_existing:
                        sess.call_tool("call_command", {"id": "file.new", "params": {"name": slug}}, timeout=30.0)
                    else:
                        # Cannot safely wipe existing bodies; report clear cross-stage variable hint
                        err_msg = s_err
                        failed_stage = label
                        user_code_line = _translate_line_from_offset(s_err, header_offset)
                        break
                    fb_code = _inject_live_frames_at_stages(full_user_code) if tk_prefix else full_user_code
                    fb_prefix = (tk_prefix + auto_frame_stmt + "\n") if tk_prefix else ""
                    fb_args: dict[str, Any] = {"source": fb_prefix + fb_code}
                    if not deltas:
                        fb_args["deltas"] = False
                    fb_res = sess.call_tool("run_script", fb_args, timeout=150.0)
                    last_script_res = fb_res
                    fb_err = _extract_script_error(fb_res)
                    if fb_err:
                        err_msg = fb_err
                        failed_stage = f"{label} (fallback)"
                        user_code_line = _translate_line_from_offset(fb_err, fb_prefix.count("\n"))
                    else:
                        stages_executed.append({"idx": 1, "total": 1, "title": "Fallback único com liveFrame", "body_count": 0})
                    break
                err_msg = s_err
                failed_stage = label
                user_code_line = _translate_line_from_offset(s_err, header_offset)
                break

            body_count = 0
            if live_active:
                try:
                    sess.call_tool("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}}, timeout=15.0)
                except Exception:
                    pass
                try:
                    sess.call_tool("call_command", {"id": "view.home", "params": {}}, timeout=15.0)
                except Exception:
                    pass
                try:
                    m_step = sess.call_tool("measure", {"summary": True}, timeout=20.0)
                    m_json = m_step.get("json") or {}
                    body_count = len(m_json.get("bodies") or [])
                except Exception:
                    body_count = 0
                _write_live_stage_sidecar(
                    stage=f"{label} ({body_count} sólidos)",
                    title=title,
                    step_idx=idx,
                    total_steps=total_n,
                    body_count=body_count,
                )
            stages_executed.append({"idx": idx, "total": total_n, "title": title, "body_count": body_count})
            if stage_pause_s > 0 and idx < total_n:
                time.sleep(stage_pause_s)

        if not err_msg:
            m_obj = sess.call_tool("measure", {"summary": True}, timeout=30.0)
            measure_res = m_obj["json"] if (m_obj and m_obj.get("json")) else {}
            try:
                sess.call_tool("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}}, timeout=15.0)
            except Exception:
                pass
            if live_active:
                try:
                    sess.call_tool("call_command", {"id": "view.home", "params": {}}, timeout=15.0)
                except Exception:
                    pass
            if check_interference:
                inter_res_obj = sess.call_tool("call_command", {"id": "inspect.interference", "params": {"budget_s": 8}}, timeout=30.0)
            sess.call_tool("call_command", {"id": "file.save", "params": {"path": str(sc_path)}}, timeout=45.0)
            for ext, out_p in exported_paths.items():
                if ext == "sc":
                    continue
                sess.call_tool("call_command", {"id": "file.export", "params": {"path": str(out_p)}}, timeout=60.0)

    interference_info = (
        _parse_interference_result(inter_res_obj)
        if check_interference
        else {"checked": False, "count": 0, "pairs": [], "raw": ""}
    )
    bodies = measure_res.get("bodies") or []
    if not err_msg and not bodies:
        err_msg = "Script executou mas não gerou nenhum sólido 3D na cena."
    elif not err_msg and stages_executed and not stage_fallback:
        stages_executed[-1]["body_count"] = len(bodies)

    files_ok: dict[str, Any] = {}
    if not err_msg:
        for ext, p in exported_paths.items():
            if p.is_file():
                files_ok[ext] = {"path": str(p), "bytes": p.stat().st_size}
                if also_copy_to_cadcraft and ext in ("step", "stl", "dxf"):
                    shutil.copy2(p, CADCRAFT_PROJECTS / p.name)

    ok = (not err_msg) and bool(files_ok.get("sc")) and len(bodies) > 0
    if ok:
        save_last_state({
            "slug": slug,
            "template": template_label,
            "params": dict(saved_params or {}),
            "prompt": original_prompt,
            "script_code": full_user_code,
            "files": files_ok,
        })
        if live_active:
            _write_live_stage_sidecar(
                stage=f"Etapa {total_n}/{total_n}: Finalizado ({len(bodies)} sólidos)",
                title="Finalizado",
                step_idx=total_n,
                total_steps=total_n,
                body_count=len(bodies),
            )

    return {
        "ok": ok,
        "slug": slug,
        "template": template_label,
        "live_mode": live_active,
        "measure": measure_res,
        "interference": interference_info,
        "files": files_ok,
        "error": err_msg,
        "user_code_line": user_code_line,
        "failed_stage": failed_stage,
        "stages_executed": stages_executed,
        "stage_fallback": stage_fallback,
        "raw_script": (last_script_res.get("text", "")[:800] if last_script_res else ""),
    }


def run_script_and_export(
    source_code: str,
    project_name: str = "script_solidcraft",
    export_formats: list[str] | None = None,
    also_copy_to_cadcraft: bool = True,
    force_headless: bool = False,
    keep_existing: bool = False,
    original_prompt: str = "",
    template_label: str = "script",
    saved_params: dict | None = None,
    check_interference: bool = True,
    deltas: bool = True,
    live_stages: bool = True,
    stage_pause_s: float = 0.85,
    prepend_toolkit: bool = False,
) -> dict:
    """Executa código TypeScript paramétrico no SolidCraft MCP (com estágios ao vivo se houver `// @etapa`), checa interferências e exporta."""
    slug = safe_slug(project_name, "script_solidcraft")
    fmts = export_formats or ["step", "stl"]
    live_active = (not force_headless) and (detect_live_port() is not None)
    sc_path = SOLIDCRAFT_PROJECTS / f"{slug}.sc"

    toolkit = ""
    user_code = source_code
    if prepend_toolkit and "function boxAt(" not in source_code:
        toolkit = SOLIDCRAFT_TS_TOOLKIT
    elif source_code.startswith(SOLIDCRAFT_TS_TOOLKIT):
        toolkit = SOLIDCRAFT_TS_TOOLKIT
        user_code = source_code[len(SOLIDCRAFT_TS_TOOLKIT):].lstrip("\r\n")

    if live_stages:
        header, stages = _split_script_stages(user_code)
        if len(stages) >= 2:
            return run_script_staged_live(
                toolkit=toolkit,
                header=header,
                stages=stages,
                full_user_code=user_code,
                slug=slug,
                fmts=fmts,
                also_copy_to_cadcraft=also_copy_to_cadcraft,
                force_headless=force_headless,
                keep_existing=keep_existing,
                original_prompt=original_prompt,
                template_label=template_label,
                saved_params=saved_params,
                check_interference=check_interference,
                deltas=deltas,
                stage_pause_s=max(0.0, float(stage_pause_s)) if live_active else 0.0,
                live_active=live_active,
            )

    auto_frame_stmt = f"_SC_LIVE_AUTO_FRAME = {'true' if live_active else 'false'};\n" if toolkit else ""
    effective_source = (toolkit + "\n\n" + auto_frame_stmt + user_code) if toolkit else user_code
    toolkit_offset = (toolkit.count("\n") + 2 + (1 if auto_frame_stmt else 0)) if toolkit else 0

    calls: list[tuple[str, dict]] = []
    if live_active and not keep_existing:
        calls.append(("call_command", {"id": "file.new", "params": {"name": slug}}))
    script_args: dict = {"source": effective_source}
    if not deltas:
        script_args["deltas"] = False
    calls.extend([
        ("run_script", script_args),
        ("measure", {"summary": True}),
        ("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}}),
    ])
    if live_active:
        calls.append(("call_command", {"id": "view.home", "params": {}}))
    if check_interference:
        calls.append(("call_command", {"id": "inspect.interference", "params": {"budget_s": 8}}))
    calls.append(("call_command", {"id": "file.save", "params": {"path": str(sc_path)}}))

    exported_paths: dict[str, Path] = {"sc": sc_path}
    for fmt in fmts:
        ext = fmt.lower().lstrip(".")
        out_p = SOLIDCRAFT_PROJECTS / f"{slug}.{ext}"
        exported_paths[ext] = out_p
        calls.append(("call_command", {"id": "file.export", "params": {"path": str(out_p)}}))

    results = run_mcp(calls, force_headless=force_headless)
    script_res = next((r for r in results if r["tool"] == "run_script"), None)
    measure_res_obj = next((r for r in results if r["tool"] == "measure"), None)
    inter_res_obj = next(
        (r for r in results if r["tool"] == "call_command" and (r.get("args") or {}).get("id") == "inspect.interference"),
        None,
    )

    interference_info = _parse_interference_result(inter_res_obj) if check_interference else {"checked": False, "count": 0, "pairs": [], "raw": ""}
    err_msg = _extract_script_error(script_res)
    user_code_line = _translate_line_from_offset(err_msg, toolkit_offset) if err_msg else None
    measure_res = measure_res_obj["json"] if (measure_res_obj and measure_res_obj.get("json")) else {}
    bodies = measure_res.get("bodies") or []
    if not err_msg and not bodies:
        err_msg = "Script executou mas não gerou nenhum sólido 3D na cena."

    files_ok = {}
    if not err_msg:
        for ext, p in exported_paths.items():
            if p.is_file():
                files_ok[ext] = {"path": str(p), "bytes": p.stat().st_size}
                if also_copy_to_cadcraft and ext in ("step", "stl", "dxf"):
                    shutil.copy2(p, CADCRAFT_PROJECTS / p.name)

    ok = (not err_msg) and bool(files_ok.get("sc")) and len(bodies) > 0
    if ok:
        save_last_state({
            "slug": slug,
            "template": template_label,
            "params": dict(saved_params or {}),
            "prompt": original_prompt,
            "script_code": user_code,
            "files": files_ok,
        })

    return {
        "ok": ok,
        "slug": slug,
        "template": template_label,
        "live_mode": live_active,
        "measure": measure_res,
        "interference": interference_info,
        "files": files_ok,
        "error": err_msg,
        "user_code_line": user_code_line,
        "stages_executed": [],
        "stage_fallback": "",
        "raw_script": (script_res["text"][:800] if script_res else ""),
    }


def load_last_state() -> dict[str, Any]:
    if not LAST_STATE_FILE.is_file():
        return {}
    try:
        return json.loads(LAST_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_last_state(state: dict[str, Any]) -> None:
    try:
        LAST_STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def list_installed_plugins(force_headless: bool = False) -> list[dict[str, Any]]:
    """Lista plugins WASM instalados no SolidCraft via MCP plugin.list normalizado (com fallback filesystem)."""
    try:
        res = run_mcp([("call_command", {"id": "plugin.list", "params": {}})], force_headless=force_headless)
        if res and not res[0].get("is_error") and isinstance(res[0].get("json"), dict):
            items = res[0]["json"].get("plugins") or []
            norm: list[dict[str, Any]] = []
            for it in items:
                if not isinstance(it, dict):
                    continue
                mf = it.get("manifest") if isinstance(it.get("manifest"), dict) else it
                pid = str(mf.get("id") or it.get("id") or "").strip()
                if not pid:
                    continue
                raw_entries = [
                    e for e in (mf.get("runtime") or {}).get("entries", [])
                    if isinstance(e, dict) and e.get("name")
                ]
                ent_names = [str(e["name"]) for e in raw_entries]
                if not ent_names and isinstance(it.get("commands"), list):
                    ent_names = [str(c).split(".", 1)[-1] for c in it["commands"] if c]
                norm.append({
                    "id": pid,
                    "name": str(mf.get("name") or pid),
                    "version": str(mf.get("version") or ""),
                    "description": str(mf.get("description") or "")[:180],
                    "disabled": bool(it.get("disabled", False)),
                    "entries": ent_names,
                    "entry_params": {str(e["name"]): _format_entry_params(e) for e in raw_entries},
                })
            if norm:
                return norm
    except Exception:
        pass
    return _scan_installed_plugins_fs()


def _find_plugin_install_dir(plugin_id: str) -> Path | None:
    pid_low = (plugin_id or "").strip().lower()
    if not pid_low:
        return None
    for item in _scan_installed_plugins_fs():
        if item["id"].lower() == pid_low or pid_low in item["id"].lower():
            return Path(item["path"])
    for root in (
        Path(os.environ.get("APPDATA", "")) / "SolidCraft" / "plugins",
        Path(os.environ.get("LOCALAPPDATA", "")) / "SolidCraft" / "plugins",
    ):
        cand = root / plugin_id
        if cand.is_dir() and (cand / "plugin.json").is_file():
            return cand
    return None


_PLUGIN_ALIASES = {
    "screw": "techsquid-screws",
    "screws": "techsquid-screws",
    "bolt": "techsquid-screws",
    "bolts": "techsquid-screws",
    "parafuso": "techsquid-screws",
    "parafusos": "techsquid-screws",
    "nut": "techsquid-nuts",
    "nuts": "techsquid-nuts",
    "porca": "techsquid-nuts",
    "porcas": "techsquid-nuts",
    "bearing": "techsquid-bearings",
    "bearings": "techsquid-bearings",
    "rolamento": "techsquid-bearings",
    "rolamentos": "techsquid-bearings",
    "extrusion": "techsquid-extrusions",
    "extrusions": "techsquid-extrusions",
    "perfil": "techsquid-extrusions",
    "perfis": "techsquid-extrusions",
    "v-slot": "techsquid-extrusions",
    "insert": "techsquid-inserts",
    "inserts": "techsquid-inserts",
    "inserto": "techsquid-inserts",
    "insertos": "techsquid-inserts",
    "heat-set": "techsquid-inserts",
    "wheel": "techsquid-v-wheels",
    "wheels": "techsquid-v-wheels",
    "v-wheel": "techsquid-v-wheels",
    "v-wheels": "techsquid-v-wheels",
    "roldana": "techsquid-v-wheels",
    "roldanas": "techsquid-v-wheels",
    "honeycomb": "solidcraft-honeycomb",
    "colmeia": "solidcraft-honeycomb",
    "mold": "solidcraft-mold",
    "moldcraft": "solidcraft-mold",
    "molde-injecao": "solidcraft-mold",
    "mould": "mould-maker",
    "molde": "mould-maker",
    "mould-maker": "mould-maker",
    "lattice": "lattice",
    "gyroid": "lattice",
    "giroide": "lattice",
    "gridfinity-gen": "gridfinity-generator",
    "gridfinity2": "gridfinity-generator",
    "gear": "solidcraft-gears",
    "gears": "solidcraft-gears",
    "engrenagem": "solidcraft-gears",
    "engrenagens": "solidcraft-gears",
    "marcenaria": "woodwork",
    "armario": "woodwork",
    "armarios": "woodwork",
    "metalcraft": "metalcraft",
    "caldeiraria": "metalcraft",
    "serralheria": "metalcraft",
    "estrutura-metalica": "metalcraft",
    "chapa-dobrada": "metalcraft",
    "solda": "metalcraft",
}

_ENTRY_ALIASES: dict[str, dict[str, str]] = {
    "woodwork": {
        "drawer": "drawers",
        "gaveta": "drawers",
        "gavetas": "drawers",
        "armario": "cabinet",
        "gabinete": "cabinet",
        "bancada": "worktop",
        "tampo": "worktop",
        "corte": "cutlist",
        "lista": "cutlist",
        "cut-list": "cutlist",
        "painel": "panel",
        "parafuso": "bolts",
        "parafusos": "bolts",
        "desenho": "drawing",
        "reconstruir": "rebuild",
        "materiais": "material",
    },
    "solidcraft-gears": {
        "gear": "make-gear",
        "engrenagem": "make-gear",
        "make_gear": "make-gear",
    },
    "techsquid-bearings": {
        "bearing": "make-bearing",
        "rolamento": "make-bearing",
        "make_bearing": "make-bearing",
    },
    "techsquid-extrusions": {
        "extrusion": "make-extrusion",
        "perfil": "make-extrusion",
        "make_extrusion": "make-extrusion",
        "tnut": "make-t-nut",
        "t-nut": "make-t-nut",
        "t_nut": "make-t-nut",
        "porca-t": "make-t-nut",
    },
    "techsquid-inserts": {
        "insert": "make-insert",
        "inserto": "make-insert",
        "make_insert": "make-insert",
    },
    "techsquid-nuts": {
        "nut": "make-nut",
        "porca": "make-nut",
        "make_nut": "make-nut",
    },
    "techsquid-screws": {
        "screw": "make-screw",
        "bolt": "make-screw",
        "parafuso": "make-screw",
        "make_screw": "make-screw",
    },
    "techsquid-v-wheels": {
        "wheel": "make-v-wheel",
        "v-wheel": "make-v-wheel",
        "roldana": "make-v-wheel",
        "make_v_wheel": "make-v-wheel",
    },
    "solidcraft-honeycomb": {
        "honeycomb": "generate",
        "colmeia": "generate",
        "perforate": "perforate-plate",
        "perfurar": "perforate-plate",
        "perforate_plate": "perforate-plate",
    },
    "mould-maker": {
        "round": "round-mould",
        "redondo": "round-mould",
        "box": "box-mould",
        "caixa": "box-mould",
        "silicone": "silicone-mould",
    },
    "solidcraft-mold": {
        "casting": "casting-mold",
        "fundicao": "casting-mold",
        "injection": "injection-mold",
        "injecao": "injection-mold",
        "silicone_box": "silicone-box",
        "silicone": "silicone-mold",
        "blow": "blow-mold",
        "vacuum": "vacuum-form",
        "sand": "sand-frames",
        "core": "sand-core",
        "shell": "shell-mold",
        "ports": "mold-ports",
        "support": "support-shell",
        "modular": "modular-box",
        "color": "color-amounts",
        "cor": "color-amounts",
    },
    "gridfinity": {
        "caixa": "bin",
        "base": "baseplate",
        "placa": "baseplate",
        "gaveta": "drawer",
        "editar": "edit",
    },
    "gridfinity-generator": {
        "caixa": "bin",
        "base": "baseplate",
        "placa": "baseplate",
        "gaveta": "baseplate",
        "editar": "edit",
    },
    "lattice": {
        "giroide": "gyroid",
        "strut": "struts",
        "colmeia": "honeycomb",
    },
    "metalcraft": {
        "mesa": "frame-rect",
        "quadro": "frame-rect",
        "frame": "frame-rect",
        "portico": "angled-brace",
        "trelica": "angled-brace",
        "mao-francesa": "angled-brace",
        "brace": "angled-brace",
        "corte": "cut-member",
        "perfil-corte": "cut-member",
        "cut": "cut-member",
        "chapa": "sheet-bend",
        "dobra": "sheet-bend",
        "sheet": "sheet-bend",
        "perfil-chapa": "sheet-profile",
        "profile": "sheet-profile",
        "placa-base": "baseplate-gussets",
        "baseplate": "baseplate-gussets",
        "solda": "weld-seam",
        "weld": "weld-seam",
    },
}

_SCENE_DEPENDENT_KEYS = {"selection", "body", "bodies", "targets", "profiles", "lattice", "bin", "part"}
_SCENE_DEPENDENT_ENTRIES = {
    "worktop", "drawers", "cutlist", "panel", "base", "bolts",
    "material", "drawing", "rebuild", "edit", "weld-seam",
}
_REPORT_ONLY_ENTRIES = {
    "cutlist", "color-amounts", "panel", "panel-refresh", "panel-select",
    "panel-show", "panel-edit", "drawing", "weld-seam",
}


def run_installed_plugin(
    plugin_id: str,
    entry: str,
    params: dict | None = None,
    project_name: str | None = None,
    export_formats: list[str] | None = None,
    also_copy_to_cadcraft: bool = True,
    force_headless: bool = False,
    keep_existing: bool = False,
) -> dict[str, Any]:
    """Executa um plugin WASM nativo instalado no SolidCraft (14 plugins suportados) com aliases e validação pré-voo."""
    raw_pid = (plugin_id or "").strip().lower()
    raw_ent = (entry or "").strip().lower()
    notes: list[str] = []

    resolved_pid = _PLUGIN_ALIASES.get(raw_pid, plugin_id.strip())

    # Strip accidental "<plugin_id>:" or "<plugin_id>." prefix from entry (e.g. "metalcraft:frame-rect" -> "frame-rect")
    for _pref in (raw_pid, resolved_pid.lower()):
        if not _pref:
            continue
        for _sep in (":", "."):
            _full = _pref + _sep
            if raw_ent.startswith(_full) and len(raw_ent) > len(_full):
                _stripped = raw_ent[len(_full):]
                notes.append(f"Prefixo removido de entry: '{raw_ent}' -> '{_stripped}'.")
                raw_ent = _stripped
                break

    # Redirect solidcraft-gears + bolt/screw -> techsquid-screws.make-screw!
    if resolved_pid.lower() == "solidcraft-gears" and raw_ent in ("bolt", "bolts", "screw", "screws", "parafuso", "parafusos"):
        resolved_pid = "techsquid-screws"
        raw_ent = "make-screw"
        notes.append("Redirecionado automaticamente de 'solidcraft-gears.bolt' para 'techsquid-screws.make-screw'.")

    pdir = _find_plugin_install_dir(resolved_pid)
    if not pdir:
        installed = [x["id"] for x in _scan_installed_plugins_fs()]
        return {
            "ok": False,
            "slug": safe_slug(f"{plugin_id}_{entry}"),
            "template": f"plugin:{plugin_id}.{entry}",
            "error": (
                f"Plugin WASM '{plugin_id}' não encontrado no SolidCraft. "
                f"Instalados ({len(installed)}): {', '.join(installed)}"
            ),
            "files": {},
            "measure": {},
        }

    try:
        manifest = json.loads((pdir / "plugin.json").read_text(encoding="utf-8"))
    except Exception as exc:
        return {
            "ok": False,
            "slug": safe_slug(f"{resolved_pid}_{entry}"),
            "template": f"plugin:{resolved_pid}.{entry}",
            "error": f"Falha ao ler plugin.json de '{resolved_pid}': {exc}",
            "files": {},
            "measure": {},
        }

    canon_pid = str(manifest.get("id") or pdir.name)
    raw_entries = [e for e in (manifest.get("runtime") or {}).get("entries", []) if isinstance(e, dict) and e.get("name")]
    entry_map = {str(e["name"]): e for e in raw_entries}

    # Resolve entry alias / single-entry default (preserve redirects modifying raw_ent!)
    resolved_ent = _ENTRY_ALIASES.get(canon_pid, {}).get(raw_ent, raw_ent or entry.strip())
    if not resolved_ent and len(raw_entries) == 1:
        resolved_ent = str(raw_entries[0]["name"])
    elif resolved_ent not in entry_map:
        alias_hit = next((k for k in entry_map if k.lower() == resolved_ent.lower()), None)
        if alias_hit:
            resolved_ent = alias_hit

    if resolved_ent not in entry_map:
        valid_desc = ", ".join(
            f"{en}({', '.join(_format_entry_params(eobj, 5))})" if _format_entry_params(eobj, 5) else en
            for en, eobj in list(entry_map.items())[:14]
        )
        hint = ""
        if canon_pid == "woodwork" and raw_ent in ("handle", "handles", "puxador", "puxadores"):
            hint = " Puxadores são configurados via 'settings-fronts', 'settings-doors' ou 'settings-drawers'."
        return {
            "ok": False,
            "slug": safe_slug(f"{canon_pid}_{entry or 'invalid'}"),
            "template": f"plugin:{canon_pid}.{entry}",
            "error": f"Entry '{entry}' não existe no plugin '{canon_pid}'.{hint} Entries válidos: {valid_desc}",
            "files": {},
            "measure": {},
        }

    if resolved_ent != entry.strip() and entry.strip():
        notes.append(f"Alias resolvido: '{entry}' -> '{resolved_ent}'.")

    e_obj = entry_map[resolved_ent]
    props = (e_obj.get("input_schema") or {}).get("properties") or {}

    # Inspect approval hash before modifying any live scene
    insp = run_mcp([("call_command", {"id": "plugin.inspect", "params": {"path": str(pdir)}})], force_headless=True)
    if not insp or insp[0].get("is_error") or not isinstance(insp[0].get("json"), dict):
        return {
            "ok": False,
            "slug": safe_slug(f"{canon_pid}_{resolved_ent}"),
            "template": f"plugin:{canon_pid}.{resolved_ent}",
            "error": f"Falha ao inspecionar plugin '{canon_pid}': {insp[0].get('text', '')[:300] if insp else 'sem resposta'}",
            "files": {},
            "measure": {},
        }
    approval = str(insp[0]["json"].get("approval") or "")
    if not approval:
        return {
            "ok": False,
            "slug": safe_slug(f"{canon_pid}_{resolved_ent}"),
            "template": f"plugin:{canon_pid}.{resolved_ent}",
            "error": f"Hash de aprovação vazio para plugin '{canon_pid}'.",
            "files": {},
            "measure": {},
        }

    # Build validated params + apply smart conversions & defaults
    input_params = dict(params or {})

    # Gridfinity mm -> Gridfinity units auto-conversion (avoids "must be at most 24")
    if canon_pid == "gridfinity" and resolved_ent in ("bin", "baseplate"):
        for dim_k in ("width", "depth"):
            v = input_params.get(dim_k)
            if isinstance(v, (int, float)) and v > 24:
                conv = max(1, min(24, int(round(float(v) / 42.0))))
                notes.append(f"Gridfinity '{dim_k}'={v}mm convertido para {conv}U (máx 24U).")
                input_params[dim_k] = conv
        hv = input_params.get("height")
        if resolved_ent == "bin" and isinstance(hv, (int, float)) and hv > 40:
            conv_h = max(2, min(40, int(round(float(hv) / 7.0))))
            notes.append(f"Gridfinity 'height'={hv}mm convertido para {conv_h}U (7 mm/U).")
            input_params["height"] = conv_h

    merged_params: dict[str, Any] = {}
    dropped_keys: list[str] = []
    if props:
        for k, v in input_params.items():
            if k in props:
                merged_params[k] = v
            else:
                dropped_keys.append(k)
        for k, spec in props.items():
            if k not in merged_params and isinstance(spec, dict) and "default" in spec:
                merged_params[k] = spec["default"]
        if dropped_keys:
            notes.append(
                f"Parâmetros ignorados (não pertencem a '{resolved_ent}'): {', '.join(dropped_keys)}. "
                f"Válidos: {', '.join(list(props.keys())[:12])}"
            )
    else:
        merged_params = input_params

    # Auto-preserve scene for entries that operate on existing cabinets/bodies
    needs_scene = (
        resolved_ent in _SCENE_DEPENDENT_ENTRIES
        or bool(set(props.keys()) & _SCENE_DEPENDENT_KEYS)
    )
    if needs_scene and not keep_existing:
        keep_existing = True
        notes.append(f"keep_existing=true ativado automaticamente para '{canon_pid}.{resolved_ent}'.")

    slug = safe_slug(project_name or f"{canon_pid}_{resolved_ent}")
    fmts = export_formats or ["step", "stl"]
    live_active = (not force_headless) and (detect_live_port() is not None)
    sc_path = SOLIDCRAFT_PROJECTS / f"{slug}.sc"
    is_report_only = resolved_ent in _REPORT_ONLY_ENTRIES

    # Auto-fill 'body' from live scene if expected & omitted
    if live_active and "body" in props and not merged_params.get("body"):
        try:
            m_pre = run_mcp([("measure", {"summary": True})], force_headless=False)
            pre_bodies = (m_pre[0].get("json") or {}).get("bodies") or [] if m_pre else []
            if pre_bodies and pre_bodies[0].get("name"):
                merged_params["body"] = str(pre_bodies[0]["name"])
                notes.append(f"body='{merged_params['body']}' selecionado automaticamente na cena ao vivo.")
        except Exception:
            pass

    if live_active:
        run_calls: list[tuple[str, dict]] = []
        if not keep_existing:
            run_calls.append(("call_command", {"id": "file.new", "params": {"name": slug}}))
        run_calls.extend([
            ("call_command", {
                "id": "plugin.run",
                "params": {
                    "path": str(pdir),
                    "approval": approval,
                    "entry": resolved_ent,
                    "params": merged_params,
                },
            }),
            ("measure", {"summary": True}),
            ("call_command", {"id": "inspect.interference", "params": {"budget_s": 8}}),
        ])
        results = run_mcp(run_calls, force_headless=False)
        pr_idx = 1 if not keep_existing else 0
        plugin_res = results[pr_idx] if pr_idx < len(results) else None
        measure_res_obj = next((r for r in results if r["tool"] == "measure"), None)
        inter_res_obj = next(
            (r for r in results if r["tool"] == "call_command" and (r.get("args") or {}).get("id") == "inspect.interference"),
            None,
        )
        if inter_res_obj is None:
            idx_m = next((i for i, r in enumerate(results) if r["tool"] == "measure"), -1)
            if idx_m >= 0 and idx_m + 1 < len(results) and results[idx_m + 1].get("tool") == "call_command":
                inter_res_obj = results[idx_m + 1]

        err_msg = ""
        if not plugin_res or plugin_res.get("is_error"):
            err_msg = (plugin_res or {}).get("text", "Erro desconhecido no plugin.run")[:600]
            if props and ("is not an input" in err_msg or "missing" in err_msg.lower() or "select" in err_msg.lower()):
                err_msg += f" | Params válidos: {', '.join(list(props.keys())[:12])}"

        measure_res = measure_res_obj["json"] if (measure_res_obj and measure_res_obj.get("json")) else {}
        interference_info = _parse_interference_result(inter_res_obj)
        files_ok: dict[str, dict[str, Any]] = {}

        # Only save/export when plugin.run succeeded (never write empty 387-byte .sc files!)
        if not err_msg and (is_report_only or len(measure_res.get("bodies") or []) > 0):
            save_calls: list[tuple[str, dict]] = [
                ("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}}),
                ("call_command", {"id": "view.home", "params": {}}),
                ("call_command", {"id": "file.save", "params": {"path": str(sc_path)}}),
            ]
            exported_paths: dict[str, Path] = {"sc": sc_path}
            if not is_report_only:
                for fmt in fmts:
                    ext = fmt.lower().lstrip(".")
                    out_p = SOLIDCRAFT_PROJECTS / f"{slug}.{ext}"
                    exported_paths[ext] = out_p
                    save_calls.append(("call_command", {"id": "file.export", "params": {"path": str(out_p)}}))
            if canon_pid == "metalcraft" and resolved_ent in ("sheet-bend", "sheet-profile"):
                dxf_p = SOLIDCRAFT_PROJECTS / f"{slug}_planificado.dxf"
                csv_p = SOLIDCRAFT_PROJECTS / f"{slug}_dobras.csv"
                exported_paths["dxf"] = dxf_p
                exported_paths["csv"] = csv_p
                save_calls.append(("call_command", {"id": "sheet.export_dxf", "params": {"path": str(dxf_p), "bend_notes": True}}))
                save_calls.append(("call_command", {"id": "sheet.export_bend_table", "params": {"format": "csv", "path": str(csv_p)}}))
            run_mcp(save_calls, force_headless=False)
            for ext, p in exported_paths.items():
                if p.is_file():
                    files_ok[ext] = {"path": str(p), "bytes": p.stat().st_size}
                    if also_copy_to_cadcraft and ext in ("step", "stl", "dxf"):
                        shutil.copy2(p, CADCRAFT_PROJECTS / p.name)
    else:
        calls: list[tuple[str, dict]] = [
            ("call_command", {
                "id": "plugin.run",
                "params": {
                    "path": str(pdir),
                    "approval": approval,
                    "entry": resolved_ent,
                    "params": merged_params,
                },
            }),
            ("measure", {"summary": True}),
            ("call_command", {"id": "inspect.interference", "params": {"budget_s": 8}}),
            ("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}}),
            ("call_command", {"id": "file.save", "params": {"path": str(sc_path)}}),
        ]
        exported_paths = {"sc": sc_path}
        if not is_report_only:
            for fmt in fmts:
                ext = fmt.lower().lstrip(".")
                out_p = SOLIDCRAFT_PROJECTS / f"{slug}.{ext}"
                exported_paths[ext] = out_p
                calls.append(("call_command", {"id": "file.export", "params": {"path": str(out_p)}}))
        if canon_pid == "metalcraft" and resolved_ent in ("sheet-bend", "sheet-profile"):
            dxf_p = SOLIDCRAFT_PROJECTS / f"{slug}_planificado.dxf"
            csv_p = SOLIDCRAFT_PROJECTS / f"{slug}_dobras.csv"
            exported_paths["dxf"] = dxf_p
            exported_paths["csv"] = csv_p
            calls.append(("call_command", {"id": "sheet.export_dxf", "params": {"path": str(dxf_p), "bend_notes": True}}))
            calls.append(("call_command", {"id": "sheet.export_bend_table", "params": {"format": "csv", "path": str(csv_p)}}))

        results = run_mcp(calls, force_headless=True)
        plugin_res = results[0] if results else None
        measure_res_obj = next((r for r in results if r["tool"] == "measure"), None)
        inter_res_obj = next(
            (r for r in results if r["tool"] == "call_command" and (r.get("args") or {}).get("id") == "inspect.interference"),
            None,
        )
        if inter_res_obj is None:
            idx_m = next((i for i, r in enumerate(results) if r["tool"] == "measure"), -1)
            if idx_m >= 0 and idx_m + 1 < len(results) and results[idx_m + 1].get("tool") == "call_command":
                inter_res_obj = results[idx_m + 1]

        err_msg = ""
        if not plugin_res or plugin_res.get("is_error"):
            err_msg = (plugin_res or {}).get("text", "Erro desconhecido no plugin.run")[:600]
            if props and ("is not an input" in err_msg or "missing" in err_msg.lower() or "select" in err_msg.lower()):
                err_msg += f" | Params válidos: {', '.join(list(props.keys())[:12])}"

        measure_res = measure_res_obj["json"] if (measure_res_obj and measure_res_obj.get("json")) else {}
        interference_info = _parse_interference_result(inter_res_obj)
        files_ok = {}

        if err_msg:
            # Clean up any empty stub file produced on failed headless run
            for p in exported_paths.values():
                if p.is_file() and (p == sc_path and p.stat().st_size < 1024 or p != sc_path):
                    try:
                        p.unlink()
                    except Exception:
                        pass
        else:
            for ext, p in exported_paths.items():
                if p.is_file():
                    files_ok[ext] = {"path": str(p), "bytes": p.stat().st_size}
                    if also_copy_to_cadcraft and ext in ("step", "stl", "dxf"):
                        shutil.copy2(p, CADCRAFT_PROJECTS / p.name)

    ok = (not err_msg) and (is_report_only or (bool(files_ok.get("sc")) and len(measure_res.get("bodies") or []) > 0))
    if ok:
        save_last_state({
            "slug": slug,
            "template": f"plugin:{canon_pid}.{resolved_ent}",
            "params": merged_params,
            "prompt": f"plugin {canon_pid}.{resolved_ent}",
            "files": files_ok,
        })

    raw_text = (plugin_res.get("text", "")[:500] if plugin_res else "")
    if notes:
        raw_text = (" | ".join(notes) + ("\n" + raw_text if raw_text else "")).strip()

    return {
        "ok": ok,
        "slug": slug,
        "template": f"plugin:{canon_pid}.{resolved_ent}",
        "live_mode": live_active,
        "measure": measure_res,
        "interference": interference_info,
        "files": files_ok,
        "error": err_msg,
        "notes": notes,
        "raw_script": raw_text,
    }


def open_showcase(name: str = "rover", force_headless: bool = False) -> dict[str, Any]:
    """Abre um modelo showcase (ex: Rover científico SELENE) no SolidCraft ao vivo ou mede em headless."""
    target = SHOWCASE_ROVER_FILE if "rover" in (name or "rover").lower() or "selene" in (name or "").lower() else Path(name)
    if not target.is_file():
        return {"ok": False, "error": f"Showcase não encontrado: {target}"}
    live_active = (not force_headless) and (detect_live_port() is not None)
    calls: list[tuple[str, dict]] = [
        ("call_command", {"id": "doc.open", "params": {"path": str(target)}}),
        ("measure", {"summary": True}),
    ]
    if live_active:
        calls.append(("call_command", {"id": "view.home", "params": {}}))
    results = run_mcp(calls, force_headless=force_headless)
    op = results[0] if results else None
    ms = next((r for r in results if r["tool"] == "measure"), None)
    err = op.get("text", "")[:300] if (op and op.get("is_error")) else ""
    mjson = ms.get("json") if (ms and ms.get("json")) else {}
    return {
        "ok": not err,
        "file": str(target),
        "live_mode": live_active,
        "measure": mjson,
        "error": err,
    }


def benchmark_design(file_path: str = "") -> dict[str, Any]:
    """Executa solidcraft-cli eval --profile em um arquivo .sc/.step (padrão: último modelo ou Rover)."""
    _, cli = find_solidcraft_bins()
    if not cli or not cli.is_file():
        return {"ok": False, "error": "solidcraft-cli.exe não encontrado."}
    target = Path(file_path) if file_path else None
    if not target or not target.is_file():
        last = load_last_state()
        lp = ((last.get("files") or {}).get("sc") or {}).get("path")
        target = Path(lp) if lp and Path(lp).is_file() else SHOWCASE_ROVER_FILE
    if not target or not target.is_file():
        return {"ok": False, "error": "Nenhum arquivo .sc encontrado para benchmark."}
    t0 = time.perf_counter()
    res = subprocess.run(
        [str(cli), "eval", "--in", str(target), "--profile"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return {
        "ok": res.returncode == 0,
        "file": str(target),
        "elapsed_ms": dt_ms,
        "stdout": (res.stdout or "")[:1200],
        "stderr": (res.stderr or "")[:800],
    }


def hide_live_sketches_and_frame(save_slug: str = "") -> dict[str, Any]:
    """Oculta esboços (browser.visibility), enquadra a vista (view.home) e opcionalmente salva o .sc."""
    live_port = detect_live_port()
    if not live_port:
        return {"ok": False, "live": False, "message": "SolidCraft não está aberto ao vivo na porta 7878."}
    calls: list[tuple[str, dict]] = [
        ("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}}),
        ("call_command", {"id": "view.home", "params": {}}),
    ]
    saved_path = ""
    if save_slug:
        sc_p = SOLIDCRAFT_PROJECTS / f"{safe_slug(save_slug, 'modelo_ativo')}.sc"
        calls.append(("call_command", {"id": "file.save", "params": {"path": str(sc_p)}}))
        saved_path = str(sc_p)
    try:
        res = run_mcp(calls, force_headless=False)
        ok = not bool(res[0].get("is_error"))
        return {
            "ok": ok,
            "live": True,
            "port": live_port,
            "saved_path": saved_path if (saved_path and Path(saved_path).is_file()) else "",
            "message": "Esboços ocultados e vista enquadrada no SolidCraft." if ok else f"Erro ao ocultar esboços: {res[0].get('text', '')[:160]}",
        }
    except Exception as exc:
        return {"ok": False, "live": True, "message": f"Erro ao ocultar esboços: {exc}"}


def ui_automation_fallback(target_name: str, action: str = "click") -> str:
    """Fallback cirúrgico: resolve comandos equivalentes via MCP primeiro, senão usa core.screenview/screenact."""
    t_raw = (target_name or "").strip()
    t_low = t_raw.lower()
    if action != "inspect" and t_low in (
        "fit all", "zoom extents", "zoom all", "home", "reset view", "enquadrar", "centralizar",
    ):
        try:
            res = run_mcp([("call_command", {"id": "view.home", "params": {}})], force_headless=False)
            return f"Vista enquadrada via MCP view.home (substituindo UI fallback '{t_raw}'): {res[0]['text'][:200]}"
        except Exception as exc:
            return f"Erro ao executar view.home via MCP: {exc}"
    if action != "inspect" and t_low in ("new project", "new", "novo projeto", "novo"):
        try:
            res = run_mcp([("call_command", {"id": "file.new", "params": {"name": "NovoProjeto"}})], force_headless=False)
            return f"Novo projeto criado via MCP file.new (substituindo UI fallback '{t_raw}'): {res[0]['text'][:200]}"
        except Exception as exc:
            return f"Erro ao executar file.new via MCP: {exc}"
    try:
        from jarvis_core import ui_probe as screenview, ui_probe as screenact
        if action != "inspect":
            screenact.focus_app("SolidCraft")
        view = screenview.look(budget_s=3.0)
        if action == "inspect":
            items = [
                {"role": e.role, "name": e.name, "enabled": e.enabled}
                for e in (view.elements or [])[:30]
            ]
            return json.dumps({"app": view.app, "title": view.title, "source": view.source, "elements": items}, ensure_ascii=False)[:1500]
        if t_raw:
            exact = [e for e in (view.elements or []) if (e.name or "").strip().lower() == t_low]
            matches = exact or [e for e in (view.elements or []) if t_low in (e.name or "").strip().lower()]
            if not matches:
                return f"Elemento UI '{t_raw}' não encontrado na janela '{view.title}' ({len(view.elements or [])} controles via {view.source})."
            act_res = screenact.click(matches[0])
            return f"UI Automation fallback ({t_raw} -> '{matches[0].name}'): ok={act_res.ok} {act_res.reason}"
        return f"UI tree capturada ({len(view.elements or [])} controles via {view.source})."
    except Exception as exc:
        return f"Fallback UI Automation indisponível: {exc}"


# ── Live Selection, Design Inspection & Safe Surgical Editing (NEVER wipes the scene!) ──

def get_live_selection(force_headless: bool = False) -> dict[str, Any]:
    """Lê selection.get {detail: true} do SolidCraft ao vivo."""
    live_port = None if force_headless else detect_live_port()
    if not live_port:
        return {
            "ok": True,
            "live": False,
            "count": 0,
            "items": [],
            "bodies": [],
            "faces": [],
            "edges": [],
            "features": [],
            "message": "SolidCraft não está aberto ao vivo na porta 7878.",
        }
    try:
        res = run_mcp([("call_command", {"id": "selection.get", "params": {"detail": True}})], force_headless=False)
        data = (res[0].get("json") or {}) if res else {}
        items = list(data.get("items") or [])
        bodies, faces, edges, features = [], [], [], []
        for it in items:
            if not isinstance(it, dict):
                continue
            kind = str(it.get("kind") or it.get("type") or "").lower()
            bname = str(it.get("body") or it.get("name") or "").strip()
            if kind == "body" and bname and bname not in bodies:
                bodies.append(bname)
            elif kind == "face":
                faces.append(it)
                if bname and bname not in bodies:
                    bodies.append(bname)
            elif kind == "edge":
                edges.append(it)
                if bname and bname not in bodies:
                    bodies.append(bname)
            elif kind == "feature":
                features.append(it)
        return {
            "ok": True,
            "live": True,
            "port": live_port,
            "count": int(data.get("count") or len(items)),
            "items": items,
            "bodies": bodies,
            "faces": faces,
            "edges": edges,
            "features": features,
        }
    except Exception as exc:
        return {"ok": False, "live": True, "count": 0, "items": [], "bodies": [], "faces": [], "edges": [], "features": [], "error": str(exc)}


def get_live_design_context(
    target_bodies: list[str] | None = None,
    input_file: Path | None = None,
    force_headless: bool = False,
) -> dict[str, Any]:
    """Lê seleção, corpos/bboxes, timeline, parâmetros e faces dos alvos em UMA única sessão MCP."""
    calls: list[tuple[str, dict]] = [
        ("call_command", {"id": "selection.get", "params": {"detail": True}}),
        ("measure", {"summary": True}),
        ("inspect_design", {"measure": False, "sketches": False}),
        ("call_command", {"id": "parameters.list", "params": {"filter": "feature"}}),
    ]
    res = run_mcp(calls, force_headless=force_headless, input_file=input_file)
    sel_data = (res[0].get("json") or {}) if len(res) > 0 else {}
    meas_data = (res[1].get("json") or {}) if len(res) > 1 else {}
    insp_data = (res[2].get("json") or {}) if len(res) > 2 else {}
    param_data = (res[3].get("json") or {}) if len(res) > 3 else {}

    sel_items = list(sel_data.get("items") or [])
    sel_bodies: list[str] = []
    for it in sel_items:
        if isinstance(it, dict):
            bn = str(it.get("body") or it.get("name") or "").strip()
            if bn and bn not in sel_bodies:
                sel_bodies.append(bn)

    all_bodies = list(meas_data.get("bodies") or [])
    all_names = [str(b.get("name") or "") for b in all_bodies if b.get("name")]

    chosen_targets: list[str] = []
    for tb in (target_bodies or []):
        tb_s = str(tb).strip()
        if not tb_s:
            continue
        if tb_s in all_names and tb_s not in chosen_targets:
            chosen_targets.append(tb_s)
        else:
            # Support group/prefix match (e.g., "Cad_P1" or "Cadeira")
            for nm in all_names:
                if tb_s.lower() in nm.lower() and nm not in chosen_targets:
                    chosen_targets.append(nm)
    if not chosen_targets:
        chosen_targets = list(sel_bodies)

    faces_map: dict[str, list[dict[str, Any]]] = {}
    if chosen_targets:
        f_calls = [("call_command", {"id": "model.faces", "params": {"body": nm}}) for nm in chosen_targets[:6]]
        try:
            f_res = run_mcp(f_calls, force_headless=force_headless, input_file=input_file)
            for nm, fr in zip(chosen_targets[:6], f_res):
                fj = fr.get("json") or {}
                faces_map[nm] = [
                    {
                        "index": fc.get("index"),
                        "name": fc.get("name"),
                        "type": fc.get("surface_type"),
                        "normal": fc.get("plane_normal"),
                        "point": fc.get("point"),
                        "centroid": fc.get("centroid"),
                    }
                    for fc in (fj.get("faces") or [])[:16]
                    if fc.get("surface_type") == "plane"
                ]
        except Exception:
            pass

    return {
        "ok": True,
        "live": (not force_headless) and (detect_live_port() is not None) and (input_file is None),
        "selection_items": sel_items,
        "selected_bodies": sel_bodies,
        "target_bodies": chosen_targets,
        "bodies": all_bodies,
        "body_count": len(all_bodies),
        "timeline": insp_data.get("timeline") or insp_data.get("features") or [],
        "user_parameters": insp_data.get("parameters") or insp_data.get("user_parameters") or [],
        "feature_parameters": (param_data.get("parameters") or [])[:80],
        "faces_map": faces_map,
    }


def run_surgical_edit_script(
    source_code: str,
    project_name: str = "edicao_cirurgica",
    export_formats: list[str] | None = None,
    also_copy_to_cadcraft: bool = True,
    force_headless: bool = False,
    input_file: Path | None = None,
    original_prompt: str = "",
    check_interference: bool = True,
) -> dict[str, Any]:
    """
    Executa edição cirúrgica SEM NUNCA chamar file.new!
    Usa edit.checkpoint antes do run_script e edit.restore_checkpoint automático se algo falhar
    ou quebrar features existentes.
    """
    slug = safe_slug(project_name, "edicao_cirurgica")
    fmts = export_formats or ["step", "stl"]
    live_active = (not force_headless) and (detect_live_port() is not None) and (input_file is None)
    sc_path = SOLIDCRAFT_PROJECTS / f"{slug}.sc"
    bak_path = SOLIDCRAFT_PROJECTS / f"{slug}.pre_edit.sc"

    # Single atomic MCP session using direct JSON-RPC 2.0 stdio (zero anyio/TaskGroup crashes)
    with _StdioMcpSession(force_headless=not live_active, input_file=(None if live_active else input_file)) as sess:
        def _call(tool_name: str, arguments: dict) -> dict:
            return sess.call_tool(tool_name, arguments, timeout=150.0)

        pre_meas = _call("measure", {"summary": True})
        pre_bodies = [str(b.get("name") or "") for b in ((pre_meas.get("json") or {}).get("bodies") or [])]
        pre_insp = _call("inspect_design", {"measure": False, "sketches": False})
        pre_tl = (pre_insp.get("json") or {}).get("timeline") or (pre_insp.get("json") or {}).get("features") or []
        pre_errors = {str(f.get("name") or f.get("id")) for f in pre_tl if isinstance(f, dict) and f.get("error")}

        # Take safety checkpoint BEFORE running script!
        ck_res = _call("call_command", {"id": "edit.checkpoint", "params": {"internal": True}})
        ck_id = (ck_res.get("json") or {}).get("checkpoint")

        # Execute surgical edit script (NO file.new!)
        script_res = _call("run_script", {"source": source_code})
        err_msg = _extract_script_error(script_res)

        post_meas = _call("measure", {"summary": True})
        post_bodies_list = (post_meas.get("json") or {}).get("bodies") or []
        post_bodies = [str(b.get("name") or "") for b in post_bodies_list]
        post_insp = _call("inspect_design", {"measure": False, "sketches": False})
        post_tl = (post_insp.get("json") or {}).get("timeline") or (post_insp.get("json") or {}).get("features") or []
        new_errors = [
            f"{f.get('name') or f.get('id')}: {f.get('error')}"
            for f in post_tl
            if isinstance(f, dict) and f.get("error") and str(f.get("name") or f.get("id")) not in pre_errors
        ]

        if not err_msg and pre_bodies and not post_bodies:
            err_msg = "Edição cirúrgica deixou a cena vazia (0 sólidos) — restaurando checkpoint!"
        elif not err_msg and new_errors:
            err_msg = "Edição cirúrgica quebrou feature(s): " + "; ".join(new_errors[:4])

        if err_msg:
            if ck_id is not None:
                _call("call_command", {"id": "edit.restore_checkpoint", "params": {"checkpoint": ck_id}})
            result = {
                "ok": False,
                "rolled_back": ck_id is not None,
                "slug": slug,
                "template": "surgical_edit",
                "live_mode": live_active,
                "error": err_msg,
                "measure": pre_meas.get("json") or {},
                "interference": {"checked": False, "count": 0, "pairs": [], "raw": ""},
                "files": {},
                "raw_script": script_res.get("text", "")[:800],
            }
        else:
            inter_res = _call("call_command", {"id": "inspect.interference", "params": {"budget_s": 8}}) if check_interference else None
            inter_info = _parse_interference_result(inter_res) if check_interference else {"checked": False, "count": 0, "pairs": [], "raw": ""}

            _call("call_command", {"id": "browser.visibility", "params": {"visible": False, "folder": "sketches"}})
            if live_active:
                _call("call_command", {"id": "view.home", "params": {}})

            if sc_path.is_file():
                try:
                    shutil.copy2(sc_path, bak_path)
                except Exception:
                    pass
            _call("call_command", {"id": "file.save", "params": {"path": str(sc_path)}})
            exported_paths: dict[str, Path] = {"sc": sc_path}
            for fmt in fmts:
                ext = fmt.lower().lstrip(".")
                out_p = SOLIDCRAFT_PROJECTS / f"{slug}.{ext}"
                exported_paths[ext] = out_p
                _call("call_command", {"id": "file.export", "params": {"path": str(out_p)}})

            files_ok: dict[str, dict[str, Any]] = {}
            for ext, p in exported_paths.items():
                if p.is_file():
                    files_ok[ext] = {"path": str(p), "bytes": p.stat().st_size}
                    if also_copy_to_cadcraft and ext in ("step", "stl", "dxf"):
                        shutil.copy2(p, CADCRAFT_PROJECTS / p.name)

            kept = [b for b in pre_bodies if b in post_bodies]
            added = [b for b in post_bodies if b not in pre_bodies]
            removed = [b for b in pre_bodies if b not in post_bodies]
            result = {
                "ok": True,
                "rolled_back": False,
                "slug": slug,
                "template": "surgical_edit",
                "live_mode": live_active,
                "measure": post_meas.get("json") or {},
                "interference": inter_info,
                "files": files_ok,
                "error": "",
                "raw_script": script_res.get("text", "")[:800],
                "diff": {"before": len(pre_bodies), "after": len(post_bodies), "kept": len(kept), "added": added[:12], "removed": removed[:12]},
            }

    if result.get("ok"):
        prev = load_last_state()
        save_last_state({
            **prev,
            "slug": slug,
            "template": "surgical_edit",
            "prompt": original_prompt or prev.get("prompt", ""),
            "last_surgical_script": source_code,
            "files": result["files"],
        })
        try:
            from jarvis_core import cad_context
            bodies_now = [str(b.get("name") or "") for b in ((result.get("measure") or {}).get("bodies") or [])]
            diff = result.get("diff") or {}
            cad_context.record_project_event(
                "solidcraft",
                slug,
                "surgical_edit",
                f"{original_prompt[:180]} | mantidos={diff.get('kept', 0)}, adicionados={len(diff.get('added') or [])}, removidos={len(diff.get('removed') or [])}",
                bodies=bodies_now,
            )
        except Exception:
            pass
    return result
