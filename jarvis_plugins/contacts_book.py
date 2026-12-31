"""
Local Contacts Book & Self Profile plugin for JARVIS Tactical Clean HUD.
Stores contacts, nicknames/aliases, and the user's own profile ("eu mesmo")
in config/contacts.json for WhatsApp and Email draft resolution.
100% original MIT-licensed clean-room code (Python stdlib only).
"""
from __future__ import annotations

import json
import re
import threading
from typing import Any

from jarvis_core import config as cfg

CONTACTS_PATH = cfg.CONTACTS_FILE
_LOCK = threading.Lock()

PLUGIN = {
    "name": "contacts_book",
    "tier": "standard",
    "brief": "Agenda local de contatos, apelidos e perfil pessoal ('eu mesmo') para WhatsApp e e-mail.",
    "description": (
        "Adiciona, consulta, lista e remove contatos locais em config/contacts.json, "
        "incluindo o próprio contato ('eu mesmo') usado para enviar mensagens de WhatsApp para si."
    ),
}

_SELF_ALIASES = {
    "eu",
    "eu mesmo",
    "mim",
    "mim mesmo",
    "para mim",
    "pra mim",
    "meu numero",
    "meu número",
    "meu whatsapp",
    "meu zap",
    "meu contato",
    "meu telefone",
    "voce",
    "você",
    "self",
    "me",
}


def _clean_phone(raw: str) -> str:
    return re.sub(r"\D+", "", str(raw or ""))


def _norm_text(raw: str) -> str:
    return re.sub(r"\s+", " ", str(raw or "").strip().lower())


def load_contacts() -> dict[str, Any]:
    default: dict[str, Any] = {
        "self": {"name": "", "phone": "", "email": ""},
        "contacts": [],
    }
    p = CONTACTS_PATH
    with _LOCK:
        if not p.is_file():
            return default
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw_self = raw.get("self") if isinstance(raw.get("self"), dict) else {}
                raw_list = raw.get("contacts") if isinstance(raw.get("contacts"), list) else []
                return {
                    "self": {
                        "name": str(raw_self.get("name") or "").strip(),
                        "phone": _clean_phone(str(raw_self.get("phone") or "")),
                        "email": str(raw_self.get("email") or "").strip(),
                    },
                    "contacts": [c for c in raw_list if isinstance(c, dict) and str(c.get("name") or "").strip()],
                }
        except Exception:
            pass
    return default


def save_contacts(data: dict[str, Any]) -> None:
    p = CONTACTS_PATH
    with _LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(p)


def get_self_profile() -> dict[str, str]:
    data = load_contacts()
    prof = dict(data.get("self") or {})
    cmd_name = str(cfg.load_config().get("commander_name") or "").strip()
    if not prof.get("name"):
        prof["name"] = cmd_name or "Você"
    prof["phone"] = _clean_phone(prof.get("phone") or "")
    prof["email"] = str(prof.get("email") or "").strip()
    return prof


def set_self_profile(*, name: str = "", phone: str = "", email: str = "") -> dict[str, str]:
    data = load_contacts()
    cur = dict(data.get("self") or {})
    if name:
        cur["name"] = str(name).strip()
    if phone:
        cur["phone"] = _clean_phone(phone)
    if email:
        cur["email"] = str(email).strip()
    data["self"] = {
        "name": str(cur.get("name") or "").strip(),
        "phone": _clean_phone(str(cur.get("phone") or "")),
        "email": str(cur.get("email") or "").strip(),
    }
    save_contacts(data)
    return get_self_profile()


def is_self_alias(query: str) -> bool:
    q = _norm_text(query).strip(" .!?,")
    return q in _SELF_ALIASES


def resolve_contact(query: str) -> dict[str, Any]:
    """Resolve a contact query (name, alias, phone digits, or 'eu mesmo') to a dict."""
    raw = str(query or "").strip()
    if not raw or is_self_alias(raw):
        prof = get_self_profile()
        return {
            "found": True,
            "is_self": True,
            "name": prof["name"] or "Você",
            "search_term": prof["name"] if prof["name"] and prof["name"].lower() != "você" else "Você",
            "phone": prof["phone"],
            "email": prof["email"],
        }

    digits = _clean_phone(raw)
    if len(digits) >= 8 and re.fullmatch(r"[\d\s+\-().]+", raw):
        return {
            "found": True,
            "is_self": False,
            "name": raw,
            "search_term": digits,
            "phone": digits,
            "email": "",
        }

    qnorm = _norm_text(raw)
    data = load_contacts()
    for c in data.get("contacts") or []:
        cname = str(c.get("name") or "").strip()
        aliases = [str(a).strip().lower() for a in (c.get("aliases") or []) if str(a).strip()]
        if _norm_text(cname) == qnorm or qnorm in aliases:
            return {
                "found": True,
                "is_self": False,
                "name": cname,
                "search_term": cname,
                "phone": _clean_phone(str(c.get("phone") or "")),
                "email": str(c.get("email") or "").strip(),
            }
    for c in data.get("contacts") or []:
        cname = str(c.get("name") or "").strip()
        aliases = [str(a).strip().lower() for a in (c.get("aliases") or []) if str(a).strip()]
        if qnorm in _norm_text(cname) or any(qnorm in a for a in aliases):
            return {
                "found": True,
                "is_self": False,
                "name": cname,
                "search_term": cname,
                "phone": _clean_phone(str(c.get("phone") or "")),
                "email": str(c.get("email") or "").strip(),
            }

    return {
        "found": False,
        "is_self": False,
        "name": raw,
        "search_term": raw,
        "phone": "",
        "email": "",
    }


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    p = dict(params or {})
    p.update(kwargs)
    action = str(p.get("action") or "list").strip().lower()

    if action == "get_self":
        prof = get_self_profile()
        return (
            f"Meu contato: {prof['name'] or 'Você'}"
            f"{(' | WhatsApp: ' + prof['phone']) if prof['phone'] else ' | WhatsApp: (não configurado)'}"
            f"{(' | E-mail: ' + prof['email']) if prof['email'] else ''}"
        )

    if action == "set_self":
        prof = set_self_profile(
            name=str(p.get("name") or ""),
            phone=str(p.get("phone") or ""),
            email=str(p.get("email") or ""),
        )
        return (
            f"Perfil pessoal salvo: {prof['name']}"
            f"{(' | WhatsApp: ' + prof['phone']) if prof['phone'] else ''}"
            f"{(' | E-mail: ' + prof['email']) if prof['email'] else ''}."
        )

    if action == "add":
        name = str(p.get("name") or "").strip()
        if not name:
            return "Informe o nome do contato para salvar."
        phone = _clean_phone(str(p.get("phone") or ""))
        email = str(p.get("email") or "").strip()
        notes = str(p.get("notes") or "").strip()
        raw_aliases = p.get("aliases")
        aliases = (
            [str(a).strip() for a in raw_aliases if str(a).strip()]
            if isinstance(raw_aliases, list)
            else [a.strip() for a in str(raw_aliases or "").split(",") if a.strip()]
        )
        data = load_contacts()
        updated = False
        for c in data["contacts"]:
            if _norm_text(c.get("name") or "") == _norm_text(name):
                if phone:
                    c["phone"] = phone
                if email:
                    c["email"] = email
                if notes:
                    c["notes"] = notes
                if aliases:
                    c["aliases"] = sorted(set((c.get("aliases") or []) + aliases))
                updated = True
                break
        if not updated:
            data["contacts"].append({
                "name": name,
                "aliases": aliases,
                "phone": phone,
                "email": email,
                "notes": notes,
            })
        save_contacts(data)
        return f"Contato '{name}' {'atualizado' if updated else 'salvo'} na agenda local."

    if action == "get":
        q = str(p.get("query") or p.get("name") or "").strip()
        info = resolve_contact(q)
        if not info["found"]:
            return f"Contato '{q}' não encontrado na agenda local."
        return (
            f"{info['name']}"
            f"{' (eu mesmo)' if info['is_self'] else ''}"
            f"{(' | Tel: ' + info['phone']) if info['phone'] else ''}"
            f"{(' | E-mail: ' + info['email']) if info['email'] else ''}"
        )

    if action == "delete":
        target = _norm_text(str(p.get("name") or p.get("query") or ""))
        if not target:
            return "Informe o nome do contato para remover."
        data = load_contacts()
        before = len(data["contacts"])
        data["contacts"] = [c for c in data["contacts"] if _norm_text(c.get("name") or "") != target]
        if len(data["contacts"]) == before:
            return f"Contato '{target}' não encontrado."
        save_contacts(data)
        return f"Contato '{target}' removido da agenda local."

    # Default: list
    data = load_contacts()
    prof = get_self_profile()
    items = data.get("contacts") or []
    lines = [
        f"• [Eu mesmo] {prof['name']}"
        f"{(' — ' + prof['phone']) if prof['phone'] else ' (configure seu número para envio direto)'}"
    ]
    for c in items[:30]:
        parts = [c["name"]]
        if c.get("phone"):
            parts.append(str(c["phone"]))
        if c.get("email"):
            parts.append(str(c["email"]))
        lines.append("• " + " — ".join(parts))
    return f"Agenda local ({len(items)} contato(s)):\n" + "\n".join(lines)
