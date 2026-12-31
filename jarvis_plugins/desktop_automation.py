"""
Clean-room Desktop UI Automation & Defect Log plugin for JARVIS Tactical Clean HUD.
Provides real Win32 mouse wheel scrolling, accent-safe clipboard pasting into apps
(like Bloco de Notas / Notepad), safe relative window clicking, hotkey dispatch,
window focusing, and automated defect report generation from logs/hud_runtime.log.
100% original MIT-licensed clean-room code (Python stdlib + browser_control helpers).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis_core import browser_control as bctrl
from jarvis_core import config as cfg
from jarvis_core import permissions as perms_mod
from jarvis_core import runtime_log as rlog

PLUGIN = {
    "name": "desktop_automation",
    "tier": "core",
    "brief": "Automação real do Windows: rolar páginas (scroll), escrever no Bloco de Notas, clicar, teclas e gerar relatório de defeitos.",
    "description": (
        "Executa rolagem real do mouse, digitação/colagem segura com acentos no Bloco de Notas ou "
        "outros aplicativos, cliques relativos em janelas, atalhos de teclado e relatórios de "
        "defeitos salvos automaticamente em logs/."
    ),
}

_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_WHEEL = 0x0800
_WHEEL_DELTA = 120

_KEY_VK_MAP: dict[str, int] = {
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "f5": 0x74,
    "f11": 0x7A,
}

_APP_WINDOW_ALIASES: dict[str, tuple[str, ...]] = {
    "bloco de notas": ("bloco de notas", "notepad", "notepad.exe"),
    "notepad": ("bloco de notas", "notepad", "notepad.exe"),
    "youtube": ("youtube",),
    "whatsapp": ("whatsapp",),
    "chrome": ("google chrome", "chrome.exe"),
    "edge": ("microsoft edge", "msedge.exe"),
    "brave": ("brave", "brave.exe"),
    "firefox": ("firefox", "firefox.exe"),
    "word": ("word", "winword.exe"),
    "excel": ("excel", "excel.exe"),
    "powerpoint": ("powerpoint", "powerpnt.exe"),
    "explorer": ("explorador", "file explorer", "explorer.exe"),
}


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def get_client_rect_screen(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return (left, top, width, height) of a window's client area in screen coordinates."""
    if os.name != "nt" or not hwnd:
        return None
    try:
        u32 = ctypes.windll.user32
        rect = _RECT()
        if not u32.GetClientRect(hwnd, ctypes.byref(rect)):
            return None
        pt = _POINT(0, 0)
        if not u32.ClientToScreen(hwnd, ctypes.byref(pt)):
            return None
        w = int(rect.right - rect.left)
        h = int(rect.bottom - rect.top)
        if w <= 0 or h <= 0:
            return None
        return int(pt.x), int(pt.y), w, h
    except Exception:
        return None


def click_screen(x: int, y: int, double: bool = False) -> bool:
    if os.name != "nt":
        return False
    try:
        u32 = ctypes.windll.user32
        u32.SetCursorPos(int(x), int(y))
        time.sleep(0.03)
        taps = 2 if double else 1
        for _ in range(taps):
            u32.mouse_event(_MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            time.sleep(0.025)
            u32.mouse_event(_MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            if double:
                time.sleep(0.05)
        return True
    except Exception:
        return False


def wheel_screen(x: int, y: int, notches: int) -> bool:
    """Scroll smoothly at screen position (x, y). Negative notches = scroll down, positive = up."""
    if os.name != "nt":
        return False
    try:
        u32 = ctypes.windll.user32
        u32.SetCursorPos(int(x), int(y))
        time.sleep(0.03)
        direction = 1 if notches >= 0 else -1
        steps = max(1, min(30, abs(int(notches))))
        for _ in range(steps):
            u32.mouse_event(_MOUSEEVENTF_WHEEL, 0, 0, direction * _WHEEL_DELTA, 0)
            time.sleep(0.035)
        return True
    except Exception:
        return False


def _find_window_by_hint(hint: str) -> tuple[int, str] | None:
    if os.name != "nt":
        return None
    low_hint = re.sub(r"\s+", " ", str(hint or "").strip().lower())
    if not low_hint:
        return None
    terms = _APP_WINDOW_ALIASES.get(low_hint, (low_hint,))
    matches: list[tuple[int, int, str]] = []
    try:
        u32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

        def _cb(hwnd: int, _lp: int) -> bool:
            try:
                if not u32.IsWindowVisible(hwnd):
                    return True
                title = bctrl._get_window_title(hwnd)
                if not title or bctrl.is_hud_window_title(title):
                    return True
                tlow = title.lower()
                pid_val = ctypes.wintypes.DWORD(0)
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
                pname = bctrl._proc_name_for_pid(int(pid_val.value))
                score = 0
                for term in terms:
                    if term.endswith(".exe") and pname == term:
                        score += 10
                    elif term in tlow:
                        score += 8
                    elif pname and term in pname:
                        score += 5
                if score > 0:
                    matches.append((score, int(hwnd), title))
            except Exception:
                pass
            return True

        u32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        return None
    if not matches:
        return None
    matches.sort(key=lambda x: x[0], reverse=True)
    return matches[0][1], matches[0][2]


def _get_non_hud_foreground() -> tuple[int, str] | None:
    if os.name != "nt":
        return None
    try:
        fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        if not fg:
            return None
        title = bctrl._get_window_title(fg)
        if not title or bctrl.is_hud_window_title(title):
            return None
        return fg, title
    except Exception:
        return None


def _resolve_vk(token: str) -> int:
    t = str(token or "").strip().lower()
    if t in _KEY_VK_MAP:
        return _KEY_VK_MAP[t]
    if len(t) == 1:
        ch = t.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch)
    return 0


def _press_key_combo(keys_expr: str) -> bool:
    if os.name != "nt":
        return False
    parts = [p.strip() for p in str(keys_expr or "").split("+") if p.strip()]
    if not parts:
        return False
    vks = [_resolve_vk(p) for p in parts]
    if any(v == 0 for v in vks):
        return False
    u32 = ctypes.windll.user32
    mods = vks[:-1]
    main = vks[-1]
    try:
        for m in mods:
            u32.keybd_event(m, 0, 0, 0)
            time.sleep(0.02)
        u32.keybd_event(main, 0, 0, 0)
        time.sleep(0.03)
        u32.keybd_event(main, 0, 2, 0)
        for m in reversed(mods):
            time.sleep(0.02)
            u32.keybd_event(m, 0, 2, 0)
        return True
    except Exception:
        return False


def _launch_app_if_needed(app_name: str) -> tuple[int, str] | None:
    hit = _find_window_by_hint(app_name)
    if hit:
        return hit
    low = str(app_name or "").strip().lower()
    # Only auto-launch Notepad when explicitly requested; never launch arbitrary surprise apps from type_in_app!
    if low not in ("bloco de notas", "notepad"):
        return None
    exe = "notepad.exe"
    if os.name == "nt" and hasattr(os, "startfile"):
        try:
            subprocess.Popen([exe], shell=False)
        except Exception as exc:
            rlog.log_event("desktop", f"failed launching {exe}: {exc}", level="WARNING")
            return None
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            hit = _find_window_by_hint(app_name)
            if hit:
                return hit
            time.sleep(0.25)
    return None


def _is_protected_path(path: Path) -> bool:
    s = str(path.resolve()).lower().replace("/", "\\")
    return any(
        frag in s
        for frag in ("\\windows\\", "\\system32\\", "\\program files\\", "\\program files (x86)\\", "\\.ssh\\", "local_secrets.json")
    )


def execute(
    action: str,
    *,
    app_name: str = "bloco de notas",
    window_hint: str = "",
    text: str = "",
    direction: str = "down",
    amount: int = 6,
    keys: str = "",
    rel_x: float = 0.5,
    rel_y: float = 0.5,
    double: bool = False,
    append: bool = True,
    save_path: str = "",
    summary: str = "",
    open_in_notepad: bool = False,
) -> dict[str, Any]:
    act = str(action or "scroll").strip().lower()

    if act == "generate_defect_log":
        logs_dir = cfg.LOGS_DIR
        logs_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        fp = logs_dir / f"defect_report_{ts}.md"
        rt_tail = rlog.read_log_tail(120)
        err_lines = [ln for ln in rt_tail if "[ERROR]" in ln or "[WARNING]" in ln or "[TIMEOUT]" in ln]
        launcher_log = logs_dir / "launcher.log"
        launch_tail = (
            launcher_log.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]
            if launcher_log.is_file()
            else []
        )
        from jarvis_core import plugin_runtime as prun
        plugins = prun.list_plugins()
        broken = [p["name"] for p in plugins if p.get("tier") == "error"]
        content_lines = [
            f"# Relatório de Defeitos — JARVIS Tactical Clean HUD",
            f"- Data/Hora: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
            f"- Plugins carregados: {len(plugins)} (com erro: {len(broken)}{' — ' + ', '.join(broken) if broken else ''})",
        ]
        if summary:
            content_lines.append(f"- Observação do usuário: {summary.strip()}")
        content_lines.extend([
            "",
            f"## Erros e Avisos Recentes ({len(err_lines)})",
            "```text",
            *(err_lines[-40:] if err_lines else ["Nenhum erro ou aviso registrado em hud_runtime.log."]),
            "```",
            "",
            "## Últimas Ações do Servidor (hud_runtime.log)",
            "```text",
            *(rt_tail[-35:] if rt_tail else ["Sem registros ainda."]),
            "```",
        ])
        if launch_tail:
            content_lines.extend(["", "## Launcher Log", "```text", *launch_tail, "```"])
        fp.write_text("\n".join(content_lines) + "\n", encoding="utf-8")
        rlog.log_event("desktop", f"generated defect report {fp.name} ({len(err_lines)} warnings/errors)")
        if open_in_notepad and os.name == "nt":
            try:
                subprocess.Popen(["notepad.exe", str(fp)], shell=False)
            except Exception:
                pass
        return {
            "ok": True,
            "blocked": False,
            "path": str(fp),
            "reply": (
                f"Relatório de defeitos gerado em {fp} "
                f"({len(err_lines)} aviso(s)/erro(s) encontrados)."
                + (" Abri o relatório no Bloco de Notas." if open_in_notepad else "")
            ),
        }

    # All UI actions require apps or tela permission
    if not (perms_mod.is_allowed("apps") or perms_mod.is_allowed("tela")):
        return {
            "ok": False,
            "blocked": True,
            "reply": "Ative 'Abrir e fechar programas' ou 'Olhar a tela' na Central Moderna para usar automação de desktop.",
        }

    if act == "scroll":
        dir_low = str(direction or "down").strip().lower()
        sign = 1 if dir_low in ("up", "cima", "subir") else -1
        try:
            steps = max(1, min(25, abs(int(amount or 6))))
        except (TypeError, ValueError):
            steps = 6
        target = _find_window_by_hint(window_hint) if window_hint else _get_non_hud_foreground()
        if not target and window_hint:
            target = bctrl.find_browser_window("default", prefer_title_hint=window_hint)
        if not target:
            target = bctrl.find_browser_window("default", prefer_title_hint="youtube")
        if not target:
            return {"ok": False, "blocked": False, "reply": "Não encontrei janela ativa (fora do HUD) para rolar."}
        hwnd, title = target
        bctrl.bring_window_to_foreground(hwnd)
        rect = get_client_rect_screen(hwnd)
        if not rect:
            return {"ok": False, "blocked": False, "reply": "Não consegui obter a área visível da janela para rolar."}
        left, top, w, h = rect
        cx = left + int(w * 0.5)
        cy = top + int(h * 0.55)
        ok = wheel_screen(cx, cy, sign * steps)
        dir_pt = "cima" if sign > 0 else "baixo"
        rlog.log_event("desktop", f"scroll {dir_pt} x{steps} ok={ok} on {title[:50]}")
        return {
            "ok": ok,
            "blocked": False,
            "reply": f"Rolei a página para {dir_pt} em {title[:50]}." if ok else "Falha ao enviar rolagem de mouse.",
        }

    if act == "focus_window":
        hit = _find_window_by_hint(window_hint or app_name)
        if not hit:
            return {"ok": False, "blocked": False, "reply": f"Janela '{window_hint or app_name}' não encontrada aberta."}
        ok = bctrl.bring_window_to_foreground(hit[0])
        return {"ok": ok, "blocked": False, "reply": f"Foquei '{hit[1][:60]}'." if ok else "Não consegui focar a janela."}

    if act == "click_window":
        hit = _find_window_by_hint(window_hint or app_name) if (window_hint or app_name) else _get_non_hud_foreground()
        if not hit:
            return {"ok": False, "blocked": False, "reply": "Não encontrei a janela alvo para clicar."}
        hwnd, title = hit
        bctrl.bring_window_to_foreground(hwnd)
        rect = get_client_rect_screen(hwnd)
        if not rect:
            return {"ok": False, "blocked": False, "reply": "Não consegui obter dimensões da janela alvo."}
        left, top, w, h = rect
        rx = max(0.02, min(0.98, float(rel_x or 0.5)))
        ry = max(0.02, min(0.98, float(rel_y or 0.5)))
        ok = click_screen(left + int(w * rx), top + int(h * ry), double=double)
        rlog.log_event("desktop", f"click_window ({rx:.2f},{ry:.2f}) ok={ok} on {title[:50]}")
        return {"ok": ok, "blocked": False, "reply": f"Cliquei na janela '{title[:50]}'." if ok else "Falha ao clicar na janela."}

    if act == "press_keys":
        if window_hint:
            hit = _find_window_by_hint(window_hint)
            if hit:
                bctrl.bring_window_to_foreground(hit[0])
                time.sleep(0.06)
        ok = _press_key_combo(keys)
        rlog.log_event("desktop", f"press_keys '{keys}' ok={ok}")
        return {"ok": ok, "blocked": False, "reply": f"Enviei tecla(s) '{keys}'." if ok else f"Não consegui enviar tecla(s) '{keys}'."}

    if act == "type_in_app":
        msg = str(text or "")
        if not msg:
            return {"ok": False, "blocked": False, "reply": "Informe o texto para escrever no aplicativo."}
        target_app = str(app_name or "bloco de notas").strip()
        if "whatsapp" in target_app.lower() or re.search(r"\bzap\b", target_app.lower()):
            rlog.log_event("desktop", f"type_in_app blocked for WhatsApp safety: app={target_app}", level="WARNING")
            return {
                "ok": False,
                "blocked": True,
                "reply": "Por segurança, não digito no WhatsApp via desktop_control. Use whatsapp_control com confirmação explícita.",
            }
        hit = _launch_app_if_needed(target_app)
        if not hit:
            return {"ok": False, "blocked": False, "reply": f"Não consegui abrir ou localizar a janela de '{target_app}'."}
        hwnd, title = hit
        if not bctrl.bring_window_to_foreground(hwnd):
            return {"ok": False, "blocked": False, "reply": f"Não consegui trazer '{target_app}' para frente com segurança."}
        time.sleep(0.18)
        rect = get_client_rect_screen(hwnd)
        if rect:
            left, top, w, h = rect
            click_screen(left + int(w * 0.45), top + int(h * 0.45))
            time.sleep(0.10)

        # Safety focus guard: ensure HUD is NOT foreground before pasting
        fg = _get_non_hud_foreground()
        if not fg:
            rlog.log_event("desktop", "type_in_app aborted: foreground is HUD or missing", level="WARNING")
            return {"ok": False, "blocked": True, "reply": "Foco fora do aplicativo alvo — nenhum texto foi colado por segurança."}

        prev_clip = bctrl._get_clipboard_text()
        try:
            if not bctrl._set_clipboard_text(msg):
                return {"ok": False, "blocked": False, "reply": "Não consegui acessar a área de transferência para colar o texto."}
            if not append:
                _press_key_combo("ctrl+a")
                time.sleep(0.06)
            time.sleep(0.06)
            _press_key_combo("ctrl+v")
            time.sleep(0.12)
        finally:
            try:
                bctrl._set_clipboard_text(prev_clip)
            except Exception:
                pass

        saved_msg = ""
        if save_path:
            sp = Path(str(save_path).strip()).expanduser()
            if not sp.is_absolute():
                sp = (cfg.DATA_DIR / sp).resolve()
            if perms_mod.is_allowed("arquivos_write") and not _is_protected_path(sp):
                sp.parent.mkdir(parents=True, exist_ok=True)
                sp.write_text(msg, encoding="utf-8")
                saved_msg = f" (e salvei cópia em {sp.name})"
            else:
                saved_msg = " (cópia em disco ignorada pelas permissões)"

        rlog.log_event("desktop", f"type_in_app ok app={target_app} chars={len(msg)}")
        return {
            "ok": True,
            "blocked": False,
            "reply": f"Escrevi o texto diretamente em {target_app} ({title[:45]}){saved_msg}.",
        }

    return {"ok": False, "blocked": False, "reply": f"Ação de desktop desconhecida: {act}."}


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    p = dict(params or {})
    p.update(kwargs)
    res = execute(
        str(p.get("action") or "scroll"),
        app_name=str(p.get("app_name") or "bloco de notas"),
        window_hint=str(p.get("window_hint") or ""),
        text=str(p.get("text") or ""),
        direction=str(p.get("direction") or "down"),
        amount=int(p.get("amount") or 6) if str(p.get("amount") or "").lstrip("-").isdigit() else 6,
        keys=str(p.get("keys") or ""),
        rel_x=float(p.get("rel_x") or 0.5),
        rel_y=float(p.get("rel_y") or 0.5),
        double=bool(p.get("double", False)),
        append=bool(p.get("append", True)),
        save_path=str(p.get("save_path") or ""),
        summary=str(p.get("summary") or ""),
        open_in_notepad=bool(p.get("open_in_notepad", False)),
    )
    return str(res.get("reply") or "")
