r"""
Reminders, Quick Notes & Windows Native Toast Notifications Plugin
(absorvido do Jarvis BRS -> jarvis.lembretes + jarvis.anotacoes + jarvis.notificacao)
- Sincronizado em tempo real com a aba Notas & Lembretes da Central BRS no JARVIS Tactical Clean HUD
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from jarvis_core import config as cfg

STORE_PATH = cfg.CONFIG_DIR / "notes_reminders.json"
LEGACY_STORE_PATH = cfg.CONFIG_DIR / "brs_notes_reminders.json"
_SCHED_STARTED = False
_SCHED_LOCK = threading.Lock()

PLUGIN = {
    "name": "reminders_notes",
    "brief": (
        "Lembretes com notificação nativa do Windows 11 + Notas Rápidas persistentes "
        "(absorvido do Jarvis BRS e sincronizado com o JARVIS Tactical Clean HUD)."
    ),
    "tier": "core",
    "description": (
        "Cria lembretes por minutos ou horário (dispara alerta visual nativo no Windows + fala no JARVIS), "
        "salva, busca e remove anotações rápidas compartilhadas com a Central BRS do HUD."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "add_reminder",
                    "list_reminders",
                    "cancel_reminder",
                    "add_note",
                    "list_notes",
                    "search_notes",
                    "delete_note",
                    "notify_windows",
                ],
                "description": "Ação de lembrete, nota rápida ou notificação nativa do Windows.",
            },
            "text": {
                "type": "STRING",
                "description": "Texto do lembrete, da anotação ou da notificação.",
            },
            "title": {
                "type": "STRING",
                "description": "Título opcional da nota ou notificação.",
            },
            "minutes": {
                "type": "INTEGER",
                "description": "Daqui a quantos minutos disparar o lembrete (para add_reminder).",
            },
            "at_time": {
                "type": "STRING",
                "description": "Horário exato HH:MM hoje/amanhã (ex: '14:30') para add_reminder.",
            },
            "item_id": {
                "type": "STRING",
                "description": "ID da nota ou lembrete para cancelar/remover.",
            },
        },
        "required": ["action"],
    },
}


def load_store() -> dict:
    default = {"notes": [], "reminders": []}
    for cand in (STORE_PATH, LEGACY_STORE_PATH):
        try:
            if cand.is_file():
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("notes", [])
                    data.setdefault("reminders", [])
                    return data
        except Exception:
            pass
    return default


def save_store(data: dict) -> None:
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(STORE_PATH)


def send_windows_toast(title: str, message: str) -> bool:
    t = (title or "JARVIS LOCAL").replace("'", "''")[:80]
    m = (message or "").replace("'", "''")[:240]
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null; "
        f"$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
        f"$xml.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{t}</text><text>{m}</text></binding></visual></toast>'); "
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('JARVIS LOCAL').Show($toast)"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except Exception:
        return False


def _ensure_scheduler(player=None):
    global _SCHED_STARTED
    with _SCHED_LOCK:
        if _SCHED_STARTED:
            return
        _SCHED_STARTED = True

    def _loop():
        while True:
            try:
                now_ts = time.time()
                data = load_store()
                changed = False
                for r in data.get("reminders", []):
                    if not r.get("fired") and float(r.get("due_ts", 0)) <= now_ts:
                        r["fired"] = True
                        changed = True
                        send_windows_toast("⏰ LEMBRETE JARVIS", r.get("text", ""))
                        if player:
                            try:
                                player.show_content("⏰ LEMBRETE", r.get("text", ""))
                            except Exception:
                                pass
                if changed:
                    save_store(data)
            except Exception:
                pass
            time.sleep(10)

    threading.Thread(target=_loop, daemon=True).start()


def run(parameters: dict, player=None, session_memory=None) -> str:
    _ensure_scheduler(player)
    p = parameters or {}
    act = str(p.get("action") or "list_notes").strip().lower()
    data = load_store()

    if act == "notify_windows":
        title = str(p.get("title") or "JARVIS LOCAL").strip()
        text = str(p.get("text") or "Alerta do sistema.").strip()
        ok = send_windows_toast(title, text)
        return f"Notificação do Windows enviada: {title} — {text}" if ok else "Não consegui exibir a notificação nativa."

    if act == "add_reminder":
        text = str(p.get("text") or "").strip()
        if not text:
            return "Diga o texto do lembrete."
        now = datetime.now()
        due = now + timedelta(minutes=int(p.get("minutes") or 10))
        at_time = str(p.get("at_time") or "").strip()
        if at_time and ":" in at_time:
            try:
                hh, mm = map(int, at_time.split(":")[:2])
                cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if cand <= now:
                    cand += timedelta(days=1)
                due = cand
            except Exception:
                pass
        rid = f"rem_{int(time.time() * 1000) % 1000000}"
        data["reminders"].append({
            "id": rid,
            "text": text,
            "due_iso": due.strftime("%Y-%m-%d %H:%M"),
            "due_ts": due.timestamp(),
            "fired": False,
        })
        save_store(data)
        return f"Lembrete '{text}' agendado para {due.strftime('%H:%M')} (ID {rid})."

    if act == "list_reminders":
        pending = [r for r in data.get("reminders", []) if not r.get("fired")]
        if not pending:
            return "Nenhum lembrete pendente no momento."
        lines = [f"- [{r['id']}] {r['due_iso']}: {r['text']}" for r in pending]
        return f"Lembretes ativos ({len(pending)}):\n" + "\n".join(lines)

    if act == "cancel_reminder":
        rid = str(p.get("item_id") or "").strip()
        before = len(data["reminders"])
        data["reminders"] = [r for r in data["reminders"] if r.get("id") != rid]
        save_store(data)
        return f"Lembrete {rid} cancelado." if len(data["reminders"]) < before else f"Lembrete {rid} não encontrado."

    if act == "add_note":
        text = str(p.get("text") or "").strip()
        if not text:
            return "Informe o texto da anotação."
        nid = f"n_{int(time.time() * 1000) % 1000000}"
        data["notes"].insert(0, {
            "id": nid,
            "title": str(p.get("title") or text[:36]).strip(),
            "text": text,
            "created": datetime.now().strftime("%d/%m %H:%M"),
        })
        save_store(data)
        return f"Anotação salva (ID {nid}): {text}"

    if act == "list_notes":
        notes = data.get("notes", [])
        if not notes:
            return "Nenhuma anotação salva ainda."
        lines = [f"- [{n['id']}] ({n.get('created','')}) {n.get('title','')}: {n.get('text','')}" for n in notes[:20]]
        return f"Anotações salvas ({len(notes)}):\n" + "\n".join(lines)

    if act == "search_notes":
        q = str(p.get("text") or "").strip().lower()
        hits = [n for n in data.get("notes", []) if q in (n.get("title", "") + " " + n.get("text", "")).lower()]
        if not hits:
            return f"Nenhuma anotação encontrada contendo '{q}'."
        return "\n".join(f"- [{n['id']}] {n['text']}" for n in hits[:15])

    if act == "delete_note":
        nid = str(p.get("item_id") or "").strip()
        before = len(data["notes"])
        data["notes"] = [n for n in data["notes"] if n.get("id") != nid]
        save_store(data)
        return f"Anotação {nid} removida." if len(data["notes"]) < before else f"Anotação {nid} não encontrada."

    return f"Ação desconhecida em reminders_notes: {act}"
