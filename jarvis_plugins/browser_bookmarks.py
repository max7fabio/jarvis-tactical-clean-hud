"""
Browser Bookmarks reader & local favorites manager for JARVIS Tactical Clean HUD.
Reads Chrome/Edge/Brave Bookmarks JSON read-only and stores custom JARVIS bookmarks
in config/bookmarks.json, opening URLs via browser_control (same-tab by default).
100% original MIT-licensed clean-room code (Python stdlib only).
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from jarvis_core import browser_control as bctrl
from jarvis_core import config as cfg
from jarvis_core import permissions as perms_mod

CUSTOM_BOOKMARKS_PATH = cfg.CONFIG_DIR / "bookmarks.json"
_LOCK = threading.Lock()

PLUGIN = {
    "name": "browser_bookmarks",
    "tier": "standard",
    "brief": "Lista, busca, salva e abre favoritos do Chrome, Edge, Brave e favoritos locais.",
    "description": (
        "Lê favoritos dos navegadores Chromium instalados (somente leitura) e mantém "
        "favoritos personalizados em config/bookmarks.json."
    ),
}


def _load_custom() -> list[dict[str, str]]:
    p = CUSTOM_BOOKMARKS_PATH
    with _LOCK:
        if not p.is_file():
            return []
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict) and str(x.get("url") or "").startswith(("http://", "https://"))]
        except Exception:
            pass
    return []


def _save_custom(items: list[dict[str, str]]) -> None:
    p = CUSTOM_BOOKMARKS_PATH
    with _LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(p)


def _walk_chromium_node(node: dict[str, Any], source: str, out: list[dict[str, str]], limit: int = 80) -> None:
    if len(out) >= limit or not isinstance(node, dict):
        return
    if node.get("type") == "url":
        url = str(node.get("url") or "").strip()
        name = str(node.get("name") or url).strip()
        if url.startswith(("http://", "https://")):
            out.append({"name": name[:80], "url": url, "source": source})
        return
    for child in node.get("children") or []:
        _walk_chromium_node(child, source, out, limit=limit)
        if len(out) >= limit:
            break


def _read_browser_bookmarks(limit: int = 80) -> list[dict[str, str]]:
    items = _load_custom()
    out: list[dict[str, str]] = [
        {"name": str(it.get("name") or it["url"]), "url": it["url"], "source": "local"}
        for it in items
    ]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA") or ""
        if local:
            candidates = (
                ("chrome", Path(local) / r"Google\Chrome\User Data\Default\Bookmarks"),
                ("edge", Path(local) / r"Microsoft\Edge\User Data\Default\Bookmarks"),
                ("brave", Path(local) / r"BraveSoftware\Brave-Browser\User Data\Default\Bookmarks"),
            )
            for src, fp in candidates:
                if not fp.is_file():
                    continue
                try:
                    raw = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
                    roots = raw.get("roots") or {}
                    for rnode in roots.values():
                        _walk_chromium_node(rnode, src, out, limit=limit)
                except Exception:
                    continue
    return out[:limit]


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    if not perms_mod.is_allowed("internet"):
        return "A permissão 'Abrir sites, pesquisar e Web Read' está desativada na Central Moderna."
    p = dict(params or {})
    p.update(kwargs)
    action = str(p.get("action") or "list").strip().lower()

    if action == "add":
        name = str(p.get("name") or p.get("title") or "").strip()
        url = str(p.get("url") or "").strip()
        if not url:
            return "Informe a URL do favorito para salvar."
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        items = _load_custom()
        items = [x for x in items if x.get("url") != url]
        items.insert(0, {"name": name or url, "url": url})
        _save_custom(items[:100])
        return f"Favorito '{name or url}' salvo em bookmarks.json."

    if action == "search":
        q = str(p.get("query") or p.get("name") or "").strip().lower()
        all_bm = _read_browser_bookmarks(limit=120)
        hits = [b for b in all_bm if q in b["name"].lower() or q in b["url"].lower()]
        if not hits:
            return f"Nenhum favorito encontrado para '{q}'."
        lines = [f"• [{h['source']}] {h['name']} — {h['url']}" for h in hits[:15]]
        return f"Favoritos encontrados ({len(hits)}):\n" + "\n".join(lines)

    if action == "open":
        q = str(p.get("query") or p.get("name") or p.get("url") or "").strip().lower()
        new_tab = bool(p.get("new_tab", False))
        all_bm = _read_browser_bookmarks(limit=120)
        match = next((b for b in all_bm if q in b["name"].lower() or q in b["url"].lower()), None)
        if not match:
            return f"Não encontrei favorito correspondente a '{q}'."
        res = bctrl.open_url(match["url"], new_tab=new_tab)
        if res.get("ok"):
            where = "na mesma aba" if res.get("reused_tab") else "em uma nova aba"
            return f"Abri o favorito '{match['name']}' {where}."
        return f"Erro ao abrir favorito: {res.get('error') or 'falha'}."

    # Default: list
    all_bm = _read_browser_bookmarks(limit=40)
    if not all_bm:
        return "Nenhum favorito encontrado nos navegadores ou na lista local."
    lines = [f"• [{b['source']}] {b['name']} — {b['url']}" for b in all_bm[:15]]
    return f"Favoritos ({len(all_bm)}):\n" + "\n".join(lines)
