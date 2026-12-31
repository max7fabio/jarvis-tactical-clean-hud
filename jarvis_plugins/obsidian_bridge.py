r"""
Obsidian Bridge Plugin (#56) — Integração Nativa de Vaults Markdown ao JARVIS v3.0
- Suporta múltiplos Vaults configuráveis via config/obsidian_vaults.json
  (ex.: "cerebro_geral" read_write e "projeto_forever" read_only por padrão).
- Respeita permissões granulares de brs_automation_guard.py na escrita.
- Zero dependências externas (apenas Python stdlib: json, pathlib, re, datetime).
- Guarda estrita contra path traversal, letras de drive, escapes via symlink e acesso a .obsidian/.git.
"""
from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis_core import config as _jcfg  # noqa: E402

_THIS_DIR = Path(__file__).resolve().parent
_APP_ROOT_DIR = _THIS_DIR.parent
_ENV_OBS_CFG = os.environ.get("JARVIS_OBSIDIAN_CONFIG", "").strip()
_CONFIG_CANDIDATES = [
    *( [Path(_ENV_OBS_CFG)] if _ENV_OBS_CFG else [] ),
    _jcfg.CONFIG_DIR / "obsidian_vaults.json",
    _APP_ROOT_DIR / "config" / "obsidian_vaults.json",
    _jcfg.CONFIG_DIR / "obsidian_vaults.json.example",
]

_IGNORED_DIRS = {".obsidian", ".git", ".trash", "__pycache__", "node_modules"}
_SUPPORTED_EXTS = (".md", ".base", ".canvas")
_OBSIDIAN_SKILL_IDS = (
    "obsidian-markdown",
    "obsidian-bases",
    "json-canvas",
    "obsidian-cli",
    "obsidian-headless",
    "defuddle",
    "knap",
)
_env_ecc_skills = os.environ.get("JARVIS_ECC_SKILLS_DIR", "").strip()
_ECC_SKILLS_DIR = (
    Path(_env_ecc_skills)
    if _env_ecc_skills
    else (
        Path(r"G:\Ollama Local\ECC_Curated\skills")
        if Path(r"G:\Ollama Local\ECC_Curated\skills").is_dir()
        else _jcfg.USER_DATA_DIR / "skills"
    )
)
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#([^\]|]+))?(?:\|([^\]]+))?\]\]")
_TAG_RE = re.compile(r"(?<![A-Za-z0-9_/#])#([A-Za-zÀ-ÿ0-9_/-]{1,48})")
_FM_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)

PLUGIN = {
    "name": "obsidian_bridge",
    "brief": (
        "Integração nativa com Vaults do Obsidian (Cérebro Geral read/write e Projeto Forever read-only): "
        "lista vaults, árvore de notas, lê Markdown/frontmatter, busca texto/tags, gera grafo de [[wikilinks]] e salva notas com guarda BRS."
    ),
    "tier": "core",
    "description": (
        "Consulta e gerencia múltiplos Vaults locais do Obsidian (.md) respeitando modo somente-leitura "
        "(ex.: Projeto Forever) e permissões granulares da Central BRS. Ações: list_vaults, tree, read_note, search, graph e write_note."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "list_vaults", "tree", "read_note", "search", "graph", "write_note",
                    "daily_note", "create_canvas", "create_base", "list_skills", "log_learning",
                ],
                "description": "Ação: list_vaults, tree, read_note, search, graph, write_note, daily_note, create_canvas, create_base, list_skills ou log_learning.",
            },
            "vault_id": {
                "type": "STRING",
                "description": "ID do Vault (ex: 'cerebro_geral' ou 'projeto_forever'). Se omitido, usa o Vault padrão.",
            },
            "rel_path": {
                "type": "STRING",
                "description": "Caminho relativo da nota ou subpasta dentro do Vault (ex: '00 - Índice/Home.md').",
            },
            "query": {
                "type": "STRING",
                "description": "Texto ou #tag para buscar no Vault (para action=search).",
            },
            "content": {
                "type": "STRING",
                "description": "Conteúdo Markdown a gravar ou acrescentar (para action=write_note).",
            },
            "mode": {
                "type": "STRING",
                "enum": ["append", "overwrite", "create"],
                "description": "Modo de escrita: append (padrão seguro), create ou overwrite (exige confirm_overwrite=true).",
            },
            "confirm_overwrite": {
                "type": "BOOLEAN",
                "description": "Confirmação explícita obrigatória para sobrescrever nota existente.",
            },
            "depth": {
                "type": "INTEGER",
                "description": "Profundidade máxima da árvore de pastas (padrão 3).",
            },
            "limit": {
                "type": "INTEGER",
                "description": "Limite de resultados na busca (padrão 20).",
            },
            "max_nodes": {
                "type": "INTEGER",
                "description": "Limite de nós no grafo de wikilinks (padrão 250).",
            },
            "topic": {
                "type": "STRING",
                "description": "Tópico do aprendizado automático (ex: 'solidcraft', 'cad', 'geral').",
            },
            "title": {
                "type": "STRING",
                "description": "Título curto da lição aprendida (para action=log_learning).",
            },
            "tags": {
                "type": "STRING",
                "description": "Tags separadas por vírgula (ex: 'cad,solidcraft,anti-clash').",
            },
        },
        "required": ["action"],
    },
}


# ── PERMISSÕES BRS ──────────────────────────────────────────────────────────
def _get_brs_file_permission() -> str:
    try:
        from jarvis_plugins import brs_automation_guard as bguard
        perms = bguard.load_permissions()
        return str(perms.get("arquivos") or "ler_gravar")
    except Exception:
        return "ler_gravar"


# ── CONFIGURAÇÃO DE VAULTS ──────────────────────────────────────────────────
def _find_config_path() -> Path | None:
    for cand in _CONFIG_CANDIDATES:
        if cand.is_file():
            return cand
    return None


def load_vaults_config() -> list[dict[str, Any]]:
    cfg_path = _find_config_path()
    vaults: list[dict[str, Any]] = []
    if cfg_path:
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            items = raw.get("vaults") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                vid = str(item.get("id") or "").strip()
                vpath = str(item.get("path") or "").strip()
                if not vid or not vpath:
                    continue
                vaults.append({
                    "id": vid,
                    "name": str(item.get("name") or vid).strip(),
                    "path": vpath,
                    "read_only": bool(item.get("read_only", True)),
                    "default": bool(item.get("default", False)),
                })
        except Exception:
            vaults = []

    if not vaults:
        _local_notes = _jcfg.DATA_DIR / "notes"
        _cg_path = Path(r"G:\Ollama Local\Obsidian_Vaults\Cerebro_Geral")
        _pf_path = Path(r"G:\Ollama Local\Obsidian_Vaults\Projeto_Forever")
        vaults = [
            {
                "id": "cerebro_geral",
                "name": "Cérebro Geral",
                "path": str(_cg_path if _cg_path.is_dir() else _local_notes),
                "read_only": False,
                "default": True,
            },
            {
                "id": "projeto_forever",
                "name": "Projeto Forever",
                "path": str(_pf_path if _pf_path.is_dir() else _local_notes),
                "read_only": True,
                "default": False,
            },
        ]
    return vaults


def _get_vault(vault_id: str | None) -> tuple[dict[str, Any] | None, str | None]:
    vaults = load_vaults_config()
    if not vaults:
        return None, "Nenhum Vault configurado."
    wanted = (vault_id or "").strip()
    if not wanted:
        for v in vaults:
            if v.get("default"):
                return v, None
        return vaults[0], None
    for v in vaults:
        if v["id"].lower() == wanted.lower():
            return v, None
    return None, f"Vault '{wanted}' não encontrado na configuração."


# ── GUARDA DE CAMINHO (ANTI PATH-TRAVERSAL / ANTI-SYMLINK ESCAPE) ──────────
def _resolve_vault_path(vault: dict[str, Any], rel_path: str, allow_root: bool = False) -> tuple[Path | None, str | None]:
    root = Path(vault["path"]).resolve()
    raw = (rel_path or "").replace("\\", "/").strip()

    if not raw:
        if allow_root:
            return root, None
        return None, "Caminho relativo obrigatório."

    if "\x00" in raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return None, "Caminho absoluto ou inválido bloqueado."

    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None, "Path traversal ('..') bloqueado por segurança."
    if any(p.lower() in _IGNORED_DIRS for p in parts):
        return None, "Acesso a diretórios internos do Vault (.obsidian/.git/.trash) bloqueado."

    target = (root / Path(*parts)).resolve() if parts else root
    try:
        target.relative_to(root)
    except ValueError:
        return None, "Caminho fora da raiz do Vault bloqueado."
    return target, None


def _to_rel_posix(root: Path, fp: Path) -> str:
    return fp.resolve().relative_to(root).as_posix()


def _iter_vault_files(root: Path, exts: tuple[str, ...] = _SUPPORTED_EXTS, limit: int = 2000) -> list[Path]:
    if not root.is_dir():
        return []
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in _IGNORED_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            if fn.lower().endswith(exts):
                fp = Path(dirpath) / fn
                try:
                    fp.resolve().relative_to(root)
                except ValueError:
                    continue
                out.append(fp)
                if len(out) >= limit:
                    return out
    return out


def _iter_md_files(root: Path, limit: int = 2000) -> list[Path]:
    return _iter_vault_files(root, exts=(".md",), limit=limit)


# ── PARSER MARKDOWN / YAML FRONTMATTER / [[WIKILINKS]] ─────────────────────
def _parse_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    m = _FM_RE.match(raw_text)
    if not m:
        return {}, raw_text
    fm_block = m.group(1)
    body = raw_text[m.end():]
    data: dict[str, Any] = {}
    cur_list_key: str | None = None

    for line in fm_block.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("- ") and cur_list_key:
            val = s[2:].strip().strip('"').strip("'")
            if isinstance(data.get(cur_list_key), list):
                data[cur_list_key].append(val)
            continue
        if ":" in s:
            k, v = s.split(":", 1)
            key = k.strip()
            val = v.strip()
            if not val:
                data[key] = []
                cur_list_key = key
            elif val.startswith("[") and val.endswith("]"):
                inner = val[1:-1].strip()
                items = [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip()]
                data[key] = items
                cur_list_key = None
            else:
                low = val.lower()
                if low == "true":
                    data[key] = True
                elif low == "false":
                    data[key] = False
                else:
                    data[key] = val.strip('"').strip("'")
                cur_list_key = None
    return data, body


def _extract_links(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    # Strip fenced code blocks to avoid false wikilink matches
    cleaned = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    for m in _WIKILINK_RE.finditer(cleaned):
        tgt = (m.group(1) or "").strip().replace("\\", "/")
        if tgt and tgt.lower() not in seen:
            seen.add(tgt.lower())
            out.append(tgt)
    return out


def _extract_tags(frontmatter: dict[str, Any], body: str) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    fm_tags = frontmatter.get("tags") or frontmatter.get("tag")
    if isinstance(fm_tags, str):
        fm_tags = [x.strip() for x in re.split(r"[,\s]+", fm_tags) if x.strip()]
    if isinstance(fm_tags, list):
        for t in fm_tags:
            tt = str(t).lstrip("#").strip()
            if tt and tt.lower() not in seen:
                seen.add(tt.lower())
                tags.append(tt)
    cleaned = re.sub(r"```.*?```", "", body, flags=re.DOTALL)
    cleaned = re.sub(r"`[^`\n]+`", "", cleaned)
    for m in _TAG_RE.finditer(cleaned):
        tt = m.group(1).strip()
        if tt and not tt.isdigit() and tt.lower() not in seen:
            seen.add(tt.lower())
            tags.append(tt)
    return tags


def _build_note_index(root: Path, max_files: int = 1000) -> tuple[dict[str, str], dict[str, str], list[Path]]:
    files = _iter_md_files(root, limit=max_files)
    by_rel_lower: dict[str, str] = {}
    by_stem_lower: dict[str, str] = {}
    for fp in files:
        rel = _to_rel_posix(root, fp)
        rel_no_ext = rel[:-3] if rel.lower().endswith(".md") else rel
        by_rel_lower[rel.lower()] = rel
        by_rel_lower[rel_no_ext.lower()] = rel
        by_stem_lower.setdefault(fp.stem.lower(), rel)
    return by_rel_lower, by_stem_lower, files


def _resolve_wikilink(target: str, by_rel_lower: dict[str, str], by_stem_lower: dict[str, str]) -> str | None:
    t = target.strip().replace("\\", "/").lstrip("/")
    if not t:
        return None
    low = t.lower()
    if low in by_rel_lower:
        return by_rel_lower[low]
    if f"{low}.md" in by_rel_lower:
        return by_rel_lower[f"{low}.md"]
    stem = Path(t).stem.lower()
    if stem in by_stem_lower:
        return by_stem_lower[stem]
    return None


# ── 6 FUNÇÕES PÚBLICAS (USADAS PELO PLUGIN E PELO server.py) ────────────────
def _is_blocked_vault_root(p: Path) -> bool:
    rp = p.resolve()
    if rp.parent == rp:
        return True
    low = str(rp).lower()
    blocked_prefixes = (
        r"c:\windows",
        r"c:\program files",
        r"c:\program files (x86)",
        r"c:\programdata",
        r".\config",
    )
    return any(low == bp or low.startswith(bp + "\\") for bp in blocked_prefixes)


def _writable_config_path() -> Path:
    for cand in _CONFIG_CANDIDATES:
        if cand.name == "obsidian_vaults.json" and cand.parent.is_dir():
            return cand
    target = _jcfg.CONFIG_DIR / "obsidian_vaults.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def obsidian_save_vault(
    vault_id: str = "",
    name: str = "",
    path: str = "",
    read_only: bool = True,
    default: bool = False,
    create_if_missing: bool = False,
) -> dict[str, Any]:
    raw_name = (name or "").strip()
    raw_path = (path or "").strip().strip('"').strip("'")
    if not raw_name or not raw_path:
        return {"ok": False, "status": 400, "error": "Informe o Nome e a Pasta do Vault no computador."}

    vid = (vault_id or "").strip().lower()
    if not vid:
        vid = re.sub(r"[^a-z0-9_-]+", "_", raw_name.lower()).strip("_")
    if not re.match(r"^[a-z0-9][a-z0-9_-]{0,47}$", vid):
        return {"ok": False, "status": 400, "error": "ID de Vault inválido (use letras, números, '_' ou '-')."}

    target = Path(raw_path).expanduser()
    if not target.is_absolute():
        return {"ok": False, "status": 400, "error": "Informe um caminho completo (ex.: C:\\Users\\...\\MeuVault ou G:\\...)."}
    try:
        resolved = target.resolve()
    except Exception:
        return {"ok": False, "status": 400, "error": "Caminho inválido."}

    if _is_blocked_vault_root(resolved):
        return {"ok": False, "status": 403, "error": f"Por segurança, não é permitido usar '{resolved}' como Vault."}

    if not resolved.exists():
        if create_if_missing:
            try:
                resolved.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                return {"ok": False, "status": 400, "error": f"Não foi possível criar a pasta: {exc}"}
        else:
            return {"ok": False, "status": 404, "error": f"Pasta não encontrada: {resolved}. Marque 'Criar pasta se não existir' se for um Vault novo."}
    elif not resolved.is_dir():
        return {"ok": False, "status": 400, "error": "O caminho informado não é uma pasta."}

    vaults = load_vaults_config()
    entry = {
        "id": vid,
        "name": raw_name,
        "path": str(resolved),
        "read_only": bool(read_only),
        "default": bool(default),
    }
    if default:
        for v in vaults:
            v["default"] = False

    replaced = False
    for i, v in enumerate(vaults):
        if v["id"].lower() == vid:
            vaults[i] = entry
            replaced = True
            break
    if not replaced:
        vaults.append(entry)

    cfg_path = _writable_config_path()
    cfg_path.write_text(json.dumps({"vaults": vaults}, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "ok": True,
        "status": 200,
        "vault": entry,
        "vaults": obsidian_list_vaults().get("vaults", []),
        "message": f"Vault '{raw_name}' conectado com sucesso ({'somente-leitura' if read_only else 'leitura/escrita'}).",
    }


def obsidian_list_vaults() -> dict[str, Any]:
    vaults = load_vaults_config()
    file_perm = _get_brs_file_permission()
    out: list[dict[str, Any]] = []
    for v in vaults:
        root = Path(v["path"]).resolve()
        exists = root.is_dir()
        note_count = len(_iter_md_files(root, limit=2000)) if exists else 0
        out.append({
            "id": v["id"],
            "name": v["name"],
            "path": v["path"],
            "read_only": bool(v["read_only"]),
            "mode": "read_only" if v["read_only"] else "read_write",
            "default": bool(v["default"]),
            "exists": exists,
            "note_count": note_count,
        })
    return {
        "ok": True,
        "status": 200,
        "vaults": out,
        "brs_file_permission": file_perm,
        "config_source": str(_find_config_path() or "defaults"),
    }


def obsidian_tree(vault_id: str | None = None, subpath: str = "", depth: int = 3) -> dict[str, Any]:
    vault, err = _get_vault(vault_id)
    if err or not vault:
        return {"ok": False, "status": 404, "error": err or "Vault inválido"}

    root = Path(vault["path"]).resolve()
    target, perr = _resolve_vault_path(vault, subpath, allow_root=True)
    if perr or not target:
        return {"ok": False, "status": 403, "error": perr or "Caminho inválido"}
    if not target.is_dir():
        return {"ok": False, "status": 404, "error": f"Diretório não encontrado no Vault: {subpath or '/'}"}

    max_d = max(1, min(int(depth or 3), 8))

    def _walk(cur: Path, level: int) -> list[dict[str, Any]]:
        if level > max_d:
            return []
        entries: list[dict[str, Any]] = []
        try:
            children = sorted(cur.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        except Exception:
            return []
        for ch in children:
            if ch.name.lower() in _IGNORED_DIRS or ch.name.startswith("."):
                continue
            try:
                ch.resolve().relative_to(root)
            except ValueError:
                continue
            rel = _to_rel_posix(root, ch)
            if ch.is_dir():
                entries.append({
                    "type": "folder",
                    "name": ch.name,
                    "path": rel,
                    "children": _walk(ch, level + 1) if level < max_d else [],
                })
            elif ch.suffix.lower() in _SUPPORTED_EXTS:
                ext = ch.suffix.lower()
                kind = "base" if ext == ".base" else ("canvas" if ext == ".canvas" else "note")
                entries.append({
                    "type": kind,
                    "ext": ext,
                    "name": ch.name,
                    "title": ch.stem,
                    "path": rel,
                })
        return entries

    return {
        "ok": True,
        "status": 200,
        "vault": {
            "id": vault["id"],
            "name": vault["name"],
            "read_only": bool(vault["read_only"]),
            "mode": "read_only" if vault["read_only"] else "read_write",
        },
        "subpath": subpath,
        "depth": max_d,
        "tree": _walk(target, 1),
    }


def obsidian_read_note(vault_id: str | None = None, rel_path: str = "") -> dict[str, Any]:
    vault, err = _get_vault(vault_id)
    if err or not vault:
        return {"ok": False, "status": 404, "error": err or "Vault inválido"}

    root = Path(vault["path"]).resolve()
    target, perr = _resolve_vault_path(vault, rel_path, allow_root=False)
    if perr or not target:
        return {"ok": False, "status": 403, "error": perr or "Caminho inválido"}
    if target.suffix.lower() not in _SUPPORTED_EXTS and (target.with_suffix(".md")).is_file():
        target = target.with_suffix(".md")
    if not target.is_file():
        return {"ok": False, "status": 404, "error": f"Nota não encontrada: {rel_path}"}

    ext = target.suffix.lower()
    raw = target.read_text(encoding="utf-8", errors="replace")
    parsed_json = None
    if ext == ".canvas":
        try:
            parsed_json = json.loads(raw)
        except Exception:
            parsed_json = None
    fm, body = _parse_frontmatter(raw) if ext == ".md" else ({}, raw)
    out_links_raw = _extract_links(body) if ext == ".md" else []
    tags = _extract_tags(fm, body) if ext == ".md" else []
    rel = _to_rel_posix(root, target)

    by_rel_lower, by_stem_lower, files = _build_note_index(root)
    links = []
    for lk in out_links_raw:
        resolved = _resolve_wikilink(lk, by_rel_lower, by_stem_lower)
        links.append({"target": lk, "path": resolved, "exists": resolved is not None})

    backlinks = []
    for fp in files:
        other_rel = _to_rel_posix(root, fp)
        if other_rel == rel:
            continue
        try:
            other_raw = fp.read_text(encoding="utf-8", errors="replace")
            _, other_body = _parse_frontmatter(other_raw)
            for lk in _extract_links(other_body):
                if _resolve_wikilink(lk, by_rel_lower, by_stem_lower) == rel:
                    backlinks.append({"title": fp.stem, "path": other_rel})
                    break
        except Exception:
            continue

    stat = target.stat()
    return {
        "ok": True,
        "status": 200,
        "vault_id": vault["id"],
        "read_only": bool(vault["read_only"]),
        "path": rel,
        "ext": ext,
        "parsed_json": parsed_json,
        "title": str(fm.get("title") or target.stem),
        "frontmatter": fm,
        "tags": tags,
        "body": body,
        "raw": raw,
        "links": links,
        "backlinks": backlinks,
        "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
        "size_bytes": stat.st_size,
    }


def obsidian_search(vault_id: str | None = None, query: str = "", limit: int = 20) -> dict[str, Any]:
    vault, err = _get_vault(vault_id)
    if err or not vault:
        return {"ok": False, "status": 404, "error": err or "Vault inválido"}

    root = Path(vault["path"]).resolve()
    q_raw = (query or "").strip()
    if not q_raw:
        return {"ok": True, "status": 200, "vault_id": vault["id"], "query": "", "hits": []}

    q_low = q_raw.lower()
    is_tag_q = q_raw.startswith("#")
    q_tag = q_raw.lstrip("#").lower()
    max_hits = max(1, min(int(limit or 20), 100))

    hits: list[dict[str, Any]] = []
    for fp in _iter_md_files(root, limit=1500):
        rel = _to_rel_posix(root, fp)
        try:
            raw = fp.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        fm, body = _parse_frontmatter(raw)
        tags = _extract_tags(fm, body)
        score = 0
        snippet = ""

        if is_tag_q:
            if any(q_tag in t.lower() for t in tags):
                score += 10
                snippet = "Tags: " + ", ".join(f"#{t}" for t in tags[:6])
        else:
            if q_low in fp.stem.lower():
                score += 12
            if q_low in rel.lower():
                score += 6
            if q_low in json.dumps(fm, ensure_ascii=False).lower():
                score += 5
            if any(q_low in t.lower() for t in tags):
                score += 5
            body_low = body.lower()
            idx = body_low.find(q_low)
            if idx >= 0:
                score += 4 + min(6, body_low.count(q_low))
                start = max(0, idx - 45)
                end = min(len(body), idx + len(q_raw) + 75)
                snippet = body[start:end].replace("\n", " ").strip()
            elif score > 0:
                snippet = body[:110].replace("\n", " ").strip()

        if score > 0:
            hits.append({
                "path": rel,
                "title": str(fm.get("title") or fp.stem),
                "score": score,
                "tags": tags,
                "snippet": snippet,
            })

    hits.sort(key=lambda h: (-h["score"], h["title"].lower()))
    return {
        "ok": True,
        "status": 200,
        "vault_id": vault["id"],
        "query": q_raw,
        "total": len(hits),
        "hits": hits[:max_hits],
    }


def obsidian_graph(vault_id: str | None = None, max_nodes: int = 450) -> dict[str, Any]:
    vault, err = _get_vault(vault_id)
    if err or not vault:
        return {"ok": False, "status": 404, "error": err or "Vault inválido"}

    root = Path(vault["path"]).resolve()
    cap = max(10, min(int(max_nodes or 450), 900))
    all_files = _iter_vault_files(root, exts=_SUPPORTED_EXTS, limit=cap)
    by_rel_lower: dict[str, str] = {}
    by_stem_lower: dict[str, str] = {}
    for fp in all_files:
        rel = _to_rel_posix(root, fp)
        rel_no_ext = rel[:-3] if rel.lower().endswith(".md") else rel
        by_rel_lower[rel.lower()] = rel
        by_rel_lower[rel_no_ext.lower()] = rel
        by_stem_lower.setdefault(fp.stem.lower(), rel)
    files = all_files

    nodes_map: dict[str, dict[str, Any]] = {}
    edges_seen: set[tuple[str, str]] = set()
    edges: list[dict[str, str]] = []
    backlinks_map: dict[str, list[dict[str, str]]] = {}

    for fp in files:
        rel = _to_rel_posix(root, fp)
        raw = fp.read_text(encoding="utf-8", errors="replace")
        fm, body = _parse_frontmatter(raw)
        folder = str(Path(rel).parent.as_posix())
        if folder == ".":
            folder = ""
        cluster = folder.split("/")[0] if folder else "Raiz"
        nodes_map[rel] = {
            "id": rel,
            "label": str(fm.get("title") or fp.stem),
            "path": rel,
            "ext": fp.suffix.lower(),
            "folder": folder,
            "cluster": cluster,
            "tags": _extract_tags(fm, body),
            "in_degree": 0,
            "out_degree": 0,
            "missing": False,
        }

    for fp in files:
        src = _to_rel_posix(root, fp)
        if fp.suffix.lower() != ".md":
            continue
        raw = fp.read_text(encoding="utf-8", errors="replace")
        _, body = _parse_frontmatter(raw)
        for lk in _extract_links(body):
            resolved = _resolve_wikilink(lk, by_rel_lower, by_stem_lower)
            if resolved:
                tgt = resolved
            else:
                tgt = f"__missing__/{lk}"
                if tgt not in nodes_map and len(nodes_map) < cap:
                    nodes_map[tgt] = {
                        "id": tgt,
                        "label": lk,
                        "path": None,
                        "ext": ".md",
                        "folder": "__missing__",
                        "cluster": "Links Pendentes",
                        "tags": [],
                        "in_degree": 0,
                        "out_degree": 0,
                        "missing": True,
                    }
            if tgt in nodes_map and (src, tgt) not in edges_seen and src != tgt:
                edges_seen.add((src, tgt))
                edges.append({"source": src, "target": tgt, "kind": "wikilink"})
                nodes_map[src]["out_degree"] += 1
                nodes_map[tgt]["in_degree"] += 1
                if not nodes_map[tgt]["missing"]:
                    backlinks_map.setdefault(tgt, []).append({
                        "title": nodes_map[src]["label"],
                        "path": src,
                    })

    # Cluster edges (backward compatibility)
    by_cluster: dict[str, list[str]] = {}
    for nid, nd in nodes_map.items():
        if not nd.get("missing"):
            by_cluster.setdefault(nd.get("cluster") or "Raiz", []).append(nid)
    cluster_edges: list[dict[str, str]] = []
    for cl, members in by_cluster.items():
        if len(members) < 2:
            continue
        hub = members[0]
        for idx, nid in enumerate(members[1:], start=1):
            if idx <= 12 or idx % 2 == 0:
                cluster_edges.append({"source": hub, "target": nid, "kind": "cluster", "cluster": cl})
            if idx >= 2 and idx < len(members):
                prev_id = members[idx - 1]
                cluster_edges.append({"source": prev_id, "target": nid, "kind": "cluster", "cluster": cl})
        if len(cluster_edges) > 600:
            break

    # Shared Tag edges for Neural 3D mode (hub = highest degree note per tag)
    by_tag: dict[str, list[str]] = {}
    for nid, nd in nodes_map.items():
        if nd.get("missing"):
            continue
        for tg in nd.get("tags") or []:
            tl = str(tg).strip().lstrip("#").lower()
            if tl:
                by_tag.setdefault(tl, []).append(nid)
    tag_edges: list[dict[str, str]] = []
    tag_edges_seen: set[tuple[str, str]] = set()
    for tag_low, members in sorted(by_tag.items()):
        if len(members) < 2:
            continue
        ordered = sorted(
            dict.fromkeys(members),
            key=lambda x: (-(nodes_map[x]["in_degree"] + nodes_map[x]["out_degree"]), x.lower()),
        )
        hub = ordered[0]
        added_for_tag = 0
        for other in ordered[1:]:
            if added_for_tag >= 18 or len(tag_edges) >= 300:
                break
            if other == hub:
                continue
            pair = (hub, other)
            rpair = (other, hub)
            if pair in edges_seen or rpair in edges_seen or pair in tag_edges_seen or rpair in tag_edges_seen:
                continue
            tag_edges_seen.add(pair)
            tag_edges.append({"source": hub, "target": other, "kind": "tag", "tag": tag_low})
            added_for_tag += 1
        if len(tag_edges) >= 300:
            break

    # Solar System 3D hierarchy: Single central Sun (Vault root) -> Planet (L1) -> Subplanet (L2..L5) -> Moon (file)
    root_sun_id = f"sun::{vault['id']}"
    root_sun: dict[str, Any] = {
        "id": root_sun_id,
        "kind": "sun",
        "depth": 0,
        "label": str(vault.get("name") or vault["id"]),
        "folder": "",
        "cluster": str(vault.get("name") or vault["id"]),
        "parent_id": None,
        "file_count": 0,
        "subfolder_count": 0,
        "_subs": set(),
    }
    planets_map: dict[str, dict[str, Any]] = {}
    solar_moons: list[dict[str, Any]] = []
    solar_edges: list[dict[str, str]] = []
    solar_edges_seen: set[tuple[str, str]] = set()

    def _add_orbit_edge(src_id: str, tgt_id: str) -> None:
        if (src_id, tgt_id) not in solar_edges_seen:
            solar_edges_seen.add((src_id, tgt_id))
            solar_edges.append({"source": src_id, "target": tgt_id, "kind": "orbit"})

    for nid, nd in nodes_map.items():
        if nd.get("missing"):
            continue
        folder = (nd.get("folder") or "").strip("/")
        parts = [pt for pt in folder.split("/") if pt]
        root_sun["file_count"] += 1

        parent_id = root_sun_id
        # Chain L1..L5 folders under the single central Vault Sun
        for lvl in range(0, min(len(parts), 5)):
            sub_key = "/".join(parts[: lvl + 1])
            planet_id = f"planet::{sub_key}"
            if planet_id not in planets_map:
                planets_map[planet_id] = {
                    "id": planet_id,
                    "kind": "planet",
                    "depth": lvl + 1,
                    "label": parts[lvl],
                    "folder": sub_key,
                    "cluster": parts[0],
                    "parent_id": parent_id,
                    "file_count": 0,
                    "subfolder_count": 0,
                    "_subs": set(),
                }
                if lvl == 0:
                    root_sun["_subs"].add(planet_id)
                elif parent_id in planets_map:
                    planets_map[parent_id]["_subs"].add(planet_id)
                _add_orbit_edge(parent_id, planet_id)
            planets_map[planet_id]["file_count"] += 1
            parent_id = planet_id

        solar_moons.append({
            "id": nid,
            "kind": "moon",
            "depth": min(len(parts), 5) + 1,
            "label": nd["label"],
            "path": nd["path"],
            "ext": nd["ext"],
            "folder": folder,
            "cluster": parts[0] if parts else root_sun["label"],
            "parent_id": parent_id,
            "tags": nd.get("tags", []),
            "in_degree": nd.get("in_degree", 0),
            "out_degree": nd.get("out_degree", 0),
            "is_external_file": False,
            "missing": False,
        })
        _add_orbit_edge(parent_id, nid)

    # Scan ALL real L1 and L2 folders (metadata-only os.scandir — never downloads OneDrive cloud files!)
    def _is_visible_dir(name: str) -> bool:
        low = name.lower()
        if not name or name.startswith(".") or name.startswith("$"):
            return False
        if low in _IGNORED_DIRS or low == "system volume information":
            return False
        return True

    md_folders_with_notes = {
        m["parent_id"] for m in solar_moons if not m.get("is_external_file")
    }
    extra_ext_cap = 220
    extra_ext_added = 0
    max_total_planets = 140
    l1_md_sum_seen: set[str] = set()

    def _scan_dir_meta(abs_dir: Path, max_entries: int = 200) -> tuple[list[os.DirEntry], list[os.DirEntry], int]:
        subdirs: list[os.DirEntry] = []
        reg_files: list[os.DirEntry] = []
        total_f = 0
        try:
            with os.scandir(abs_dir) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if _is_visible_dir(entry.name):
                                subdirs.append(entry)
                        elif entry.is_file(follow_symlinks=False):
                            total_f += 1
                            if len(reg_files) < 12 and not entry.name.startswith(".") and entry.name.lower() != "desktop.ini":
                                reg_files.append(entry)
                    except OSError:
                        continue
                    if total_f >= max_entries and len(subdirs) >= 40:
                        break
        except OSError:
            pass
        subdirs.sort(key=lambda e: e.name.lower())
        reg_files.sort(key=lambda e: e.name.lower())
        return subdirs, reg_files, total_f

    def _attach_external_samples(planet_id: str, cluster_name: str, folder_rel: str, depth_lvl: int, reg_files: list[os.DirEntry]) -> None:
        nonlocal extra_ext_added
        if planet_id in md_folders_with_notes or extra_ext_added >= extra_ext_cap:
            return
        per_folder = 0
        for fe in reg_files:
            if per_folder >= 6 or extra_ext_added >= extra_ext_cap:
                break
            rel_f = f"{folder_rel}/{fe.name}" if folder_rel else fe.name
            ext_low = Path(fe.name).suffix.lower()
            fid = f"file::{rel_f}"
            if fid in solar_edges_seen:
                continue
            solar_moons.append({
                "id": fid,
                "kind": "moon",
                "depth": depth_lvl + 1,
                "label": Path(fe.name).stem or fe.name,
                "path": rel_f,
                "ext": ext_low,
                "folder": folder_rel,
                "cluster": cluster_name,
                "parent_id": planet_id,
                "tags": [],
                "in_degree": 0,
                "out_degree": 0,
                "is_external_file": True,
                "missing": False,
            })
            _add_orbit_edge(planet_id, fid)
            per_folder += 1
            extra_ext_added += 1

    l1_dirs, _, _ = _scan_dir_meta(root, max_entries=80)
    for d1 in l1_dirs:
        p1_id = f"planet::{d1.name}"
        if p1_id not in planets_map:
            if len(planets_map) >= max_total_planets:
                continue
            planets_map[p1_id] = {
                "id": p1_id,
                "kind": "planet",
                "depth": 1,
                "label": d1.name,
                "folder": d1.name,
                "cluster": d1.name,
                "parent_id": root_sun_id,
                "file_count": 0,
                "subfolder_count": 0,
                "_subs": set(),
            }
            root_sun["_subs"].add(p1_id)
            _add_orbit_edge(root_sun_id, p1_id)
        l2_dirs, l1_files, l1_total_f = _scan_dir_meta(Path(d1.path), max_entries=200)
        planets_map[p1_id]["file_count"] = max(planets_map[p1_id]["file_count"], l1_total_f)
        _attach_external_samples(p1_id, d1.name, d1.name, 1, l1_files)

        for d2 in l2_dirs[:18]:
            sub_key = f"{d1.name}/{d2.name}"
            p2_id = f"planet::{sub_key}"
            if p2_id not in planets_map:
                if len(planets_map) >= max_total_planets:
                    continue
                planets_map[p2_id] = {
                    "id": p2_id,
                    "kind": "planet",
                    "depth": 2,
                    "label": d2.name,
                    "folder": sub_key,
                    "cluster": d1.name,
                    "parent_id": p1_id,
                    "file_count": 0,
                    "subfolder_count": 0,
                    "_subs": set(),
                }
                planets_map[p1_id]["_subs"].add(p2_id)
                _add_orbit_edge(p1_id, p2_id)
            _, l2_files, l2_total_f = _scan_dir_meta(Path(d2.path), max_entries=200)
            planets_map[p2_id]["file_count"] = max(planets_map[p2_id]["file_count"], l2_total_f)
            if p1_id not in l1_md_sum_seen:
                planets_map[p1_id]["file_count"] = max(planets_map[p1_id]["file_count"], l2_total_f)
            _attach_external_samples(p2_id, d1.name, sub_key, 2, l2_files)

    root_sun["subfolder_count"] = len(root_sun.pop("_subs", set()))
    solar_suns = [root_sun]
    solar_planets = []
    for p in sorted(planets_map.values(), key=lambda x: (x["depth"], x["cluster"].lower(), x["label"].lower())):
        p["subfolder_count"] = len(p.pop("_subs", set()))
        solar_planets.append(p)
    solar_nodes = solar_suns + solar_planets + solar_moons

    return {
        "ok": True,
        "status": 200,
        "vault_id": vault["id"],
        "read_only": bool(vault["read_only"]),
        "nodes": list(nodes_map.values()),
        "edges": edges,
        "tag_edges": tag_edges,
        "cluster_edges": cluster_edges[:600],
        "clusters": sorted(by_cluster.keys()),
        "solar_nodes": solar_nodes,
        "solar_edges": solar_edges,
        "backlinks": backlinks_map,
    }


def obsidian_delete_vault(vault_id: str) -> dict[str, Any]:
    vid = (vault_id or "").strip().lower()
    if not vid:
        return {"ok": False, "status": 400, "error": "Informe vault_id para desconectar."}
    vaults = load_vaults_config()
    if len(vaults) <= 1:
        return {"ok": False, "status": 400, "error": "Mantenha pelo menos 1 Vault conectado."}
    kept = [v for v in vaults if v["id"].lower() != vid]
    if len(kept) == len(vaults):
        return {"ok": False, "status": 404, "error": f"Vault '{vault_id}' não encontrado."}
    if not any(v.get("default") for v in kept):
        kept[0]["default"] = True
    cfg_path = _writable_config_path()
    cfg_path.write_text(json.dumps({"vaults": kept}, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "ok": True,
        "status": 200,
        "removed": vault_id,
        "vaults": obsidian_list_vaults().get("vaults", []),
        "message": f"Vault '{vault_id}' desconectado (seus arquivos no disco foram preservados).",
    }


def obsidian_toggle_vault_ro(vault_id: str, read_only: bool) -> dict[str, Any]:
    vid = (vault_id or "").strip().lower()
    vaults = load_vaults_config()
    found = None
    for v in vaults:
        if v["id"].lower() == vid:
            v["read_only"] = bool(read_only)
            found = v
            break
    if not found:
        return {"ok": False, "status": 404, "error": f"Vault '{vault_id}' não encontrado."}
    cfg_path = _writable_config_path()
    cfg_path.write_text(json.dumps({"vaults": vaults}, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "ok": True,
        "status": 200,
        "vault": found,
        "vaults": obsidian_list_vaults().get("vaults", []),
        "message": f"Vault '{found['name']}' alterado para {'somente-leitura' if found['read_only'] else 'leitura/escrita'}.",
    }


def obsidian_daily_note(vault_id: str | None = None, append_text: str = "") -> dict[str, Any]:
    vault, err = _get_vault(vault_id)
    if err or not vault:
        return {"ok": False, "status": 404, "error": err or "Vault inválido"}

    root = Path(vault["path"]).resolve()
    folder = "02 - Ideias/Diário"
    date_fmt = "%Y-%m-%d"
    dn_cfg = root / ".obsidian" / "daily-notes.json"
    if dn_cfg.is_file():
        try:
            d = json.loads(dn_cfg.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("folder"):
                folder = str(d["folder"]).strip().strip("/")
            if isinstance(d, dict) and d.get("format"):
                mf = str(d["format"])
                date_fmt = mf.replace("YYYY", "%Y").replace("MM", "%m").replace("DD", "%d")
        except Exception:
            pass

    today_name = datetime.now().strftime(date_fmt)
    rel = f"{folder}/{today_name}.md" if folder else f"{today_name}.md"
    target, perr = _resolve_vault_path(vault, rel, allow_root=False)
    if perr or not target:
        return {"ok": False, "status": 403, "error": perr or "Caminho diário inválido"}

    if not target.is_file():
        if vault.get("read_only"):
            return {"ok": False, "status": 403, "error": f"Vault '{vault['name']}' está em somente-leitura: não foi possível criar a Nota Diária."}
        starter = (
            f"---\ntitle: Diário {datetime.now().strftime('%Y-%m-%d')}\n"
            f"tags: [diario, daily]\n"
            f"date: {datetime.now().strftime('%Y-%m-%d')}\n---\n\n"
            f"# 📅 {datetime.now().strftime('%d/%m/%Y')}\n\n"
            f"> [!tip] Nota Diária conectada ao JARVIS\n"
            f"> Registre ideias, decisões e links `[[Nota]]` aqui.\n\n"
            f"- [ ] Revisar prioridades do dia\n"
        )
        if append_text.strip():
            starter += f"\n{append_text.strip()}\n"
        wr = obsidian_write_note(vault["id"], rel, starter, mode="create")
        if not wr.get("ok"):
            return wr
    elif append_text.strip():
        wr = obsidian_write_note(vault["id"], rel, append_text.strip(), mode="append")
        if not wr.get("ok"):
            return wr

    return obsidian_read_note(vault["id"], rel)


def obsidian_create_canvas(
    vault_id: str | None = None,
    rel_path: str = "",
    title: str = "Mapa Visual",
    source_notes: list[str] | None = None,
) -> dict[str, Any]:
    vault, err = _get_vault(vault_id)
    if err or not vault:
        return {"ok": False, "status": 404, "error": err or "Vault inválido"}
    if vault.get("read_only"):
        return {"ok": False, "status": 403, "error": f"Vault '{vault['name']}' está em modo SOMENTE-LEITURA (read_only=true)."}
    file_perm = _get_brs_file_permission()
    if file_perm not in ("ler_gravar", "ler_gravar_excluir"):
        return {"ok": False, "status": 403, "error": f"Permissão BRS ('{file_perm}') bloqueia gravação."}

    clean_rel = (rel_path or f"02 - Ideias/{re.sub(r'[^A-Za-z0-9À-ÿ _-]+', '', title).strip() or 'Mapa Visual'}.canvas").strip()
    if not clean_rel.lower().endswith(".canvas"):
        clean_rel += ".canvas"
    root = Path(vault["path"]).resolve()
    target, perr = _resolve_vault_path(vault, clean_rel, allow_root=False)
    if perr or not target:
        return {"ok": False, "status": 403, "error": perr or "Caminho inválido"}

    # Gather up to 6 vault notes if none explicitly provided
    notes_list = list(source_notes or [])
    if not notes_list:
        notes_list = [_to_rel_posix(root, fp) for fp in _iter_md_files(root, limit=6)]

    # Valid JSON Canvas Spec 1.0 (16-char unique hex IDs, clean non-overlapping positions)
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    grp_id = secrets.token_hex(8)
    hub_id = secrets.token_hex(8)
    nodes.append({"id": grp_id, "type": "group", "x": -60, "y": -60, "width": 1020, "height": 580, "label": title, "color": "5"})
    nodes.append({"id": hub_id, "type": "text", "x": 20, "y": 140, "width": 260, "height": 140, "color": "4", "text": f"# {title}\n\nCriado pelo **JARVIS Obsidian Studio** (JSON Canvas 1.0)."})

    for idx, npath in enumerate(notes_list[:6]):
        nid = secrets.token_hex(8)
        col = idx % 2
        row = idx // 2
        nodes.append({"id": nid, "type": "file", "x": 360 + col * 290, "y": 20 + row * 170, "width": 250, "height": 130, "file": npath})
        edges.append({"id": secrets.token_hex(8), "fromNode": hub_id, "fromSide": "right", "toNode": nid, "toSide": "left"})

    canvas_obj = {"nodes": nodes, "edges": edges}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(canvas_obj, indent=2, ensure_ascii=False), encoding="utf-8")
    rel_out = _to_rel_posix(root, target)
    return {
        "ok": True,
        "status": 200,
        "vault_id": vault["id"],
        "path": rel_out,
        "nodes_count": len(nodes),
        "edges_count": len(edges),
        "message": f"JSON Canvas criado em '{vault['name']}': {rel_out}",
    }


def obsidian_create_base(
    vault_id: str | None = None,
    rel_path: str = "",
    title: str = "Base de Notas",
    filter_tag: str = "",
    view_type: str = "table",
) -> dict[str, Any]:
    vault, err = _get_vault(vault_id)
    if err or not vault:
        return {"ok": False, "status": 404, "error": err or "Vault inválido"}
    if vault.get("read_only"):
        return {"ok": False, "status": 403, "error": f"Vault '{vault['name']}' está em modo SOMENTE-LEITURA (read_only=true)."}
    file_perm = _get_brs_file_permission()
    if file_perm not in ("ler_gravar", "ler_gravar_excluir"):
        return {"ok": False, "status": 403, "error": f"Permissão BRS ('{file_perm}') bloqueia gravação."}

    vtype = (view_type or "table").strip().lower()
    if vtype not in ("table", "cards", "list", "map", "kanban"):
        vtype = "table"
    clean_rel = (rel_path or f"02 - Ideias/{re.sub(r'[^A-Za-z0-9À-ÿ _-]+', '', title).strip() or 'Base de Notas'}.base").strip()
    if not clean_rel.lower().endswith(".base"):
        clean_rel += ".base"
    root = Path(vault["path"]).resolve()
    target, perr = _resolve_vault_path(vault, clean_rel, allow_root=False)
    if perr or not target:
        return {"ok": False, "status": 403, "error": perr or "Caminho inválido"}

    ftag = (filter_tag or "").strip().lstrip("#")
    filter_line = f'filters: \'file.hasTag("{ftag}")\'' if ftag else 'filters: \'file.ext == "md"\''
    yaml_text = (
        f"# Obsidian Base — {title}\n"
        f"{filter_line}\n\n"
        "properties:\n"
        "  file.name:\n"
        "    displayName: \"Nota\"\n"
        "  note.tags:\n"
        "    displayName: \"Tags\"\n"
        "  file.mtime:\n"
        "    displayName: \"Atualizado\"\n\n"
        "views:\n"
        f"  - type: {vtype}\n"
        f"    name: \"{title}\"\n"
        "    order:\n"
        "      - file.name\n"
        "      - note.tags\n"
        "      - file.mtime\n"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml_text, encoding="utf-8")
    rel_out = _to_rel_posix(root, target)
    return {
        "ok": True,
        "status": 200,
        "vault_id": vault["id"],
        "path": rel_out,
        "message": f"Obsidian Base criada em '{vault['name']}': {rel_out}",
    }


_OBSIDIAN_SKILL_META_PT: dict[str, dict[str, str]] = {
    "obsidian-markdown": {
        "summary_pt": "Cria e edita notas ricas em Obsidian Flavored Markdown (wikilinks, callouts, destaques ==texto==, propriedades YAML e checklists).",
        "action_type": "note",
        "action_label": "📝 Criar Nota .md",
        "sample_prompt": "Crie uma nota estruturada em Obsidian Markdown com frontmatter YAML, callout [!tip], checklist e [[wikilinks]] sobre: ",
    },
    "obsidian-bases": {
        "summary_pt": "Gera bancos de dados visuais .base (tabelas e cards filtrados por tags, propriedades e datas) direto no Vault ativo.",
        "action_type": "base",
        "action_label": "🗂 Gerar Base .base",
        "sample_prompt": "Crie uma Obsidian Base (.base) filtrando notas por tag #projeto com visualização em tabela ordenada por data de modificação.",
    },
    "json-canvas": {
        "summary_pt": "Constrói mapas mentais e quadros visuais infinitos (.canvas spec 1.0) conectando notas reais do Vault.",
        "action_type": "canvas",
        "action_label": "🧩 Gerar Canvas .canvas",
        "sample_prompt": "Monte um mapa visual JSON Canvas (.canvas) conectando minhas notas principais e projetos em grupos organizados.",
    },
    "obsidian-cli": {
        "summary_pt": "Referência de comandos CLI do Obsidian para automatizar notas, busca, propriedades, plugins e inspeção de Vault.",
        "action_type": "chat",
        "action_label": "⚡ Enviar p/ Chat",
        "sample_prompt": "Me mostre comandos práticos do Obsidian CLI para buscar notas, atualizar propriedades YAML e organizar meu Vault.",
    },
    "obsidian-headless": {
        "summary_pt": "Sincronização e publicação automatizada de Vaults via terminal (Obsidian Headless / `ob`).",
        "action_type": "chat",
        "action_label": "⚡ Enviar p/ Chat",
        "sample_prompt": "Explique passo a passo como configurar backup/sincronização automatizada do Vault usando Obsidian Headless (`ob`).",
    },
    "defuddle": {
        "summary_pt": "Extrai páginas web em Markdown limpo (sem anúncios nem menus) pronto para salvar como nota no Obsidian.",
        "action_type": "chat",
        "action_label": "⚡ Enviar p/ Chat",
        "sample_prompt": "Use a abordagem Defuddle para transformar um artigo ou documentação da web em uma nota Markdown limpa com frontmatter e tags.",
    },
    "knap": {
        "summary_pt": "Renderiza notas Markdown a partir de templates e dados JSON/CSV estruturados em lote.",
        "action_type": "chat",
        "action_label": "⚡ Enviar p/ Chat",
        "sample_prompt": "Crie um template Markdown reutilizável estilo Knap para gerar fichas técnicas padronizadas a partir de JSON ou CSV.",
    },
}


def obsidian_list_skills() -> dict[str, Any]:
    skills: list[dict[str, Any]] = []
    for sid in _OBSIDIAN_SKILL_IDS:
        sk_dir = _ECC_SKILLS_DIR / sid
        sk_md = sk_dir / "SKILL.md"
        desc = ""
        excerpt = ""
        if sk_md.is_file():
            raw = sk_md.read_text(encoding="utf-8", errors="replace")
            fm, body = _parse_frontmatter(raw)
            desc = str(fm.get("description") or "").strip()
            excerpt = body.strip()[:1400]
        meta = _OBSIDIAN_SKILL_META_PT.get(sid, {})
        skills.append({
            "id": sid,
            "name": sid.replace("-", " ").title(),
            "description": desc,
            "summary_pt": meta.get("summary_pt") or desc,
            "action_type": meta.get("action_type", "chat"),
            "action_label": meta.get("action_label", "⚡ Enviar p/ Chat"),
            "sample_prompt": meta.get("sample_prompt", ""),
            "installed": sk_md.is_file(),
            "path": str(sk_md) if sk_md.is_file() else "",
            "excerpt": excerpt,
        })
    return {
        "ok": True,
        "status": 200,
        "source": r"G:\03 - Projetos, CAD e IA\obsidian-skills-main",
        "count": len([s for s in skills if s["installed"]]),
        "skills": skills,
    }


def obsidian_write_note(
    vault_id: str | None = None,
    rel_path: str = "",
    content: str = "",
    mode: str = "append",
    confirm_overwrite: bool = False,
) -> dict[str, Any]:
    vault, err = _get_vault(vault_id)
    if err or not vault:
        return {"ok": False, "status": 404, "error": err or "Vault inválido"}

    if vault.get("read_only"):
        return {
            "ok": False,
            "status": 403,
            "error": f"Vault '{vault['name']}' está em modo SOMENTE-LEITURA (read_only=true). Escrita bloqueada.",
        }

    file_perm = _get_brs_file_permission()
    if file_perm not in ("ler_gravar", "ler_gravar_excluir"):
        return {
            "ok": False,
            "status": 403,
            "error": f"Permissão BRS de arquivos ('{file_perm}') bloqueia gravação. Ative 'Ler e gravar' na Central BRS.",
        }

    clean_rel = (rel_path or "").strip()
    if not clean_rel:
        return {"ok": False, "status": 400, "error": "Informe 'rel_path' (ex.: '02 - Ideias/Nova Nota.md')."}
    if not clean_rel.lower().endswith(".md"):
        clean_rel += ".md"

    root = Path(vault["path"]).resolve()
    target, perr = _resolve_vault_path(vault, clean_rel, allow_root=False)
    if perr or not target:
        return {"ok": False, "status": 403, "error": perr or "Caminho inválido"}

    write_mode = (mode or "append").strip().lower()
    if write_mode not in ("append", "overwrite", "create"):
        return {"ok": False, "status": 400, "error": f"Modo inválido '{write_mode}'. Use: append, create ou overwrite."}

    existed = target.is_file()
    if write_mode == "create" and existed:
        return {"ok": False, "status": 409, "error": f"A nota já existe: {clean_rel}. Use mode='append' ou 'overwrite'."}
    if write_mode == "overwrite" and existed and not confirm_overwrite:
        return {
            "ok": False,
            "status": 409,
            "needs_confirmation": True,
            "error": f"Sobrescrever '{clean_rel}' exige confirmação explícita (confirm_overwrite=true).",
        }

    target.parent.mkdir(parents=True, exist_ok=True)
    text = str(content or "")

    if write_mode == "append" and existed:
        prev = target.read_text(encoding="utf-8", errors="replace")
        sep = "" if (not prev or prev.endswith("\n")) else "\n"
        final_text = f"{prev}{sep}\n{text}" if text and not text.startswith("\n") else f"{prev}{sep}{text}"
    else:
        final_text = text

    target.write_text(final_text, encoding="utf-8")
    rel_out = _to_rel_posix(root, target)
    return {
        "ok": True,
        "status": 200,
        "vault_id": vault["id"],
        "path": rel_out,
        "mode": write_mode,
        "existed": existed,
        "size_bytes": target.stat().st_size,
        "message": f"Nota salva com sucesso em '{vault['name']}': {rel_out}",
    }


# ── AUTO-APRENDIZADO NO OBSIDIAN (VAULT GRAVÁVEL) ───────────────────────────
_CAD_TOPICS = {"cad", "solidcraft", "cadcraft", "autocad", "autocad_mcp", "engenharia", "mecanica"}


def _learning_note_rel_path(topic: str) -> str:
    t = re.sub(r"[^a-z0-9_]+", "", (topic or "geral").strip().lower())
    if t in _CAD_TOPICS or any(k in t for k in ("solid", "cad", "tube", "tubo", "clash", "supino")):
        return "01 - Engenharia/Aprendizado CAD e SolidCraft.md"
    return "02 - Ideias/Aprendizados JARVIS.md"


def _get_writable_learning_vault(preferred_id: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
    if preferred_id:
        v, err = _get_vault(preferred_id)
        if err or not v:
            return None, err or "Vault inválido."
        if v.get("read_only"):
            return None, f"Vault '{v['name']}' está em modo SOMENTE-LEITURA (read_only=true). Aprendizado bloqueado."
        return v, None

    vaults = load_vaults_config()
    # Prioridade: default gravável -> cerebro_geral gravável -> qualquer gravável
    for v in vaults:
        if v.get("default") and not v.get("read_only"):
            return v, None
    for v in vaults:
        if v["id"].lower() == "cerebro_geral" and not v.get("read_only"):
            return v, None
    for v in vaults:
        if not v.get("read_only"):
            return v, None
    return None, "Nenhum Vault gravável (read_only=false) configurado para auto-aprendizado."


def obsidian_log_learning(
    topic: str = "solidcraft",
    title: str = "Lição aprendida",
    summary: str = "",
    errors: list[str] | None = None,
    solution: str = "",
    rules: list[str] | None = None,
    tags: list[str] | None = None,
    source: str = "jarvis",
    vault_id: str | None = None,
) -> dict[str, Any]:
    """Registra lições, erros/interferências e regras aprendidas no Vault gravável do Obsidian."""
    vault, err = _get_writable_learning_vault(vault_id)
    if err or not vault:
        return {"ok": False, "status": 403 if "SOMENTE-LEITURA" in str(err or "") else 404, "error": err or "Vault indisponível"}

    rel_path = _learning_note_rel_path(topic)
    target, perr = _resolve_vault_path(vault, rel_path, allow_root=False)
    if perr or not target:
        return {"ok": False, "status": 403, "error": perr or "Caminho inválido"}

    clean_title = re.sub(r"\s+", " ", str(title or "Lição aprendida")).strip()[:120]
    clean_solution = str(solution or "").strip()
    clean_summary = str(summary or "").strip()
    err_list = [re.sub(r"\s+", " ", str(e)).strip()[:320] for e in (errors or []) if str(e).strip()]
    rule_list = [re.sub(r"\s+", " ", str(r)).strip()[:240] for r in (rules or []) if str(r).strip()]

    # Evitar duplicata exata consecutiva nos últimos 1500 caracteres
    if target.is_file():
        try:
            tail = target.read_text(encoding="utf-8", errors="replace")[-1500:]
            sig = clean_solution[:120]
            if clean_title in tail and (not sig or sig in tail):
                return {
                    "ok": True,
                    "status": 200,
                    "skipped_duplicate": True,
                    "vault_id": vault["id"],
                    "path": rel_path,
                    "message": f"Lição já registrada recentemente em {rel_path}.",
                }
        except Exception:
            pass

    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")
    today_iso = datetime.now().strftime("%Y-%m-%d")
    is_cad = rel_path.startswith("01 - Engenharia/")

    all_tags = []
    seen_t: set[str] = set()
    base_tags = ["aprendizado", "jarvis"] + (["cad", "solidcraft", "anti-clash"] if is_cad else ["conhecimento"])
    for raw_t in base_tags + list(tags or []):
        tt = re.sub(r"[^A-Za-zÀ-ÿ0-9_/-]+", "", str(raw_t).lstrip("#").strip()).lower()
        if tt and tt not in seen_t:
            seen_t.add(tt)
            all_tags.append(tt)

    header_block = ""
    if not target.is_file():
        note_title = "Aprendizado CAD e SolidCraft" if is_cad else "Aprendizados JARVIS"
        links = "- [[Home]]\n- [[CAD e SolidCraft]]\n- [[JARVIS Ecossistema]]" if is_cad else "- [[Home]]\n- [[JARVIS Ecossistema]]"
        header_block = (
            f"---\n"
            f"title: {note_title}\n"
            f"tags: [{', '.join(all_tags)}]\n"
            f"updated: {today_iso}\n"
            f"---\n\n"
            f"# 🧠 {note_title}\n\n"
            f"Diário automático de erros, interferências detectadas, soluções e regras técnicas consolidadas pelo JARVIS.\n\n"
            f"## Conexões\n{links}\n\n---\n"
        )

    lines = [f"## {now_iso} — {clean_title}"]
    lines.append(f"**Origem:** `{source}` · **Tópico:** `{topic}` · " + " ".join(f"#{t}" for t in all_tags))
    if clean_summary:
        lines.append(f"\n**Contexto:** {clean_summary}")
    if err_list:
        lines.append("\n**Erros / Interferências Detectadas:**")
        lines.extend(f"- {e}" for e in err_list[:10])
    if clean_solution:
        lines.append(f"\n**Solução Aplicada:** {clean_solution}")
    if rule_list:
        lines.append("\n**Regras para Próximas Gerações:**")
        for r in rule_list[:8]:
            r_clean = re.sub(r"^(?:REGRA\s*:\s*)", "", r, flags=re.IGNORECASE).strip()
            lines.append(f"- REGRA: {r_clean}")
    lines.append("")
    entry_block = header_block + "\n".join(lines)

    return obsidian_write_note(vault["id"], rel_path, entry_block, mode="append")


def obsidian_get_recent_lessons(topic: str = "solidcraft", limit: int = 6) -> list[str]:
    """Lê as regras aprendidas mais recentes do Vault gravável para injetar em prompts CAD/SolidCraft."""
    try:
        vault, err = _get_writable_learning_vault(None)
        if err or not vault:
            return []
        rel_path = _learning_note_rel_path(topic)
        target, perr = _resolve_vault_path(vault, rel_path, allow_root=False)
        if perr or not target or not target.is_file():
            return []
        raw = target.read_text(encoding="utf-8", errors="replace")
        found: list[str] = []
        seen: set[str] = set()
        for line in raw.splitlines():
            s = line.strip()
            m = re.match(r"^-\s*(?:\*\*)?REGRA(?:\*\*)?\s*:\s*(.+)$", s, flags=re.IGNORECASE)
            if not m:
                continue
            rule = re.sub(r"\s+", " ", m.group(1)).strip()[:220]
            key = rule.lower()
            if rule and key not in seen:
                seen.add(key)
                found.append(rule)
        max_n = max(1, min(int(limit or 6), 12))
        return found[-max_n:]
    except Exception:
        return []


# ── DESPACHO PARA O JARVIS LOCAL (VOZ / TEXTO) ──────────────────────────────
def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    act = str(p.get("action") or "list_vaults").strip().lower()
    vid = p.get("vault_id") or p.get("vault")

    if act == "list_vaults":
        res = obsidian_list_vaults()
        lines = [
            f"- {v['name']} ({v['id']}): {v['mode']} · {v['note_count']} notas"
            + ("" if v["exists"] else " [pasta não criada]")
            for v in res["vaults"]
        ]
        return f"Vaults do Obsidian configurados (BRS arquivos: {res['brs_file_permission']}):\n" + "\n".join(lines)

    if act == "tree":
        res = obsidian_tree(vid, str(p.get("rel_path") or ""), int(p.get("depth") or 3))
        if not res.get("ok"):
            return f"Erro: {res.get('error')}"
        flat: list[str] = []

        def _fmt(items: list[dict[str, Any]], ind: str = ""):
            for it in items:
                if it["type"] == "folder":
                    flat.append(f"{ind}📁 {it['name']}/")
                    _fmt(it.get("children") or [], ind + "  ")
                else:
                    flat.append(f"{ind}📄 {it['path']}")

        _fmt(res["tree"])
        return f"Árvore de '{res['vault']['name']}' ({res['vault']['mode']}):\n" + ("\n".join(flat[:60]) or "(vazio)")

    if act == "read_note":
        res = obsidian_read_note(vid, str(p.get("rel_path") or ""))
        if not res.get("ok"):
            return f"Erro: {res.get('error')}"
        bl = ", ".join(b["title"] for b in res["backlinks"][:6]) or "nenhum"
        out = f"Nota '{res['title']}' ({res['path']}) | Backlinks: {bl}\n\n{res['body'][:1800]}"
        if player:
            try:
                player.show_content(f"🔮 {res['title'][:38]}", out)
            except Exception:
                pass
        return out

    if act == "search":
        res = obsidian_search(vid, str(p.get("query") or ""), int(p.get("limit") or 20))
        if not res.get("ok"):
            return f"Erro: {res.get('error')}"
        if not res["hits"]:
            return f"Nenhum resultado para '{res['query']}' no Vault '{res['vault_id']}'."
        lines = [f"- {h['title']} ({h['path']}): {h['snippet'][:100]}" for h in res["hits"][:15]]
        return f"Resultados em '{res['vault_id']}' para '{res['query']}' ({res['total']}):\n" + "\n".join(lines)

    if act == "graph":
        res = obsidian_graph(vid, int(p.get("max_nodes") or 250))
        if not res.get("ok"):
            return f"Erro: {res.get('error')}"
        return (
            f"Grafo do Vault '{res['vault_id']}': "
            f"{len(res['nodes'])} nós e {len(res['edges'])} conexões [[wikilink]]."
        )

    if act == "write_note":
        res = obsidian_write_note(
            vid,
            str(p.get("rel_path") or ""),
            str(p.get("content") or ""),
            str(p.get("mode") or "append"),
            bool(p.get("confirm_overwrite", False)),
        )
        return res.get("message") if res.get("ok") else f"Bloqueado/Erro: {res.get('error')}"

    if act == "daily_note":
        res = obsidian_daily_note(vid, str(p.get("content") or ""))
        return f"Nota Diária pronta: {res['path']}\n\n{res.get('body', '')[:900]}" if res.get("ok") else f"Bloqueado/Erro: {res.get('error')}"

    if act == "create_canvas":
        res = obsidian_create_canvas(vid, str(p.get("rel_path") or ""), str(p.get("query") or "Mapa Visual"))
        return res.get("message") if res.get("ok") else f"Bloqueado/Erro: {res.get('error')}"

    if act == "create_base":
        res = obsidian_create_base(vid, str(p.get("rel_path") or ""), "Base de Notas", str(p.get("query") or ""))
        return res.get("message") if res.get("ok") else f"Bloqueado/Erro: {res.get('error')}"

    if act == "list_skills":
        res = obsidian_list_skills()
        return f"Skills Obsidian instaladas ({res['count']}):\n" + "\n".join(f"- {s['id']}: {s['description'][:90]}" for s in res["skills"])

    if act == "log_learning":
        raw_tags = str(p.get("tags") or "")
        tag_list = [t.strip() for t in re.split(r"[,;\s]+", raw_tags) if t.strip()] if raw_tags else []
        res = obsidian_log_learning(
            topic=str(p.get("topic") or "solidcraft"),
            title=str(p.get("title") or "Lição aprendida"),
            summary=str(p.get("content") or p.get("query") or ""),
            solution=str(p.get("content") or ""),
            tags=tag_list,
            source="jarvis_voice",
            vault_id=vid,
        )
        return res.get("message") if res.get("ok") else f"Bloqueado/Erro: {res.get('error')}"

    return f"Ação desconhecida em obsidian_bridge: {act}"
