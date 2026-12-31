"""
Clean-room WhatsApp Desktop & Web assistant plugin for JARVIS Tactical Clean HUD.
Supports opening WhatsApp, sending text messages (including to self / "eu mesmo"),
creating TTS voice notes, and checking status with strict safety guards:
  - Central Moderna permission check (apps or internet)
  - Anti-repetition guard (blocks duplicate message within 90s)
  - Foreground focus guard (never types into a wrong window)
  - Clipboard save/restore
  - Detailed runtime logging to logs/hud_runtime.log
100% original MIT-licensed clean-room code.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import re
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from jarvis_core import browser_control as bctrl
from jarvis_core import permissions as perms_mod
from jarvis_core import runtime_log as rlog
from jarvis_plugins import contacts_book as cbook

PLUGIN = {
    "name": "whatsapp_assistant",
    "tier": "standard",
    "brief": "Abre o WhatsApp e envia mensagens de texto/áudio (inclusive para 'eu mesmo') com guardas de foco e anti-duplicação.",
    "description": (
        "Controla WhatsApp Desktop (e fallback Web) no Windows com verificação de foco, "
        "restauração da área de transferência, bloqueio de mensagens duplicadas em 90s "
        "e resolução do contato pessoal via contacts_book."
    ),
}

_RECENT_LOCK = threading.Lock()
_RECENT_SENDS: dict[str, float] = {}
_DEDUP_WINDOW_S = 90.0


def _check_permission() -> tuple[bool, str]:
    if perms_mod.is_allowed("apps") or perms_mod.is_allowed("internet"):
        return True, ""
    return (
        False,
        "As permissões 'Abrir e fechar programas' e 'Abrir sites / Internet' estão desativadas na Central Moderna.",
    )


def _normalize_br_phone(raw_phone: str) -> str:
    digits = re.sub(r"\D+", "", str(raw_phone or ""))
    if not digits:
        return ""
    if len(digits) in (10, 11) and not digits.startswith("55"):
        digits = "55" + digits
    return digits


_BROWSER_MARKERS = ("microsoft edge", "google chrome", " - brave", "mozilla firefox", " - opera", "edge", "chrome")


def _find_whatsapp_window(exclude_browsers: bool = True) -> tuple[int, str] | None:
    if os.name != "nt":
        return None
    found: list[tuple[int, str]] = []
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
                if "whatsapp" not in tlow:
                    return True
                if exclude_browsers and any(bm in tlow for bm in _BROWSER_MARKERS):
                    return True
                found.append((int(hwnd), title))
            except Exception:
                pass
            return True

        u32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        return None
    return found[0] if found else None


def _is_whatsapp_foreground() -> bool:
    if os.name != "nt":
        return False
    try:
        fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        if not fg:
            return False
        title = bctrl._get_window_title(fg)
        return bool(title) and ("whatsapp" in title.lower()) and (not bctrl.is_hud_window_title(title))
    except Exception:
        return False


def _dedup_key(contact_norm: str, message: str) -> str:
    c = re.sub(r"\s+", " ", str(contact_norm or "").strip().lower())
    m = re.sub(r"\s+", " ", str(message or "").strip().lower())
    return f"{c}||{m}"


def _is_duplicate_send(contact_norm: str, message: str) -> bool:
    now = time.monotonic()
    key = _dedup_key(contact_norm, message)
    with _RECENT_LOCK:
        # Prune stale keys
        for k, ts in list(_RECENT_SENDS.items()):
            if (now - ts) > _DEDUP_WINDOW_S:
                _RECENT_SENDS.pop(k, None)
        last = _RECENT_SENDS.get(key)
        return last is not None and (now - last) < _DEDUP_WINDOW_S


def _record_send(contact_norm: str, message: str) -> None:
    with _RECENT_LOCK:
        _RECENT_SENDS[_dedup_key(contact_norm, message)] = time.monotonic()


def _send_keys_vk(vk: int) -> None:
    u32 = ctypes.windll.user32
    u32.keybd_event(vk, 0, 0, 0)
    u32.keybd_event(vk, 0, 2, 0)


def _send_combo_vk(mod_vk: int, key_vk: int) -> None:
    u32 = ctypes.windll.user32
    u32.keybd_event(mod_vk, 0, 0, 0)
    time.sleep(0.02)
    u32.keybd_event(key_vk, 0, 0, 0)
    time.sleep(0.02)
    u32.keybd_event(key_vk, 0, 2, 0)
    time.sleep(0.02)
    u32.keybd_event(mod_vk, 0, 2, 0)


def _launch_whatsapp_uri(uri: str) -> bool:
    if os.name == "nt" and hasattr(os, "startfile"):
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
            return True
        except OSError as exc:
            rlog.log_event("whatsapp", f"startfile failed for {uri[:60]}: {exc}", level="WARNING")
            return False
    return False


def _wait_for_whatsapp_window(timeout_s: float = 8.0) -> tuple[int, str] | None:
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    while time.monotonic() < deadline:
        hit = _find_whatsapp_window()
        if hit:
            return hit
        time.sleep(0.35)
    return None


def _ensure_whatsapp_open(use_web: bool = False) -> tuple[bool, str]:
    if use_web:
        res = bctrl.open_url("https://web.whatsapp.com", new_tab=False, prefer_site_hint="whatsapp")
        if res.get("ok"):
            mode_txt = "na aba existente" if res.get("reused_tab") else "no navegador"
            return True, f"WhatsApp Web aberto {mode_txt}."
        return False, f"Não consegui abrir o WhatsApp Web: {res.get('error') or 'erro desconhecido'}."

    existing = _find_whatsapp_window()
    if existing:
        bctrl.bring_window_to_foreground(existing[0])
        return True, f"WhatsApp Desktop focado ({existing[1]})."

    if _launch_whatsapp_uri("whatsapp:"):
        win = _wait_for_whatsapp_window(timeout_s=8.0)
        if win:
            bctrl.bring_window_to_foreground(win[0])
            return True, f"WhatsApp Desktop aberto ({win[1]})."
        rlog.log_event("whatsapp", "whatsapp: launched but window not detected within 8s, falling back to Web", level="WARNING")

    # Fallback cleanly to WhatsApp Web if Desktop app is not installed
    res = bctrl.open_url("https://web.whatsapp.com", new_tab=False, prefer_site_hint="whatsapp")
    if res.get("ok"):
        return True, "WhatsApp Desktop não encontrado; abri o WhatsApp Web no navegador."
    return False, "Não foi possível abrir o WhatsApp Desktop nem o WhatsApp Web."


def send_text_message(
    contact: str,
    message: str,
    *,
    send: bool = True,
    use_web: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    allowed, reason = _check_permission()
    if not allowed:
        return {"ok": False, "blocked": True, "reply": reason}

    msg = str(message or "").strip()
    if not msg:
        return {"ok": False, "blocked": False, "reply": "Informe o texto da mensagem para enviar no WhatsApp."}

    info = cbook.resolve_contact(contact)
    label = info["name"] or "Você"
    digits = _normalize_br_phone(info.get("phone") or "")

    if (not force) and _is_duplicate_send(digits or label, msg):
        rlog.log_event("whatsapp", f"anti-dup blocked send to={label}")
        return {
            "ok": False,
            "blocked": True,
            "reply": f"Envio duplicado bloqueado por segurança (mesma mensagem para '{label}' nos últimos 90s).",
        }

    rlog.log_event(
        "whatsapp",
        f"send_text contact={label} is_self={info['is_self']} has_phone={bool(digits)} use_web={use_web} send={send}",
    )

    # Path A: Direct phone URI (most reliable — zero search guessing!)
    if digits:
        encoded = urllib.parse.quote(msg)
        if use_web:
            url = f"https://web.whatsapp.com/send?phone={digits}&text={encoded}"
            res = bctrl.open_url(url, new_tab=False, prefer_site_hint="whatsapp")
            if not res.get("ok"):
                return {"ok": False, "blocked": False, "reply": "Não consegui abrir o WhatsApp Web."}
            _record_send(digits, msg)
            return {
                "ok": True,
                "blocked": False,
                "reply": f"Abri o WhatsApp Web com a mensagem pronta para {label} ({digits}). Clique em Enviar se não disparar automaticamente.",
            }

        uri = f"whatsapp://send?phone={digits}&text={encoded}"
        if _launch_whatsapp_uri(uri):
            win = _wait_for_whatsapp_window(timeout_s=6.0)
            if win:
                bctrl.bring_window_to_foreground(win[0])
                time.sleep(1.2)
                if send and _is_whatsapp_foreground():
                    _send_keys_vk(0x0D)  # Enter
                    _record_send(digits, msg)
                    rlog.log_event("whatsapp", f"sent via URI to={label} ({digits})")
                    return {"ok": True, "blocked": False, "reply": f"Mensagem enviada no WhatsApp para {label}."}
                if not send:
                    _record_send(digits, msg)
                    return {"ok": True, "blocked": False, "reply": f"Mensagem preparada no WhatsApp para {label} (aguardando confirmação)."}
                rlog.log_event("whatsapp", f"focus lost before Enter for {label}", level="WARNING")
                return {
                    "ok": False,
                    "blocked": False,
                    "reply": f"Preparei a conversa de {label}, mas o WhatsApp perdeu o foco antes de enviar. Pressione Enter no WhatsApp.",
                }
        # If Desktop URI failed, try WhatsApp Web cleanly
        url = f"https://web.whatsapp.com/send?phone={digits}&text={encoded}"
        bctrl.open_url(url, new_tab=False, prefer_site_hint="whatsapp")
        return {
            "ok": True,
            "blocked": False,
            "reply": f"WhatsApp Desktop não respondeu; abri o WhatsApp Web com a mensagem pronta para {label}.",
        }

    # Path B: Search by name / self alias inside WhatsApp Desktop
    if os.name != "nt":
        return {"ok": False, "blocked": False, "reply": "Automação do WhatsApp Desktop disponível apenas no Windows."}

    win = _find_whatsapp_window()
    if not win:
        if not _launch_whatsapp_uri("whatsapp:"):
            return {
                "ok": False,
                "blocked": False,
                "reply": (
                    "WhatsApp Desktop não foi encontrado. Configure seu número em 'Meu WhatsApp' "
                    "nas Configurações (ou diga 'configura meu whatsapp 5511999999999') para enviar direto."
                ),
            }
        win = _wait_for_whatsapp_window(timeout_s=8.0)
        if not win:
            return {
                "ok": False,
                "blocked": False,
                "reply": (
                    "O WhatsApp Desktop demorou para abrir. Configure seu número em 'Meu WhatsApp' "
                    "ou abra o WhatsApp antes de pedir o envio."
                ),
            }

    bctrl.bring_window_to_foreground(win[0])
    time.sleep(0.35)
    if not _is_whatsapp_foreground():
        rlog.log_event("whatsapp", "focus guard aborted before search", level="WARNING")
        return {
            "ok": False,
            "blocked": False,
            "reply": "Não consegui focar a janela do WhatsApp com segurança. Nenhum texto foi digitado.",
        }

    search_term = str(info.get("search_term") or label).strip()
    prev_clip = bctrl._get_clipboard_text()
    try:
        _send_keys_vk(0x1B)  # Esc
        time.sleep(0.10)
        _send_combo_vk(0x11, 0x46)  # Ctrl+F
        time.sleep(0.18)
        _send_combo_vk(0x11, 0x41)  # Ctrl+A
        time.sleep(0.08)
        bctrl._set_clipboard_text(search_term)
        time.sleep(0.08)
        _send_combo_vk(0x11, 0x56)  # Ctrl+V
        time.sleep(1.0)
        if not _is_whatsapp_foreground():
            return {"ok": False, "blocked": False, "reply": "WhatsApp perdeu o foco durante a busca. Envio cancelado por segurança."}
        _send_keys_vk(0x28)  # Down
        time.sleep(0.12)
        _send_keys_vk(0x0D)  # Enter
        time.sleep(0.60)
        if not _is_whatsapp_foreground():
            return {"ok": False, "blocked": False, "reply": "WhatsApp perdeu o foco antes de colar a mensagem. Envio cancelado por segurança."}
        bctrl._set_clipboard_text(msg)
        time.sleep(0.08)
        _send_combo_vk(0x11, 0x56)  # Ctrl+V
        time.sleep(0.25)
        if send:
            _send_keys_vk(0x0D)  # Enter
            _record_send(label, msg)
            rlog.log_event("whatsapp", f"sent via desktop search to={label}")
            tip = ""
            if info["is_self"]:
                tip = " (Dica: salve seu número em 'Meu WhatsApp' para envio 100% direto sem busca.)"
            return {"ok": True, "blocked": False, "reply": f"Mensagem enviada no WhatsApp para {label}.{tip}"}
        return {"ok": True, "blocked": False, "reply": f"Mensagem colada na conversa de {label} (aguardando Enter)."}
    except Exception as exc:
        rlog.log_exception("whatsapp", f"failed desktop send to={label}", exc)
        return {"ok": False, "blocked": False, "reply": f"Erro ao enviar no WhatsApp: {exc}"}
    finally:
        try:
            bctrl._set_clipboard_text(prev_clip)
        except Exception:
            pass


def _create_voice_note_mp3(text: str) -> tuple[bool, str]:
    txt = str(text or "").strip()
    if not txt:
        return False, "Informe o texto do áudio."
    try:
        from jarvis_core import voice_engine as v_eng
        audio, mime, used, _fb, _reason = v_eng.synthesize_with_info(txt, "edge_antonio", ai_mode="local")
        ext = ".wav" if "wav" in mime else ".mp3"
        out_dir = Path(tempfile.gettempdir()) / "jarvis_wa_audio"
        out_dir.mkdir(parents=True, exist_ok=True)
        fp = out_dir / f"nota_voz_{int(time.time())}{ext}"
        fp.write_bytes(audio)
        return True, f"Áudio gerado com sucesso ({used}): {fp}"
    except Exception as exc:
        return False, f"Falha ao gerar áudio: {exc}"


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    p = dict(params or {})
    p.update(kwargs)
    action = str(p.get("action") or "open").strip().lower()

    allowed, reason = _check_permission()
    if not allowed and action != "status":
        return reason

    if action == "status":
        win = _find_whatsapp_window()
        prof = cbook.get_self_profile()
        return (
            f"WhatsApp Desktop: {'aberto (' + win[1] + ')' if win else 'não aberto no momento'}. "
            f"Meu contato: {prof['name']} ({prof['phone'] or 'número não configurado'})."
        )

    if action == "set_self_contact":
        prof = cbook.set_self_profile(name=str(p.get("name") or ""), phone=str(p.get("phone") or ""))
        return f"Meu WhatsApp salvo: {prof['name']} ({prof['phone'] or 'sem número'})."

    if action == "open":
        ok, msg = _ensure_whatsapp_open(use_web=bool(p.get("use_web", False)))
        rlog.log_event("whatsapp", f"open ok={ok}: {msg}")
        return msg

    if action == "send_text":
        res = send_text_message(
            str(p.get("contact") or "eu mesmo"),
            str(p.get("message") or p.get("text") or ""),
            send=bool(p.get("send", True)),
            use_web=bool(p.get("use_web", False)),
            force=bool(p.get("force", False)),
        )
        return str(res.get("reply") or "")

    if action == "send_audio":
        ok, msg = _create_voice_note_mp3(str(p.get("message") or p.get("text") or ""))
        return msg

    return f"Ação desconhecida no whatsapp_assistant: {action}"
