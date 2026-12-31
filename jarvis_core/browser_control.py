"""
Clean-room Windows browser selector & smart same-tab reuse engine.
Detects installed browsers (Chrome, Edge, Brave, Firefox, Opera), lets the user
choose their preferred browser, and reuses the existing non-HUD browser window/tab
by default instead of spamming new tabs unless explicitly requested.
100% original MIT-licensed code (Python stdlib + optional pyperclip/psutil).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import shutil
import subprocess
import time
import webbrowser
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg
from jarvis_core import runtime_log as rlog

BROWSER_SPECS: list[dict[str, Any]] = [
    {
        "id": "default",
        "label": "Padrão do Windows",
        "exes": (),
        "proc_names": (),
        "title_hints": (),
        "paths": (),
    },
    {
        "id": "chrome",
        "label": "Google Chrome",
        "exes": ("chrome.exe", "google-chrome"),
        "proc_names": ("chrome.exe",),
        "title_hints": ("google chrome", " - chrome"),
        "paths": (
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        ),
    },
    {
        "id": "edge",
        "label": "Microsoft Edge",
        "exes": ("msedge.exe",),
        "proc_names": ("msedge.exe",),
        "title_hints": ("microsoft edge", " - edge"),
        "paths": (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
            r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe",
        ),
    },
    {
        "id": "brave",
        "label": "Brave",
        "exes": ("brave.exe",),
        "proc_names": ("brave.exe",),
        "title_hints": (" - brave",),
        "paths": (
            r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ),
    },
    {
        "id": "firefox",
        "label": "Mozilla Firefox",
        "exes": ("firefox.exe",),
        "proc_names": ("firefox.exe",),
        "title_hints": ("mozilla firefox", " - firefox"),
        "paths": (
            r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
            r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
            r"%LOCALAPPDATA%\Mozilla Firefox\firefox.exe",
        ),
    },
    {
        "id": "opera",
        "label": "Opera",
        "exes": ("opera.exe", "launcher.exe"),
        "proc_names": ("opera.exe",),
        "title_hints": (" - opera",),
        "paths": (
            r"%LOCALAPPDATA%\Programs\Opera\opera.exe",
            r"%LOCALAPPDATA%\Programs\Opera GX\opera.exe",
            r"%ProgramFiles%\Opera\opera.exe",
            r"%ProgramFiles%\Opera\launcher.exe",
        ),
    },
]

_SPEC_BY_ID: dict[str, dict[str, Any]] = {s["id"]: s for s in BROWSER_SPECS}
_ALL_BROWSER_PROCS: set[str] = {
    p for s in BROWSER_SPECS for p in s["proc_names"]
}
_ALL_TITLE_HINTS: tuple[str, ...] = tuple(
    h for s in BROWSER_SPECS for h in s["title_hints"]
)
_HUD_EXCLUDE_MARKERS: tuple[str, ...] = (
    "jarvis",
    "127.0.0.1:11440",
    "localhost:11440",
)

BROWSER_ALIASES: dict[str, str] = {
    "padrao": "default",
    "padrão": "default",
    "default": "default",
    "sistema": "default",
    "windows": "default",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "edge",
    "microsoft edge": "edge",
    "msedge": "edge",
    "brave": "brave",
    "firefox": "firefox",
    "mozilla": "firefox",
    "mozilla firefox": "firefox",
    "opera": "opera",
    "opera gx": "opera",
}


def normalize_browser_id(raw: str) -> str:
    low = str(raw or "").strip().lower()
    if low in _SPEC_BY_ID:
        return low
    return BROWSER_ALIASES.get(low, "default")


def _lookup_registry_app_path(exe_name: str) -> str:
    if os.name != "nt":
        return ""
    try:
        import winreg
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}") as k:
                    val, _ = winreg.QueryValueEx(k, "")
                    cand = str(val or "").strip().strip('"')
                    if cand and Path(cand).is_file():
                        return cand
            except OSError:
                continue
    except Exception:
        pass
    return ""


def resolve_browser_exe(browser_id: str) -> str:
    bid = normalize_browser_id(browser_id)
    if bid == "default":
        return ""
    spec = _SPEC_BY_ID.get(bid)
    if not spec:
        return ""
    for exe in spec["exes"]:
        which = shutil.which(exe)
        if which and Path(which).is_file():
            return which
        reg = _lookup_registry_app_path(exe)
        if reg:
            return reg
    for raw_path in spec["paths"]:
        expanded = Path(os.path.expandvars(raw_path))
        if expanded.is_file():
            return str(expanded)
    return ""


def detect_installed_browsers() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for spec in BROWSER_SPECS:
        bid = spec["id"]
        if bid == "default":
            out.append({"id": "default", "label": spec["label"], "installed": True, "exe": ""})
        else:
            exe = resolve_browser_exe(bid)
            out.append({"id": bid, "label": spec["label"], "installed": bool(exe), "exe": exe})
    return out


def _proc_name_for_pid(pid: int) -> str:
    if pid <= 0:
        return ""
    try:
        import psutil  # type: ignore
        return str(psutil.Process(pid).name() or "").strip().lower()
    except Exception:
        return ""


def _get_window_title(hwnd: int) -> str:
    if os.name != "nt":
        return ""
    try:
        u32 = ctypes.windll.user32
        length = int(u32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        u32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def is_hud_window_title(title: str) -> bool:
    low = str(title or "").lower()
    return any(marker in low for marker in _HUD_EXCLUDE_MARKERS)


def bring_window_to_foreground(hwnd: int) -> bool:
    """Safely bring a Windows HWND to foreground with AttachThreadInput fallback."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            time.sleep(0.08)
        fg = u32.GetForegroundWindow()
        if fg == hwnd:
            return True
        cur_tid = k32.GetCurrentThreadId()
        fg_tid = u32.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = u32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(u32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid:
                attached_tgt = bool(u32.AttachThreadInput(cur_tid, tgt_tid, True))
            u32.BringWindowToTop(hwnd)
            u32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                u32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                u32.AttachThreadInput(cur_tid, fg_tid, False)
        time.sleep(0.10)
        return int(u32.GetForegroundWindow() or 0) == int(hwnd)
    except Exception:
        return False


def find_browser_window(browser_id: str = "default", prefer_title_hint: str = "") -> tuple[int, str] | None:
    """Find an open, visible non-HUD browser window, preferring matching title hint."""
    if os.name != "nt":
        return None
    bid = normalize_browser_id(browser_id)
    spec = _SPEC_BY_ID.get(bid)
    allowed_procs = set(spec["proc_names"]) if (spec and bid != "default") else set(_ALL_BROWSER_PROCS)
    allowed_hints = tuple(spec["title_hints"]) if (spec and bid != "default") else _ALL_TITLE_HINTS
    pref_low = str(prefer_title_hint or "").strip().lower()

    matches: list[tuple[int, int, str]] = []
    try:
        u32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            try:
                if not u32.IsWindowVisible(hwnd):
                    return True
                title = _get_window_title(hwnd)
                if not title or is_hud_window_title(title):
                    return True
                tlow = title.lower()
                pid_val = ctypes.wintypes.DWORD(0)
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
                pname = _proc_name_for_pid(int(pid_val.value))
                is_browser = (pname in allowed_procs) or any(h in tlow for h in allowed_hints)
                if not is_browser:
                    return True
                score = 1
                if pname in allowed_procs:
                    score += 2
                if pref_low and pref_low in tlow:
                    score += 10
                matches.append((score, int(hwnd), title))
            except Exception:
                pass
            return True

        u32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
    except Exception:
        return None

    if not matches:
        return None
    matches.sort(key=lambda it: it[0], reverse=True)
    return matches[0][1], matches[0][2]


def _get_clipboard_text() -> str:
    try:
        import pyperclip  # type: ignore
        return str(pyperclip.paste() or "")
    except Exception:
        pass
    if os.name == "nt":
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=4, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return r.stdout or ""
        except Exception:
            pass
    return ""


def _set_clipboard_text(text: str) -> bool:
    try:
        import pyperclip  # type: ignore
        pyperclip.copy(str(text or ""))
        return True
    except Exception:
        pass
    if os.name == "nt":
        try:
            subprocess.run(
                ["clip"],
                input=str(text or "").encode("utf-16-le"),
                capture_output=True, timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return True
        except Exception:
            pass
    return False


def _send_vk(vk: int) -> None:
    u32 = ctypes.windll.user32
    u32.keybd_event(vk, 0, 0, 0)
    u32.keybd_event(vk, 0, 2, 0)


def _send_combo(mod_vk: int, key_vk: int) -> None:
    u32 = ctypes.windll.user32
    u32.keybd_event(mod_vk, 0, 0, 0)
    time.sleep(0.02)
    u32.keybd_event(key_vk, 0, 0, 0)
    time.sleep(0.02)
    u32.keybd_event(key_vk, 0, 2, 0)
    time.sleep(0.02)
    u32.keybd_event(mod_vk, 0, 2, 0)


def _navigate_window_same_tab(hwnd: int, url: str) -> bool:
    """Focus browser window and navigate the current active tab via Ctrl+L, paste, Enter."""
    if os.name != "nt" or not hwnd:
        return False
    prev_clip = _get_clipboard_text()
    try:
        if not bring_window_to_foreground(hwnd):
            return False
        if not _set_clipboard_text(url):
            return False
        time.sleep(0.12)
        _send_combo(0x11, 0x4C)  # Ctrl+L
        time.sleep(0.10)
        _send_combo(0x11, 0x56)  # Ctrl+V
        time.sleep(0.08)
        _send_vk(0x0D)  # Enter
        time.sleep(0.15)
        return True
    except Exception as exc:
        rlog.log_exception("browser", f"same-tab nav failed for {url}", exc)
        return False
    finally:
        try:
            _set_clipboard_text(prev_clip)
        except Exception:
            pass


def _open_url_in_new_tab_of_window(hwnd: int, url: str) -> bool:
    """Focus browser window and open URL in a brand-new tab (Ctrl+T, paste, Enter) without clobbering active tab."""
    if os.name != "nt" or not hwnd:
        return False
    prev_clip = _get_clipboard_text()
    try:
        if not bring_window_to_foreground(hwnd):
            return False
        if not _set_clipboard_text(url):
            return False
        time.sleep(0.10)
        _send_combo(0x11, 0x54)  # Ctrl+T
        time.sleep(0.22)
        _send_combo(0x11, 0x56)  # Ctrl+V
        time.sleep(0.08)
        _send_vk(0x0D)  # Enter
        time.sleep(0.15)
        return True
    except Exception as exc:
        rlog.log_exception("browser", f"new-tab nav failed for {url}", exc)
        return False
    finally:
        try:
            _set_clipboard_text(prev_clip)
        except Exception:
            pass


def open_url(
    url: str,
    *,
    new_tab: bool = False,
    prefer_site_hint: str = "",
    browser: str = "",
) -> dict[str, Any]:
    """Open URL in chosen browser, reusing an existing tab ONLY when it already matches prefer_site_hint (never clobbering unrelated work tabs)."""
    app_cfg = cfg.load_config()
    eff_browser = normalize_browser_id(browser or str(app_cfg.get("preferred_browser") or "default"))
    reuse_enabled = bool(app_cfg.get("browser_reuse_tab", True))
    want_reuse = (not new_tab) and reuse_enabled
    hint_low = str(prefer_site_hint or "").strip().lower()

    if os.name == "nt":
        hit = find_browser_window(eff_browser, prefer_title_hint=prefer_site_hint)
        if hit:
            hwnd, title = hit
            title_matches = (not hint_low) or (hint_low in title.lower())
            if want_reuse and title_matches:
                if _navigate_window_same_tab(hwnd, url):
                    rlog.log_event("browser", f"reused tab ({eff_browser}) -> {url} [{title[:60]}]")
                    return {"ok": True, "reused_tab": True, "browser": eff_browser, "window_title": title}
            elif hint_low and not title_matches:
                # Never overwrite unrelated active tab (e.g. Tripo / Gmail / GitHub); open a new tab inside the same browser window!
                if _open_url_in_new_tab_of_window(hwnd, url):
                    rlog.log_event("browser", f"opened new tab inside existing window ({eff_browser}) -> {url} [kept: {title[:50]}]")
                    return {"ok": True, "reused_tab": False, "browser": eff_browser, "window_title": title}

    # Open in a new tab / browser window
    try:
        if eff_browser != "default":
            exe = resolve_browser_exe(eff_browser)
            if exe:
                subprocess.Popen([exe, url], shell=False)
                rlog.log_event("browser", f"opened {'new tab' if new_tab else 'window'} ({eff_browser}) -> {url}")
                return {"ok": True, "reused_tab": False, "browser": eff_browser}
        if os.name == "nt" and hasattr(os, "startfile"):
            try:
                os.startfile(url)  # type: ignore[attr-defined]
                rlog.log_event("browser", f"opened {'new tab' if new_tab else 'window'} (default) -> {url}")
                return {"ok": True, "reused_tab": False, "browser": eff_browser}
            except OSError:
                pass
        webbrowser.open(url, new=2, autoraise=True)
        rlog.log_event("browser", f"opened via webbrowser ({eff_browser}) -> {url}")
        return {"ok": True, "reused_tab": False, "browser": eff_browser}
    except Exception as exc:
        rlog.log_exception("browser", f"failed opening {url}", exc)
        return {"ok": False, "reused_tab": False, "browser": eff_browser, "error": str(exc)}
