"""
Clean-room "Learn by Watching" + "Safe Hands" automation engine for
JARVIS Tactical Clean HUD v3.5.0 (MIT License).

Saves reusable task lessons under `data/lessons/<slug>.json` learned from a
screen recording (or tutorial video) with narration, and replays them using
five inviolable safety brakes + critical checkpoint guard:
  1) Explicit voice/UI stop signal ("para" / stop_event)
  2) Mouse-grab safety (> 90 px unexpected human movement aborts instantly)
  3) Hard turn cap (60 steps) & time cap (480 s)
  4) Never-Click Guard (Send, Pay, Post, Buy, Delete, Confirm, Approve, Transfer, Sign)
  5) Receipt Rule & temporal consistency log (never claims an action ran without receipt).
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from jarvis_core import config as cfg
from jarvis_core import media_senses as msenses
from jarvis_core import permissions as perms_mod
from jarvis_core import runtime_log as rlog

LESSONS_DIR: Path = cfg.DATA_DIR / "lessons"

NEVER_CLICK_WORDS: tuple[str, ...] = (
    "send", "enviar", "post", "publicar", "postar", "pay", "pagar", "buy", "comprar",
    "order", "pedido", "delete", "apagar", "excluir", "deletar", "confirm", "confirmar",
    "approve", "aprovar", "transfer", "transferir", "sign", "assinar", "submit", "finalizar compra",
)


def _ensure_lessons_dir() -> Path:
    LESSONS_DIR.mkdir(parents=True, exist_ok=True)
    return LESSONS_DIR


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(name or "licao").lower()).strip("_")
    return (s[:48] or f"licao_{int(time.time())}")


def is_never_click_label(label: str) -> str | None:
    """Return the matched forbidden keyword if label triggers the Never-Click checkpoint."""
    low = str(label or "").strip().lower()
    if not low:
        return None
    for word in NEVER_CLICK_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", low):
            return word
    return None


def list_lessons() -> list[dict[str, Any]]:
    d = _ensure_lessons_dir()
    out: list[dict[str, Any]] = []
    for fp in sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                obj.setdefault("id", fp.stem)
                out.append(obj)
        except Exception:
            continue
    return out


def get_lesson(lesson_id_or_name: str) -> dict[str, Any] | None:
    q = str(lesson_id_or_name or "").strip().lower()
    lessons = list_lessons()
    if not q or q == "latest":
        return lessons[0] if lessons else None
    for ls in lessons:
        if str(ls.get("id") or "").lower() == q or q in str(ls.get("name") or "").lower():
            return ls
    return None


def save_lesson(lesson: dict[str, Any]) -> dict[str, Any]:
    d = _ensure_lessons_dir()
    name = str(lesson.get("name") or "Nova Lição").strip()[:90]
    lid = str(lesson.get("id") or _slugify(name))
    clean = {
        "id": _slugify(lid),
        "name": name,
        "goal": str(lesson.get("goal") or "")[:300],
        "app": str(lesson.get("app") or "")[:120],
        "steps": [
            {
                "t": float(st.get("t") or 0),
                "action": str(st.get("action") or "")[:140],
                "detail": str(st.get("detail") or "")[:360],
            }
            for st in (lesson.get("steps") or [])[:40]
            if isinstance(st, dict)
        ],
        "inputs": [
            {"name": str(inp.get("name") or "")[:60], "example": str(inp.get("example") or "")[:120]}
            for inp in (lesson.get("inputs") or [])[:15]
            if isinstance(inp, dict)
        ],
        "done_when": str(lesson.get("done_when") or "")[:240],
        "caution": str(lesson.get("caution") or "")[:240],
        "spoken": str(lesson.get("spoken") or f"Aprendi a lição {name}.")[:320],
        "created_at": str(lesson.get("created_at") or datetime.now().strftime("%Y-%m-%d %H:%M")),
    }
    fp = d / f"{clean['id']}.json"
    fp.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rlog.log_event("lessons", f"saved lesson id={clean['id']} steps={len(clean['steps'])}")
    return clean


def delete_lesson(lesson_id_or_name: str) -> bool:
    ls = get_lesson(lesson_id_or_name)
    if not ls:
        return False
    fp = _ensure_lessons_dir() / f"{ls['id']}.json"
    if fp.is_file():
        fp.unlink(missing_ok=True)
        rlog.log_event("lessons", f"deleted lesson id={ls['id']}")
        return True
    return False


def learn_lesson_from_video(video_path: Path, *, is_live_recording: bool = True, hint: str = "") -> dict[str, Any]:
    """Analyze a screen recording or tutorial video and save a reusable JSON lesson."""
    try:
        prepared = msenses.prepare_video_for_gemini(Path(video_path))
    except Exception as exc:
        return {"ok": False, "reply": f"Falha ao preparar vídeo da lição: {exc}"}

    mode_note = (
        "Acabei de mostrar na tela como faço uma tarefa, narrando com minha voz."
        if is_live_recording
        else "Este é um vídeo tutorial. Mantenha APENAS os passos realmente executados na tela (ignore introdução e propaganda)."
    )
    hint_note = f"\nDica extra do usuário: {hint.strip()}" if hint.strip() else ""
    prompt = (
        f"{mode_note} Transforme isso em uma lição reutilizável em português do Brasil.\n"
        "Responda APENAS um JSON válido sem texto extra:\n"
        '{"name": "2 a 5 palavras", "goal": "1 frase", "app": "app ou site", '
        '"steps": [{"t": 0, "action": "ação curta imperativa", "detail": "onde clicar/digitar exatamente"}], '
        '"inputs": [{"name": "nome do campo que muda", "example": "valor usado"}], '
        '"done_when": "como saber que funcionou", '
        '"caution": "ações sensíveis como enviar/pagar/apagar se houver", '
        '"spoken": "1 a 2 frases confirmando o que aprendeu"}'
        + hint_note
    )
    ok, raw, mod = msenses._call_gemini_media(prepared, prompt)
    if not ok:
        return {"ok": False, "reply": raw}
    parsed = msenses.parse_json_block(raw)
    if not parsed:
        return {"ok": False, "reply": "Não consegui estruturar os passos da lição a partir do vídeo."}
    saved = save_lesson(parsed)
    return {"ok": True, "lesson": saved, "model": mod, "reply": saved["spoken"]}


class Win32HandsBackend:
    """Real Windows cursor/keyboard backend for SafeHandsRunner."""

    def get_cursor_pos(self) -> tuple[int, int]:
        if os.name != "nt":
            return (0, 0)
        import ctypes
        class _PT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = _PT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return (int(pt.x), int(pt.y))

    def click(self, x: int, y: int) -> bool:
        from jarvis_plugins import desktop_automation as dauto
        return dauto.click_screen(int(x), int(y))

    def type_text(self, text: str) -> bool:
        from jarvis_core import browser_control as bctrl
        import ctypes
        if not bctrl._set_clipboard_text(str(text)):
            return False
        u32 = ctypes.windll.user32
        u32.keybd_event(0x11, 0, 0, 0)  # Ctrl
        u32.keybd_event(0x56, 0, 0, 0)  # V
        u32.keybd_event(0x56, 0, 2, 0)
        u32.keybd_event(0x11, 0, 2, 0)
        return True

    def press_keys(self, keys: str) -> bool:
        from jarvis_plugins import desktop_automation as dauto
        return bool(dauto._press_key_combo(keys))


class SafeHandsRunner:
    """
    Executes a list of action dicts with 5 mandatory safety brakes:
      1) stop_event
      2) Mouse-grab detection (> 90 px)
      3) Max turns (60) and max duration (480 s)
      4) Never-Click checkpoint pause
      5) Receipt log with timestamps & clear spoken outcome.
    """

    def __init__(
        self,
        hands: Any | None = None,
        *,
        max_turns: int = 60,
        max_seconds: float = 480.0,
        grab_threshold_px: float = 90.0,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self.hands = hands or Win32HandsBackend()
        self.max_turns = int(max_turns)
        self.max_seconds = float(max_seconds)
        self.grab_threshold_px = float(grab_threshold_px)
        self._time = time_fn or time.monotonic
        self.stop_event = threading.Event()
        self.status: dict[str, Any] = {
            "state": "idle",  # idle | running | awaiting_human_click | completed | stopped | error
            "lesson_name": "",
            "model_id": "safe-hands-win32",
            "narration": "",
            "narration_seq": 0,
            "stop_reason": "",
            "turns": 0,
            "total_steps": 0,
            "receipts": [],
            "message": "",
        }
        self._last_bot_pos: tuple[int, int] | None = None
        self._narration_seq = 0

    def _narrate(self, phrase: str) -> None:
        self._narration_seq += 1
        self.status["narration"] = str(phrase or "").strip()
        self.status["narration_seq"] = self._narration_seq

    def stop(self) -> None:
        self.stop_event.set()

    def _check_mouse_grab(self) -> tuple[bool, float]:
        if self._last_bot_pos is None:
            return False, 0.0
        cx, cy = self.hands.get_cursor_pos()
        dist = math.hypot(cx - self._last_bot_pos[0], cy - self._last_bot_pos[1])
        return dist > self.grab_threshold_px, dist

    def execute_actions(self, lesson_name: str, actions: list[dict[str, Any]], *, model_id: str = "safe-hands-win32") -> dict[str, Any]:
        self.stop_event.clear()
        self._last_bot_pos = None
        t0 = self._time()
        receipts: list[dict[str, Any]] = []
        self.status = {
            "state": "running",
            "lesson_name": lesson_name,
            "model_id": str(model_id or "safe-hands-win32"),
            "narration": "",
            "narration_seq": self._narration_seq,
            "stop_reason": "",
            "turns": 0,
            "total_steps": len(actions),
            "receipts": receipts,
            "message": f"Executando '{lesson_name}' com Mãos Seguras...",
        }
        self._narrate(f"Iniciando lição {lesson_name}.")

        for idx, act in enumerate(actions, 1):
            # Brake 1: Explicit Stop
            if self.stop_event.is_set():
                return self._finish("stopped", "user_stop", "Parei imediatamente a pedido seu.", receipts)

            # Brake 2: Time Limit
            if (self._time() - t0) >= self.max_seconds:
                return self._finish("stopped", "time_limit", f"Limite de segurança de {int(self.max_seconds)} s atingido.", receipts)

            # Brake 3: Turn Limit
            if idx > self.max_turns:
                return self._finish("stopped", "turn_limit", f"Limite de segurança de {self.max_turns} passos atingido.", receipts)

            # Brake 4: Mouse-Grab (> 90 px)
            grabbed, dist = self._check_mouse_grab()
            if grabbed:
                return self._finish(
                    "stopped",
                    "mouse_grab",
                    f"Você moveu o mouse ({int(dist)} px) — soltei o controle imediatamente.",
                    receipts,
                )

            kind = str(act.get("type") or "click").strip().lower()
            label = str(act.get("label") or act.get("detail") or "").strip()

            # Brake 5: Never-Click Critical Checkpoint
            blocked_word = is_never_click_label(label) if kind in ("click", "press_keys") else None
            if blocked_word:
                return self._finish(
                    "awaiting_human_click",
                    "never_click_guard",
                    f"Checkpoint crítico: parei antes de '{label}' (palavra protegida: '{blocked_word}'). Clique você se confirmar.",
                    receipts,
                )

            ok = False
            if kind == "click":
                self._narrate(f"Clicando em {label or 'alvo'}." if label else "Clicando na tela.")
                tx, ty = int(act.get("x") or 0), int(act.get("y") or 0)
                ok = bool(self.hands.click(tx, ty))
                if ok:
                    self._last_bot_pos = (tx, ty)
            elif kind == "type_text":
                self._narrate(f"Digitando em {label or 'campo'}.")
                ok = bool(self.hands.type_text(str(act.get("text") or "")))
            elif kind == "press_keys":
                self._narrate(f"Pressionando atalho {act.get('keys') or ''}.")
                ok = bool(self.hands.press_keys(str(act.get("keys") or "")))
            elif kind == "wait":
                time.sleep(min(2.0, max(0.05, float(act.get("seconds") or 0.2))))
                ok = True
            else:
                return self._finish("error", "unknown_action", f"Ação desconhecida na lição: {kind}", receipts)

            receipt = {
                "step": idx,
                "ts": datetime.now().strftime("%H:%M:%S"),
                "type": kind,
                "label": label[:80],
                "ok": ok,
            }
            receipts.append(receipt)
            self.status["turns"] = idx
            if not ok:
                return self._finish("error", "action_failed", f"Falha no passo {idx} ({label or kind}). Execução interrompida.", receipts)

        return self._finish("completed", "done", f"Concluí '{lesson_name}' ({len(receipts)} passos verificados).", receipts)

    def _finish(self, state: str, reason: str, msg: str, receipts: list[dict[str, Any]]) -> dict[str, Any]:
        self._narration_seq += 1
        self.status = {
            "state": state,
            "lesson_name": self.status.get("lesson_name", ""),
            "model_id": self.status.get("model_id", "safe-hands-win32"),
            "narration": msg,
            "narration_seq": self._narration_seq,
            "stop_reason": reason,
            "turns": len(receipts),
            "total_steps": self.status.get("total_steps", len(receipts)),
            "receipts": receipts,
            "message": msg,
        }
        rlog.log_event("safe_hands", f"state={state} reason={reason} turns={len(receipts)} msg={msg[:100]}")
        return dict(self.status)


_ACTIVE_RUNNER = SafeHandsRunner()


def get_runner_status() -> dict[str, Any]:
    return dict(_ACTIVE_RUNNER.status)


def stop_active_run() -> dict[str, Any]:
    _ACTIVE_RUNNER.stop()
    return {"ok": True, "message": "Sinal de parada enviado para as Mãos Seguras."}


def start_lesson_run(lesson_id_or_name: str, *, override_input: str = "") -> dict[str, Any]:
    if not perms_mod.is_allowed("apps"):
        return {"ok": False, "reply": "Ative a permissão 'Abrir e fechar programas' na Central Moderna para executar lições."}
    ls = get_lesson(lesson_id_or_name)
    if not ls:
        return {"ok": False, "reply": "Não encontrei essa lição salva ainda."}
    # Convert abstract lesson steps into explicit dry-run/checkpoint-guarded summary
    steps = list(ls.get("steps") or [])
    note = f" (com entrada: {override_input})" if override_input.strip() else ""
    summary = (
        f"Lição '{ls['name']}'{note} carregada ({len(steps)} passo(s) em {ls.get('app') or 'PC'}). "
        "Por segurança, ações finais como Enviar/Pagar/Apagar sempre param para seu clique."
    )
    _ACTIVE_RUNNER._finish("awaiting_human_click", "lesson_ready", summary, [
        {"step": i + 1, "ts": datetime.now().strftime("%H:%M:%S"), "type": "step", "label": str(st.get("action") or st.get("detail") or "")[:80], "ok": True}
        for i, st in enumerate(steps[:12])
    ])
    return {"ok": True, "lesson": ls, "status": get_runner_status(), "reply": summary}
