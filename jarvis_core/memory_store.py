"""
100% original local memory store + hierarchical multi-vault 3D Orbital / Neural
graph builder compatible with web/assets/obsidian_graph3d.js.
MIT License.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg

_lock = threading.Lock()
MEMORY_JSON = cfg.DATA_DIR / "memory.json"

_MAX_DEPTH = 5
_SKIP_DIRS: set[str] = {
    ".git",
    ".obsidian",
    ".trash",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".cache",
    "target",
}

_ALLOWED_EXTS: set[str] = {
    # Notes & docs
    ".md", ".txt", ".canvas", ".base",
    # CAD / 3D
    ".step", ".stp", ".stl", ".dxf", ".dwg", ".sc", ".obj",
    ".fcstd", ".sldprt", ".sldasm", ".catpart", ".catproduct",
    # Office / Data
    ".xlsx", ".xls", ".csv", ".docx", ".doc", ".pptx", ".json",
    # Media / PDF / Code
    ".pdf", ".png", ".jpg", ".jpeg", ".webp",
    ".py", ".js", ".ts", ".html", ".css", ".rs",
}

_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)")
_INLINE_TAG_RE = re.compile(r"(?<![\w&/])#([A-Za-zÀ-ÿ_][\wÀ-ÿ/\-]{1,36})")
_HEX_COLOR_RE = re.compile(r"^[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?(?:[0-9a-fA-F]{2})?$")
_FM_TAGS_INLINE_RE = re.compile(r"^tags\s*:\s*\[([^\]]*)\]", re.MULTILINE | re.IGNORECASE)
_FM_TAGS_BLOCK_RE = re.compile(r"^tags\s*:\s*\n((?:\s*-\s*[^\n]+\n?)+)", re.MULTILINE | re.IGNORECASE)

_SEED_NOTES: list[tuple[str, str, str]] = [
    ("JARVIS_Core.md", "Sistema", "Núcleo autoral MIT v3.4.0 — autonomia de hardware, 3 cérebros e barra ao vivo. [[Autonomia_Hardware]] [[Brain_Modes_3]]"),
    ("Autonomia_Hardware.md", "IA", "Detecta GPU/VRAM e RAM para recomendar Nuvem Gratuita (Gemini) ou Ollama local. [[JARVIS_Core]]"),
    ("Modo_Tactical_Clean.md", "HUD", "Layout limpo com barra lateral de ícones, 9 malhas espaciais e 9 avatares. [[Memoria_Orbital_Neural]]"),
    ("Memoria_Orbital_Neural.md", "Memória", "Grafo 3D WebGL alternável entre modo Orbital e Neural, alimentado por notas locais e Vaults Obsidian. [[JARVIS_Core]] [[SolidCraft_CAD]]"),
    ("Brain_Modes_3.md", "Cérebros", "1) JARVIS Plugins Direto · 2) Antigravity Só CAD · 3) Antigravity Total Híbrido. [[SolidCraft_CAD]]"),
    ("SolidCraft_CAD.md", "Engenharia", "Integração ao vivo por etapas (`// @etapa`), checagem B-Rep e ocultação de esboços. [[Brain_Modes_3]]"),
]


def _norm_path_key(p: Path) -> str:
    try:
        return str(p.resolve()).replace("\\", "/").rstrip("/").lower()
    except Exception:
        return str(p).replace("\\", "/").rstrip("/").lower()


def _active_notes_dir() -> Path:
    app_cfg = cfg.load_config()
    raw = str(app_cfg.get("notes_dir") or "").strip()
    if raw:
        cand = Path(raw).expanduser()
        try:
            cand.mkdir(parents=True, exist_ok=True)
            if cand.is_dir():
                return cand
        except Exception:
            pass
    return cfg.NOTES_DIR


def _ensure_seed_notes(notes_dir: Path | None = None) -> None:
    nd = notes_dir or cfg.NOTES_DIR
    try:
        nd.mkdir(parents=True, exist_ok=True)
        if any(nd.rglob("*.md")):
            return
        for fn, tag, body in _SEED_NOTES:
            p = nd / fn
            p.write_text(f"# {fn[:-3].replace('_', ' ')}\n\ntags: [{tag}]\n\n{body}\n", encoding="utf-8")
    except Exception:
        pass


def list_available_vaults() -> list[dict[str, Any]]:
    """Returns deduplicated list of selectable vaults for the 3D graph."""
    app_cfg = cfg.load_config()
    vaults: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(vid: str, name: str, path: Path, kind: str, is_primary: bool) -> None:
        key = _norm_path_key(path)
        if key in seen:
            return
        seen.add(key)
        vaults.append({
            "id": vid,
            "name": (name or path.name or "Vault").strip(),
            "path": str(path),
            "kind": kind,
            "is_primary": is_primary,
        })

    primary_raw = str(app_cfg.get("notes_dir") or "").strip()
    primary_added = False
    if primary_raw:
        pp = Path(primary_raw).expanduser()
        if pp.is_dir():
            _add("primary", pp.name or "Notas Principal", pp, "obsidian", True)
            primary_added = True

    _ensure_seed_notes(cfg.NOTES_DIR)
    _add("local", "Memória Local", cfg.NOTES_DIR, "local", not primary_added)

    for idx, entry in enumerate(app_cfg.get("obsidian_vaults") or []):
        vp = Path(str(entry.get("path") if isinstance(entry, dict) else entry)).expanduser()
        if not vp.is_dir():
            continue
        vname = str(entry.get("name") if isinstance(entry, dict) else vp.name).strip() or vp.name
        _add(f"vault_{idx}", vname, vp, "obsidian", False)

    gem_raw = str(app_cfg.get("gemini_memory_dir") or "").strip()
    if gem_raw:
        gp = Path(gem_raw).expanduser()
        if gp.is_dir():
            _add("gemini", f"Memória Gemini ({gp.name})", gp, "gemini", False)

    return vaults


def _resolve_vault(vault_id: str, vaults: list[dict[str, Any]]) -> dict[str, Any]:
    if not vaults:
        _ensure_seed_notes(cfg.NOTES_DIR)
        return {"id": "local", "name": "Memória Local", "path": str(cfg.NOTES_DIR), "kind": "local", "is_primary": True}
    target = str(vault_id or "").strip()
    if target:
        low = target.lower()
        norm_t = target.replace("\\", "/").rstrip("/").lower()
        for v in vaults:
            if v["id"].lower() == low or v["name"].lower() == low:
                return v
            if v["path"].replace("\\", "/").rstrip("/").lower() == norm_t:
                return v
    for v in vaults:
        if v.get("is_primary"):
            return v
    return vaults[0]


def _extract_tags(text: str) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()

    def _push(raw: str) -> None:
        t = raw.strip().lstrip("#").strip(".,;:()[]{}\"'`").lower()
        if not t or len(t) < 2 or len(t) > 32:
            return
        if _HEX_COLOR_RE.match(t) and len(t) in (3, 6, 8):
            return
        if t not in seen:
            seen.add(t)
            tags.append(t)

    # Frontmatter tags (first 1200 chars)
    head = text[:1200]
    m_in = _FM_TAGS_INLINE_RE.search(head)
    if m_in:
        for part in m_in.group(1).split(","):
            _push(part)
    m_blk = _FM_TAGS_BLOCK_RE.search(head)
    if m_blk:
        for line in m_blk.group(1).splitlines():
            clean = line.strip().lstrip("-").strip()
            if clean:
                _push(clean)

    # Inline #tags (skip markdown headings lines)
    for m in _INLINE_TAG_RE.finditer(text):
        _push(m.group(1))
        if len(tags) >= 8:
            break
    return tags


def load_memory() -> dict[str, Any]:
    with _lock:
        if MEMORY_JSON.is_file():
            try:
                raw = json.loads(MEMORY_JSON.read_text(encoding="utf-8"))
                return raw if isinstance(raw, dict) else {}
            except Exception:
                pass
    return {"identity": {}, "projects": {}, "preferences": {}}


def remember(key: str, value: str, category: str = "projects") -> None:
    mem = load_memory()
    cat = mem.setdefault(category, {})
    cat[str(key)] = {"value": str(value), "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    with _lock:
        cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = MEMORY_JSON.with_suffix(".tmp")
        tmp.write_text(json.dumps(mem, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(MEMORY_JSON)


def add_note(title: str, content: str, folder: str = "", vault_id: str = "") -> dict[str, Any]:
    if vault_id:
        vaults = list_available_vaults()
        chosen = _resolve_vault(vault_id, vaults)
        nd = Path(chosen["path"])
    else:
        nd = _active_notes_dir()
    if _norm_path_key(nd) == _norm_path_key(cfg.NOTES_DIR):
        _ensure_seed_notes(nd)
    slug = re.sub(r"[^a-zA-Z0-9_\-]+", "_", (title or "nota").strip()).strip("_") or f"nota_{int(time.time())}"
    target_dir = (nd / folder) if folder else nd
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{slug}.md"
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = f"# {title.strip() or slug}\n\nAtualizado em: {stamp}\n\n{(content or '').strip()}\n"
    path.write_text(text, encoding="utf-8")
    return {"ok": True, "path": str(path), "name": path.name, "vault": str(nd)}


def build_memory_graph(max_nodes: int = 800, vault_id: str = "") -> dict[str, Any]:
    """
    Builds a rich hierarchical Orbital/Neural 3D graph from the selected Vault
    with solar_nodes (sun/planet/moon), solar_edges, wikilink edges, tag_edges,
    plus backward-compatible flat nodes/links arrays.
    """
    max_nodes = max(50, min(2000, int(max_nodes or 800)))
    vaults = list_available_vaults()
    active_vault = _resolve_vault(vault_id, vaults)
    root = Path(active_vault["path"])
    vault_name = active_vault["name"]

    if not root.is_dir():
        root = cfg.NOTES_DIR
        _ensure_seed_notes(root)

    # Traverse filesystem cleanly up to depth _MAX_DEPTH
    dirs_found: list[tuple[int, str, Path, str]] = []  # (depth, rel_posix, path, parent_rel_posix)
    files_found: list[tuple[int, str, Path, str]] = []  # (depth, rel_posix, path, parent_rel_posix)

    try:
        for dirpath, dirnames, filenames in os.walk(root):
            cur = Path(dirpath)
            try:
                rel_dir = cur.relative_to(root)
            except ValueError:
                dirnames[:] = []
                continue

            depth_dir = len(rel_dir.parts)
            # Filter out hidden / noisy directories in-place
            dirnames[:] = sorted(
                d for d in dirnames
                if not d.startswith(".") and d.lower() not in _SKIP_DIRS
            )
            if depth_dir >= _MAX_DEPTH:
                dirnames[:] = []

            parent_rel = "" if depth_dir == 0 else rel_dir.as_posix()
            if depth_dir > 0:
                anc = "" if depth_dir == 1 else rel_dir.parent.as_posix()
                dirs_found.append((depth_dir, parent_rel, cur, anc))

            for fn in sorted(filenames):
                if fn.startswith("."):
                    continue
                fp = cur / fn
                ext = fp.suffix.lower()
                if ext not in _ALLOWED_EXTS:
                    continue
                rel_f = (rel_dir / fn).as_posix() if depth_dir > 0 else fn
                files_found.append((depth_dir + 1, rel_f, fp, parent_rel))
                if len(files_found) >= max_nodes * 2:
                    break
    except Exception:
        pass

    # Cap planets generously so folders always appear before files saturate budget
    max_folders = max(25, int(max_nodes * 0.45))
    dirs_kept = sorted(dirs_found, key=lambda x: (x[0], x[1].lower()))[:max_folders]
    kept_dir_ids: dict[str, str] = {"": "sun::root"}
    for _depth, rel_d, _p, _anc in dirs_kept:
        kept_dir_ids[rel_d] = f"dir::{rel_d}"

    # Precompute folder counts across kept subtree
    folder_file_counts: dict[str, int] = {"sun::root": 0}
    folder_sub_counts: dict[str, int] = {"sun::root": 0}
    for _d, rel_d, _p, anc in dirs_kept:
        nid = kept_dir_ids[rel_d]
        folder_file_counts[nid] = 0
        folder_sub_counts[nid] = 0
        pid = kept_dir_ids.get(anc, "sun::root")
        folder_sub_counts[pid] = folder_sub_counts.get(pid, 0) + 1

    # Prioritize markdown & shallow files when applying node budget
    files_budget = max(10, max_nodes - 1 - len(dirs_kept))
    files_sorted = sorted(
        files_found,
        key=lambda x: (0 if x[2].suffix.lower() == ".md" else 1, x[0], x[1].lower()),
    )[:files_budget]

    # Build solar_nodes & solar_edges
    sun_node: dict[str, Any] = {
        "id": "sun::root",
        "label": vault_name,
        "kind": "sun",
        "parent_id": None,
        "depth": 0,
        "cluster": vault_name,
        "path": str(root),
        "folder": "",
        "file_count": 0,
        "folder_count": 0,
        "tags": [],
        "excerpt": f"Vault ativo: {root}",
        "in_degree": 0,
        "out_degree": 0,
    }
    solar_nodes: list[dict[str, Any]] = [sun_node]
    solar_edges: list[dict[str, str]] = []
    node_by_id: dict[str, dict[str, Any]] = {"sun::root": sun_node}

    for depth, rel_d, dp, anc in dirs_kept:
        nid = kept_dir_ids[rel_d]
        pid = kept_dir_ids.get(anc, "sun::root")
        cluster = rel_d.split("/", 1)[0]
        pnode: dict[str, Any] = {
            "id": nid,
            "label": dp.name,
            "kind": "planet",
            "parent_id": pid,
            "depth": depth,
            "cluster": cluster,
            "path": str(dp),
            "folder": rel_d,
            "file_count": 0,
            "folder_count": 0,
            "tags": [],
            "excerpt": f"Pasta: {rel_d}",
            "in_degree": 0,
            "out_degree": 0,
        }
        solar_nodes.append(pnode)
        node_by_id[nid] = pnode
        solar_edges.append({"source": pid, "target": nid})

    # File nodes + index for wikilinks and tags
    stem_lookup: dict[str, str] = {}
    rel_lookup: dict[str, str] = {}
    md_contents: dict[str, str] = {}
    tag_buckets: dict[str, list[str]] = {}

    for depth, rel_f, fp, parent_rel in files_sorted:
        nid = f"file::{rel_f}"
        # Attach to nearest kept ancestor folder (or Sun if parent exceeded folder cap)
        anc = parent_rel
        while anc and anc not in kept_dir_ids:
            anc = anc.rsplit("/", 1)[0] if "/" in anc else ""
        pid = kept_dir_ids.get(anc, "sun::root")
        ext = fp.suffix.lower()
        cluster = rel_f.split("/", 1)[0] if "/" in rel_f else vault_name

        # Increment file_count up ancestor chain
        cur_p = pid
        while cur_p:
            folder_file_counts[cur_p] = folder_file_counts.get(cur_p, 0) + 1
            cur_p = str(node_by_id.get(cur_p, {}).get("parent_id") or "")

        tags: list[str] = []
        excerpt = f"Arquivo {ext.upper().lstrip('.') or 'FILE'} em {parent_rel or vault_name}"
        if ext in (".md", ".txt"):
            try:
                raw_txt = fp.read_text(encoding="utf-8", errors="replace")[:8192]
            except Exception:
                raw_txt = ""
            if raw_txt:
                excerpt = raw_txt.strip()[:260]
                if ext == ".md":
                    md_contents[nid] = raw_txt
                    tags = _extract_tags(raw_txt)
                    for tg in tags:
                        tag_buckets.setdefault(tg, []).append(nid)

        mnode: dict[str, Any] = {
            "id": nid,
            "label": fp.stem.replace("_", " "),
            "kind": "moon",
            "parent_id": pid,
            "depth": depth,
            "cluster": cluster,
            "path": str(fp),
            "folder": parent_rel or vault_name,
            "ext": ext,
            "is_external_file": ext != ".md",
            "tags": tags,
            "excerpt": excerpt,
            "in_degree": 0,
            "out_degree": 0,
        }
        solar_nodes.append(mnode)
        node_by_id[nid] = mnode
        solar_edges.append({"source": pid, "target": nid})

        stem_lookup.setdefault(fp.stem.lower(), nid)
        rel_lookup[rel_f.lower()] = nid
        if ext == ".md":
            rel_lookup[rel_f[:-3].lower()] = nid

    # Write final counts back into sun & planets
    for sn in solar_nodes:
        if sn["kind"] in ("sun", "planet"):
            sn["file_count"] = int(folder_file_counts.get(sn["id"], 0))
            sn["folder_count"] = int(folder_sub_counts.get(sn["id"], 0))

    # Extract [[wikilinks]]
    edges: list[dict[str, str]] = []
    wl_seen: set[tuple[str, str]] = set()
    for src_id, txt in md_contents.items():
        for m in _WIKILINK_RE.finditer(txt):
            tgt_raw = m.group(1).strip().replace("\\", "/").lower()
            if not tgt_raw:
                continue
            tgt_id = rel_lookup.get(tgt_raw) or stem_lookup.get(tgt_raw.rsplit("/", 1)[-1])
            if tgt_id and tgt_id != src_id:
                pair = (src_id, tgt_id) if src_id < tgt_id else (tgt_id, src_id)
                if pair not in wl_seen:
                    wl_seen.add(pair)
                    edges.append({"source": src_id, "target": tgt_id})
                    node_by_id[src_id]["out_degree"] += 1
                    node_by_id[tgt_id]["in_degree"] += 1

    # Extract bounded shared #tag edges (chain up to 12 nodes per tag)
    tag_edges: list[dict[str, str]] = []
    tg_seen: set[tuple[str, str, str]] = set()
    for tg, members in tag_buckets.items():
        if len(members) < 2:
            continue
        capped = members[:12]
        for i in range(len(capped) - 1):
            a, b = capped[i], capped[i + 1]
            key = (a, b, tg) if a < b else (b, a, tg)
            if key not in tg_seen:
                tg_seen.add(key)
                tag_edges.append({"source": a, "target": b, "tag": tg})

    # Backward-compatible flat nodes/links payload
    group_map: dict[str, int] = {}
    flat_nodes: list[dict[str, Any]] = []
    for sn in solar_nodes:
        grp = group_map.setdefault(sn["cluster"], len(group_map) + 1)
        flat_nodes.append({
            "id": sn["id"],
            "label": sn["label"],
            "title": sn["label"],
            "path": sn["path"],
            "group": grp,
            "vault": vault_name,
            "folder": sn["folder"] or vault_name,
            "is_hub": sn["kind"] == "sun",
            "excerpt": sn["excerpt"],
            "size": 10 if sn["kind"] == "sun" else (7 if sn["kind"] == "planet" else 4),
        })
    flat_links = [{"source": e["source"], "target": e["target"], "weight": 1} for e in solar_edges]
    flat_links.extend({"source": e["source"], "target": e["target"], "weight": 2} for e in edges)

    return {
        "ok": True,
        "notes_dir": str(root),
        "active_vault": active_vault,
        "vaults": vaults,
        "solar_nodes": solar_nodes,
        "solar_edges": solar_edges,
        "edges": edges,
        "tag_edges": tag_edges,
        "nodes": flat_nodes,
        "links": flat_links,
        "stats": {
            "total_nodes": len(solar_nodes),
            "total_links": len(solar_edges) + len(edges) + len(tag_edges),
            "folder_count": len(dirs_kept),
            "file_count": len(files_sorted),
            "wikilink_count": len(edges),
            "tag_count": len(tag_edges),
            "vault_count": len(vaults),
        },
    }
