"""
Pomodoro Timer & Focus Mode plugin for JARVIS Tactical Clean HUD.
Runs a non-blocking background timer and sends a native Windows Toast notification
when the work or break cycle completes.
100% original MIT-licensed clean-room code (Python stdlib only).
"""
from __future__ import annotations

import threading
import time
from typing import Any

from jarvis_core import permissions as perms_mod
from jarvis_plugins import reminders_notes as rn

PLUGIN = {
    "name": "pomodoro_focus",
    "tier": "standard",
    "brief": "Timer Pomodoro em segundo plano e Modo Foco com notificação Toast do Windows.",
    "description": (
        "Inicia, consulta e cancela ciclos Pomodoro (padrão 25 min foco / 5 min pausa) "
        "com alerta nativo do Windows ao concluir."
    ),
}

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {
    "running": False,
    "focus_mode": False,
    "label": "Foco",
    "minutes": 25,
    "started_at": 0.0,
    "ends_at": 0.0,
    "timer": None,
}


def _finish_cycle(label: str, minutes: int) -> None:
    with _LOCK:
        _STATE["running"] = False
        _STATE["timer"] = None
    try:
        rn.send_windows_toast("JARVIS Pomodoro", f"Ciclo '{label}' ({minutes} min) concluído!")
    except Exception:
        pass


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    if not perms_mod.is_allowed("dia_a_dia"):
        return "A permissão 'Lembretes, notas, Office e som' está desativada na Central Moderna."
    p = dict(params or {})
    p.update(kwargs)
    action = str(p.get("action") or "status").strip().lower()

    if action == "focus_on":
        mins = 25
        try:
            mins = max(1, min(180, int(p.get("minutes") or 25)))
        except (TypeError, ValueError):
            mins = 25
        with _LOCK:
            _STATE["focus_mode"] = True
            old = _STATE.get("timer")
            if isinstance(old, threading.Timer):
                old.cancel()
            t = threading.Timer(mins * 60.0, _finish_cycle, args=("Modo Foco", mins))
            t.daemon = True
            _STATE.update({
                "running": True,
                "label": "Modo Foco",
                "minutes": mins,
                "started_at": time.time(),
                "ends_at": time.time() + mins * 60.0,
                "timer": t,
            })
            t.start()
        return f"Modo Foco ativado por {mins} minuto(s). Avisarei com notificação ao finalizar."

    if action == "focus_off":
        with _LOCK:
            _STATE["focus_mode"] = False
            old = _STATE.get("timer")
            if isinstance(old, threading.Timer):
                old.cancel()
            _STATE["running"] = False
            _STATE["timer"] = None
        return "Modo Foco desativado e timer encerrado."

    if action == "start":
        mins = 25
        try:
            mins = max(1, min(180, int(p.get("minutes") or 25)))
        except (TypeError, ValueError):
            mins = 25
        label = str(p.get("label") or "Pomodoro").strip()[:40] or "Pomodoro"
        with _LOCK:
            old = _STATE.get("timer")
            if isinstance(old, threading.Timer):
                old.cancel()
            t = threading.Timer(mins * 60.0, _finish_cycle, args=(label, mins))
            t.daemon = True
            _STATE.update({
                "running": True,
                "label": label,
                "minutes": mins,
                "started_at": time.time(),
                "ends_at": time.time() + mins * 60.0,
                "timer": t,
            })
            t.start()
        return f"{label} iniciado por {mins} minuto(s). Você receberá uma notificação Toast ao concluir."

    if action == "stop":
        with _LOCK:
            old = _STATE.get("timer")
            if isinstance(old, threading.Timer):
                old.cancel()
            was = bool(_STATE["running"])
            _STATE["running"] = False
            _STATE["focus_mode"] = False
            _STATE["timer"] = None
        return "Timer Pomodoro encerrado." if was else "Nenhum Pomodoro ativo no momento."

    # Default: status
    with _LOCK:
        if not _STATE["running"]:
            fm = "ativo" if _STATE["focus_mode"] else "inativo"
            return f"Nenhum Pomodoro rodando agora (Modo Foco: {fm})."
        rem_s = max(0, int(_STATE["ends_at"] - time.time()))
        lbl = _STATE["label"]
    mm, ss = divmod(rem_s, 60)
    return f"{lbl} em andamento: faltam {mm:02d}:{ss:02d}."
