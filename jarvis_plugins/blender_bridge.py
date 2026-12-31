"""
JARVIS Plugin — Blender 3D Bridge.
Localiza o Blender instalado no Windows, executa scripts Python em cena (.blend) ou abre o Blender.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

PLUGIN = {
    "name": "blender_bridge",
    "tier": "extra",
    "brief": "Controls Blender 3D: checks installation, opens Blender, inspects a .blend scene or runs Python bpy scripts.",
    "description": (
        "Integrates with Blender 3D on Windows. Actions: status (find Blender executable), "
        "open (launch Blender visibly, optionally with a .blend file), "
        "run_script (run Python bpy code in background on a .blend or new scene)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "status | open | run_script"},
            "blend_file": {"type": "STRING", "description": "Optional path to .blend file"},
            "code": {"type": "STRING", "description": "For run_script: Python bpy script source"},
        },
        "required": ["action"],
    },
}


def _find_blender() -> str | None:
    found = shutil.which("blender")
    if found:
        return found
    base = Path(r"C:\Program Files\Blender Foundation")
    if base.is_dir():
        for exe in sorted(base.rglob("blender.exe"), reverse=True):
            return str(exe)
    return None


def run(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters or {}
    action = (params.get("action") or "status").strip().lower()
    exe = _find_blender()

    if action == "status":
        return f"Blender encontrado em: {exe}" if exe else "Blender não está instalado neste PC."

    if not exe:
        return "Blender não foi encontrado em C:\\Program Files\\Blender Foundation nem no PATH."

    blend_file = (params.get("blend_file") or "").strip()

    if action == "open":
        orig_popen = getattr(subprocess, "_OrigPopen", subprocess.Popen)
        cmd = [exe, blend_file] if blend_file and Path(blend_file).exists() else [exe]
        orig_popen(cmd, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        return f"Blender aberto ({blend_file or 'nova cena'})."

    if action == "run_script":
        code = (params.get("code") or "").strip()
        if not code:
            return "Informe o script Python bpy em 'code'."
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tf:
            tf.write(code)
            script_path = Path(tf.name)
        try:
            cmd = [exe, "--background"]
            if blend_file and Path(blend_file).exists():
                cmd.append(blend_file)
            cmd += ["--python", str(script_path)]
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
            out = (r.stdout or "").strip()[-1200:]
            err = (r.stderr or "").strip()[-400:]
            return f"Blender script rc={r.returncode}:\n{out or err or '(sem saída)'}"
        except Exception as exc:
            return f"Erro ao executar script no Blender: {exc}"
        finally:
            script_path.unlink(missing_ok=True)

    return f"Ação desconhecida: '{action}'."
