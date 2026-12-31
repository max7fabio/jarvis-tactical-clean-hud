"""
Unified deterministic desktop & browser control skill/plugin for
JARVIS Tactical Clean HUD (100% original MIT-licensed code).

Routing strategy:
  - Browser / Web (YouTube, tabs, DOM click/type, Accessibility Tree, WhatsApp Web):
      1) microsoft/playwright-mcp (Apache-2.0, external via npx)
      2) CursorTouch/windows-mcp State-Tool with use_dom=True (MIT, external via uvx)
      3) Built-in Win32 fallback (browser_control / youtube_controller / whatsapp_assistant)
  - Windows OS / Desktop (volume, media, window maximize/minimize/focus, shortcuts, UIA):
      1) CursorTouch/windows-mcp (MIT, external via uvx)
      2) Built-in Win32 fallback (desktop_automation / music_control)

Safety guards:
  - Respects JARVIS granular permissions (apps, internet, dia_a_dia, tela).
  - Blocks destructive shell/registry/file actions without explicit confirmation.
  - Requires confirmed=True before sending real WhatsApp messages.
"""
from __future__ import annotations

import ctypes
import os
import urllib.parse
from typing import Any

from jarvis_core import browser_control as bctrl
from jarvis_core import mcp_client
from jarvis_core import permissions as perms_mod
from jarvis_core import runtime_log as rlog

PLUGIN = {
    "name": "desktop_and_browser_control",
    "tier": "core",
    "brief": "Automação híbrida determinística (Playwright MCP p/ navegador + Windows-MCP p/ desktop) com fallback nativo.",
    "description": (
        "Roteia comandos de voz para Playwright MCP (DOM/Accessibility Tree em YouTube, guias e WhatsApp Web) "
        "ou Windows-MCP (UIA nativo para volume, janelas, mouse, teclado e atalhos), mantendo fallback Win32 "
        "para o executável portátil e confirmação humana para ações sensíveis."
    ),
}

_VK_VOLUME_MUTE = 0xAD
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_UP = 0xAF
_VK_MEDIA_NEXT = 0xB0
_VK_MEDIA_PREV = 0xB1
_VK_MEDIA_PLAY_PAUSE = 0xB3

_VK_EXTRA: dict[str, int] = {
    "win": 0x5B, "super": 0x5B, "meta": 0x5B, "lwin": 0x5B,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20,
}


def _tap_combo_win32(keys: list[str]) -> bool:
    if os.name != "nt" or not keys:
        return False
    vks: list[int] = []
    for k in keys:
        low = str(k or "").strip().lower()
        if low in _VK_EXTRA:
            vks.append(_VK_EXTRA[low])
        elif len(low) == 1 and low.isalnum():
            vks.append(ord(low.upper()))
        else:
            return False
    try:
        u32 = ctypes.windll.user32
        for vk in vks:
            u32.keybd_event(vk, 0, 0, 0)
        for vk in reversed(vks):
            u32.keybd_event(vk, 0, 2, 0)
        return True
    except Exception:
        return False


def _tap_vk(vk: int, repeat: int = 1) -> bool:
    if os.name != "nt":
        return False
    try:
        u32 = ctypes.windll.user32
        for _ in range(max(1, min(15, int(repeat)))):
            u32.keybd_event(vk, 0, 0, 0)
            u32.keybd_event(vk, 0, 2, 0)
        return True
    except Exception:
        return False


def _send_win_shortcut(keys: list[str], *, confirmed: bool = False) -> tuple[bool, str]:
    res = mcp_client.call_server_tool(
        "windows-mcp",
        ["Shortcut", "Shortcut-Tool", "Hotkey", "Key"],
        {"shortcut": "+".join(keys)},
        confirmed=confirmed,
    )
    if res.get("ok"):
        return True, f"windows-mcp:{res.get('tool')}"
    # Fallback to built-in Win32 combo (handles Win+D, Win+Up, Win+Down, Ctrl+T/W)
    if _tap_combo_win32(keys):
        return True, "native_win32"
    try:
        from jarvis_plugins import desktop_automation as dauto
        if dauto._press_key_combo("+".join(keys)):
            return True, "native_win32"
        return False, "atalho não suportado no fallback"
    except Exception as exc:
        return False, str(exc)


def _handle_browser_open(url: str, *, new_tab: bool = False) -> str:
    if not perms_mod.is_allowed("internet"):
        return "Permissão 'internet' desativada na Central Moderna."
    target = (url or "about:blank").strip()
    if target != "about:blank" and not target.startswith(("http://", "https://")):
        target = "https://" + target
    if new_tab:
        tab_res = mcp_client.call_server_tool(
            "playwright",
            ["browser_tabs"],
            {"action": "new"},
            timeout=25.0,
        )
        if tab_res.get("ok"):
            nav = mcp_client.call_server_tool(
                "playwright",
                ["browser_navigate"],
                {"url": target},
                timeout=30.0,
            )
            if nav.get("ok"):
                return f"[Playwright MCP] Nova guia aberta em {target}."
    else:
        nav = mcp_client.call_server_tool(
            "playwright",
            ["browser_navigate"],
            {"url": target},
            timeout=30.0,
        )
        if nav.get("ok"):
            return f"[Playwright MCP] Navegado para {target}."

    # Fallback: built-in browser controller
    out = bctrl.open_url(target, new_tab=new_tab)
    return f"[Fallback Nativo] {out.get('message') or out.get('window_title') or ('Aberto ' + target)}"


def _handle_browser_snapshot() -> str:
    if not perms_mod.is_allowed("internet"):
        return "Permissão 'internet' desativada na Central Moderna."
    res = mcp_client.call_server_tool("playwright", ["browser_snapshot"], {}, timeout=25.0)
    if res.get("ok"):
        txt = res.get("text") or "(snapshot vazio)"
        return f"[Playwright MCP · Accessibility Tree]\n{txt[:2200]}"
    # Fallback: Windows-MCP State-Tool with use_dom=True
    win_res = mcp_client.call_server_tool(
        "windows-mcp",
        ["Snapshot", "State-Tool", "State"],
        {"use_dom": True},
        timeout=25.0,
    )
    if win_res.get("ok"):
        return f"[Windows-MCP · use_dom=True]\n{(win_res.get('text') or '')[:2200]}"
    return f"Não foi possível capturar snapshot agora: {res.get('text') or win_res.get('text')}"


def _handle_youtube(action: str, query: str = "", index: int = 1, percent: int | None = None, amount: int = 6) -> str:
    if not perms_mod.is_allowed("internet"):
        return "Permissão 'internet' desativada na Central Moderna."
    from jarvis_plugins import youtube_controller as yt

    if action == "youtube_open":
        out = bctrl.open_url("https://www.youtube.com", new_tab=False, prefer_site_hint="youtube")
        lbl = "na mesma aba do YouTube" if out.get("reused_tab") else "em nova aba"
        return f"YouTube aberto {lbl}."
    if action in ("youtube_search", "youtube_play"):
        q = (query or "").strip()
        if action == "youtube_play" and q:
            watch_url = yt._resolve_youtube_watch_url(q)
            if watch_url:
                bctrl.open_url(watch_url, new_tab=False, prefer_site_hint="youtube")
                return f"Abri e iniciei o vídeo '{q}' no YouTube."
        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}" if q else "https://www.youtube.com"
        out = bctrl.open_url(url, new_tab=False, prefer_site_hint="youtube")
        lbl = "na mesma aba do YouTube" if out.get("reused_tab") else "em nova aba"
        return f"YouTube aberto {lbl}{(' pesquisando por ' + q) if q else ''}."

    # Prefer the user's real open YouTube browser tab (Windows-MCP DOM + Vision + Win32)
    hit = bctrl.find_browser_window("default", prefer_title_hint="youtube")
    yt_map = {
        "youtube_fullscreen": "fullscreen",
        "youtube_play_pause": "play_pause",
        "youtube_play_video": "play_video",
        "youtube_click_video": "click_video",
        "youtube_next": "next",
        "youtube_previous": "previous",
        "youtube_switch_video": "switch_video",
        "youtube_volume_up": "youtube_volume_up",
        "youtube_volume_down": "youtube_volume_down",
        "youtube_mute": "youtube_mute",
        "youtube_volume_set": "youtube_volume_set",
    }
    mapped_act = yt_map.get(action, "play_pause")

    if not hit or "youtube" not in hit[1].lower():
        if action in ("youtube_volume_up", "youtube_volume_down", "youtube_mute", "youtube_volume_set", "youtube_play_video"):
            return str(yt.run({"action": mapped_act, "query": query, "index": index, "percent": percent, "amount": amount}))
        # Only try Playwright if already running
        sess = mcp_client.get_session("playwright")
        if sess and sess.is_alive() and action in ("youtube_fullscreen", "youtube_play_pause"):
            key = "f" if action == "youtube_fullscreen" else "k"
            pw = mcp_client.call_server_tool("playwright", ["browser_press_key"], {"key": key}, timeout=15.0)
            if pw.get("ok"):
                lbl = "Tela cheia alternada" if key == "f" else "Play/Pause alternado"
                return f"[Playwright MCP] {lbl} no YouTube."

    return str(yt.run({"action": mapped_act, "query": query, "index": index, "percent": percent, "amount": amount}))


def _handle_whatsapp(action: str, contact: str = "", message: str = "", confirmed: bool = False) -> str:
    if not perms_mod.is_allowed("internet"):
        return "Permissão 'internet' desativada na Central Moderna."
    if action == "whatsapp_open":
        return _handle_browser_open("https://web.whatsapp.com", new_tab=True)

    if action == "whatsapp_send" and not confirmed:
        alvo = contact or "contato selecionado"
        return (
            f"[CONFIRMAÇÃO NECESSÁRIA] Preparei a mensagem para '{alvo}': \"{message[:220]}\". "
            "Confirme explicitamente (confirmed=True) antes de enviar no WhatsApp Web."
        )

    # Open/inspect WhatsApp Web via Playwright Accessibility Tree
    snap = mcp_client.call_server_tool("playwright", ["browser_snapshot"], {}, timeout=20.0)
    if not snap.get("ok") or "whatsapp" not in (snap.get("text") or "").lower():
        _handle_browser_open("https://web.whatsapp.com", new_tab=True)
        snap = mcp_client.call_server_tool("playwright", ["browser_snapshot"], {}, timeout=20.0)

    if action == "whatsapp_prepare_message":
        preview = (snap.get("text") or "")[:900]
        return (
            f"[Playwright MCP] WhatsApp Web aberto/lido via Accessibility Tree. "
            f"Destino: '{contact or 'não informado'}' | Mensagem preparada: \"{message[:200]}\". "
            "Aguardando confirmação para envio real.\n"
            + (preview if preview else "")
        )

    # Confirmed send falls back to JARVIS safe whatsapp_assistant if DOM ref isn't supplied
    from jarvis_plugins import whatsapp_assistant as wa
    return str(wa.run({
        "action": "send",
        "contact": contact or "eu mesmo",
        "message": message,
        "use_web": True,
        "send": bool(confirmed),
    }))


def run(params: dict[str, Any] | str | None = None) -> str:
    p = params if isinstance(params, dict) else {"action": str(params or "status")}
    action = str(p.get("action") or "status").strip().lower()
    target = str(p.get("target") or "").strip()
    url = str(p.get("url") or target or "").strip()
    query = str(p.get("query") or target or "").strip()
    text = str(p.get("text") or "").strip()
    raw_keys = p.get("keys")
    keys = [str(k).strip() for k in raw_keys] if isinstance(raw_keys, list) else (
        [k.strip() for k in str(raw_keys).replace("+", ",").split(",") if k.strip()] if raw_keys else []
    )
    use_dom = bool(p.get("use_dom", False))
    confirmed = bool(p.get("confirmed", False))
    raw_pct = p.get("percent")
    percent: int | None = None
    if raw_pct is not None and str(raw_pct).strip() != "":
        try:
            percent = max(0, min(100, int(float(raw_pct))))
        except (TypeError, ValueError):
            percent = None
    amount = max(1, min(40, int(p.get("amount") or 6)))
    index = max(1, min(6, int(p.get("index") or 1)))

    rlog.log_event("mcp_skill", f"action={action} target={target[:60]} use_dom={use_dom} confirmed={confirmed}")

    # ── Status & Diagnostics ──
    if action in ("status", "list_tools"):
        st = mcp_client.get_mcp_status()
        lines = ["Servidores MCP configurados no JARVIS:"]
        for s in st.get("servers") or []:
            state_lbl = "DISPONÍVEL" if s["available"] else "FALLBACK NATIVO"
            run_lbl = "ATIVO" if s["running"] else "STANDBY"
            lines.append(
                f"- {s['name']} ({s['domain']} · {s['license']}): {state_lbl} / {run_lbl}"
                + (f" · cmd={s['command']}" if s.get("command") else "")
                + (f" · {len(s['tools'])} tools" if s.get("tools") else "")
            )
        return "\n".join(lines)

    # ── Browser / Web (Playwright MCP first) ──
    if action in ("browser_open", "browser_new_tab"):
        return _handle_browser_open(url, new_tab=(action == "browser_new_tab"))
    if action == "browser_snapshot":
        return _handle_browser_snapshot()
    if action == "browser_click":
        if not perms_mod.is_allowed("internet"):
            return "Permissão 'internet' desativada."
        res = mcp_client.call_server_tool(
            "playwright",
            ["browser_click"],
            {"element": target or text, "ref": str(p.get("ref") or target)},
            timeout=25.0,
        )
        return res.get("text") or ("Clique DOM concluído." if res.get("ok") else f"Falha: {res.get('text')}")
    if action == "browser_type":
        if not perms_mod.is_allowed("internet"):
            return "Permissão 'internet' desativada."
        res = mcp_client.call_server_tool(
            "playwright",
            ["browser_type"],
            {"element": target, "ref": str(p.get("ref") or target), "text": text, "submit": bool(p.get("submit", False))},
            timeout=25.0,
        )
        return res.get("text") or ("Texto preenchido via DOM." if res.get("ok") else f"Falha: {res.get('text')}")
    if action in (
        "youtube_open", "youtube_search", "youtube_play", "youtube_fullscreen", "youtube_play_pause",
        "youtube_play_video", "youtube_click_video", "youtube_next", "youtube_previous",
        "youtube_switch_video", "youtube_volume_up", "youtube_volume_down", "youtube_mute",
        "youtube_volume_set",
    ):
        return _handle_youtube(action, query=query, index=index, percent=percent, amount=amount)
    if action in ("whatsapp_open", "whatsapp_prepare_message", "whatsapp_send"):
        return _handle_whatsapp(action, contact=str(p.get("contact") or target), message=text, confirmed=confirmed)

    # ── Separate Browser Volume (WASAPI per-app session — never touches Windows Master!) ──
    if action in ("browser_volume_up", "browser_volume_down", "browser_volume_mute", "browser_volume_set"):
        if not (perms_mod.is_allowed("dia_a_dia") or perms_mod.is_allowed("internet")):
            return "Permissão 'Lembretes, notas, Office e som' ou 'Internet' desativada na Central Moderna."
        from jarvis_core import audio_mixer as amix
        br_act = action.replace("browser_volume_", "")
        hit_br = bctrl.find_browser_window("default", prefer_title_hint="youtube")
        proc_hint = target or (amix.get_process_name_for_hwnd(hit_br[0]) if hit_br else "")
        step = amount if p.get("amount") is not None else 12
        return str(amix.adjust_browser_volume(br_act, process_hint=proc_hint, percent=percent, step_pct=step).get("reply") or "")

    # ── System Master Volume & Media (Windows WASAPI EndpointVolume + VK fallback) ──
    if action in (
        "system_volume_up", "system_volume_down", "system_volume_mute", "system_volume_set",
        "volume_up", "volume_down", "volume_mute",
    ):
        if not perms_mod.is_allowed("dia_a_dia"):
            return "Permissão 'Lembretes, notas, Office e som' desativada na Central Moderna."
        from jarvis_core import audio_mixer as amix
        sys_act = action.replace("system_volume_", "").replace("volume_", "")
        step = amount if p.get("amount") is not None else 10
        return str(amix.adjust_system_volume(sys_act, percent=percent, step_pct=step).get("reply") or "")

    if action in ("play_pause", "next_track", "prev_track"):
        if not perms_mod.is_allowed("dia_a_dia"):
            return "Permissão 'Lembretes, notas, Office e som' desativada na Central Moderna."
        vk_map = {
            "play_pause": (_VK_MEDIA_PLAY_PAUSE, 1, "Play/Pause de mídia enviado."),
            "next_track": (_VK_MEDIA_NEXT, 1, "Próxima faixa."),
            "prev_track": (_VK_MEDIA_PREV, 1, "Faixa anterior."),
        }
        vk, rep, label = vk_map[action]
        ok = _tap_vk(vk, rep)
        return label if ok else "Controle de mídia disponível apenas no Windows."

    # ── Window & OS Shortcuts (Windows-MCP first + Win32 fallback) ──
    if action in ("maximize_window", "minimize_window", "close_tab", "new_tab", "show_desktop"):
        if not perms_mod.is_allowed("apps"):
            return "Permissão 'Abrir e fechar programas' desativada na Central Moderna."
        sc_map = {
            "maximize_window": (["win", "up"], "Janela maximizada."),
            "minimize_window": (["win", "down"], "Janela minimizada."),
            "close_tab": (["ctrl", "w"], "Aba fechada."),
            "new_tab": (["ctrl", "t"], "Nova guia aberta."),
            "show_desktop": (["win", "d"], "Área de trabalho alternada (Win+D)."),
        }
        combo, msg = sc_map[action]
        ok, via = _send_win_shortcut(combo, confirmed=confirmed)
        return f"{msg} ({via})" if ok else f"Falha ao executar '{action}': {via}"

    if action == "focus_app":
        if not perms_mod.is_allowed("apps"):
            return "Permissão 'Abrir e fechar programas' desativada na Central Moderna."
        from jarvis_plugins import desktop_automation as dauto
        # Safety guard: NEVER launch a closed app when asked only to focus it!
        if not dauto._find_window_by_hint(target):
            return f"O aplicativo '{target}' não está aberto agora (não abri automaticamente)."
        res = mcp_client.call_server_tool(
            "windows-mcp",
            ["App", "App-Tool", "Switch-Tool"],
            {"mode": "switch", "name": target},
            confirmed=confirmed,
        )
        if res.get("ok"):
            return f"[Windows-MCP] Foco alterado para '{target}'."
        return str(dauto.run({"action": "focus_window", "app": target}))

    if action == "desktop_state":
        if not perms_mod.is_allowed("tela"):
            return "Permissão 'Olhar a tela' desativada na Central Moderna."
        res = mcp_client.call_server_tool(
            "windows-mcp",
            ["Snapshot", "State-Tool", "State"],
            {"use_dom": use_dom},
            timeout=25.0,
        )
        if res.get("ok"):
            return f"[Windows-MCP · UIA use_dom={use_dom}]\n{(res.get('text') or '')[:2200]}"
        return f"Snapshot UIA indisponível ({res.get('text')})."

    if action == "shortcut":
        if not perms_mod.is_allowed("apps"):
            return "Permissão 'Abrir e fechar programas' desativada."
        if not keys:
            return "Informe as teclas em 'keys' (ex: ['ctrl', 't'])."
        ok, via = _send_win_shortcut(keys, confirmed=confirmed)
        return f"Atalho {'+'.join(keys)} enviado ({via})." if ok else f"Falha: {via}"

    if action == "click":
        if not perms_mod.is_allowed("apps"):
            return "Permissão 'Abrir e fechar programas' desativada."
        loc = p.get("loc")
        if isinstance(loc, list) and len(loc) == 2:
            args: dict[str, Any] = {"loc": [int(loc[0]), int(loc[1])]}
        elif target.isdigit():
            args = {"label": int(target)}
        else:
            args = {}
        res = mcp_client.call_server_tool("windows-mcp", ["Click", "Click-Tool"], args, confirmed=confirmed) if args else {"ok": False}
        if res.get("ok"):
            return f"[Windows-MCP] Clique executado ({res.get('tool')})."
        from jarvis_plugins import desktop_automation as dauto
        return str(dauto.run({"action": "click_window", "app": target}))

    if action == "type_text":
        if not perms_mod.is_allowed("apps"):
            return "Permissão 'Abrir e fechar programas' desativada."
        res = mcp_client.call_server_tool("windows-mcp", ["Type", "Type-Tool"], {"text": text}, confirmed=confirmed)
        if res.get("ok"):
            return f"[Windows-MCP] Texto digitado ({len(text)} chars)."
        from jarvis_plugins import desktop_automation as dauto
        return str(dauto.run({"action": "type_in_app", "app": target or "bloco de notas", "text": text}))

    if action == "scroll":
        direction = str(p.get("direction") or "down").lower()
        res = mcp_client.call_server_tool(
            "windows-mcp",
            ["Scroll", "Scroll-Tool"],
            {"direction": direction, "wheel_times": amount},
            confirmed=confirmed,
        )
        if res.get("ok"):
            return f"[Windows-MCP] Rolagem {direction} executada."
        from jarvis_plugins import desktop_automation as dauto
        return str(dauto.run({"action": "scroll", "direction": direction, "amount": amount}))

    return f"Ação '{action}' desconhecida em desktop_and_browser_control."
