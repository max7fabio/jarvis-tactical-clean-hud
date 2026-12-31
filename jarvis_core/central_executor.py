"""
Unified Central Moderna execution engine for JARVIS Tactical Clean HUD.
Provides BOTH:
  - Native Gemini Live `functionDeclarations` + `execute_tool()`
  - Deterministic PT-BR natural-language matcher `try_match_and_execute()`
Works 100% independently of Antigravity in Brain 1 (Plugins), Brain 2 (AGY CAD),
and Brain 3 (AGY Total), strictly enforcing Central Moderna granular permissions.
100% original MIT-licensed code (Python stdlib core + optional ddgs/PIL/psutil).
"""
from __future__ import annotations

import ctypes
import html as _html
import io
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis_core import antigravity_jobs as agy_jm
from jarvis_core import browser_control as bctrl
from jarvis_core import cad_context as ccm
from jarvis_core import config as cfg
from jarvis_core import gemini_client as gclient
from jarvis_core import hardware_autonomy as hw_auto
from jarvis_core import permissions as perms_mod
from jarvis_core import plugin_runtime as prun
from jarvis_core import runtime_log as rlog
from jarvis_core import voice_engine as v_eng

_APP_ALIASES: dict[str, tuple[str, str]] = {
    "bloco de notas": ("notepad.exe", "notepad.exe"),
    "notepad": ("notepad.exe", "notepad.exe"),
    "calculadora": ("calc.exe", "calculatorapp.exe"),
    "calc": ("calc.exe", "calculatorapp.exe"),
    "explorador": ("explorer.exe", "explorer.exe"),
    "explorador de arquivos": ("explorer.exe", "explorer.exe"),
    "arquivos": ("explorer.exe", "explorer.exe"),
    "explorer": ("explorer.exe", "explorer.exe"),
    "paint": ("mspaint.exe", "mspaint.exe"),
    "mspaint": ("mspaint.exe", "mspaint.exe"),
    "terminal": ("wt.exe", "windowsterminal.exe"),
    "wt": ("wt.exe", "windowsterminal.exe"),
    "cmd": ("cmd.exe", "cmd.exe"),
    "prompt de comando": ("cmd.exe", "cmd.exe"),
    "powershell": ("powershell.exe", "powershell.exe"),
    "chrome": ("chrome.exe", "chrome.exe"),
    "google chrome": ("chrome.exe", "chrome.exe"),
    "edge": ("msedge.exe", "msedge.exe"),
    "microsoft edge": ("msedge.exe", "msedge.exe"),
    "firefox": ("firefox.exe", "firefox.exe"),
    "word": ("winword.exe", "winword.exe"),
    "excel": ("excel.exe", "excel.exe"),
    "powerpoint": ("powerpnt.exe", "powerpnt.exe"),
    "outlook": ("outlook.exe", "outlook.exe"),
    "vscode": ("code", "code.exe"),
    "vs code": ("code", "code.exe"),
    "visual studio code": ("code", "code.exe"),
    "code": ("code", "code.exe"),
    "spotify": ("spotify.exe", "spotify.exe"),
    "discord": ("discord.exe", "discord.exe"),
    "whatsapp": ("whatsapp:", "whatsapp.exe"),
    "steam": ("steam.exe", "steam.exe"),
    "vlc": ("vlc.exe", "vlc.exe"),
    "obs": ("obs64.exe", "obs64.exe"),
    "blender": ("blender.exe", "blender.exe"),
    "solidworks": ("SLDWORKS.exe", "SLDWORKS.exe"),
    "catia": ("CNEXT.exe", "CNEXT.exe"),
    "autocad": ("acad.exe", "acad.exe"),
    "configuracoes": ("ms-settings:", "systemsettings.exe"),
    "configurações": ("ms-settings:", "systemsettings.exe"),
    "settings": ("ms-settings:", "systemsettings.exe"),
    "gerenciador de tarefas": ("taskmgr.exe", "taskmgr.exe"),
    "taskmgr": ("taskmgr.exe", "taskmgr.exe"),
    "captura": ("snippingtool.exe", "snippingtool.exe"),
    "ferramenta de captura": ("snippingtool.exe", "snippingtool.exe"),
}

_PROTECTED_PROCS = {
    "explorer.exe",
    "svchost.exe",
    "csrss.exe",
    "lsass.exe",
    "wininit.exe",
    "dwm.exe",
    "services.exe",
    "winlogon.exe",
    "smss.exe",
    "system",
    "registry",
    "idle",
    "python.exe",
    "pythonw.exe",
}

_SITE_SHORTCUTS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "whatsapp": "https://web.whatsapp.com",
    "whatsapp web": "https://web.whatsapp.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "google ai studio": "https://aistudio.google.com/apikey",
    "ai studio": "https://aistudio.google.com/apikey",
    "chatgpt": "https://chatgpt.com",
    "gemini": "https://gemini.google.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "drive": "https://drive.google.com",
    "google drive": "https://drive.google.com",
    "netflix": "https://www.netflix.com",
    "spotify web": "https://open.spotify.com",
    "linkedin": "https://www.linkedin.com",
    "instagram": "https://www.instagram.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
}

_START_MENU_LOCK = threading.Lock()
_START_MENU_CACHE: tuple[float, dict[str, Path]] = (0.0, {})


def _blocked(label: str, action_type: str = "permission") -> dict[str, Any]:
    return {
        "ok": False,
        "blocked": True,
        "badge": "[🛡 PERMISSÃO BLOQUEADA]",
        "model": "permissions-guard",
        "action_type": action_type,
        "reply": f"A permissão '{label}' está desativada na Central Moderna. Ative-a para eu executar essa ação.",
    }


def _safe_int(val: Any, default: int = 15) -> int:
    try:
        if val is None or val == "":
            return default
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _open_url_foreground(
    url: str,
    *,
    new_tab: bool = False,
    prefer_site_hint: str = "",
    browser: str = "",
) -> dict[str, Any]:
    """Open URL in preferred browser, reusing the active non-HUD tab unless new_tab=True."""
    return bctrl.open_url(
        url,
        new_tab=new_tab,
        prefer_site_hint=prefer_site_hint,
        browser=browser,
    )


def _scan_start_menu_shortcuts() -> dict[str, Path]:
    now = time.monotonic()
    with _START_MENU_LOCK:
        ts, data = _START_MENU_CACHE
        if data and (now - ts) < 300.0:
            return dict(data)
    found: dict[str, Path] = {}
    if os.name == "nt":
        roots = [
            Path(os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs")),
            Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs")),
        ]
        for root in roots:
            if not root.is_dir():
                continue
            try:
                for lnk in root.rglob("*.lnk"):
                    found[lnk.stem.strip().lower()] = lnk
            except Exception:
                continue
    with _START_MENU_LOCK:
        globals()["_START_MENU_CACHE"] = (now, found)
    return dict(found)


def _lookup_app_path_registry(exe_name: str) -> str:
    if os.name != "nt":
        return ""
    try:
        import winreg
        cand = exe_name if exe_name.lower().endswith(".exe") else f"{exe_name}.exe"
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{cand}") as k:
                    val, _ = winreg.QueryValueEx(k, "")
                    if val and Path(str(val)).is_file():
                        return str(val)
            except OSError:
                continue
    except Exception:
        pass
    return ""


def _resolve_app_target(raw_name: str) -> tuple[str, str]:
    """Return (launch_target, exe_hint) for an application name."""
    low = re.sub(r"\s+", " ", str(raw_name or "").strip().lower()).strip(" .!?")
    low = re.sub(r"^(?:o|a|um|uma)\s+", "", low).strip()
    if not low:
        return "", ""
    if low in _APP_ALIASES:
        return _APP_ALIASES[low]
    for alias, pair in _APP_ALIASES.items():
        if low == alias or (len(low) >= 4 and low in alias):
            return pair
    # Direct executable / PATH
    which = shutil.which(low) or shutil.which(f"{low}.exe")
    if which:
        return which, Path(which).name
    reg = _lookup_app_path_registry(low)
    if reg:
        return reg, Path(reg).name
    # Start Menu shortcut match
    shortcuts = _scan_start_menu_shortcuts()
    if low in shortcuts:
        return str(shortcuts[low]), f"{low}.exe"
    for name, path in shortcuts.items():
        if low in name:
            return str(path), f"{name}.exe"
    return "", ""


def _list_running_apps() -> list[str]:
    names: set[str] = set()
    try:
        import psutil  # type: ignore
        for p in psutil.process_iter(["name"]):
            n = str((p.info or {}).get("name") or "").strip()
            if n and n.lower() not in _PROTECTED_PROCS:
                names.add(n)
    except Exception:
        if os.name == "nt":
            try:
                r = subprocess.run(
                    ["tasklist", "/FO", "CSV", "/NH"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=6, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                for ln in (r.stdout or "").splitlines():
                    if ln.startswith('"'):
                        n = ln.split('"', 2)[1].strip()
                        if n and n.lower() not in _PROTECTED_PROCS:
                            names.add(n)
            except Exception:
                pass
    return sorted(names)[:30]


def _manage_apps(action: str, app_name: str = "") -> dict[str, Any]:
    if not perms_mod.is_allowed("apps"):
        return _blocked("Abrir e fechar programas", "apps")

    act = str(action or "open").strip().lower()
    if act == "list_running":
        apps = _list_running_apps()
        txt = (
            f"Programas em execução agora ({len(apps)}): " + ", ".join(apps)
            if apps
            else "Não encontrei aplicativos de usuário listados no momento."
        )
        return {"ok": True, "blocked": False, "badge": "[💻 APPS ATIVOS]", "model": "central-apps", "action_type": "apps", "reply": txt}

    clean = str(app_name or "").strip()
    if not clean:
        return {"ok": False, "blocked": False, "badge": "[💻 APPS]", "model": "central-apps", "action_type": "apps", "reply": "Informe o nome do programa."}

    target, exe_hint = _resolve_app_target(clean)
    if act == "close":
        exe = (exe_hint or (clean if clean.lower().endswith(".exe") else f"{clean}.exe")).strip()
        if exe.lower() in _PROTECTED_PROCS:
            return {
                "ok": False,
                "blocked": True,
                "badge": "[🛡 PROTEÇÃO IMUTÁVEL]",
                "model": "permissions-guard",
                "action_type": "apps",
                "reply": f"O processo '{exe}' é protegido do sistema e não pode ser encerrado.",
            }
        if os.name != "nt":
            return {"ok": False, "blocked": False, "badge": "[💻 APPS]", "model": "central-apps", "action_type": "apps", "reply": "Fechamento de apps disponível apenas no Windows."}
        try:
            r = subprocess.run(
                ["taskkill", "/IM", exe, "/T"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if r.returncode == 0:
                return {"ok": True, "blocked": False, "badge": "[💻 APP FECHADO]", "model": "central-apps", "action_type": "apps", "reply": f"Pronto, enviei o fechamento para {clean} ({exe})."}
            return {"ok": False, "blocked": False, "badge": "[💻 APPS]", "model": "central-apps", "action_type": "apps", "reply": f"Não encontrei '{exe}' aberto para fechar."}
        except Exception as exc:
            return {"ok": False, "blocked": False, "badge": "[💻 APPS]", "model": "central-apps", "action_type": "apps", "reply": f"Erro ao fechar {clean}: {exc}"}

    # Open action (visibly in foreground!)
    if not target:
        return {
            "ok": False,
            "blocked": False,
            "badge": "[💻 APP NÃO ENCONTRADO]",
            "model": "central-apps",
            "action_type": "apps",
            "reply": f"Não encontrei o programa '{clean}' instalado no Windows ou no Menu Iniciar.",
        }
    try:
        if os.name == "nt" and hasattr(os, "startfile"):
            os.startfile(target)  # type: ignore[attr-defined]
        else:
            subprocess.Popen([target], shell=False)
        return {
            "ok": True,
            "blocked": False,
            "badge": "[💻 APP ABERTO]",
            "model": "central-apps",
            "action_type": "apps",
            "reply": f"Pronto, abri {clean} na sua tela.",
        }
    except Exception as exc:
        try:
            subprocess.Popen(target, shell=True)
            return {"ok": True, "blocked": False, "badge": "[💻 APP ABERTO]", "model": "central-apps", "action_type": "apps", "reply": f"Pronto, abri {clean}."}
        except Exception:
            return {"ok": False, "blocked": False, "badge": "[💻 ERRO AO ABRIR]", "model": "central-apps", "action_type": "apps", "reply": f"Não consegui abrir {clean}: {exc}"}


def _is_safe_public_url(url: str) -> tuple[bool, str]:
    """Strict Anti-SSRF guard: allows only public HTTP/HTTPS targets."""
    try:
        parsed = urllib.parse.urlparse(str(url or "").strip())
    except Exception:
        return False, "URL inválida."
    if parsed.scheme.lower() not in ("http", "https"):
        return False, f"Protocolo bloqueado pelo guarda anti-SSRF: {parsed.scheme or '(vazio)'}."
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "Host ausente na URL."
    if host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal")):
        return False, "Acesso a endereços locais/internos bloqueado pelo guarda anti-SSRF."
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError:
        return False, f"Não foi possível resolver o host '{host}'."
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, "Endereço IP inválido."
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False, f"Endereço IP privado/reservado bloqueado ({ip_str}) pelo guarda anti-SSRF."
    return True, ""


def _ddg_search(query: str, max_results: int = 5, timeout_s: float = 5.0) -> list[dict[str, str]]:
    """Non-blocking web search with strict timeout so it never hangs REST or Live sessions."""
    holder: dict[str, Any] = {"items": []}

    def _worker() -> None:
        try:
            from ddgs import DDGS  # type: ignore
            with DDGS() as ddgs:
                items = list(ddgs.text(str(query or "").strip(), max_results=max_results))
            out: list[dict[str, str]] = []
            for it in items:
                out.append({
                    "title": str(it.get("title") or "").strip(),
                    "url": str(it.get("href") or it.get("link") or "").strip(),
                    "body": str(it.get("body") or it.get("snippet") or "").strip(),
                })
            holder["items"] = out
        except Exception as exc:
            rlog.log_event("central_web", f"ddg search error: {exc}", level="WARNING")

    t = threading.Thread(target=_worker, daemon=True, name="ddg-search")
    t.start()
    t.join(timeout=max(1.0, float(timeout_s)))
    if t.is_alive():
        rlog.log_event("central_web", f"ddg search timeout after {timeout_s:.1f}s query={query!r}", level="WARNING")
        return []
    return list(holder.get("items") or [])


def quick_web_context(query: str, max_results: int = 4) -> str:
    """Return compact web search snippets for injecting live context into LLM replies."""
    if not perms_mod.is_allowed("internet"):
        return ""
    hits = _ddg_search(query, max_results=max_results)
    if not hits:
        return ""
    lines = [
        f"[{i}] {h['title']} ({h['url']}): {h['body'][:240]}"
        for i, h in enumerate(hits, start=1)
    ]
    return "[CONTEXTO WEB AO VIVO]\n" + "\n".join(lines)


def _read_public_page(url: str) -> tuple[bool, str]:
    safe, reason = _is_safe_public_url(url)
    if not safe:
        return False, reason
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JARVIS-HUD/3.4"},
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            raw = resp.read(160_000).decode("utf-8", errors="ignore")
        raw = re.sub(r"<(script|style|noscript|svg)[^>]*>[\s\S]*?</\1>", " ", raw, flags=re.I)
        txt = re.sub(r"<[^>]+>", " ", raw)
        txt = _html.unescape(re.sub(r"\s+", " ", txt)).strip()
        return True, txt[:2200] if txt else "Página sem texto legível."
    except Exception as exc:
        return False, f"Erro ao ler página: {str(exc)[:140]}"


def _tab_label(res: Any, new_tab: bool) -> str:
    if isinstance(res, dict) and res.get("reused_tab"):
        return "na mesma aba"
    if new_tab:
        return "em uma nova aba"
    return "no navegador"


def _web_navigate_and_search(
    action: str,
    target: str = "",
    query: str = "",
    analyze: bool = False,
    new_tab: bool = False,
    browser: str = "",
    autoplay: bool = False,
) -> dict[str, Any]:
    if not perms_mod.is_allowed("internet"):
        return _blocked("Abrir sites, pesquisar e Web Read", "internet")

    act = str(action or "open_url").strip().lower()
    tgt = str(target or "").strip()
    q = str(query or "").strip()

    if act == "youtube":
        direct_watch = ""
        if q and autoplay:
            try:
                from jarvis_plugins import youtube_controller as ytc
                direct_watch = ytc._resolve_youtube_watch_url(q)
            except Exception:
                direct_watch = ""
        url = direct_watch or (
            f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
            if q
            else "https://www.youtube.com"
        )
        nav_res = _open_url_foreground(url, new_tab=new_tab, prefer_site_hint="youtube", browser=browser)
        where = _tab_label(nav_res, new_tab)
        rlog.log_event("central_web", f"youtube q={q!r} new_tab={new_tab} analyze={analyze} autoplay={bool(direct_watch)} reused={isinstance(nav_res, dict) and bool(nav_res.get('reused_tab'))}")
        if direct_watch:
            reply = f"Pronto, abri e dei play direto em '{q}' no YouTube {where}."
        else:
            reply = f"Pronto, abri o YouTube {where}{(' pesquisando por ' + q) if q else ''}."
        if q and analyze:
            hits = _ddg_search(f"{q} youtube", max_results=3, timeout_s=4.5)
            if hits:
                bullets = "\n".join(f"• {h['title']}: {h['body'][:160]}" for h in hits)
                reply += f"\n\nResumo rápido encontrado na web:\n{bullets}"
        return {"ok": True, "blocked": False, "badge": "[🌐 YOUTUBE]", "model": "central-web", "action_type": "web", "reply": reply}

    if act == "google_search":
        term = q or tgt
        if not term:
            nav_res = _open_url_foreground("https://www.google.com", new_tab=new_tab, prefer_site_hint="google", browser=browser)
            where = _tab_label(nav_res, new_tab)
            return {"ok": True, "blocked": False, "badge": "[🌐 GOOGLE]", "model": "central-web", "action_type": "web", "reply": f"Pronto, abri o Google {where}."}
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(term)}"
        nav_res = _open_url_foreground(url, new_tab=new_tab, prefer_site_hint="google", browser=browser)
        where = _tab_label(nav_res, new_tab)
        rlog.log_event("central_web", f"google_search q={term!r} new_tab={new_tab} analyze={analyze}")
        reply = f"Pronto, abri a pesquisa no Google {where} para '{term}'."
        if analyze:
            hits = _ddg_search(term, max_results=4, timeout_s=4.5)
            if hits:
                reply += "\n\nPrincipais resultados:\n" + "\n".join(f"• {h['title']} — {h['body'][:180]}" for h in hits)
        return {"ok": True, "blocked": False, "badge": "[🔍 PESQUISA GOOGLE]", "model": "central-web", "action_type": "web", "reply": reply}

    if act == "web_search":
        term = q or tgt
        if not term:
            return {"ok": False, "blocked": False, "badge": "[🔍 PESQUISA WEB]", "model": "central-web", "action_type": "web", "reply": "Informe o que você deseja pesquisar."}
        hits = _ddg_search(term, max_results=5, timeout_s=5.0)
        if not hits:
            return {"ok": False, "blocked": False, "badge": "[🔍 PESQUISA WEB]", "model": "central-web", "action_type": "web", "reply": f"Não encontrei resultados ao vivo para '{term}' agora."}
        lines = [f"[{i}] {h['title']} — {h['body'][:190]} ({h['url']})" for i, h in enumerate(hits, start=1)]
        return {
            "ok": True,
            "blocked": False,
            "badge": "[🔍 PESQUISA WEB]",
            "model": "central-web",
            "action_type": "web",
            "reply": f"Resultados ao vivo para '{term}':\n" + "\n".join(lines),
        }

    if act == "read_page":
        url = tgt if tgt.startswith(("http://", "https://")) else f"https://{tgt}" if tgt else ""
        ok, text = _read_public_page(url)
        badge = "[📖 WEB READ]" if ok else "[🛡 ANTI-SSRF / ERRO]"
        return {"ok": ok, "blocked": (not ok and "anti-SSRF" in text), "badge": badge, "model": "central-web", "action_type": "web", "reply": text}

    # Default: open_url or known site shortcut
    low = tgt.lower().strip(" .!?")
    if low in _SITE_SHORTCUTS:
        url = _SITE_SHORTCUTS[low]
        nav_res = _open_url_foreground(url, new_tab=new_tab, prefer_site_hint=low, browser=browser)
        where = _tab_label(nav_res, new_tab)
        rlog.log_event("central_web", f"open shortcut={low} new_tab={new_tab}")
        return {"ok": True, "blocked": False, "badge": "[🌐 SITE ABERTO]", "model": "central-web", "action_type": "web", "reply": f"Pronto, abri {low.title()} {where}."}
    if tgt.startswith(("http://", "https://")):
        nav_res = _open_url_foreground(tgt, new_tab=new_tab, browser=browser)
        where = _tab_label(nav_res, new_tab)
        rlog.log_event("central_web", f"open url={tgt} new_tab={new_tab}")
        return {"ok": True, "blocked": False, "badge": "[🌐 NAVEGADOR]", "model": "central-web", "action_type": "web", "reply": f"Pronto, abri {tgt} {where}."}
    if "." in low and " " not in low:
        url = f"https://{tgt}"
        nav_res = _open_url_foreground(url, new_tab=new_tab, browser=browser)
        where = _tab_label(nav_res, new_tab)
        rlog.log_event("central_web", f"open domain={url} new_tab={new_tab}")
        return {"ok": True, "blocked": False, "badge": "[🌐 NAVEGADOR]", "model": "central-web", "action_type": "web", "reply": f"Pronto, abri {url} {where}."}
    return {"ok": False, "blocked": False, "badge": "[🌐 SITE]", "model": "central-web", "action_type": "web", "reply": f"Não reconheci o site '{tgt}'."}


def _volume_key(vk_code: int, taps: int = 1) -> bool:
    if os.name != "nt":
        return False
    try:
        u32 = ctypes.windll.user32
        for _ in range(max(1, taps)):
            u32.keybd_event(vk_code, 0, 0, 0)
            u32.keybd_event(vk_code, 0, 2, 0)
        return True
    except Exception:
        return False


def _notes_reminders_office_sound(
    action: str,
    text: str = "",
    title: str = "",
    minutes: int = 15,
    item_id: str = "",
    file_path: str = "",
) -> dict[str, Any]:
    if not perms_mod.is_allowed("dia_a_dia"):
        return _blocked("Lembretes, notas, Office e som", "dia_a_dia")

    act = str(action or "list_notes").strip().lower()
    if act in ("volume_up", "volume_down", "volume_mute"):
        if act == "volume_up":
            ok = _volume_key(0xAF, taps=5)
            msg = "Aumentei o volume do Windows." if ok else "Controle de volume indisponível neste sistema."
        elif act == "volume_down":
            ok = _volume_key(0xAE, taps=5)
            msg = "Diminuí o volume do Windows." if ok else "Controle de volume indisponível neste sistema."
        else:
            ok = _volume_key(0xAD, taps=1)
            msg = "Alternei o mudo do sistema." if ok else "Controle de volume indisponível neste sistema."
        return {"ok": ok, "blocked": False, "badge": "[🔊 SOM WINDOWS]", "model": "central-sound", "action_type": "sound", "reply": msg}

    if act in ("office_create_docx", "office_create_xlsx", "office_list_docs"):
        from jarvis_plugins import office_automation as oa
        mapped = act.replace("office_", "")
        out = oa.run({"action": mapped, "title": title, "content": text, "file_path": file_path})
        return {"ok": True, "blocked": False, "badge": "[📄 OFFICE]", "model": "office-automation", "action_type": "office", "reply": out}

    from jarvis_plugins import reminders_notes as rn
    out = rn.run({"action": act, "text": text, "title": title, "minutes": minutes, "item_id": item_id})
    badge = "[⏰ LEMBRETE]" if "reminder" in act else ("[🔔 NOTIFICAÇÃO]" if act == "notify_windows" else "[📝 NOTAS]")
    return {"ok": True, "blocked": False, "badge": badge, "model": "reminders-notes", "action_type": "notes", "reply": out}


def _enumerate_drives() -> list[dict[str, Any]]:
    drives: list[str] = []
    if os.name == "nt":
        try:
            bitmask = ctypes.windll.kernel32.GetLogicalDrives()
            for idx in range(26):
                if bitmask & (1 << idx):
                    drives.append(f"{chr(65 + idx)}:\\")
        except Exception:
            pass
    if not drives:
        try:
            import psutil  # type: ignore
            drives = [p.mountpoint for p in psutil.disk_partitions(all=False) if p.mountpoint]
        except Exception:
            drives = ["/"]
    out: list[dict[str, Any]] = []
    for drv in drives:
        try:
            usage = shutil.disk_usage(drv)
            tot_gb = round(usage.total / (1024 ** 3), 1)
            free_gb = round(usage.free / (1024 ** 3), 1)
            used_pct = round(((usage.total - usage.free) / usage.total) * 100.0, 1) if usage.total > 0 else 0.0
            out.append({"drive": drv, "total_gb": tot_gb, "free_gb": free_gb, "used_pct": used_pct})
        except OSError:
            continue
    return out


def _list_drives() -> dict[str, Any]:
    allow_other = perms_mod.is_allowed("outros_drives")
    all_drives = _enumerate_drives()
    if os.name == "nt" and not allow_other:
        visible = [d for d in all_drives if d["drive"].upper().startswith("C:")]
        note = " (Outros discos como G: e D: estão bloqueados na Central Moderna.)"
    else:
        visible = all_drives
        note = ""
    if not visible:
        return {"ok": False, "blocked": not allow_other, "badge": "[💾 DISCOS]", "model": "central-drives", "action_type": "drives", "reply": f"Nenhum disco disponível.{note}"}
    lines = [f"• {d['drive']} — {d['free_gb']} GB livres de {d['total_gb']} GB ({d['used_pct']}% usado)" for d in visible]
    return {
        "ok": True,
        "blocked": False,
        "badge": "[💾 DISCOS]",
        "model": "central-drives",
        "action_type": "drives",
        "reply": f"Discos disponíveis ({len(visible)}):{note}\n" + "\n".join(lines),
    }


def _is_immutable_protected_path(path: Path) -> bool:
    s = str(path.resolve()).lower().replace("/", "\\")
    protected_fragments = (
        "\\windows\\",
        "\\windows",
        "\\program files\\",
        "\\program files (x86)\\",
        "\\programdata\\",
        "\\system32\\",
        "\\.ssh\\",
        "local_secrets.json",
        "permissions.json",
    )
    if s.endswith(("\\windows", "\\system32", "\\program files", "\\program files (x86)")):
        return True
    return any(frag in s for frag in protected_fragments)


def _resolve_user_path(raw: str, cwd: str = "") -> Path:
    s = str(raw or "").strip().strip('"').strip("'")
    low = s.lower()
    if not s or low in ("workspace", "projeto", "pasta atual"):
        return Path(cwd) if cwd else cfg.USER_DATA_DIR
    if low in ("desktop", "area de trabalho", "área de trabalho"):
        return Path.home() / "Desktop"
    if low in ("documentos", "documents", "meus documentos"):
        return Path.home() / "Documents"
    if low in ("downloads", "download"):
        return Path.home() / "Downloads"
    p = Path(s).expanduser()
    if not p.is_absolute():
        base = Path(cwd) if cwd else cfg.USER_DATA_DIR
        return (base / p).resolve()
    return p.resolve()


def _manage_files(action: str, path_str: str = "", content: str = "", cwd: str = "") -> dict[str, Any]:
    act = str(action or "list_dir").strip().lower()
    target = _resolve_user_path(path_str, cwd=cwd)

    if os.name == "nt":
        drive = target.drive.upper()
        if drive and drive != "C:" and not perms_mod.is_allowed("outros_drives"):
            return _blocked("Outros discos (G:, D:, pendrives)", "files")

    if act in ("list_dir", "read_file"):
        if not perms_mod.is_allowed("arquivos_read"):
            return _blocked("Nível de acesso a arquivos e pastas (leitura)", "files")
        if act == "list_dir":
            if not target.is_dir():
                return {"ok": False, "blocked": False, "badge": "[📁 ARQUIVOS]", "model": "central-files", "action_type": "files", "reply": f"Pasta não encontrada: {target}"}
            items = sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:35]
            lines = [f"{'📁' if it.is_dir() else '📄'} {it.name}" for it in items]
            return {"ok": True, "blocked": False, "badge": "[📁 PASTA]", "model": "central-files", "action_type": "files", "reply": f"Conteúdo de {target} ({len(items)} itens):\n" + ("\n".join(lines) or "(pasta vazia)")}
        if not target.is_file():
            return {"ok": False, "blocked": False, "badge": "[📄 ARQUIVO]", "model": "central-files", "action_type": "files", "reply": f"Arquivo não encontrado: {target}"}
        if _is_immutable_protected_path(target) and target.name.lower() in ("local_secrets.json", "permissions.json"):
            return {"ok": False, "blocked": True, "badge": "[🛡 PROTEÇÃO IMUTÁVEL]", "model": "permissions-guard", "action_type": "files", "reply": "Este arquivo de credenciais/permissões é protegido e não pode ser exposto."}
        txt = target.read_text(encoding="utf-8", errors="replace")[:2000]
        return {"ok": True, "blocked": False, "badge": "[📄 ARQUIVO]", "model": "central-files", "action_type": "files", "reply": f"Conteúdo de {target.name}:\n{txt}"}

    if act == "write_file":
        if not perms_mod.is_allowed("arquivos_write"):
            return _blocked("Nível de acesso a arquivos e pastas (gravação)", "files")
        if _is_immutable_protected_path(target):
            return {"ok": False, "blocked": True, "badge": "[🛡 PROTEÇÃO IMUTÁVEL]", "model": "permissions-guard", "action_type": "files", "reply": f"Gravação bloqueada em caminho protegido do sistema: {target}"}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(content or ""), encoding="utf-8")
        return {"ok": True, "blocked": False, "badge": "[💾 ARQUIVO SALVO]", "model": "central-files", "action_type": "files", "reply": f"Arquivo salvo em {target}."}

    if act == "recycle_delete":
        if not perms_mod.is_allowed("arquivos_delete"):
            return _blocked("Nível de acesso a arquivos e pastas (Lixeira segura)", "files")
        if _is_immutable_protected_path(target):
            return {"ok": False, "blocked": True, "badge": "[🛡 PROTEÇÃO IMUTÁVEL]", "model": "permissions-guard", "action_type": "files", "reply": f"Exclusão bloqueada em caminho protegido do sistema: {target}"}
        if not target.exists():
            return {"ok": False, "blocked": False, "badge": "[🗑 LIXEIRA]", "model": "central-files", "action_type": "files", "reply": f"Caminho não encontrado: {target}"}
        if os.name == "nt":
            safe_p = str(target).replace("'", "''")
            op_kind = "DeleteDirectory" if target.is_dir() else "DeleteFile"
            ps = (
                "Add-Type -AssemblyName Microsoft.VisualBasic; "
                f"[Microsoft.VisualBasic.FileIO.FileSystem]::{op_kind}('{safe_p}', 'OnlyErrorDialogs', 'SendToRecycleBin')"
            )
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if r.returncode == 0:
                return {"ok": True, "blocked": False, "badge": "[🗑 LIXEIRA SEGURA]", "model": "central-files", "action_type": "files", "reply": f"Movido para a Lixeira do Windows com segurança: {target.name}"}
            return {"ok": False, "blocked": False, "badge": "[🗑 LIXEIRA]", "model": "central-files", "action_type": "files", "reply": f"Erro ao mover para a Lixeira: {(r.stderr or r.stdout)[:160]}"}
        return {"ok": False, "blocked": False, "badge": "[🗑 LIXEIRA]", "model": "central-files", "action_type": "files", "reply": "Lixeira segura disponível apenas no Windows."}

    return {"ok": False, "blocked": False, "badge": "[📁 ARQUIVOS]", "model": "central-files", "action_type": "files", "reply": f"Ação de arquivo desconhecida: {act}"}


def _capture_screen_jpeg() -> bytes:
    try:
        from PIL import ImageGrab  # type: ignore
        img = ImageGrab.grab()
        if img.width > 1280:
            ratio = 1280.0 / img.width
            img = img.resize((1280, max(1, int(img.height * ratio))))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=78)
        return buf.getvalue()
    except Exception:
        pass
    if os.name == "nt":
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tf:
            tmp_p = Path(tf.name)
        try:
            sp = str(tmp_p).replace("'", "''")
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
                "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
                "$bmp=New-Object System.Drawing.Bitmap($b.Width,$b.Height); "
                "$g=[System.Drawing.Graphics]::FromImage($bmp); "
                "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); "
                f"$bmp.Save('{sp}',[System.Drawing.Imaging.ImageFormat]::Jpeg); "
                "$g.Dispose(); $bmp.Dispose();"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if tmp_p.is_file() and tmp_p.stat().st_size > 1000:
                return tmp_p.read_bytes()
        finally:
            tmp_p.unlink(missing_ok=True)
    return b""


def _inspect_screen(question: str = "") -> dict[str, Any]:
    if not perms_mod.is_allowed("tela"):
        return _blocked("Olhar a tela (Visão / UI Automation)", "screen")
    img_bytes = _capture_screen_jpeg()
    if not img_bytes:
        return {"ok": False, "blocked": False, "badge": "[👁 VISÃO]", "model": "central-vision", "action_type": "screen", "reply": "Não consegui capturar a tela agora."}
    prompt = str(question or "").strip() or "Descreva de forma direta e natural em português do Brasil o que está aberto na tela agora."
    ok, txt, mod = gclient.analyze_image(img_bytes, prompt, mime_type="image/jpeg")
    if not ok:
        return {"ok": False, "blocked": False, "badge": "[👁 VISÃO]", "model": "central-vision", "action_type": "screen", "reply": f"Capturei a tela, mas não consegui analisar agora: {txt}"}
    return {"ok": True, "blocked": False, "badge": f"[👁 VISÃO · {mod}]", "model": mod, "action_type": "screen", "reply": txt}


def _prepare_email(to: str = "", subject: str = "", body: str = "", open_client: bool = False) -> dict[str, Any]:
    if not perms_mod.is_allowed("email"):
        return _blocked("Preparar e-mails", "email")
    draft_dir = cfg.DATA_DIR / "email_drafts"
    draft_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (subject or to or "rascunho")[:28]).strip("_") or "rascunho"
    fp = draft_dir / f"{ts}_{slug}.txt"
    draft_txt = (
        f"Para: {str(to or '(definir)').strip()}\n"
        f"Assunto: {str(subject or '(sem assunto)').strip()}\n"
        f"Criado em: {datetime.now().strftime('%d/%m/%Y %H:%M')}\n"
        "---\n"
        f"{str(body or '').strip()}\n"
    )
    fp.write_text(draft_txt, encoding="utf-8")
    if open_client:
        params = urllib.parse.urlencode({"subject": subject or "", "body": body or ""})
        _open_url_foreground(f"mailto:{urllib.parse.quote(to or '')}?{params}")
    return {
        "ok": True,
        "blocked": False,
        "badge": "[✉ RASCUNHO DE E-MAIL]",
        "model": "central-email",
        "action_type": "email",
        "reply": f"Rascunho de e-mail salvo para revisão em {fp.name} (nunca envio automaticamente).",
    }


def _switch_voice(voice_text: str, ai_mode: str = "cloud_free") -> dict[str, Any]:
    cand = v_eng.resolve_voice_command(f"voz {voice_text}", ai_mode=ai_mode)
    if not cand:
        low = str(voice_text or "").strip().lower()
        cand = low if low in v_eng.VOICE_CATALOG else None
    if not cand or cand not in v_eng.VOICE_CATALOG:
        return {"ok": False, "blocked": False, "badge": "[🔊 VOZ]", "model": "voice-router", "action_type": "voice", "reply": f"Não encontrei a voz '{voice_text}'. Opções: Charon, Fenrir, Orus, Puck, Aoede, Kore, Leda, Zephyr."}
    cfg.save_config({"voice_engine": cand})
    vlabel = str(v_eng.VOICE_CATALOG[cand]["label"]).split("(", 1)[0].strip()
    return {
        "ok": True,
        "blocked": False,
        "badge": "[🔊 VOZ ATUALIZADA]",
        "model": "voice-router",
        "action_type": "voice",
        "set_voice": cand,
        "reply": f"Pronto, alterei minha voz para {vlabel}. Como posso ajudar você agora?",
    }


def _delegate_antigravity(task: str, domain: str = "general", cwd: str = "") -> dict[str, Any]:
    br = ccm.load_brain_routing()
    agy_bin = hw_auto.find_agy_cli()
    bmode = str(br.get("brain_mode") or "jarvis")
    if bmode == "jarvis" or not br.get("antigravity_takeover") or not agy_bin:
        return {
            "ok": False,
            "blocked": False,
            "badge": "[🤖 CÉREBRO 1 · PLUGINS]",
            "model": "brain-router",
            "action_type": "antigravity",
            "reply": "O Cérebro 1 (Plugins) está ativo para tarefas diretas. Para projetos pesados (HTML/código do zero, CAD 3D ou vídeo), troque para o Cérebro 3 (Total Híbrido) à direita.",
        }
    out = prun.run_plugin(
        "antigravity_agent",
        {"action": "start", "task": task, "domain": domain or "general", "workspace": cwd or str(cfg.USER_DATA_DIR), "engine": "agy", "_source": "tactical_hud"},
    )
    return {"ok": True, "blocked": False, "badge": f"[🚀 ANTIGRAVITY · {(domain or 'general').upper()}]", "model": "antigravity-agy", "action_type": "antigravity", "reply": out}


GEMINI_LIVE_TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "manage_apps",
        "description": "Abre, fecha ou lista aplicativos e programas instalados no Windows (ex: calculadora, bloco de notas, chrome, vscode, word, excel, spotify, steam, paint, terminal).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "open, close ou list_running"},
                "app_name": {"type": "STRING", "description": "Nome do programa (ex: calculadora, bloco de notas, chrome)"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "web_navigate_and_search",
        "description": "Abre sites (YouTube, Google, Gmail, WhatsApp, GitHub, URLs), faz buscas no YouTube ou Google, pesquisa na web ao vivo (ddgs) e lê páginas públicas com guarda anti-SSRF. Reutiliza a aba atual por padrão; use new_tab=true só se o usuário pedir nova aba.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "open_url, youtube, google_search, web_search ou read_page"},
                "target": {"type": "STRING", "description": "Nome do site (youtube, google, etc.) ou URL completa"},
                "query": {"type": "STRING", "description": "Termo de pesquisa opcional"},
                "analyze": {"type": "BOOLEAN", "description": "True apenas se o usuário pedir para analisar/resumir resultados na web"},
                "new_tab": {"type": "BOOLEAN", "description": "True somente se o usuário pedir explicitamente para abrir em uma nova aba"},
                "browser": {"type": "STRING", "description": "Navegador opcional: default, chrome, edge, brave, firefox, opera"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "youtube_control",
        "description": "Controla reprodução, escolha de vídeo visível na tela (DOM + Visão + URL direta), troca de vídeo, volume SOMENTE do YouTube/navegador (sem alterar o Windows) e rolagem na aba aberta do YouTube.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "play_video, click_video, play_pause, play, pause, resume, next, switch_video, previous, forward, rewind, youtube_volume_up, youtube_volume_down, youtube_mute, youtube_volume_set, browser_volume_up, browser_volume_down, browser_volume_mute, browser_volume_set, system_volume_up, system_volume_down, system_volume_mute, system_volume_set, captions, fullscreen, theater, miniplayer, restart, seek_percent, skip_ad, scroll_down, scroll_up, page_down ou page_up"},
                "query": {"type": "STRING", "description": "Título ou palavras-chave do vídeo na tela para play_video"},
                "index": {"type": "INTEGER", "description": "Posição do vídeo visível na tela (1=primeiro, 2=segundo, 3=terceiro)"},
                "percent": {"type": "INTEGER", "description": "Porcentagem (0-100) para seek_percent ou *_volume_set"},
                "amount": {"type": "INTEGER", "description": "Intensidade da rolagem ou volume (padrão 6)"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "desktop_control",
        "description": "Automação real do Windows: rolar páginas (scroll), escrever diretamente no Bloco de Notas ou outro app (type_in_app), clicar em janela (click_window), enviar teclas (press_keys), focar janela (focus_window) ou gerar relatório de defeitos dos logs (generate_defect_log).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "scroll, type_in_app, click_window, press_keys, focus_window ou generate_defect_log"},
                "app_name": {"type": "STRING", "description": "App alvo (ex: bloco de notas)"},
                "window_hint": {"type": "STRING", "description": "Trecho do título da janela alvo (ex: youtube, bloco de notas)"},
                "text": {"type": "STRING", "description": "Texto a digitar/colar no app ou resumo do defeito"},
                "direction": {"type": "STRING", "description": "down ou up para scroll"},
                "amount": {"type": "INTEGER", "description": "Quantidade de rolagem (padrão 6)"},
                "keys": {"type": "STRING", "description": "Tecla ou atalho (ex: f, pagedown, ctrl+s)"},
                "rel_x": {"type": "NUMBER", "description": "Posição X relativa 0..1 para click_window"},
                "rel_y": {"type": "NUMBER", "description": "Posição Y relativa 0..1 para click_window"},
                "save_path": {"type": "STRING", "description": "Caminho opcional para salvar cópia"},
                "open_in_notepad": {"type": "BOOLEAN", "description": "Abrir relatório de defeitos no Bloco de Notas"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "office_suite",
        "description": "Pacote Office completo: cria/lê Word (.docx), Excel (.xlsx com fórmulas =SUM/=AVERAGE, gráficos e macros VBA .bas/.xlsm), PowerPoint (.pptx) e lista documentos.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "create_docx, append_docx, read_docx, create_xlsx, add_excel_formula, create_excel_macro, read_xlsx, create_pptx, add_pptx_image, read_pptx ou list_docs"},
                "file_path": {"type": "STRING", "description": "Nome ou caminho do arquivo"},
                "title": {"type": "STRING", "description": "Título do documento, aba Excel ou apresentação"},
                "content": {"type": "STRING", "description": "Texto, CSV/JSON de linhas ou seções separadas por ---"},
                "image_path": {"type": "STRING", "description": "Caminho de imagem (.png/.jpg) para PowerPoint"},
                "formulas_json": {"type": "STRING", "description": "JSON de fórmulas Excel ex: {\"B6\":\"=SUM(B2:B5)\"}"},
                "slides_json": {"type": "STRING", "description": "JSON de slides PowerPoint"},
                "macro_name": {"type": "STRING", "description": "Nome da macro VBA"},
                "vba_code": {"type": "STRING", "description": "Código VBA ou template (auto_format, sum_report)"},
                "add_chart": {"type": "BOOLEAN", "description": "Adicionar gráfico no Excel"},
                "open_after": {"type": "BOOLEAN", "description": "Abrir arquivo criado"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "whatsapp_control",
        "description": "Abre o WhatsApp Desktop/Web, envia mensagens de texto (inclusive para 'eu mesmo' / contato pessoal), salva meu número ou gera áudio.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "open, send_text, send_audio, set_self_contact ou status"},
                "contact": {"type": "STRING", "description": "Nome, número ou 'eu mesmo'"},
                "message": {"type": "STRING", "description": "Texto da mensagem"},
                "phone": {"type": "STRING", "description": "Número com DDD para set_self_contact"},
                "use_web": {"type": "BOOLEAN", "description": "True para usar WhatsApp Web"},
                "send": {"type": "BOOLEAN", "description": "True para pressionar Enter automaticamente"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "productivity_plugins",
        "description": "Executa plugins locais de produtividade: contacts_book, music_control, clipboard_tools, pomodoro_focus, browser_bookmarks, file_organizer, network_tools ou document_search.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "plugin": {"type": "STRING", "description": "Nome do plugin"},
                "action": {"type": "STRING", "description": "Ação do plugin"},
                "text": {"type": "STRING", "description": "Texto/termo/query opcional"},
                "path": {"type": "STRING", "description": "Pasta opcional"},
                "name": {"type": "STRING", "description": "Nome opcional (contato/favorito)"},
                "phone": {"type": "STRING", "description": "Telefone opcional"},
                "url": {"type": "STRING", "description": "URL opcional"},
                "host": {"type": "STRING", "description": "Host opcional para rede"},
                "minutes": {"type": "INTEGER", "description": "Minutos para Pomodoro/Foco"},
            },
            "required": ["plugin"],
        },
    },
    {
        "name": "notes_reminders_office_sound",
        "description": "Gerencia notas rápidas, lembretes com notificação Toast Windows, documentos Word/Excel e volume do sistema.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "add_note, list_notes, delete_note, add_reminder, list_reminders, cancel_reminder, notify_windows, office_create_docx, office_create_xlsx, office_list_docs, volume_up, volume_down ou volume_mute",
                },
                "text": {"type": "STRING", "description": "Texto da nota, lembrete, notificação ou conteúdo do documento"},
                "title": {"type": "STRING", "description": "Título opcional"},
                "minutes": {"type": "INTEGER", "description": "Minutos até disparar o lembrete"},
                "item_id": {"type": "STRING", "description": "ID da nota/lembrete para remover"},
                "file_path": {"type": "STRING", "description": "Nome ou caminho do arquivo DOCX/XLSX"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "list_drives",
        "description": "Lista discos e unidades disponíveis no PC (C:, D:, G:, pendrives) com espaço livre e total.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "manage_files",
        "description": "Lista pastas, lê arquivos, grava arquivos ou move para a Lixeira segura respeitando permissões e proteção imutável.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "list_dir, read_file, write_file ou recycle_delete"},
                "path": {"type": "STRING", "description": "Caminho completo ou atalho (desktop, documentos, downloads, workspace)"},
                "content": {"type": "STRING", "description": "Conteúdo para write_file"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "inspect_screen",
        "description": "Captura a tela atual do computador e analisa o que está visível usando visão multimodal.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "question": {"type": "STRING", "description": "O que observar ou responder sobre a tela"},
            },
        },
    },
    {
        "name": "prepare_email",
        "description": "Cria um rascunho de e-mail para revisão do usuário (nunca envia automaticamente).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "to": {"type": "STRING", "description": "Destinatário"},
                "subject": {"type": "STRING", "description": "Assunto"},
                "body": {"type": "STRING", "description": "Corpo do e-mail"},
                "open_client": {"type": "BOOLEAN", "description": "Abrir rascunho no app de e-mail padrão"},
            },
        },
    },
    {
        "name": "switch_voice",
        "description": "Troca a voz ativa do JARVIS (Charon, Fenrir, Orus, Puck, Aoede, Kore, Leda, Zephyr).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "voice": {"type": "STRING", "description": "Nome da voz desejada"},
            },
            "required": ["voice"],
        },
    },
    {
        "name": "search_memory",
        "description": "Pesquisa em TODA a memória local de longo prazo e no arquivo completo de conversas importadas do usuário (projetos antigos, motor gravitacional, malha do espaço-tempo, saúde, finanças, preferências). CHAME SEMPRE antes de dizer que não lembra de um assunto passado.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING", "description": "Palavras-chave ou assunto a pesquisar (ex: motor gravitacional, malha espaço-tempo, tireoide)"},
                "max_results": {"type": "INTEGER", "description": "Quantidade máxima de resultados (padrão 5)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "save_memory",
        "description": "Salva um fato permanente na memória local de longo prazo do usuário (preferência, projeto, contato familiar ou regra).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "key": {"type": "STRING", "description": "Título curto do fato"},
                "value": {"type": "STRING", "description": "Conteúdo completo a memorizar"},
                "category": {"type": "STRING", "description": "proj, pref, rela ou fact"},
            },
            "required": ["value"],
        },
    },
    {
        "name": "desktop_and_browser_control",
        "description": (
            "Controle determinístico híbrido via MCP com fallback Win32 nativo. "
            "ROTEAMENTO OBRIGATÓRIO: para navegador/sites (YouTube, nova guia, tela cheia no player, WhatsApp Web, clicar caixas de texto/DOM, snapshot) "
            "priorize ações browser_*/youtube_*/whatsapp_* (Playwright MCP / use_dom=True). "
            "Para sistema Windows (VOLUME DO SISTEMA separado do navegador, mídia, maximizar/minimizar/focar janela, Ctrl+T/F/Space/Win+D, mouse/teclado em apps desktop, estado UIA) "
            "use ações system_volume_*/browser_volume_*/maximize_window/minimize_window/show_desktop/focus_app/shortcut/desktop_state/click/type_text/scroll. "
            "NUNCA confunda system_volume_* (Windows master) com youtube_volume_*/youtube_mute/browser_volume_* (apenas navegador/player). "
            "SEMPRE peça confirmação antes de whatsapp_send (confirmed=true)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "status, browser_open, browser_new_tab, browser_snapshot, browser_click, browser_type, youtube_open, youtube_search, youtube_play, youtube_play_video, youtube_click_video, youtube_fullscreen, youtube_play_pause, youtube_next, youtube_previous, youtube_switch_video, youtube_volume_up, youtube_volume_down, youtube_mute, youtube_volume_set, browser_volume_up, browser_volume_down, browser_volume_mute, browser_volume_set, system_volume_up, system_volume_down, system_volume_mute, system_volume_set, whatsapp_open, whatsapp_prepare_message, whatsapp_send, volume_up, volume_down, volume_mute, play_pause, next_track, prev_track, maximize_window, minimize_window, focus_app, close_tab, new_tab, show_desktop, desktop_state, shortcut, click, type_text ou scroll",
                },
                "target": {"type": "STRING", "description": "App, elemento DOM ou contato"},
                "url": {"type": "STRING", "description": "URL para abrir no navegador"},
                "query": {"type": "STRING", "description": "Termo de busca ou título do vídeo (ex: YouTube)"},
                "index": {"type": "INTEGER", "description": "Posição do vídeo na tela (1=primeiro, 2=segundo, 3=terceiro)"},
                "percent": {"type": "INTEGER", "description": "Porcentagem exata (0-100) para *_volume_set"},
                "text": {"type": "STRING", "description": "Texto para digitar ou mensagem"},
                "keys": {"type": "STRING", "description": "Atalho separado por + (ex: ctrl+t, win+d)"},
                "use_dom": {"type": "BOOLEAN", "description": "Ativar leitura DOM em desktop_state"},
                "confirmed": {"type": "BOOLEAN", "description": "Confirmação humana explícita para ações sensíveis"},
                "amount": {"type": "INTEGER", "description": "Intensidade (volume/scroll)"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "delegate_antigravity",
        "description": "Delega projetos pesados ao Antigravity (apenas nos Cérebros 2/3): HTML/app/código do zero, CAD 3D (SolidCraft/CATIA/AutoCAD/Blender) ou edição de vídeo.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "task": {"type": "STRING", "description": "Descrição completa da tarefa"},
                "domain": {"type": "STRING", "description": "code, general, research, video_edit, solidcraft, catia, autocad, cadcraft ou blender"},
            },
            "required": ["task"],
        },
    },
]


def _search_memory_tool(query: str, max_results: int = 5) -> dict[str, Any]:
    from jarvis_core import long_term_memory as ltmem
    sr = ltmem.search_memory(query, max_results=max(1, min(10, int(max_results or 5))))
    hits = sr.get("results") or []
    if not hits:
        return {
            "ok": True,
            "blocked": False,
            "badge": "[🧠 MEMÓRIA LOCAL]",
            "model": "long-term-memory",
            "action_type": "memory_search",
            "reply": (
                f"Pesquisei '{query}' em {sr.get('total_facts', 0)} fato(s) e "
                f"{sr.get('total_conversations', 0)} conversa(s) importada(s), mas não encontrei correspondência."
            ),
        }
    blocks: list[str] = []
    budget = 2000
    for h in hits:
        excerpt_clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", str(h.get("excerpt") or ""))
        excerpt_clean = re.sub(r"[ \t]{2,}", " ", excerpt_clean)
        excerpt_clean = re.sub(r"\n{3,}", "\n\n", excerpt_clean).strip()
        chunk = f"[{h['kind'].upper()}] {h['title']} ({h['updated_at']} · {h['category']})\n{excerpt_clean}"
        if budget - len(chunk) < 0 and blocks:
            break
        blocks.append(chunk[:budget])
        budget -= len(chunk)
    return {
        "ok": True,
        "blocked": False,
        "badge": "[🧠 MEMÓRIA LOCAL]",
        "model": "long-term-memory",
        "action_type": "memory_search",
        "reply": f"Encontrei {len(hits)} resultado(s) para '{query}':\n\n" + "\n\n".join(blocks),
    }


def _save_memory_tool(key: str, value: str, category: str = "fact") -> dict[str, Any]:
    from jarvis_core import long_term_memory as ltmem
    try:
        fact = ltmem.add_fact(key, value, category=category)
        return {
            "ok": True,
            "blocked": False,
            "badge": "[🧠 MEMÓRIA SALVA]",
            "model": "long-term-memory",
            "action_type": "memory_save",
            "reply": f"Memorizei na memória local: {fact['key']} — {fact['value']}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "blocked": False,
            "badge": "[⚠ MEMÓRIA]",
            "model": "long-term-memory",
            "action_type": "memory_save",
            "reply": f"Não consegui salvar a memória: {exc}",
        }


def _switch_browser(browser_id: str) -> dict[str, Any]:
    bid = bctrl.normalize_browser_id(browser_id)
    cfg.save_config({"preferred_browser": bid})
    lbl = next((b["label"] for b in bctrl.BROWSER_SPECS if b["id"] == bid), bid)
    rlog.log_event("browser", f"preferred_browser set to {bid}")
    return {
        "ok": True,
        "blocked": False,
        "badge": "[🌐 NAVEGADOR]",
        "model": "browser-router",
        "action_type": "browser",
        "reply": f"Pronto, defini {lbl} como navegador preferido (reutilizando a mesma aba por padrão).",
    }


def _whatsapp_action(
    action: str,
    contact: str = "eu mesmo",
    message: str = "",
    phone: str = "",
    name: str = "",
    use_web: bool = False,
    send: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    from jarvis_plugins import whatsapp_assistant as wa
    act = str(action or "open").strip().lower()
    if act == "send_text":
        res = wa.send_text_message(contact or "eu mesmo", message, send=send, use_web=use_web, force=force)
        return {
            "ok": bool(res.get("ok")),
            "blocked": bool(res.get("blocked")),
            "badge": "[💬 WHATSAPP]" if not res.get("blocked") else "[🛡 WHATSAPP]",
            "model": "whatsapp-assistant",
            "action_type": "whatsapp",
            "reply": str(res.get("reply") or ""),
        }
    out = wa.run({"action": act, "contact": contact, "message": message, "phone": phone, "name": name, "use_web": use_web, "send": send})
    blocked = "desativada" in out.lower() or "bloqueado" in out.lower()
    return {
        "ok": not blocked,
        "blocked": blocked,
        "badge": "[💬 WHATSAPP]" if not blocked else "[🛡 PERMISSÃO BLOQUEADA]",
        "model": "whatsapp-assistant",
        "action_type": "whatsapp",
        "reply": out,
    }


def _youtube_control_action(
    action: str,
    percent: int | None = None,
    amount: int = 6,
    query: str = "",
    index: int = 1,
) -> dict[str, Any]:
    from jarvis_plugins import youtube_controller as ytc
    res = ytc.control(action, percent=percent, amount=amount, query=query, index=index)
    return {
        "ok": bool(res.get("ok")),
        "blocked": bool(res.get("blocked")),
        "badge": "[▶ YOUTUBE]" if not res.get("blocked") else "[🛡 PERMISSÃO BLOQUEADA]",
        "model": "youtube-controller",
        "action_type": "youtube",
        "reply": str(res.get("reply") or ""),
    }


def _desktop_control_action(params: dict[str, Any]) -> dict[str, Any]:
    from jarvis_plugins import desktop_automation as dauto
    res = dauto.execute(
        str(params.get("action") or "scroll"),
        app_name=str(params.get("app_name") or "bloco de notas"),
        window_hint=str(params.get("window_hint") or ""),
        text=str(params.get("text") or ""),
        direction=str(params.get("direction") or "down"),
        amount=_safe_int(params.get("amount"), 6),
        keys=str(params.get("keys") or ""),
        rel_x=float(params.get("rel_x") or 0.5),
        rel_y=float(params.get("rel_y") or 0.5),
        double=bool(params.get("double", False)),
        append=bool(params.get("append", True)),
        save_path=str(params.get("save_path") or ""),
        summary=str(params.get("summary") or params.get("text") or ""),
        open_in_notepad=bool(params.get("open_in_notepad", False)),
    )
    badge = "[📋 LOG DE DEFEITO]" if str(params.get("action") or "").lower() == "generate_defect_log" else "[🖱 DESKTOP]"
    if res.get("blocked"):
        badge = "[🛡 PERMISSÃO BLOQUEADA]"
    return {
        "ok": bool(res.get("ok")),
        "blocked": bool(res.get("blocked")),
        "badge": badge,
        "model": "desktop-automation",
        "action_type": "desktop",
        "reply": str(res.get("reply") or ""),
    }


def _office_suite_action(params: dict[str, Any]) -> dict[str, Any]:
    from jarvis_plugins import office_automation as oa
    out = oa.run(params)
    blocked = "desativada na central moderna" in out.lower() or "bloqueada na central moderna" in out.lower()
    ok = (not blocked) and (not out.lower().startswith("erro no pacote office")) and ("não encontrado" not in out.lower())
    return {
        "ok": ok,
        "blocked": blocked,
        "badge": "[📄 OFFICE SUITE]" if not blocked else "[🛡 PERMISSÃO BLOQUEADA]",
        "model": "office-automation",
        "action_type": "office",
        "reply": out,
    }


_ALLOWED_PRODUCTIVITY_PLUGINS = {
    "contacts_book",
    "music_control",
    "clipboard_tools",
    "pomodoro_focus",
    "browser_bookmarks",
    "file_organizer",
    "network_tools",
    "document_search",
}


def _run_productivity_plugin(plugin: str, params: dict[str, Any]) -> dict[str, Any]:
    pname = str(plugin or "").strip().lower()
    if pname not in _ALLOWED_PRODUCTIVITY_PLUGINS:
        return {"ok": False, "blocked": False, "badge": "[⚠ PLUGIN]", "model": "plugin-router", "action_type": "plugin", "reply": f"Plugin de produtividade desconhecido: {pname}"}
    out = prun.run_plugin(pname, params)
    blocked = "desativada na central moderna" in out.lower() or "bloqueada na central moderna" in out.lower() or "pasta protegida" in out.lower()
    return {
        "ok": not blocked,
        "blocked": blocked,
        "badge": f"[🧩 {pname.upper()}]",
        "model": pname,
        "action_type": "plugin",
        "reply": out,
    }


def execute_tool(
    name: str,
    args: dict[str, Any] | None = None,
    *,
    cwd: str = "",
    ai_mode: str = "cloud_free",
) -> dict[str, Any]:
    """Execute a Central Moderna tool by name with full permission enforcement."""
    p = args if isinstance(args, dict) else {}
    tname = str(name or "").strip()
    if tname == "manage_apps":
        return _manage_apps(str(p.get("action") or "open"), str(p.get("app_name") or ""))
    if tname == "web_navigate_and_search":
        return _web_navigate_and_search(
            str(p.get("action") or "open_url"),
            target=str(p.get("target") or ""),
            query=str(p.get("query") or ""),
            analyze=bool(p.get("analyze", False)),
            new_tab=bool(p.get("new_tab", False)),
            browser=str(p.get("browser") or ""),
            autoplay=bool(p.get("autoplay", False)),
        )
    if tname == "youtube_control":
        pct = _safe_int(p.get("percent"), -1) if p.get("percent") is not None else None
        return _youtube_control_action(
            str(p.get("action") or "play_pause"),
            percent=(pct if pct is not None and pct >= 0 else None),
            amount=_safe_int(p.get("amount"), 6),
            query=str(p.get("query") or ""),
            index=max(1, _safe_int(p.get("index"), 1)),
        )
    if tname == "desktop_control":
        return _desktop_control_action(p)
    if tname == "office_suite":
        return _office_suite_action(p)
    if tname == "whatsapp_control":
        return _whatsapp_action(
            str(p.get("action") or "open"),
            contact=str(p.get("contact") or "eu mesmo"),
            message=str(p.get("message") or p.get("text") or ""),
            phone=str(p.get("phone") or ""),
            name=str(p.get("name") or ""),
            use_web=bool(p.get("use_web", False)),
            send=bool(p.get("send", True)),
            force=bool(p.get("force", False)),
        )
    if tname == "productivity_plugins":
        pname = str(p.get("plugin") or "")
        params = {k: v for k, v in p.items() if k != "plugin"}
        if "text" in params and "query" not in params:
            params["query"] = params["text"]
        return _run_productivity_plugin(pname, params)
    if tname == "notes_reminders_office_sound":
        return _notes_reminders_office_sound(
            str(p.get("action") or "list_notes"),
            text=str(p.get("text") or ""),
            title=str(p.get("title") or ""),
            minutes=_safe_int(p.get("minutes"), 15),
            item_id=str(p.get("item_id") or ""),
            file_path=str(p.get("file_path") or ""),
        )
    if tname == "list_drives":
        return _list_drives()
    if tname == "manage_files":
        return _manage_files(
            str(p.get("action") or "list_dir"),
            path_str=str(p.get("path") or ""),
            content=str(p.get("content") or ""),
            cwd=cwd,
        )
    if tname == "inspect_screen":
        return _inspect_screen(str(p.get("question") or ""))
    if tname == "prepare_email":
        return _prepare_email(
            to=str(p.get("to") or ""),
            subject=str(p.get("subject") or ""),
            body=str(p.get("body") or ""),
            open_client=bool(p.get("open_client", False)),
        )
    if tname == "switch_voice":
        return _switch_voice(str(p.get("voice") or ""), ai_mode=ai_mode)
    if tname == "search_memory":
        return _search_memory_tool(str(p.get("query") or ""), max_results=_safe_int(p.get("max_results"), 5))
    if tname == "save_memory":
        return _save_memory_tool(str(p.get("key") or ""), str(p.get("value") or ""), category=str(p.get("category") or "fact"))
    if tname == "desktop_and_browser_control":
        from jarvis_plugins import desktop_and_browser_control as dbc
        reply_txt = str(dbc.run(p))
        blocked = "[CONFIRMAÇÃO NECESSÁRIA]" in reply_txt or "desativada" in reply_txt.lower()
        return {
            "ok": not blocked and not reply_txt.startswith("Falha"),
            "blocked": blocked,
            "badge": "[🛡 CONFIRMAÇÃO]" if blocked else "[🧭 MCP HÍBRIDO]",
            "model": "mcp-router",
            "action_type": "mcp_control",
            "reply": reply_txt,
        }
    if tname == "delegate_antigravity":
        return _delegate_antigravity(str(p.get("task") or ""), str(p.get("domain") or "general"), cwd=cwd)
    return {"ok": False, "blocked": False, "badge": "[⚠ TOOL]", "model": "central-router", "action_type": "unknown", "reply": f"Ferramenta desconhecida: {tname}"}


def _clean_lead(text: str) -> str:
    s = re.sub(r"^(?:jarvis[,:\s]+|por\s+favor[,:\s]+|pode\s+|poderia\s+|simula(?:r)?\s+)+", "", str(text or "").strip(), flags=re.I)
    return s.strip()


_NEW_TAB_RE = re.compile(r"\b(?:em\s+(?:uma\s+)?)?(?:nova|outra)\s+(?:aba|guia)\b|\bnew\s+tab\b", re.I)
_SAME_TAB_STRIP_RE = re.compile(r"\b(?:na\s+mesma\s+(?:aba|guia)|em\s+(?:uma\s+)?(?:nova|outra)\s+(?:aba|guia)|na\s+(?:nova|outra)\s+(?:aba|guia)|new\s+tab)\b", re.I)


def _extract_new_tab(low: str) -> bool:
    return bool(_NEW_TAB_RE.search(low))


def _strip_tab_phrases(text: str) -> str:
    s = _SAME_TAB_STRIP_RE.sub(" ", str(text or ""))
    return re.sub(r"\s+", " ", s).strip(" ,.!?")


def try_match_and_execute(user_message: str, *, cwd: str = "", ai_mode: str = "cloud_free") -> dict[str, Any] | None:
    """Deterministic PT-BR matcher for REST /api/chat (Brain 1, 2, 3, Cloud & Local)."""
    msg = str(user_message or "").strip()
    if not msg:
        return None
    low = msg.lower().strip()
    clean_low = _clean_lead(low).rstrip(" .!?")
    want_new_tab = _extract_new_tab(low)

    # 1) Stop running Antigravity job
    if re.search(r"\b(ficou\s+bom|pode\s+parar|para\s+de\s+modelar|stop\s+antigravity|parar\s+antigravity|cancelar?\s+tarefa)\b", low):
        res_s = agy_jm.stop_active_job(save_current_scene=True, reason="hud_chat_stop")
        return {"handled": True, "badge": "[⏹ ANTIGRAVITY PARADO]", "model": "antigravity-agy", "reply": str(res_s.get("message") or "Parado.")}

    # 2) Voice switch command
    new_vkey = v_eng.resolve_voice_command(msg, ai_mode=ai_mode)
    if new_vkey:
        res = _switch_voice(new_vkey, ai_mode=ai_mode)
        return {"handled": True, **res}

    # 2b) Preferred browser switch
    br_m = re.search(
        r"\b(?:usar?|mudar?|trocar?|alterar?|definir?)\s+(?:o\s+)?navegador\s+(?:para\s+)?(padr[aã]o|default|chrome|google\s+chrome|edge|microsoft\s+edge|brave|firefox|mozilla|opera)\b",
        low,
    )
    if br_m:
        return {"handled": True, **_switch_browser(br_m.group(1))}
    if re.fullmatch(r"navegador\s+(padr[aã]o|default|chrome|edge|brave|firefox|opera)", clean_low):
        return {"handled": True, **_switch_browser(clean_low.split()[-1])}

    # 2b2) Defect log report generation
    if re.search(r"\b(?:gera(?:r)?|cria(?:r)?|faz(?:er)?|salva(?:r)?)\s+(?:um\s+|o\s+)?(?:log|relat[oó]rio)\s+de\s+(?:defeitos?|erros?|falhas?)\b", low):
        open_np = "bloco de notas" in low or "notepad" in low
        return {"handled": True, **_desktop_control_action({"action": "generate_defect_log", "summary": msg, "open_in_notepad": open_np})}

    # 2b3) Direct write in Bloco de Notas / Notepad
    np_write_m = re.search(
        r"(?:escrev[ae]r?|digit[ae]r?|coloc[ae]r?|anot[ae]r?)\s+(?:no\s+)?(?:bloco\s+de\s+notas|notepad)\s*(?::|dizendo|o\s+texto)?\s*(.+)$",
        msg,
        re.I,
    )
    if np_write_m and np_write_m.group(1).strip():
        return {"handled": True, **_desktop_control_action({"action": "type_in_app", "app_name": "bloco de notas", "text": np_write_m.group(1).strip()})}

    # 2b4) Office Suite shortcuts (Excel, Macros, PowerPoint, Word)
    if re.search(r"\b(?:cria(?:r)?|gera(?:r)?|faz(?:er)?)\s+(?:uma?\s+)?macro\s+(?:no\s+|de\s+|do\s+)?excel\b", low):
        tmpl = "sum_report" if re.search(r"\b(soma|total|sum)\b", low) else "auto_format"
        return {"handled": True, **_office_suite_action({"action": "create_excel_macro", "macro_name": "MacroJarvis", "vba_code": tmpl, "open_after": True})}
    if re.search(r"\b(?:cria(?:r)?|gera(?:r)?|faz(?:er)?)\s+(?:uma?\s+)?(?:apresenta[cç][aã]o|slides?)\s+(?:no\s+|de\s+|do\s+)?(?:power\s*point|pptx)\b", low):
        return {"handled": True, **_office_suite_action({"action": "create_pptx", "title": "Apresentação JARVIS", "content": msg, "open_after": True})}
    if re.search(r"\b(?:cria(?:r)?|gera(?:r)?|faz(?:er)?)\s+(?:uma?\s+)?planilha\s+(?:no\s+|de\s+|do\s+)?(?:excel|xlsx)\b", low):
        sample = "Item;Quantidade;Valor;Total\nProduto A;2;50;=B2*C2\nProduto B;3;30;=B3*C3\nTOTAL;;;=SUM(D2:D3)"
        return {"handled": True, **_office_suite_action({"action": "create_xlsx", "title": "Dados", "content": sample, "add_chart": ("gráfico" in low or "grafico" in low), "open_after": True})}
    if re.search(r"\b(?:cria(?:r)?|gera(?:r)?|faz(?:er)?)\s+(?:um\s+)?(?:documento|relat[oó]rio)\s+(?:no\s+|de\s+|do\s+)?(?:word|docx)\b", low):
        return {"handled": True, **_office_suite_action({"action": "create_docx", "title": "Documento JARVIS", "content": msg, "open_after": True})}

    # 2b5) Long-Term Memory ("O que o JARVIS lembra") & Morning Brief
    if re.search(r"\b(?:resumo\s+matinal|bom\s+dia\s+jarvis|jarvis[,:\s]+bom\s+dia)\b", low):
        from jarvis_core import morning_brief as mbrief
        res_mb = mbrief.build_morning_brief(mark_shown=True)
        return {"handled": True, "ok": True, "blocked": False, "badge": "[☀ RESUMO MATINAL]", "model": "morning-brief", "action_type": "brief", "reply": res_mb["text"]}

    mem_save_m = re.match(
        r"^(?:jarvis[,:\s]+)?(?:lembr[ae]\s+que|memoriz[ae]\s+que|guard[ae]\s+na\s+mem[oó]ria\s+que|n[aã]o\s+esque[cç][ae]\s+que)\s+(.+)$",
        msg,
        re.I,
    )
    if mem_save_m:
        from jarvis_core import long_term_memory as ltmem
        val = mem_save_m.group(1).strip().rstrip(".")
        cat = "proj" if re.search(r"\b(projeto|cad|pe[cç]a|solidcraft|catia|autocad|blender)\b", val, re.I) else (
            "pref" if re.search(r"\b(prefiro|gosto|favorit|sempre|nunca)\b", val, re.I) else "fact"
        )
        key = " ".join(val.split()[:5]).strip(" ,.!?:;")[:52]
        fact = ltmem.add_fact(key, val, category=cat)
        return {"handled": True, "ok": True, "blocked": False, "badge": "[🧠 MEMÓRIA SALVA]", "model": "long-term-memory", "action_type": "memory", "reply": f"Memorizei na memória local: {fact['key']} — {fact['value']}"}

    if re.search(r"\b(o\s+que\s+voc[eê]\s+(?:lembra|sabe)\s+sobre\s+mim|minhas?\s+mem[oó]rias|listar?\s+mem[oó]ria)\b", low) and not re.search(r"\bsobre\s+(?:o|a|os|as|meu|minha|um|uma)\b", low):
        from jarvis_core import long_term_memory as ltmem
        facts = ltmem.list_facts(limit=12)
        stats = ltmem.get_archive_stats()
        conv_cnt = int(stats.get("conversations_count") or 0)
        if not facts and conv_cnt == 0:
            return {"handled": True, "ok": True, "blocked": False, "badge": "[🧠 MEMÓRIA LOCAL]", "model": "long-term-memory", "action_type": "memory", "reply": "Ainda não tenho fatos salvos na memória local. Diga 'lembre que...' para eu memorizar."}
        lines = [f"• [{f['category']}] {f['key']} — {f['value'][:120]}" for f in facts]
        extra = f" e {conv_cnt} conversa(s) importada(s) no arquivo pesquisável" if conv_cnt else ""
        return {"handled": True, "ok": True, "blocked": False, "badge": "[🧠 MEMÓRIA LOCAL]", "model": "long-term-memory", "action_type": "memory", "reply": f"Tenho {stats['facts_count']} fato(s) salvo(s){extra}:\n" + "\n".join(lines)}

    # 2c) WhatsApp self-number configuration
    wa_cfg_m = re.search(
        r"\b(?:configura(?:r)?|salva(?:r)?|defin[ei]r?)\s+(?:o\s+)?meu\s+(?:whatsapp|zap|n[uú]mero)\s*:?\s*([\d+\s\-().]{8,})",
        msg,
        re.I,
    )
    if wa_cfg_m:
        return {"handled": True, **_whatsapp_action("set_self_contact", phone=wa_cfg_m.group(1).strip())}

    # 2d) WhatsApp messaging (MUST precede generic open_m!)
    if "whatsapp" in low or " zap " in f" {low} ":
        wa_send_m = re.search(
            r"(?:envia|enviar|envie|manda|mandar|mande)(?:\s+uma?)?\s+(?:mensagem(?:\s+no\s+whatsapp|\s+no\s+zap)?|whatsapp|zap)?\s+para\s+(.+?)\s+(?:dizendo|falando|com\s+o\s+texto|texto|:)\s*(.+)$",
            msg,
            re.I,
        )
        if wa_send_m:
            contact = wa_send_m.group(1).strip(" ,.")
            text_body = wa_send_m.group(2).strip()
            use_web = "web" in low
            return {"handled": True, **_whatsapp_action("send_text", contact=contact, message=text_body, use_web=use_web, send=True)}
        wa_send_m2 = re.search(
            r"(?:envia|enviar|envie|manda|mandar|mande)(?:\s+uma?)?\s+(?:mensagem|whatsapp|zap)\s+(?:no\s+whatsapp\s+)?para\s+(mim\s+mesmo|eu\s+mesmo|mim)\s+(.+)$",
            msg,
            re.I,
        )
        if wa_send_m2:
            contact = wa_send_m2.group(1).strip()
            text_body = re.sub(r"^(?:dizendo|falando|:)\s*", "", wa_send_m2.group(2).strip(), flags=re.I)
            return {"handled": True, **_whatsapp_action("send_text", contact=contact, message=text_body, use_web=("web" in low), send=True)}
        if re.search(r"\b(abre|abrir|abra|inicia|iniciar|foca|focar)\b", low):
            if "whatsapp web" in low:
                return {"handled": True, **_web_navigate_and_search("open_url", target="whatsapp web", new_tab=want_new_tab)}
            return {"handled": True, **_whatsapp_action("open", use_web=False)}

    # 3) Screen vision
    if re.search(r"\b(olha(?:r)?\s+(?:a|minha)\s+tela|o\s+que\s+(?:tem|est[aá])\s+na\s+(?:minha\s+)?tela|analis[ae]r?\s+(?:a|minha)\s+tela|v[eê]\s+(?:a|minha)\s+tela)\b", low):
        res = _inspect_screen(msg)
        return {"handled": True, **res}

    # 4) Drives listing
    if re.search(r"\b(quais?\s+(?:os\s+)?discos?|ver\s+(?:os\s+)?discos?|meus?\s+discos?|listar?\s+discos?|mostrar?\s+drives?|ver\s+drives?|espa[cç]o\s+em\s+disco)\b", low):
        res = _list_drives()
        return {"handled": True, **res}

    # 5) Volume & Music/Media control — STRICT separation: System Master vs. Browser/YouTube!
    _vol_pct_m = re.search(r"\b(\d{1,3})\s*(?:%|por\s*cento\b)", low)
    _vol_is_yt = bool(re.search(r"\b(youtube|navegador|browser|edge|chrome|brave|firefox|v[ií]deo|aba)\b", low))
    _vol_is_sys = bool(re.search(r"\b(sistema|windows|pc|computador|geral|master)\b", low))
    if _vol_pct_m and re.search(r"\b(?:volume|som|[aá]udio)\b", low):
        pct_val = max(0, min(100, _safe_int(_vol_pct_m.group(1), 50)))
        if _vol_is_yt:
            act_v = "browser_volume_set" if re.search(r"\b(navegador|browser|edge|chrome|brave|firefox|aba)\b", low) else "youtube_volume_set"
            return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": act_v, "percent": pct_val})}
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "system_volume_set", "percent": pct_val})}
    if re.search(r"\b(?:aumenta(?:r)?|sobe|subir|aumente)\s+(?:o\s+)?(?:volume|som)\b|\bmais\s+alto\b", low):
        if _vol_is_yt:
            act_v = "browser_volume_up" if re.search(r"\b(navegador|browser|edge|chrome|brave|firefox|aba)\b", low) else "youtube_volume_up"
            return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": act_v})}
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "system_volume_up"})}
    if re.search(r"\b(?:diminui(?:r)?|abaixa(?:r)?|abaixe|desce(?:r)?|baixa(?:r)?)\s+(?:o\s+)?(?:volume|som)\b|\bmais\s+baixo\b", low):
        if _vol_is_yt:
            act_v = "browser_volume_down" if re.search(r"\b(navegador|browser|edge|chrome|brave|firefox|aba)\b", low) else "youtube_volume_down"
            return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": act_v})}
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "system_volume_down"})}
    if re.search(r"\b(?:muta(?:r)?|silencia(?:r)?(?:\s+(?:o\s+)?(?:som|volume|[aá]udio|youtube|navegador|v[ií]deo|sistema|windows))?|sem\s+som|tirar?\s+(?:o\s+)?som)\b", low):
        if _vol_is_yt and not _vol_is_sys:
            act_v = "browser_volume_mute" if re.search(r"\b(navegador|browser|edge|chrome|brave|firefox|aba)\b", low) else "youtube_mute"
            return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": act_v})}
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "system_volume_mute"})}
    if re.search(r"\b(pr[oó]xima\s+m[uú]sica|pula(?:r)?\s+m[uú]sica|avan[cç]a(?:r)?\s+m[uú]sica)\b", low):
        return {"handled": True, **_run_productivity_plugin("music_control", {"action": "next"})}
    if re.search(r"\b(m[uú]sica\s+anterior|volta(?:r)?\s+m[uú]sica)\b", low):
        return {"handled": True, **_run_productivity_plugin("music_control", {"action": "previous"})}
    if re.search(r"\b(pausa(?:r)?\s+(?:a\s+)?m[uú]sica|continua(?:r)?\s+(?:a\s+)?m[uú]sica|toca(?:r)?\s+(?:a\s+)?m[uú]sica)\b", low):
        return {"handled": True, **_run_productivity_plugin("music_control", {"action": "play_pause"})}
    if re.search(r"\b(para(?:r)?\s+(?:a\s+)?m[uú]sica)\b", low):
        return {"handled": True, **_run_productivity_plugin("music_control", {"action": "stop"})}

    # 5b) Pomodoro & Focus
    pom_m = re.search(r"\b(?:inicia(?:r)?|come[cç]a(?:r)?|liga(?:r)?)\s+(?:um\s+)?(?:pomodoro|modo\s+foco)(?:\s+(?:de\s+)?(\d+)\s*min(?:utos?)?)?", low)
    if pom_m:
        mins = _safe_int(pom_m.group(1), 25)
        act = "focus_on" if "foco" in low else "start"
        return {"handled": True, **_run_productivity_plugin("pomodoro_focus", {"action": act, "minutes": mins})}
    if re.search(r"\b(para(?:r)?|desliga(?:r)?|cancela(?:r)?)\s+(?:o\s+)?(?:pomodoro|modo\s+foco)\b", low):
        act = "focus_off" if "foco" in low else "stop"
        return {"handled": True, **_run_productivity_plugin("pomodoro_focus", {"action": act})}

    # 5c) Contacts / Clipboard / Bookmarks / Network
    if re.search(r"\b(meus?\s+contatos|listar?\s+contatos|ver\s+contatos|agenda\s+de\s+contatos)\b", low):
        return {"handled": True, **_run_productivity_plugin("contacts_book", {"action": "list"})}
    if re.search(r"\b(hist[oó]rico\s+da\s+[aá]rea\s+de\s+transfer[eê]ncia|ver\s+clipboard|o\s+que\s+copiei)\b", low):
        return {"handled": True, **_run_productivity_plugin("clipboard_tools", {"action": "history"})}
    if re.search(r"\b(meus?\s+favoritos|listar?\s+favoritos|ver\s+favoritos)\b", low):
        return {"handled": True, **_run_productivity_plugin("browser_bookmarks", {"action": "list"})}
    if re.search(r"\b(qual\s+(?:o\s+)?meu\s+ip|ver\s+meu\s+ip|meu\s+ip\s+local)\b", low):
        return {"handled": True, **_run_productivity_plugin("network_tools", {"action": "local_ip"})}
    ping_m = re.search(r"\bping\s+(?:no\s+|em\s+|para\s+)?([a-zA-Z0-9.\-]{3,80})", low)
    if ping_m:
        return {"handled": True, **_run_productivity_plugin("network_tools", {"action": "ping", "host": ping_m.group(1)})}

    # 5d) Deterministic MCP window / tab / snapshot / status shortcuts
    if re.search(r"\b(status\s+(?:do\s+|dos\s+)?mcp|mcps?\s+ativos?|ferramentas?\s+mcp)\b", low):
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "status"})}
    if re.search(r"\b(snapshot\s+(?:do\s+)?navegador|ler\s+[aá]rvore\s+dom|acessibilidade\s+da\s+p[aá]gina)\b", low):
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "browser_snapshot"})}
    if re.search(r"\b(maximiza(?:r)?\s+(?:a\s+)?janela|tela\s+cheia\s+na\s+janela)\b", low):
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "maximize_window"})}
    if re.search(r"\b(minimiza(?:r)?\s+(?:a\s+)?janela)\b", low):
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "minimize_window"})}
    if re.search(r"\b(mostra(?:r)?\s+(?:a\s+)?[aá]rea\s+de\s+trabalho|win\s*\+\s*d)\b", low):
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "show_desktop"})}
    if re.search(r"\b(fecha(?:r)?\s+(?:a\s+|esta\s+)?aba|ctrl\s*\+\s*w)\b", low):
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "close_tab"})}
    if re.search(r"\b(abre|abrir|abra)?\s*(?:uma\s+)?nova\s+(?:aba|guia)\s*$", clean_low):
        return {"handled": True, **execute_tool("desktop_and_browser_control", {"action": "new_tab"})}

    # 6) Notes & Reminders
    rem_m = re.match(
        r"^(?:jarvis[,:\s]+)?(?:me\s+lembr[ae]r?|cria(?:r)?\s+(?:um\s+)?lembrete)\s+(?:em\s+|daqui\s+a\s+)?(\d+)\s*(?:min(?:utos?)?)\s*(?:de\s+|para\s+|:)?\s*(.+)$",
        msg,
        re.I,
    )
    if rem_m:
        return {"handled": True, **_notes_reminders_office_sound("add_reminder", text=rem_m.group(2).strip(), minutes=max(1, _safe_int(rem_m.group(1), 15)))}
    note_m = re.match(
        r"^(?:jarvis[,:\s]+)?(?:anot[ae]r?|salva(?:r)?\s+(?:uma\s+)?nota)\s*:?\s*(.+)$",
        msg,
        re.I,
    )
    if note_m:
        return {"handled": True, **_notes_reminders_office_sound("add_note", text=note_m.group(1).strip())}
    if re.search(r"\b(minhas?\s+notas|listar?\s+notas|ver\s+notas)\b", low):
        return {"handled": True, **_notes_reminders_office_sound("list_notes")}
    if re.search(r"\b(meus?\s+lembretes|listar?\s+lembretes|ver\s+lembretes)\b", low):
        return {"handled": True, **_notes_reminders_office_sound("list_reminders")}

    # 7) Prepare email draft
    mail_m = re.match(
        r"^(?:jarvis[,:\s]+)?(?:prepara(?:r)?|cria(?:r)?|redige|faz(?:er)?)\s+(?:um\s+)?(?:rascunho\s+de\s+)?e[\s-]*mail(?:\s+para\s+([^\s,:]+))?(?:\s+(?:sobre|assunto)\s*:?\s*(.+))?$",
        msg,
        re.I,
    )
    if mail_m:
        to_addr = (mail_m.group(1) or "").strip()
        subj = (mail_m.group(2) or "Rascunho JARVIS").strip()
        return {"handled": True, **_prepare_email(to=to_addr, subject=subj, body=msg, open_client=False)}

    # 8) Web Read (Anti-SSRF)
    read_m = re.search(r"\b(?:leia|ler|resume|resumir)\s+(?:a\s+p[aá]gina\s+|o\s+site\s+)?(https?://\S+)", msg, re.I)
    if read_m:
        url = read_m.group(1).rstrip(".,!?)")
        return {"handled": True, **_web_navigate_and_search("read_page", target=url)}

    # 8b) YouTube playback, video selection, switch video, scroll & click controls (BEFORE generic YouTube open/search!)
    if re.search(r"\b(rola(?:r)?|desce(?:r)?|scroll)\s+(?:a\s+p[aá]gina\s+|o\s+youtube\s+)?(?:para\s+)?baixo\b", low):
        if "youtube" in low:
            return {"handled": True, **_youtube_control_action("scroll_down", amount=6)}
        return {"handled": True, **_desktop_control_action({"action": "scroll", "direction": "down", "amount": 6})}
    if re.search(r"\b(rola(?:r)?|sobe|subir|scroll)\s+(?:a\s+p[aá]gina\s+|o\s+youtube\s+)?(?:para\s+)?cima\b", low):
        if "youtube" in low:
            return {"handled": True, **_youtube_control_action("scroll_up", amount=6)}
        return {"handled": True, **_desktop_control_action({"action": "scroll", "direction": "up", "amount": 6})}
    if re.search(r"\b(?:troca(?:r)?|muda(?:r)?|pula(?:r)?)\s+(?:de\s+|o\s+)?v[ií]deo\b|\bpr[oó]ximo\s+v[ií]deo\b", low):
        return {"handled": True, **_youtube_control_action("next")}
    if re.search(r"\b(v[ií]deo\s+anterior|volta(?:r)?\s+(?:para\s+o\s+)?v[ií]deo\s+anterior)\b", low):
        return {"handled": True, **_youtube_control_action("previous")}
    # Choose/play specific visible video on screen (by ordinal index and/or title query)
    yt_ord_map = {"primeiro": 1, "1º": 1, "1°": 1, "1": 1, "segundo": 2, "2º": 2, "2°": 2, "2": 2,
                  "terceiro": 3, "3º": 3, "3°": 3, "3": 3, "quarto": 4, "4º": 4, "4°": 4, "4": 4,
                  "quinto": 5, "5º": 5, "5": 5, "sexto": 6, "6º": 6, "6": 6}
    yt_pick_m = re.search(
        r"\b(?:d[aá]r?\s+play|aperta(?:r)?\s+play|clica(?:r)?|abre|abrir|toca(?:r)?|coloca(?:r)?|bota(?:r)?|escolh(?:e|er))\s+"
        r"(?:no|na|o|a|em|nesse|nessa|naquele|naquela|esse|essa|aquele|aquela)?\s*"
        r"(?:(primeiro|1[º°]|segundo|2[º°]|terceiro|3[º°]|quarto|4[º°]|quinto|5[º°]|sexto|6[º°])\s+)?v[ií]deo"
        r"(?:\s+(?:d[aoe]s?|sobre|chamado|com)\s+(.+?))?(?:\s+no\s+youtube|\s+na\s+tela)?[.!?]*$",
        low,
    )
    if yt_pick_m:
        ord_tok = (yt_pick_m.group(1) or "").strip().lower()
        idx_sel = yt_ord_map.get(ord_tok, 1)
        q_sel = re.sub(r"\s+(?:no\s+youtube|na\s+tela|por\s+favor)$", "", (yt_pick_m.group(2) or "").strip(), flags=re.I).strip(" .!?")
        return {"handled": True, **_youtube_control_action("play_video", query=q_sel, index=idx_sel)}
    if re.search(r"\b(?:d[aá]r?\s+play|aperte?\s+play)\b", clean_low):
        return {"handled": True, **_youtube_control_action("play")}
    if re.search(r"\b(pula(?:r)?\s+an[uú]ncio)\b", low):
        return {"handled": True, **_youtube_control_action("skip_ad")}
    if re.search(r"\b(pausa(?:r)?\s+(?:o\s+)?(?:youtube|v[ií]deo))\b", low):
        return {"handled": True, **_youtube_control_action("pause")}
    if re.search(r"\b(despausa(?:r)?|continua(?:r)?|retoma(?:r)?)\s+(?:o\s+)?(?:youtube|v[ií]deo)\b", low):
        return {"handled": True, **_youtube_control_action("resume")}
    if re.search(r"\b(avan[cç]a(?:r)?\s+(?:o\s+)?v[ií]deo)\b", low):
        return {"handled": True, **_youtube_control_action("forward")}
    if re.search(r"\b(volta(?:r)?\s+(?:o\s+)?v[ií]deo)\b", low):
        return {"handled": True, **_youtube_control_action("rewind")}
    if re.search(r"\b(tela\s+cheia\s+(?:no\s+)?youtube|youtube\s+em\s+tela\s+cheia)\b", low):
        return {"handled": True, **_youtube_control_action("fullscreen")}
    if re.search(r"\b(ativa(?:r)?|desativa(?:r)?)\s+(?:as\s+)?legendas?\b", low):
        return {"handled": True, **_youtube_control_action("captions")}

    # 9) YouTube open/search (non-blocking unless explicit analisar/resumir/explicar; autoplay when verb is tocar/colocar/reproduzir!)
    if "youtube" in low and re.search(r"\b(abre|abrir|abra|toca|tocar|coloca|colocar|reproduz|reproduzir|busca|buscar|pesquisa|pesquisar|pesquisando|procura|procurar|ver|assistir)\b", low):
        want_analyze = bool(re.search(r"\b(analis\w*|resum\w*|explic\w*)\b", low))
        want_autoplay = bool(re.search(r"\b(toca|tocar|coloca|colocar|reproduz|reproduzir)\b", low)) and not bool(re.search(r"\b(pesquis\w*|busc\w*|procur\w*)\b", low))
        q = ""
        qm = re.search(
            r"youtube(?:\s+e\s+|\s+para\s+|\s+por\s+|\s+sobre\s+|\s+)?(?:(?:em\s+(?:uma\s+)?(?:nova|outra)\s+(?:aba|guia)|na\s+(?:mesma|nova|outra)\s+(?:aba|guia))\s*)?(?:(?:busca|buscar|buscando|pesquisa|pesquisar|pesquisando|toca|tocar|coloca|colocar|reproduz|reproduzir|procura|procurar|analisa|analisar)\s+)?(?:por\s+|sobre\s+)?(.*)$",
            low,
        )
        if qm:
            q = re.sub(r"^(?:e\s+|analis\w*\s+)", "", qm.group(1).strip()).strip(" .!?")
            q = re.sub(r"\s+e\s+analis\w*$", "", q).strip(" .!?")
        if not q:
            qm2 = re.search(r"\b(?:toca|tocar|coloca|colocar|reproduz|reproduzir|busca|buscar|pesquisa|pesquisar|pesquisando|procura|procurar)\s+(.+?)\s+no\s+youtube\b", low)
            if qm2:
                q = qm2.group(1).strip(" .!?")
        q = _strip_tab_phrases(q)
        return {"handled": True, **_web_navigate_and_search("youtube", query=q, analyze=want_analyze, new_tab=want_new_tab, autoplay=want_autoplay)}

    # 10) Open explicit URL
    url_m = re.search(r"(https?://\S+)", msg, re.I)
    if url_m and re.search(r"\b(abre|abrir|abra|acessa|acessar|vai\s+para)\b", low):
        url = url_m.group(1).rstrip(".,!?)")
        return {"handled": True, **_web_navigate_and_search("open_url", target=url, new_tab=want_new_tab)}

    # 11) Google search
    gs_m = re.search(r"\b(?:pesquis\w*|busca\w*|procur\w*)\s+no\s+google\s+(?:por\s+|sobre\s+)?(.+?)[.!?]*$", low)
    if gs_m:
        term = _strip_tab_phrases(gs_m.group(1).strip())
        want_analyze = bool(re.search(r"\b(analis\w*|resum\w*|explic\w*)\b", low))
        return {"handled": True, **_web_navigate_and_search("google_search", query=term, analyze=want_analyze, new_tab=want_new_tab)}

    # 12) Close / List running apps
    if re.search(r"\b(quais?\s+(?:os\s+)?programas?\s+(?:est[aã]o\s+)?abertos?|apps?\s+abertos?|programas?\s+em\s+execu[cç][aã]o)\b", low):
        return {"handled": True, **_manage_apps("list_running")}
    close_m = re.match(r"^(?:fecha|fechar|feche|encerra|encerrar|finaliza|finalizar)\s+(?:o\s+|a\s+|um\s+|uma\s+)?(.+?)$", clean_low)
    if close_m:
        tgt = close_m.group(1).strip()
        if _resolve_app_target(tgt)[0]:
            return {"handled": True, **_manage_apps("close", tgt)}

    # 13) List directory / files
    dir_m = re.match(r"^(?:lista|listar|ver|mostra|mostrar)\s+(?:os\s+)?(?:arquivos?|pastas?|conteudo|conteúdo)\s+(?:d[aoe]|em|no|na)\s+(.+?)$", clean_low)
    if dir_m:
        return {"handled": True, **_manage_files("list_dir", path_str=dir_m.group(1).strip(), cwd=cwd)}

    # 13b) Video / Raw Audio Senses & "Learn by Watching" / "Safe Hands" Lessons
    if re.search(r"\b(assiste|assistir|watch|v[eê]|analisa|analisar)\b.*\b(aberto|aberta|open\s+tab|have\s+open)\b", low) and re.search(r"\b(youtube|v[ií]deo|aba|tab)\b", low):
        from jarvis_core import media_senses as msenses
        r_vid = msenses.analyze_video("open_tab", question=msg)
        return {"handled": True, "ok": bool(r_vid.get("ok")), "blocked": False, "badge": "[🎬 OLHOS · ABA YOUTUBE]", "model": str(r_vid.get("model") or "media-senses"), "action_type": "senses_video", "reply": str(r_vid.get("spoken") or r_vid.get("reply") or "")}
    if re.search(r"\b(assiste|assistir|watch|v[eê]|analisa|analisar)\b.*\b(copiei|copiado|copied|clipboard)\b", low):
        from jarvis_core import media_senses as msenses
        r_vid = msenses.analyze_video("clipboard", question=msg)
        return {"handled": True, "ok": bool(r_vid.get("ok")), "blocked": False, "badge": "[🎬 OLHOS · LINK COPIADO]", "model": str(r_vid.get("model") or "media-senses"), "action_type": "senses_video", "reply": str(r_vid.get("spoken") or r_vid.get("reply") or "")}
    if re.search(r"\b(assiste|assistir|v[eê]|analisa|analisar)\s+(?:o\s+)?(?:[uú]ltimo\s+)?v[ií]deo(?:\s+(?:nos|dos|em)\s+(?:meus?\s+)?downloads?)?", low):
        from jarvis_core import media_senses as msenses
        r_vid = msenses.analyze_video("latest", question=msg)
        return {"handled": True, "ok": bool(r_vid.get("ok")), "blocked": False, "badge": "[🎬 OLHOS · VÍDEO]", "model": str(r_vid.get("model") or "media-senses"), "action_type": "senses_video", "reply": str(r_vid.get("spoken") or r_vid.get("reply") or "")}
    if re.search(r"\b(escuta|escutar|ouve|ouvir)\s+(?:o\s+)?(?:ambiente|som|[uú]ltimo\s+[aá]udio|grava[cç][aã]o)\b", low):
        from jarvis_core import media_senses as msenses
        latest_a = msenses.find_latest_media("audio")
        if latest_a:
            r_aud = msenses.analyze_raw_audio(latest_a, question=msg)
            return {"handled": True, "ok": bool(r_aud.get("ok")), "blocked": False, "badge": "[👂 OUVIDOS · ÁUDIO]", "model": str(r_aud.get("model") or "media-senses"), "action_type": "senses_audio", "reply": str(r_aud.get("spoken") or r_aud.get("reply") or "")}
        return {"handled": True, "ok": True, "blocked": False, "badge": "[👂 OUVIDOS]", "model": "media-senses", "action_type": "senses_audio_open", "reply": "Abra a aba Sentidos -> Áudio Bruto para gravar o ambiente com o filtro de ruído desligado."}
    if re.search(r"\b(quais?\s+(?:as\s+)?li[cç][oõ]es|o\s+que\s+(?:voc[eê]\s+)?aprendeu|listar?\s+li[cç][oõ]es)\b", low):
        from jarvis_core import lesson_engine as leng
        ls = leng.list_lessons()
        if not ls:
            return {"handled": True, "ok": True, "blocked": False, "badge": "[🎓 LIÇÕES]", "model": "lesson-engine", "action_type": "lessons", "reply": "Ainda não tenho lições salvas. Diga 'olha como eu faço' na aba Sentidos para me ensinar uma tarefa."}
        names = ", ".join(f"'{x['name']}'" for x in ls[:8])
        return {"handled": True, "ok": True, "blocked": False, "badge": "[🎓 LIÇÕES]", "model": "lesson-engine", "action_type": "lessons", "reply": f"Tenho {len(ls)} lição(ões) aprendida(s): {names}."}
    forget_m = re.search(r"\b(?:esquece|esquecer|apaga|apagar|remove|remover)\s+(?:a\s+)?li[cç][aã]o\s+(.+?)[.!?]*$", low)
    if forget_m:
        from jarvis_core import lesson_engine as leng
        ok_del = leng.delete_lesson(forget_m.group(1).strip())
        return {"handled": True, "ok": ok_del, "blocked": False, "badge": "[🎓 LIÇÕES]", "model": "lesson-engine", "action_type": "lessons", "reply": "Lição removida." if ok_del else "Não encontrei essa lição."}
    if re.search(r"\b(sua\s+vez|agora\s+(?:[eé]\s+)?voc[eê]\s+faz|faz\s+o\s+que\s+(?:eu\s+)?(?:te\s+)?mostrei|executa(?:r)?\s+(?:a\s+)?li[cç][aã]o)\b", low):
        from jarvis_core import lesson_engine as leng
        ls_m = re.search(r"li[cç][aã]o\s+(.+?)[.!?]*$", low)
        target_ls = ls_m.group(1).strip() if ls_m else "latest"
        r_run = leng.start_lesson_run(target_ls)
        return {"handled": True, "ok": bool(r_run.get("ok")), "blocked": False, "badge": "[🤖 MÃOS SEGURAS]", "model": "safe-hands", "action_type": "lesson_run", "reply": str(r_run.get("reply") or "")}

    # 14) Open site or app
    open_m = re.match(r"^(?:abre|abrir|abra|inicia|iniciar|executa|executar|roda|rodar)\s+(?:o\s+|a\s+|um\s+|uma\s+)*(?:programa\s+|app\s+|aplicativo\s+|site\s+)?(.+?)$", clean_low)
    if open_m:
        tgt = _strip_tab_phrases(open_m.group(1).strip())
        primary = re.split(r"\s+e\s+", tgt, maxsplit=1)[0].strip()
        for cand in (tgt, primary):
            if cand in _SITE_SHORTCUTS:
                return {"handled": True, **_web_navigate_and_search("open_url", target=cand, new_tab=want_new_tab)}
            if _resolve_app_target(cand)[0]:
                return {"handled": True, **_manage_apps("open", cand)}

    # 14b) Mangled-STT safety net (Prompt 10)
    try:
        from jarvis_core import intent_eval as ie
        m_act, m_det = ie.classify_mangled_intent(msg)
        if m_act:
            m_res = handle_semantic_cmd_tag(f"[CMD:{m_act}|{m_det}]")
            if m_res:
                return {"handled": True, "ok": True, "blocked": False, "action_type": m_act, **m_res}
    except Exception:
        pass

    return None


_SEMANTIC_CMD_RE = re.compile(r"^\s*\[CMD:([a-z_]+)\|([^\]]*)\]\s*$", re.I)


def handle_semantic_cmd_tag(raw_reply: str) -> dict[str, Any] | None:
    """Intercept structured `[CMD:<action>|<detail>]` tags from LLM fallback — never spoken aloud."""
    m = _SEMANTIC_CMD_RE.match(str(raw_reply or "").strip())
    if not m:
        return None
    act = m.group(1).strip().lower()
    detail = m.group(2).strip()
    if act == "watch_video":
        from jarvis_core import media_senses as msenses
        r_v = msenses.analyze_video(detail or "latest")
        return {"badge": "[🎬 OLHOS · VÍDEO]", "model": "semantic-cmd", "reply": str(r_v.get("spoken") or r_v.get("reply") or "")}
    if act == "listen_audio":
        return {"badge": "[👂 OUVIDOS]", "model": "semantic-cmd", "reply": "Pronta para ouvir. Abra a aba Sentidos -> Áudio Bruto ou envie um áudio."}
    if act == "learn_live":
        return {"badge": "[🎓 APRENDER]", "model": "semantic-cmd", "reply": "Abra Sentidos -> Lições e clique em 'Gravar: Olha como eu faço' para me ensinar."}
    if act == "learn_video":
        from jarvis_core import lesson_engine as leng, media_senses as msenses
        if detail in ("open_tab", "clipboard"):
            yt_u = msenses.read_open_browser_youtube_url() if detail == "open_tab" else msenses.read_clipboard_youtube_url()
            if not yt_u:
                return {"badge": "[🎓 LIÇÕES]", "model": "semantic-cmd", "reply": "Não encontrei um vídeo do YouTube aberto nem link copiado para aprender."}
            fetched = msenses.fetch_youtube_video(yt_u)
            if not fetched.get("ok"):
                return {"badge": "[🎓 LIÇÕES]", "model": "semantic-cmd", "reply": str(fetched.get("reply") or "Falha ao obter vídeo.")}
            r_l = leng.learn_lesson_from_video(Path(str(fetched["path"])), is_live_recording=False)
            return {"badge": "[🎓 LIÇÃO APRENDIDA]", "model": "semantic-cmd", "reply": str(r_l.get("reply") or "")}
        src = msenses.find_latest_media("video") if not detail or detail == "latest" else Path(detail)
        if src and src.is_file():
            r_l = leng.learn_lesson_from_video(src, is_live_recording=False)
            return {"badge": "[🎓 LIÇÃO APRENDIDA]", "model": "semantic-cmd", "reply": str(r_l.get("reply") or "")}
        return {"badge": "[🎓 LIÇÕES]", "model": "semantic-cmd", "reply": "Não encontrei o vídeo para aprender a lição."}
    if act == "run_lesson":
        from jarvis_core import lesson_engine as leng
        r_r = leng.start_lesson_run(detail or "latest")
        return {"badge": "[🤖 MÃOS SEGURAS]", "model": "semantic-cmd", "reply": str(r_r.get("reply") or "")}
    if act == "youtube_play":
        r_y = _youtube_control_action("play_video", query=detail, index=1)
        return {"badge": "[▶ YOUTUBE]", "model": "semantic-cmd", "reply": str(r_y.get("reply") or "")}
    return None
