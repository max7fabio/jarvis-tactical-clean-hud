"""
Windows Desktop Shortcut & Current-User Auto-Start integration for JARVIS Tactical Clean HUD.
Uses HKCU Run registry key (zero admin rights required).
100% original MIT-licensed clean-room code (Python stdlib only).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg
from jarvis_core import runtime_log as rlog

_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE_NAME = "JarvisTacticalCleanHUD"


def _launch_target() -> tuple[str, str]:
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return str(exe), str(exe.parent)
    bat = cfg.APP_DIR / "START_JARVIS_TACTICAL.bat"
    if bat.is_file():
        return str(bat.resolve()), str(cfg.APP_DIR.resolve())
    return str(Path(sys.executable).resolve()), str(cfg.APP_DIR.resolve())


def get_autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, _RUN_VALUE_NAME)
            return bool(str(val or "").strip())
    except OSError:
        return False
    except Exception:
        return False


def set_autostart(enabled: bool) -> dict[str, Any]:
    if os.name != "nt":
        return {"ok": False, "enabled": False, "error": "Auto-Start disponível apenas no Windows."}
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                target, _cwd = _launch_target()
                winreg.SetValueEx(k, _RUN_VALUE_NAME, 0, winreg.REG_SZ, f'"{target}"')
                rlog.log_event("system", f"autostart enabled -> {target}")
                return {"ok": True, "enabled": True, "message": "Auto-Start ativado! O JARVIS iniciará com o Windows."}
            try:
                winreg.DeleteValue(k, _RUN_VALUE_NAME)
            except FileNotFoundError:
                pass
            rlog.log_event("system", "autostart disabled")
            return {"ok": True, "enabled": False, "message": "Auto-Start desativado."}
    except Exception as exc:
        rlog.log_exception("system", "set_autostart failed", exc)
        return {"ok": False, "enabled": get_autostart_enabled(), "error": str(exc)}


def create_desktop_shortcut() -> dict[str, Any]:
    if os.name != "nt":
        return {"ok": False, "error": "Atalho na Área de Trabalho disponível apenas no Windows."}
    target, work_dir = _launch_target()
    icon = cfg.WEB_DIR / "assets" / "jarvis_tactical.ico"
    desktop = Path.home() / "Desktop"
    if not desktop.is_dir():
        desktop = Path(os.path.expandvars(r"%USERPROFILE%\Desktop"))
    lnk = desktop / "JARVIS Tactical Clean HUD.lnk"

    t_esc = target.replace("'", "''")
    w_esc = work_dir.replace("'", "''")
    l_esc = str(lnk).replace("'", "''")
    ico_line = f"$s.IconLocation = '{str(icon).replace(chr(39), chr(39)*2)}';" if icon.is_file() else ""
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{l_esc}'); "
        f"$s.TargetPath = '{t_esc}'; "
        f"$s.WorkingDirectory = '{w_esc}'; "
        "$s.Description = 'JARVIS Tactical Clean HUD'; "
        f"{ico_line} "
        "$s.Save();"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0 and lnk.is_file():
            rlog.log_event("system", f"created desktop shortcut {lnk}")
            return {"ok": True, "path": str(lnk), "message": f"Atalho criado na Área de Trabalho: {lnk.name}"}
        return {"ok": False, "error": (r.stderr or r.stdout or "Falha ao criar atalho.")[:200]}
    except Exception as exc:
        rlog.log_exception("system", "create_desktop_shortcut failed", exc)
        return {"ok": False, "error": str(exc)}


def get_status() -> dict[str, Any]:
    desktop = Path.home() / "Desktop"
    lnk = desktop / "JARVIS Tactical Clean HUD.lnk"
    return {
        "ok": True,
        "autostart_enabled": get_autostart_enabled(),
        "desktop_shortcut_exists": lnk.is_file(),
        "is_windows": os.name == "nt",
    }


def pick_folder_dialog(title: str = "Selecionar pasta de memória do Gemini") -> dict[str, Any]:
    if os.name != "nt":
        return {"ok": False, "cancelled": True, "error": "Seletor nativo disponível apenas no Windows."}
    t_esc = str(title or "Selecionar pasta").replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.Form; "
        "$f.TopMost = $true; $f.StartPosition = 'CenterScreen'; $f.Opacity = 0; $f.ShowInTaskbar = $false; "
        "$f.Size = New-Object System.Drawing.Size(1,1); "
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
        f"$d.Description = '{t_esc}'; "
        "$d.ShowNewFolderButton = $false; "
        "$res = $d.ShowDialog($f); "
        "$f.Dispose(); "
        "if ($res -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.Write($d.SelectedPath) }"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        chosen = str(r.stdout or "").strip()
        if chosen and Path(chosen).is_dir():
            rlog.log_event("system", f"picked folder -> {chosen}")
            return {"ok": True, "path": str(Path(chosen).resolve()), "cancelled": False}
        return {"ok": True, "path": "", "cancelled": True}
    except subprocess.TimeoutExpired:
        return {"ok": False, "cancelled": True, "error": "Tempo esgotado ao aguardar seleção da pasta."}
    except Exception as exc:
        rlog.log_exception("system", "pick_folder_dialog failed", exc)
        return {"ok": False, "cancelled": True, "error": str(exc)}
