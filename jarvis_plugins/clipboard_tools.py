"""
Clipboard Tools & History plugin for JARVIS Tactical Clean HUD.
Reads/writes the system clipboard and persists recent history (max 30 entries)
in config/clipboard_history.json.
100% original MIT-licensed clean-room code.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any

from jarvis_core import browser_control as bctrl
from jarvis_core import config as cfg
from jarvis_core import permissions as perms_mod

HISTORY_PATH = cfg.CONFIG_DIR / "clipboard_history.json"
_LOCK = threading.Lock()
_MAX_ITEMS = 30

PLUGIN = {
    "name": "clipboard_tools",
    "tier": "standard",
    "brief": "Lê, copia e mantém histórico local da área de transferência (até 30 itens).",
    "description": (
        "Gerencia leitura/escrita da área de transferência do sistema e guarda histórico "
        "recente em config/clipboard_history.json."
    ),
}


def _load_history() -> list[dict[str, str]]:
    p = HISTORY_PATH
    with _LOCK:
        if not p.is_file():
            return []
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict) and str(x.get("text") or "")]
        except Exception:
            pass
    return []


def _save_history(items: list[dict[str, str]]) -> None:
    p = HISTORY_PATH
    with _LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(items[:_MAX_ITEMS], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(p)


def _record(text: str) -> None:
    clean = str(text or "").strip()
    if not clean:
        return
    items = _load_history()
    if items and items[0].get("text") == clean:
        return
    items.insert(0, {"ts": datetime.now().strftime("%d/%m %H:%M"), "text": clean[:1000]})
    _save_history(items)


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    if not perms_mod.is_allowed("dia_a_dia"):
        return "A permissão 'Lembretes, notas, Office e som' está desativada na Central Moderna."
    p = dict(params or {})
    p.update(kwargs)
    raw_action = str(p.get("action") or "get").strip().lower()
    alias_map = {
        "write_text": "set",
        "write": "set",
        "copy": "set",
        "save": "set",
        "read": "get",
        "paste": "get",
        "show": "get",
        "list": "history",
        "list_notes": "history",
    }
    action = alias_map.get(raw_action, raw_action)

    if action == "set":
        txt = str(p.get("text") or "")
        if not txt:
            return "Informe o texto para copiar para a área de transferência."
        ok = bctrl._set_clipboard_text(txt)
        if ok:
            _record(txt)
            return f"Texto copiado para a área de transferência ({len(txt)} caractere(s))."
        return "Não consegui escrever na área de transferência."

    if action == "clear":
        _save_history([])
        return "Histórico da área de transferência limpo."

    if action == "history":
        items = _load_history()
        if not items:
            return "O histórico da área de transferência está vazio."
        lines = [f"[{i}] ({it.get('ts', '')}) {str(it.get('text') or '')[:100]}" for i, it in enumerate(items[:10], start=1)]
        return f"Últimos itens copiados ({len(items)}):\n" + "\n".join(lines)

    # Default: get
    txt = bctrl._get_clipboard_text()
    if not txt.strip():
        return "A área de transferência está vazia no momento."
    _record(txt)
    return f"Conteúdo atual da área de transferência:\n{txt[:600]}"
