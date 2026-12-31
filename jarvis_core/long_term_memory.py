"""
Local Long-Term Fact Memory & Deep Conversation Archive ("O que o JARVIS lembra")
for JARVIS Tactical Clean HUD.
Stores persistent facts locally in data/long_term_memory.json and full searchable
imported conversation transcripts in data/memory_archive_index.json.
Supports ChatGPT/OpenAI exports (conversations-*.json + conversation_summaries.json),
Google Takeout / Gemini exports, Markdown, TXT, and HTML.
100% original MIT-licensed clean-room code (Python stdlib only).
"""
from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
import threading
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg

MEMORY_FILE = cfg.LONG_TERM_MEMORY_FILE
ARCHIVE_INDEX_FILE: Path = cfg.DATA_DIR / "memory_archive_index.json"
_LOCK = threading.Lock()
_VALID_CATEGORIES = ("proj", "pref", "rela", "fact")

_NOISE_FILES = {
    "export_manifest.json",
    "library_files.json",
    "conversation_asset_file_names.json",
    "ads.json",
    "user_settings.json",
    "sectioned_conversations.json",
    "shared_conversations.json",
    "third_party_notices.txt",
}

_STOPWORDS = {
    "de", "da", "do", "das", "dos", "em", "no", "na", "nos", "nas",
    "para", "por", "com", "sem", "que", "qual", "quais", "sobre",
    "voce", "vc", "lembra", "lembrar", "assunto", "fala", "falar",
    "me", "eu", "meu", "minha", "meus", "minhas", "seu", "sua",
    "um", "uma", "uns", "umas", "os", "as", "o", "a", "e", "ou", "se",
    "ao", "aos", "pelo", "pela", "esse", "essa", "isso", "isto", "aquele",
    "como", "onde", "quando", "porque", "porquê", "esta", "este", "foi",
    "sao", "ser", "ter", "tem", "tinha", "the", "and", "for", "with",
    "about", "you", "that", "this", "from", "what", "when", "where",
}

_STALE_CONV_KEY_RE = re.compile(r"^conversations-\d+\s+#\d+$", re.I)


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _ts_to_iso(val: Any) -> str:
    try:
        if isinstance(val, (int, float)) and val > 1000000:
            return datetime.fromtimestamp(float(val)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    return _now_iso()


def _norm_key(raw: str) -> str:
    return re.sub(r"\s+", " ", str(raw or "").strip().lower())


def _strip_accents(text: str) -> str:
    norm = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()


def _tokenize(text: str) -> list[str]:
    clean = _strip_accents(text)
    raw = re.findall(r"[a-z0-9]{2,}", clean)
    out: list[str] = []
    seen: set[str] = set()
    for tok in raw:
        if tok in _STOPWORDS or tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
    return out


def _make_id(key: str) -> str:
    return hashlib.sha1(_norm_key(key).encode("utf-8", errors="ignore")).hexdigest()[:12]


def _load_all() -> list[dict[str, Any]]:
    fp = MEMORY_FILE
    with _LOCK:
        if not fp.is_file():
            return []
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("facts"), list):
                return [x for x in raw["facts"] if isinstance(x, dict) and str(x.get("value") or "").strip()]
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict) and str(x.get("value") or "").strip()]
        except Exception:
            pass
    return []


def _save_all(facts: list[dict[str, Any]]) -> None:
    fp = MEMORY_FILE
    with _LOCK:
        fp.parent.mkdir(parents=True, exist_ok=True)
        tmp = fp.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "facts": facts}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(fp)


def _load_archive() -> list[dict[str, Any]]:
    fp = ARCHIVE_INDEX_FILE
    with _LOCK:
        if not fp.is_file():
            return []
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("conversations"), list):
                return [x for x in raw["conversations"] if isinstance(x, dict) and (x.get("text") or x.get("title"))]
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict) and (x.get("text") or x.get("title"))]
        except Exception:
            pass
    return []


def _save_archive(entries: list[dict[str, Any]]) -> None:
    fp = ARCHIVE_INDEX_FILE
    with _LOCK:
        fp.parent.mkdir(parents=True, exist_ok=True)
        tmp = fp.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"version": 1, "conversations": entries[:1000]}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(fp)


def get_archive_stats() -> dict[str, int]:
    return {
        "facts_count": len(_load_all()),
        "conversations_count": len(_load_archive()),
    }


def list_facts(query: str = "", category: str = "", limit: int = 200) -> list[dict[str, Any]]:
    facts = _load_all()
    q_low = _strip_accents(query).strip()
    c_low = str(category or "").strip().lower()
    if c_low and c_low in _VALID_CATEGORIES:
        facts = [f for f in facts if str(f.get("category") or "fact").lower() == c_low]
    if q_low:
        toks = _tokenize(q_low)
        facts = [
            f for f in facts
            if q_low in _strip_accents(f"{f.get('key') or ''} {f.get('value') or ''}")
            or (toks and all(t in _strip_accents(f"{f.get('key') or ''} {f.get('value') or ''}") for t in toks))
        ]
    facts.sort(key=lambda f: str(f.get("updated_at") or f.get("created_at") or ""), reverse=True)
    return facts[:max(1, min(500, int(limit or 200)))]


def add_fact(key: str, value: str, category: str = "fact") -> dict[str, Any]:
    val = str(value or "").strip()
    if not val:
        raise ValueError("Informe o conteúdo do fato para memorizar.")
    k_clean = str(key or "").strip()
    if not k_clean:
        k_clean = " ".join(val.split()[:5]).strip(" ,.!?:;")[:60] or "nota"
    cat = str(category or "fact").strip().lower()
    if cat not in _VALID_CATEGORIES:
        cat = "fact"
    fid = _make_id(k_clean)
    now = _now_iso()
    facts = _load_all()
    updated_item: dict[str, Any] | None = None
    for f in facts:
        if f.get("id") == fid or _norm_key(str(f.get("key") or "")) == _norm_key(k_clean):
            f["key"] = k_clean
            f["value"] = val[:1500]
            f["category"] = cat
            f["updated_at"] = now
            updated_item = dict(f)
            break
    if updated_item is None:
        updated_item = {
            "id": fid,
            "key": k_clean,
            "value": val[:1500],
            "category": cat,
            "created_at": now,
            "updated_at": now,
        }
        facts.insert(0, updated_item)
    _save_all(facts[:300])
    return updated_item


def delete_fact(fact_id: str) -> bool:
    tid = str(fact_id or "").strip()
    if not tid:
        return False
    facts = _load_all()
    after = [f for f in facts if str(f.get("id") or "") != tid]
    if len(after) == len(facts):
        return False
    _save_all(after)
    return True


def clear_facts() -> int:
    facts = _load_all()
    cnt = len(facts)
    _save_all([])
    return cnt


def _extract_best_excerpt(text: str, tokens: list[str], window: int = 720) -> str:
    raw = str(text or "").strip()
    if len(raw) <= window:
        return raw
    norm = _strip_accents(raw)
    positions: list[int] = []
    for tok in tokens:
        idx = 0
        hits = 0
        while hits < 12:
            pos = norm.find(tok, idx)
            if pos < 0:
                break
            positions.append(pos)
            idx = pos + max(1, len(tok))
            hits += 1
    if not positions:
        return raw[:window].rstrip() + "..."
    positions.sort()
    best_pos = positions[0]
    best_score = -1
    half = window // 2
    # Choose window containing the highest count of unique tokens + total hits
    for p in positions[::max(1, len(positions) // 25)]:
        s0 = max(0, p - 120)
        s1 = min(len(norm), s0 + window)
        slice_n = norm[s0:s1]
        uniq = sum(1 for t in tokens if t in slice_n)
        hits = sum(1 for q in positions if s0 <= q < s1)
        sc = uniq * 10 + hits
        if sc > best_score:
            best_score = sc
            best_pos = p
    start = max(0, best_pos - half // 2)
    end = min(len(raw), start + window)
    if start > 0:
        sp = raw.find(" ", start)
        if 0 < sp - start < 40:
            start = sp + 1
    excerpt = raw[start:end].strip()
    if start > 0:
        excerpt = "..." + excerpt
    if end < len(raw):
        excerpt = excerpt + "..."
    return excerpt


def search_memory(query: str, max_results: int = 6) -> dict[str, Any]:
    q_raw = str(query or "").strip()
    q_norm = _strip_accents(q_raw)
    tokens = _tokenize(q_raw)
    facts = _load_all()
    convs = _load_archive()
    if not q_norm:
        return {
            "ok": True,
            "query": q_raw,
            "total_facts": len(facts),
            "total_conversations": len(convs),
            "results": [],
        }

    scored: list[dict[str, Any]] = []
    # Score facts
    for f in facts:
        title = str(f.get("key") or "")
        val = str(f.get("value") or "")
        tn = _strip_accents(title)
        vn = _strip_accents(val)
        sc = 0.0
        matched_toks = 0
        if q_norm in tn:
            sc += 25.0
        if q_norm in vn:
            sc += 14.0
        for tok in tokens:
            hit_t = tok in tn
            cnt_v = vn.count(tok)
            if hit_t or cnt_v:
                matched_toks += 1
            if hit_t:
                sc += 6.0
            if cnt_v:
                sc += 2.0 + min(4.0, (cnt_v - 1) * 0.5)
        if tokens and matched_toks == len(tokens):
            sc += 10.0
        if sc > 0:
            scored.append({
                "kind": "fact",
                "title": title,
                "category": str(f.get("category") or "fact"),
                "updated_at": str(f.get("updated_at") or f.get("created_at") or ""),
                "score": round(sc, 2),
                "excerpt": val[:720],
            })

    # Score full archived conversations
    for c in convs:
        title = str(c.get("title") or "")
        body = str(c.get("text") or "")
        tn = _strip_accents(title)
        bn = _strip_accents(body)
        sc = 0.0
        matched_toks = 0
        if q_norm in tn:
            sc += 25.0
        if q_norm in bn:
            sc += 14.0
        for tok in tokens:
            hit_t = tok in tn
            cnt_b = bn.count(tok)
            if hit_t or cnt_b:
                matched_toks += 1
            if hit_t:
                sc += 6.0
            if cnt_b:
                sc += 2.0 + min(4.0, (cnt_b - 1) * 0.5)
        if tokens and matched_toks == len(tokens):
            sc += 10.0
        if sc > 0:
            scored.append({
                "kind": "conversation",
                "title": title,
                "category": str(c.get("category") or "fact"),
                "updated_at": str(c.get("updated_at") or ""),
                "score": round(sc, 2),
                "excerpt": _extract_best_excerpt(body, tokens or [q_norm], window=720),
            })

    scored.sort(key=lambda r: (r["score"], r["updated_at"]), reverse=True)
    lim = max(1, min(20, int(max_results or 6)))
    return {
        "ok": True,
        "query": q_raw,
        "total_facts": len(facts),
        "total_conversations": len(convs),
        "results": scored[:lim],
    }


def build_memory_prompt_block(max_items: int = 24, query: str = "", lang: str = "") -> str:
    is_en = str(lang or cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    facts = _load_all()
    convs = _load_archive()
    if not facts and not convs:
        return ""

    # Prioritize profile summaries, preferences, relations, projects, and manual facts
    def _rank_fact(f: dict[str, Any]) -> tuple[int, str]:
        k = str(f.get("key") or "")
        cat = str(f.get("category") or "fact").lower()
        prio = 0 if "resumo de perfil importado" in k.lower() else (
            1 if cat in ("pref", "rela") else (2 if cat == "proj" else 3)
        )
        return (prio, str(f.get("updated_at") or ""))

    ranked = sorted(facts, key=lambda f: (_rank_fact(f)[0], -hash(str(f.get("id") or ""))))
    # Actually sort newest-first inside each priority group
    ranked.sort(key=lambda f: str(f.get("updated_at") or f.get("created_at") or ""), reverse=True)
    ranked.sort(key=lambda f: _rank_fact(f)[0])
    top_facts = [f for f in ranked if not _STALE_CONV_KEY_RE.match(str(f.get("key") or ""))][:max_items]

    sections: list[str] = []
    if top_facts:
        lines = [
            f"- [{str(f.get('category') or 'fact')}] {str(f.get('key') or '')}: {str(f.get('value') or '')[:220]}"
            for f in top_facts
        ]
        hdr_facts = "[LOCAL LONG-TERM MEMORY — USER SAVED FACTS]" if is_en else "[MEMÓRIA LOCAL DE LONGO PRAZO — FATOS SALVOS PELO USUÁRIO]"
        sections.append(hdr_facts + "\n" + "\n".join(lines))

    if convs:
        seen_titles: set[str] = set()
        titles: list[str] = []
        for c in convs:
            t = str(c.get("title") or "").strip()
            tn = _strip_accents(t)
            if not t or tn in seen_titles:
                continue
            seen_titles.add(tn)
            titles.append(t[:56])
            if len(titles) >= 75:
                break
        if titles:
            hdr_idx = (
                f"[IMPORTED CONVERSATIONS / PROJECTS INDEX ({len(convs)} conversations available via search_memory)]"
                if is_en
                else f"[ÍNDICE DE CONVERSAS/PROJETOS IMPORTADOS ({len(convs)} conversas disponíveis via search_memory)]"
            )
            sections.append(hdr_idx + "\n" + "; ".join(titles))

    if query and str(query).strip():
        sr = search_memory(query, max_results=4)
        hits = [h for h in (sr.get("results") or []) if h.get("score", 0) >= 6.0]
        if hits:
            rag_lines: list[str] = []
            budget = 3000
            for h in hits:
                chunk = f"### [{h['kind'].upper()}] {h['title']} ({h['updated_at']})\n{h['excerpt']}"
                if budget - len(chunk) < 0 and rag_lines:
                    break
                rag_lines.append(chunk[:budget])
                budget -= len(chunk)
            if rag_lines:
                hdr_rag = "[RELEVANT EXCERPTS RETRIEVED AUTOMATICALLY]" if is_en else "[TRECHOS RECUPERADOS DA MEMÓRIA PARA ESTA PERGUNTA]"
                sections.append(hdr_rag + "\n" + "\n\n".join(rag_lines))

    return "\n\n".join(sections)


def _guess_category(key: str, value: str) -> str:
    txt = _strip_accents(f"{key} {value}")
    if any(w in txt for w in ("projeto", "project", "cad", "solid", "catia", "hud", "galley", "app", "codigo", "python", "motor", "gravita", "malha", "espaco-tempo", "quantic", "arduino", "engenharia")):
        return "proj"
    if any(w in txt for w in ("pref", "gosto", "prefiro", "favorit", "sempre", "nunca", "idioma", "voz", "skin", "tema", "estilo", "resumo de perfil")):
        return "pref"
    if any(w in txt for w in ("pai", "mae", "esposa", "marido", "filh", "irma", "irmao", "amigo", "contato", "chefe", "equipe", "whatsapp")):
        return "rela"
    return "fact"


def _extract_facts_from_text(text: str, source_name: str) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    heading = Path(source_name).stem.replace("_", " ").replace("-", " ").strip()[:48] or "gemini"
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            h = line.lstrip("#").strip(" :—-")[:48]
            if h:
                heading = h
            continue
        cleaned = re.sub(r"^[-*•\d.)]+\s+", "", line).strip()
        cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
        if len(cleaned) < 6:
            continue
        key = ""
        val = ""
        m_sep = re.match(r"^([^:]{2,56}):\s+(.{3,})$", cleaned)
        if m_sep and not m_sep.group(1).lower().startswith(("http", "https", "www")):
            key = m_sep.group(1).strip()
            val = m_sep.group(2).strip()
        elif re.match(r"^[-*•]\s+", line) or len(cleaned) >= 18:
            words = cleaned.split()[:5]
            key = f"{heading}: {' '.join(words)}"[:60].strip(" ,.!?:;")
            val = cleaned[:1200]
        else:
            continue
        sig = _norm_key(f"{key}|{val[:120]}")
        if sig in seen:
            continue
        seen.add(sig)
        found.append((key[:64], val[:1200], _guess_category(key, val)))
        if len(found) >= 80:
            break
    return found


def _extract_chatgpt_conversations(data: Any, source_name: str) -> list[dict[str, Any]]:
    if not isinstance(data, list) or not data:
        return []
    sample = data[0]
    if not isinstance(sample, dict) or not isinstance(sample.get("mapping"), dict):
        return []

    out: list[dict[str, Any]] = []
    for conv in data:
        if not isinstance(conv, dict):
            continue
        mapping = conv.get("mapping")
        if not isinstance(mapping, dict):
            continue
        title = re.sub(r"\s+", " ", str(conv.get("title") or "Conversa sem título")).strip()[:120]
        msgs: list[tuple[float, int, str, str]] = []
        order_idx = 0
        for node in mapping.values():
            order_idx += 1
            if not isinstance(node, dict):
                continue
            m = node.get("message")
            if not isinstance(m, dict):
                continue
            role = str(((m.get("author") or {}).get("role")) or "").strip().lower()
            if role not in ("user", "assistant"):
                continue
            parts = ((m.get("content") or {}).get("parts")) or []
            if not isinstance(parts, list):
                continue
            txt_parts = [p.strip() for p in parts if isinstance(p, str) and p.strip()]
            if not txt_parts:
                continue
            joined = re.sub(r"\s+", " ", "\n".join(txt_parts)).strip()
            if len(joined) < 2:
                continue
            ct = m.get("create_time")
            ts_val = float(ct) if isinstance(ct, (int, float)) else 0.0
            msgs.append((ts_val, order_idx, role, joined))
        if not msgs:
            continue
        msgs.sort(key=lambda x: (x[0] if x[0] > 0 else 1e18, x[1]))

        lines: list[str] = []
        total_len = 0
        first_user = ""
        first_asst = ""
        for _ts, _ord, role, txt in msgs:
            tag = "[Usuário]" if role == "user" else "[IA]"
            if role == "user" and not first_user:
                first_user = txt[:160]
            if role == "assistant" and not first_asst:
                first_asst = txt[:180]
            seg = f"{tag} {txt}"
            if total_len + len(seg) > 24000:
                rem = 24000 - total_len
                if rem > 80:
                    lines.append(seg[:rem])
                break
            lines.append(seg)
            total_len += len(seg) + 1

        full_text = "\n".join(lines).strip()
        if not full_text:
            continue
        summary_parts = []
        if first_user:
            summary_parts.append(first_user)
        if first_asst:
            summary_parts.append(first_asst)
        summary = " | ".join(summary_parts)[:260] or full_text[:260]
        upd = _ts_to_iso(conv.get("update_time") or conv.get("create_time"))
        cid = str(conv.get("conversation_id") or conv.get("id") or _make_id(f"{source_name}:{title}:{upd}"))[:40]
        out.append({
            "id": cid,
            "title": title,
            "updated_at": upd,
            "category": _guess_category(title, full_text[:800]),
            "source": source_name,
            "msg_count": len(msgs),
            "summary": summary,
            "text": full_text,
        })
    return out


def _extract_conversation_summaries(data: Any) -> list[tuple[str, str, str]]:
    if not isinstance(data, list) or not data:
        return []
    found: list[tuple[str, str, str]] = []
    idx = 0
    for item in data:
        if not isinstance(item, dict):
            continue
        for v in item.values():
            if not isinstance(v, str) or "memory" not in v:
                continue
            try:
                inner = json.loads(v)
            except Exception:
                continue
            if not isinstance(inner, dict):
                continue
            mem = str(inner.get("memory") or "").strip()
            if not mem:
                continue
            reason = str(inner.get("reason") or "").strip()
            idx += 1
            val = f"{mem} | {reason}" if reason else mem
            found.append((f"Resumo de Perfil Importado #{idx}", val[:1400], "pref"))
    return found


def _extract_facts_from_json(data: Any, source_name: str) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    stem = Path(source_name).stem.replace("_", " ").strip()[:40] or "gemini"

    def _push(k: str, v: str, c: str = "") -> None:
        v_s = re.sub(r"\s+", " ", str(v or "")).strip()
        k_s = re.sub(r"\s+", " ", str(k or "")).strip()
        if len(v_s) < 3:
            return
        if not k_s:
            k_s = " ".join(v_s.split()[:5]).strip(" ,.!?:;")[:60] or stem
        cat = c if c in _VALID_CATEGORIES else _guess_category(k_s, v_s)
        found.append((k_s[:64], v_s[:1200], cat))

    if isinstance(data, dict):
        if isinstance(data.get("facts"), list):
            return _extract_facts_from_json(data["facts"], source_name)
        if isinstance(data.get("memories"), list):
            return _extract_facts_from_json(data["memories"], source_name)
        if isinstance(data.get("items"), list):
            return _extract_facts_from_json(data["items"], source_name)
        for k, v in data.items():
            if len(found) >= 120:
                break
            if isinstance(v, (str, int, float, bool)):
                _push(str(k), str(v))
            elif isinstance(v, dict):
                val = v.get("value") or v.get("content") or v.get("text") or v.get("summary") or ""
                if val:
                    _push(str(v.get("key") or v.get("title") or k), str(val), str(v.get("category") or ""))
            elif isinstance(v, list):
                for idx, item in enumerate(v[:20]):
                    if isinstance(item, str):
                        _push(f"{k} #{idx + 1}", item)
                    elif isinstance(item, dict):
                        val = item.get("value") or item.get("content") or item.get("text") or item.get("title") or ""
                        if val:
                            _push(str(item.get("key") or item.get("title") or f"{k} #{idx + 1}"), str(val), str(item.get("category") or ""))
        return found

    if isinstance(data, list):
        for idx, item in enumerate(data[:120]):
            if len(found) >= 120:
                break
            if isinstance(item, str):
                _push(f"{stem} #{idx + 1}", item)
            elif isinstance(item, dict):
                title = str(item.get("key") or item.get("title") or item.get("name") or item.get("header") or "").strip()
                val = str(item.get("value") or item.get("content") or item.get("text") or item.get("memory") or "").strip()
                if not val and isinstance(item.get("safeHtmlItem"), list) and item["safeHtmlItem"]:
                    raw_h = str(item["safeHtmlItem"][0].get("html") or "")
                    val = re.sub(r"<[^>]+>", " ", html_lib.unescape(raw_h))
                if not val and isinstance(item.get("subtitles"), list) and item["subtitles"]:
                    val = " · ".join(str(s.get("name") or "") for s in item["subtitles"][:3] if isinstance(s, dict))
                if not val and title:
                    val = title
                    title = f"{stem} #{idx + 1}"
                if val:
                    _push(title or f"{stem} #{idx + 1}", val, str(item.get("category") or ""))
    return found


def _inspect_dat_media(fp: Path) -> str:
    try:
        with fp.open("rb") as fh:
            hdr = fh.read(16)
        if hdr.startswith(b"\xff\xd8\xff"):
            return "jpeg"
        if hdr.startswith(b"\x89PNG"):
            return "png"
        if hdr.startswith(b"RIFF") and b"WEBP" in hdr:
            return "webp"
        if hdr.startswith(b"%PDF"):
            return "pdf"
        if b"ftyp" in hdr[:12]:
            return "mp4"
    except Exception:
        pass
    return ""


def import_memory_folder(folder_path: str) -> dict[str, Any]:
    raw = str(folder_path or "").strip().strip('"')
    if not raw:
        return {"ok": False, "error": "Informe ou selecione uma pasta de memória do Gemini."}
    target = Path(raw).expanduser()
    if not target.is_dir():
        return {"ok": False, "error": f"Pasta não encontrada: {raw}"}

    cfg.save_config({"gemini_memory_dir": str(target.resolve())})
    allowed_exts = {".json", ".md", ".txt", ".html", ".htm"}
    max_files = 180
    max_text_bytes = 5 * 1024 * 1024
    max_json_bytes = 40 * 1024 * 1024
    max_imported = 150

    files_scanned = 0
    files_skipped = 0
    media_attachments = 0
    extracted_facts: list[tuple[str, str, str]] = []
    archive_entries: list[dict[str, Any]] = []
    errors: list[str] = []

    try:
        all_files = sorted(
            (p for p in target.rglob("*") if p.is_file()),
            key=lambda p: p.stat().st_mtime if p.exists() else 0,
            reverse=True,
        )
    except Exception as exc:
        return {"ok": False, "error": f"Falha ao ler pasta: {exc}"}

    for fp in all_files:
        ext = fp.suffix.lower()
        name_low = fp.name.lower()
        if ext == ".dat":
            if _inspect_dat_media(fp):
                media_attachments += 1
            else:
                media_attachments += 1
            continue
        if ext not in allowed_exts:
            continue
        if name_low in _NOISE_FILES:
            files_skipped += 1
            continue
        if files_scanned >= max_files:
            files_skipped += 1
            continue

        try:
            fsize = fp.stat().st_size
            limit_bytes = max_json_bytes if ext == ".json" else max_text_bytes
            if fsize > limit_bytes:
                files_skipped += 1
                continue
            files_scanned += 1
            raw_text = fp.read_text(encoding="utf-8", errors="replace")
            if ext == ".json":
                data = json.loads(raw_text)
                if "conversation_summaries" in name_low:
                    sum_facts = _extract_conversation_summaries(data)
                    if sum_facts:
                        extracted_facts.extend(sum_facts)
                        continue
                conv_list = _extract_chatgpt_conversations(data, fp.name)
                if conv_list:
                    archive_entries.extend(conv_list)
                    continue
                extracted_facts.extend(_extract_facts_from_json(data, fp.name))
            elif ext in (".html", ".htm"):
                plain = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_text, flags=re.S | re.I)
                plain = re.sub(r"<(br|p|div|li|tr|h[1-6])[^>]*>", "\n", plain, flags=re.I)
                plain = re.sub(r"<[^>]+>", " ", plain)
                plain = html_lib.unescape(plain)
                plain = re.sub(r"[ \t]+", " ", plain)
                extracted_facts.extend(_extract_facts_from_text(plain, fp.name))
            else:
                extracted_facts.extend(_extract_facts_from_text(raw_text, fp.name))
        except Exception as exc:
            errors.append(f"{fp.name}: {exc}")

    # Deduplicate and save full conversation archive
    seen_cids: set[str] = set()
    dedup_archive: list[dict[str, Any]] = []
    archive_entries.sort(key=lambda c: str(c.get("updated_at") or ""), reverse=True)
    for c in archive_entries:
        cid = str(c.get("id") or "")
        if cid and cid in seen_cids:
            continue
        if cid:
            seen_cids.add(cid)
        dedup_archive.append(c)
    if dedup_archive:
        _save_archive(dedup_archive)

    # Remove stale bare-title entries ("conversations-000 #90") before upserting clean facts
    cleaned_existing = [f for f in _load_all() if not _STALE_CONV_KEY_RE.match(str(f.get("key") or ""))]
    _save_all(cleaned_existing)

    # Add up to 40 key project/recent conversation summaries as clean facts in long_term_memory.json
    proj_first = sorted(
        dedup_archive,
        key=lambda c: (0 if c.get("category") == "proj" else 1, -int(c.get("msg_count") or 0)),
    )
    for c in proj_first[:40]:
        extracted_facts.append((
            str(c.get("title") or "Projeto")[:64],
            str(c.get("summary") or "")[:400],
            str(c.get("category") or "proj"),
        ))

    imported = 0
    seen_keys: set[str] = set()
    for k, v, cat in extracted_facts:
        nk = _norm_key(k)
        if not nk or nk in seen_keys:
            continue
        seen_keys.add(nk)
        try:
            add_fact(k, v, category=cat)
            imported += 1
        except Exception:
            continue
        if imported >= max_imported:
            break

    total_convs = len(_load_archive())
    parts = [f"{imported} fato(s) salvo(s)"]
    if dedup_archive:
        parts.append(f"{len(dedup_archive)} conversa(s) indexada(s) em texto completo")
    if media_attachments:
        parts.append(f"{media_attachments} anexo(s) .dat detectado(s)")
    summary_msg = f"Importação concluída: {', '.join(parts)} ({files_scanned} arquivo(s) lido(s))."

    return {
        "ok": True,
        "gemini_memory_dir": str(target.resolve()),
        "files_scanned": files_scanned,
        "files_skipped": files_skipped,
        "imported": imported,
        "conversations_indexed": len(dedup_archive),
        "archive_conversations_count": total_convs,
        "media_attachments": media_attachments,
        "errors": errors[:5],
        "facts": list_facts(limit=250),
        "message": summary_msg if (imported or dedup_archive) else f"Nenhum fato novo encontrado em {files_scanned} arquivo(s).",
    }
