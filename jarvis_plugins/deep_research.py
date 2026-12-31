"""
Deep Research 5-Stage Verified Engine (ported from ULTRON core/tasks/research.py)
Stages enforced in code:
  1. PLAN        - Break question into focused sub-queries
  2. INVESTIGATE - Search live web (ddgs) & fetch real page text
  3. REVIEW      - Expand thin coverage with follow-up query if needed
  4. WRITE       - Synthesize structured report using ONLY collected sources
  5. VERIFY      - Cross-check citations and append verified numbered source list
"""
from __future__ import annotations

import html as _html
import re
import threading
import time
import urllib.request
from pathlib import Path

PLUGIN = {
    "name": "deep_research",
    "brief": "Pesquisa Profunda em 5 estágios (PLAN→INVESTIGATE→REVIEW→WRITE→VERIFY) com fontes verificadas.",
    "tier": "core",
    "description": (
        "Executa pesquisa profunda estruturada em 5 estágios (PLAN, INVESTIGATE, REVIEW, WRITE, VERIFY) "
        "lendo páginas reais da web e garantindo citações verificadas sem inventar fontes."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "topic": {
                "type": "STRING",
                "description": "Tema, pergunta técnica, comparação ou assunto para pesquisar profundamente.",
            },
            "max_sources": {
                "type": "INTEGER",
                "description": "Número máximo de fontes reais a ler (padrão 5, máx 8).",
            },
        },
        "required": ["topic"],
    },
}

_REPORTS_DIR = Path(r".\memory\research_reports")


def _fetch_page_text(url: str, timeout: float = 7.0) -> str:
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JARVIS-Research/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(140_000).decode("utf-8", errors="ignore")
        raw = re.sub(r"<(script|style|noscript|svg)[^>]*>[\s\S]*?</\1>", " ", raw, flags=re.I)
        txt = re.sub(r"<[^>]+>", " ", raw)
        txt = _html.unescape(re.sub(r"\s+", " ", txt)).strip()
        return txt[:3200]
    except Exception:
        return ""


def _ddg_search(query: str, max_results: int = 5) -> list[dict]:
    try:
        from ddgs import DDGS
        with DDGS() as ddgs:
            return list(ddgs.text(query, max_results=max_results))
    except Exception:
        return []


def run_five_stage_research(topic: str, max_sources: int = 5, player=None) -> dict:
    t0 = time.time()
    max_sources = max(2, min(8, int(max_sources or 5)))

    # 1) PLAN
    sub_queries = [
        topic,
        f"{topic} análise técnica comparação especificações",
    ]
    if player:
        try:
            player.write_log(f"[DeepResearch] 1/5 PLAN: {len(sub_queries)} frentes para '{topic[:60]}'")
        except Exception:
            pass

    # 2) INVESTIGATE
    seen_urls: set[str] = set()
    sources: list[dict] = []
    for q in sub_queries:
        for r in _ddg_search(q, max_results=max_sources):
            url = (r.get("href") or r.get("link") or "").strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            title = (r.get("title") or url).strip()
            snippet = (r.get("body") or r.get("snippet") or "").strip()
            page_txt = _fetch_page_text(url)
            sources.append({
                "id": len(sources) + 1,
                "title": title,
                "url": url,
                "snippet": snippet,
                "extract": page_txt[:1500] if page_txt else snippet,
                "verified_page": bool(page_txt),
            })
            if len(sources) >= max_sources:
                break
        if len(sources) >= max_sources:
            break

    # 3) REVIEW (if coverage is thin, broaden once)
    if len(sources) < 3:
        for r in _ddg_search(f"{topic} guia resumo 2026", max_results=4):
            url = (r.get("href") or r.get("link") or "").strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            page_txt = _fetch_page_text(url)
            sources.append({
                "id": len(sources) + 1,
                "title": (r.get("title") or url).strip(),
                "url": url,
                "snippet": (r.get("body") or "").strip(),
                "extract": page_txt[:1200] if page_txt else (r.get("body") or "").strip(),
                "verified_page": bool(page_txt),
            })
            if len(sources) >= max_sources:
                break

    # 4) WRITE (synthesize via core.gemini / local LLM if available, fallback to structured digest)
    evidence_block = "\n\n".join(
        f"[{s['id']}] {s['title']} ({s['url']})\n{s['extract'][:700]}"
        for s in sources
    )
    summary = ""
    try:
        from jarvis_core import gemini_client as gemini
        prompt = (
            f"Você é o motor de Pesquisa Profunda em 5 estágios do JARVIS. "
            f"Escreva um relatório objetivo e técnico em Português do Brasil sobre: '{topic}'.\n"
            f"REGRAS OBRIGATÓRIAS:\n"
            f"- Use APENAS as evidências numeradas abaixo [1]..[{len(sources)}].\n"
            f"- Cite os números [1], [2], etc. ao lado de cada afirmação.\n"
            f"- NÃO invente fontes nem números fora do intervalo 1..{len(sources)}.\n\n"
            f"EVIDÊNCIAS COLETADAS:\n{evidence_block}"
        )
        summary = (gemini.text(prompt, tier=gemini.SMART) or "").strip()
    except Exception:
        summary = ""

    if not summary:
        summary = "Principais achados coletados:\n" + "\n".join(
            f"- [{s['id']}] {s['title']}: {s['snippet'][:240]}" for s in sources
        )

    # 5) VERIFY (strip invalid citations + append machine-verified source table)
    valid_ids = {s["id"] for s in sources}
    def _check_cite(m):
        n = int(m.group(1))
        return m.group(0) if n in valid_ids else ""
    summary = re.sub(r"\[(\d+)\]", _check_cite, summary)

    verified_count = sum(1 for s in sources if s["verified_page"])
    sources_md = "\n".join(
        f"[{s['id']}] {s['title']} {'✓ página lida' if s['verified_page'] else '• resumo'} — {s['url']}"
        for s in sources
    )
    elapsed = round(time.time() - t0, 1)
    full_report = (
        f"PESQUISA PROFUNDA (5 ESTÁGIOS) — {topic}\n"
        f"Fontes coletadas: {len(sources)} ({verified_count} páginas lidas na íntegra) · {elapsed}s\n\n"
        f"{summary}\n\nFONTES VERIFICADAS:\n{sources_md}"
    )

    try:
        _REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", topic[:40]).strip("_") or "pesquisa"
        (_REPORTS_DIR / f"{int(time.time())}_{slug}.md").write_text(full_report, encoding="utf-8")
    except Exception:
        pass

    return {
        "topic": topic,
        "report": full_report,
        "summary": summary,
        "sources": sources,
        "verified_count": verified_count,
        "elapsed": elapsed,
    }


def run(parameters: dict, player=None, session_memory=None) -> str:
    topic = str((parameters or {}).get("topic") or "").strip()
    if not topic:
        return "Me diga qual assunto você quer que eu pesquise em profundidade."
    max_sources = int((parameters or {}).get("max_sources") or 5)

    def _worker():
        res = run_five_stage_research(topic, max_sources=max_sources, player=player)
        if player:
            try:
                player.show_content(f"PESQUISA 5 ESTÁGIOS: {topic[:36]}", res["report"][:3900])
                player.write_log(
                    f"[DeepResearch] Concluído ({res['verified_count']}/{len(res['sources'])} páginas verificadas em {res['elapsed']}s)."
                )
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()
    return f"Iniciei a pesquisa profunda em 5 estágios sobre {topic} em segundo plano. O relatório verificado vai aparecer na tela em instantes."
