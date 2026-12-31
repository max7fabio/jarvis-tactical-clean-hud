"""
Local Document Search plugin for JARVIS Tactical Clean HUD.
Searches text across .txt, .md, .csv, .json and .docx files inside the configured
notes directory or an allowed user folder.
100% original MIT-licensed clean-room code.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from jarvis_core import config as cfg
from jarvis_core import permissions as perms_mod

PLUGIN = {
    "name": "document_search",
    "tier": "standard",
    "brief": "Busca texto em documentos locais (TXT, MD, CSV, JSON, DOCX) respeitando permissões.",
    "description": (
        "Indexa sob demanda arquivos de texto e Word na pasta de notas ou em uma pasta indicada, "
        "retornando trechos relevantes."
    ),
}

_EXTS = {".txt", ".md", ".csv", ".json", ".docx"}


def _read_text(fp: Path) -> str:
    if fp.suffix.lower() == ".docx":
        try:
            import docx  # type: ignore
            d = docx.Document(str(fp))
            return "\n".join(par.text for par in d.paragraphs)
        except Exception:
            return ""
    try:
        return fp.read_text(encoding="utf-8", errors="ignore")[:80_000]
    except Exception:
        return ""


def _resolve_root(raw: str) -> Path:
    s = str(raw or "").strip().strip('"').strip("'")
    if not s:
        app_cfg = cfg.load_config()
        nd = str(app_cfg.get("notes_dir") or "").strip()
        if nd and Path(nd).is_dir():
            return Path(nd).resolve()
        return cfg.NOTES_DIR.resolve()
    p = Path(s).expanduser()
    if not p.is_absolute():
        return (cfg.USER_DATA_DIR / p).resolve()
    return p.resolve()


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    if not perms_mod.is_allowed("arquivos_read"):
        return "Leitura de arquivos bloqueada na Central Moderna."
    p = dict(params or {})
    p.update(kwargs)
    action = str(p.get("action") or "search").strip().lower()
    root = _resolve_root(str(p.get("path") or p.get("folder") or ""))

    if root.drive and root.drive.upper() != "C:" and not perms_mod.is_allowed("outros_drives"):
        return "A permissão 'Outros discos (G:, D:, pendrives)' está desativada na Central Moderna."
    if not root.is_dir():
        return f"Pasta não encontrada: {root}"

    files = [
        f for f in sorted(root.rglob("*"))
        if f.is_file() and f.suffix.lower() in _EXTS
    ][:150]

    if action == "list_docs":
        if not files:
            return f"Nenhum documento suportado encontrado em {root}."
        lines = [f"• {f.relative_to(root)}" for f in files[:25]]
        return f"Documentos em {root} ({len(files)}):\n" + "\n".join(lines)

    query = str(p.get("query") or p.get("text") or "").strip()
    if not query:
        return "Informe o termo que deseja buscar nos documentos."
    qlow = query.lower()
    hits: list[str] = []
    for f in files:
        txt = _read_text(f)
        idx = txt.lower().find(qlow)
        if idx >= 0:
            start = max(0, idx - 50)
            end = min(len(txt), idx + len(query) + 110)
            snippet = " ".join(txt[start:end].split())
            hits.append(f"• {f.relative_to(root)}: ...{snippet}...")
            if len(hits) >= 8:
                break
    if not hits:
        return f"Nenhum trecho com '{query}' encontrado em {root}."
    return f"Resultados para '{query}' ({len(hits)}):\n" + "\n".join(hits)
