"""
Safe File Organizer plugin for JARVIS Tactical Clean HUD.
Groups loose files inside a user folder (e.g., Downloads) by category subfolder,
with preview (dry-run) support and strict Central Moderna permission & immutable path guards.
100% original MIT-licensed clean-room code (Python stdlib only).
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg
from jarvis_core import permissions as perms_mod

PLUGIN = {
    "name": "file_organizer",
    "tier": "standard",
    "brief": "Organiza arquivos de uma pasta (ex: Downloads) por categoria com modo preview seguro.",
    "description": (
        "Classifica arquivos em Documentos, Imagens, Videos, Audio, Arquivos_CAD, "
        "Compactados, Instaladores e Outros. Bloqueia caminhos protegidos do sistema."
    ),
}

_CATEGORIES: dict[str, set[str]] = {
    "Documentos": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".csv", ".odt"},
    "Imagens": {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico", ".tif", ".tiff"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv"},
    "Audio": {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".wma"},
    "Arquivos_CAD": {".step", ".stp", ".iges", ".igs", ".stl", ".obj", ".dxf", ".dwg", ".sldprt", ".sldasm", ".catpart", ".catproduct", ".blend", ".3mf"},
    "Compactados": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"},
    "Instaladores": {".exe", ".msi", ".msix", ".bat", ".ps1"},
}


def _category_for(ext: str) -> str:
    low = ext.lower()
    for cat, exts in _CATEGORIES.items():
        if low in exts:
            return cat
    return "Outros"


def _is_protected(path: Path) -> bool:
    s = str(path.resolve()).lower().replace("/", "\\")
    fragments = (
        "\\windows\\",
        "\\system32\\",
        "\\program files\\",
        "\\program files (x86)\\",
        "\\programdata\\",
        "\\.ssh\\",
    )
    if s.endswith(("\\windows", "\\system32", "\\program files", "\\program files (x86)")):
        return True
    return any(f in s for f in fragments)


def _resolve_folder(raw: str) -> Path:
    s = str(raw or "").strip().strip('"').strip("'")
    low = s.lower()
    if not s or low in ("downloads", "download"):
        return (Path.home() / "Downloads").resolve()
    if low in ("desktop", "area de trabalho", "área de trabalho"):
        return (Path.home() / "Desktop").resolve()
    if low in ("documentos", "documents", "meus documentos"):
        return (Path.home() / "Documents").resolve()
    p = Path(s).expanduser()
    if not p.is_absolute():
        return (cfg.USER_DATA_DIR / p).resolve()
    return p.resolve()


def _unique_dest(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem, suffix = dest.stem, dest.suffix
    idx = 1
    while True:
        cand = dest.with_name(f"{stem}_{idx}{suffix}")
        if not cand.exists():
            return cand
        idx += 1


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    p = dict(params or {})
    p.update(kwargs)
    action = str(p.get("action") or "preview").strip().lower()
    folder = _resolve_folder(str(p.get("path") or p.get("folder") or "downloads"))

    if _is_protected(folder):
        return f"Ação bloqueada: '{folder}' é uma pasta protegida do sistema."

    if folder.drive and folder.drive.upper() != "C:" and not perms_mod.is_allowed("outros_drives"):
        return "A permissão 'Outros discos (G:, D:, pendrives)' está desativada na Central Moderna."

    if action == "organize":
        if not perms_mod.is_allowed("arquivos_write"):
            return "Gravação de arquivos bloqueada na Central Moderna (ajuste 'Nível de acesso a arquivos')."
    else:
        if not perms_mod.is_allowed("arquivos_read"):
            return "Leitura de arquivos bloqueada na Central Moderna."

    if not folder.is_dir():
        return f"Pasta não encontrada: {folder}"

    files = [it for it in folder.iterdir() if it.is_file() and not it.name.startswith(".")]
    if not files:
        return f"Nenhum arquivo solto para organizar em {folder}."

    counts: dict[str, int] = {}
    moved = 0
    for f in files:
        cat = _category_for(f.suffix)
        counts[cat] = counts.get(cat, 0) + 1
        if action == "organize":
            target_dir = folder / cat
            target_dir.mkdir(parents=True, exist_ok=True)
            dest = _unique_dest(target_dir / f.name)
            shutil.move(str(f), str(dest))
            moved += 1

    summary = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
    if action == "organize":
        return f"Organizei {moved} arquivo(s) em {folder} ({summary})."
    return f"Preview de organização em {folder} ({len(files)} arquivo(s)): {summary}. Peça 'organizar' para mover."
