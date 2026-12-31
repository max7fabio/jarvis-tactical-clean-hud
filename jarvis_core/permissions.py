"""
Granular runtime permissions manager for JARVIS Tactical Clean HUD.
Persists user toggles in config/permissions.json and enforces them at runtime
across PC shortcuts, web navigation, notes/reminders, and file writes.
100% original MIT-licensed code (Python stdlib only).
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg

PERMISSIONS_FILE: Path = cfg.PERMISSIONS_FILE
VALID_FILE_LEVELS = ("nenhum", "ler", "ler_gravar", "ler_gravar_excluir")
BOOL_KEYS = ("apps", "internet", "dia_a_dia", "tela", "outros_drives", "email")

DEFAULT_PERMISSIONS: dict[str, Any] = {
    "arquivos": "ler_gravar",
    "apps": True,
    "internet": True,
    "dia_a_dia": True,
    "tela": True,
    "outros_drives": True,
    "email": False,
}

_LABELS_PT: dict[str, str] = {
    "apps": "Abrir e fechar programas",
    "internet": "Abrir sites, pesquisar e Web Read",
    "dia_a_dia": "Lembretes, notas, Office e som",
    "tela": "Olhar a tela (Visão / UI Automation)",
    "outros_drives": "Outros discos (G:, D:, pendrives)",
    "email": "Preparar e-mails",
}

_LABELS_EN: dict[str, str] = {
    "apps": "Open and close apps",
    "internet": "Open websites, search, and Web Read",
    "dia_a_dia": "Reminders, notes, Office, and audio",
    "tela": "See screen (Vision / UI Automation)",
    "outros_drives": "Other drives (G:, D:, USB)",
    "email": "Draft emails",
}

_FILE_LEVEL_LABELS: dict[str, str] = {
    "nenhum": "Nenhum acesso",
    "ler": "Somente leitura",
    "ler_gravar": "Ler e gravar",
    "ler_gravar_excluir": "Ler, gravar e Lixeira segura",
}

_FILE_LEVEL_LABELS_EN: dict[str, str] = {
    "nenhum": "No access",
    "ler": "Read only",
    "ler_gravar": "Read and write",
    "ler_gravar_excluir": "Read, write, and safe Recycle Bin",
}

_lock = threading.Lock()


def sanitize_permissions(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize arbitrary permission payload into a safe typed dictionary."""
    out = dict(DEFAULT_PERMISSIONS)
    if not isinstance(raw, dict):
        return out
    arq = str(raw.get("arquivos", out["arquivos"]) or "").strip().lower()
    out["arquivos"] = arq if arq in VALID_FILE_LEVELS else DEFAULT_PERMISSIONS["arquivos"]
    for key in BOOL_KEYS:
        if key in raw:
            val = raw[key]
            if isinstance(val, str):
                out[key] = val.strip().lower() in ("1", "true", "sim", "yes", "on")
            else:
                out[key] = bool(val)
    return out


def load_permissions() -> dict[str, Any]:
    """Thread-safe load of granular permissions from disk."""
    with _lock:
        if PERMISSIONS_FILE.is_file():
            try:
                raw = json.loads(PERMISSIONS_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return sanitize_permissions(raw)
            except Exception:
                pass
    return dict(DEFAULT_PERMISSIONS)


def save_permissions(updates: dict[str, Any]) -> dict[str, Any]:
    """Merge updates into current permissions, sanitize, and persist atomically."""
    cur = load_permissions()
    if isinstance(updates, dict):
        merged = dict(cur)
        for key in ("arquivos", *BOOL_KEYS):
            if key in updates:
                merged[key] = updates[key]
        cur = sanitize_permissions(merged)
    with _lock:
        PERMISSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = PERMISSIONS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(PERMISSIONS_FILE)
    return cur


def is_allowed(capability: str, perms: dict[str, Any] | None = None) -> bool:
    """Check whether a given capability or file operation is currently allowed."""
    p = sanitize_permissions(perms) if isinstance(perms, dict) else load_permissions()
    cap = str(capability or "").strip().lower()
    if cap == "arquivos_read":
        return p["arquivos"] != "nenhum"
    if cap == "arquivos_write":
        return p["arquivos"] in ("ler_gravar", "ler_gravar_excluir")
    if cap == "arquivos_delete":
        return p["arquivos"] == "ler_gravar_excluir"
    if cap in BOOL_KEYS:
        return bool(p.get(cap, False))
    return False


def build_permissions_prompt_block(perms: dict[str, Any] | None = None, lang: str = "") -> str:
    """Compact localized summary injected into system prompts so the LLM obeys active toggles."""
    p = sanitize_permissions(perms) if isinstance(perms, dict) else load_permissions()
    is_en = str(lang or cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    if is_en:
        allowed = [_LABELS_EN[k] for k in BOOL_KEYS if p.get(k)]
        blocked = [_LABELS_EN[k] for k in BOOL_KEYS if not p.get(k)]
        arq_lbl = _FILE_LEVEL_LABELS_EN.get(p["arquivos"], p["arquivos"])
        return (
            "[ACTIVE GRANULAR PERMISSIONS — IMMUTABLE PROTECTION]\n"
            f"- Files and folders: {arq_lbl}.\n"
            f"- Allowed: {', '.join(allowed) if allowed else 'no external actions'}.\n"
            f"- Blocked: {', '.join(blocked) if blocked else 'none'}.\n"
            "Never execute or simulate a blocked action; if requested, state naturally that the permission is disabled in Modern Center."
        )
    allowed = [_LABELS_PT[k] for k in BOOL_KEYS if p.get(k)]
    blocked = [_LABELS_PT[k] for k in BOOL_KEYS if not p.get(k)]
    arq_lbl = _FILE_LEVEL_LABELS.get(p["arquivos"], p["arquivos"])
    return (
        "[PERMISSÕES GRANULARES ATIVAS — PROTEÇÃO IMUTÁVEL]\n"
        f"- Arquivos e pastas: {arq_lbl}.\n"
        f"- Liberado: {', '.join(allowed) if allowed else 'nenhuma ação externa'}.\n"
        f"- Bloqueado: {', '.join(blocked) if blocked else 'nenhuma'}.\n"
        "Nunca execute nem simule uma ação bloqueada; se solicitada, informe com naturalidade que a permissão está desativada na Central Moderna."
    )
