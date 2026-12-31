"""
Morning Brief ("Resumo Matinal") builder for JARVIS Tactical Clean HUD.
Generates a warm, natural spoken PT-BR briefing with greeting, date/time,
pending reminders, recent notes, recent remembered project facts, and system status.
100% original MIT-licensed clean-room code.
"""
from __future__ import annotations

import re as _re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any

from jarvis_core import config as cfg
from jarvis_core import hardware_autonomy as hw_auto
from jarvis_core import long_term_memory as ltmem
from jarvis_core import permissions as perms_mod


def _fetch_top_news(is_en: bool = False, max_items: int = 3, timeout_s: float = 3.5) -> list[str]:
    """Fetch top headlines from Google News RSS (stdlib only, non-fatal)."""
    if not perms_mod.is_allowed("internet"):
        return []
    url = (
        "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"
        if is_en
        else "https://news.google.com/rss?hl=pt-BR&gl=BR&ceid=BR:pt-419"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            xml_bytes = resp.read(250000)
        root = ET.fromstring(xml_bytes)
        out: list[str] = []
        for item in root.findall("./channel/item"):
            title_el = item.find("title")
            if title_el is None or not title_el.text:
                continue
            title = _re.sub(r"\s+-\s+[^-]{2,45}$", "", title_el.text.strip())
            if len(title) >= 12:
                out.append(title[:110])
            if len(out) >= max_items:
                break
        return out
    except Exception:
        return []


def _fetch_top_news_ptbr(max_items: int = 3, timeout_s: float = 3.5) -> list[str]:
    return _fetch_top_news(is_en=False, max_items=max_items, timeout_s=timeout_s)


def build_morning_brief(mark_shown: bool = False, include_news: bool = True) -> dict[str, Any]:
    app_cfg = cfg.load_config()
    is_en = str(app_cfg.get("language") or "pt-BR").strip().lower().startswith("en")
    now = datetime.now()
    hour = now.hour
    if is_en:
        greet = "Good morning" if 5 <= hour < 12 else ("Good afternoon" if 12 <= hour < 18 else "Good evening")
    else:
        greet = "Bom dia" if 5 <= hour < 12 else ("Boa tarde" if 12 <= hour < 18 else "Boa noite")

    cmd_name = str(app_cfg.get("commander_name") or "").strip().split(" ", 1)[0]
    who = f", {cmd_name}" if cmd_name else ""
    date_str = now.strftime("%Y-%m-%d" if is_en else "%d/%m/%Y")
    time_str = now.strftime("%H:%M")

    # Reminders & Notes
    rem_count = 0
    note_count = 0
    rem_preview = ""
    try:
        from jarvis_plugins import reminders_notes as rn
        store = rn.load_store()
        rems = store.get("reminders") or []
        notes = store.get("notes") or []
        rem_count = len(rems)
        note_count = len(notes)
        if rems:
            top = str(rems[0].get("text") or "").strip()
            if top:
                rem_preview = (
                    f" Next reminder: {top[:70]}."
                    if is_en
                    else f" O próximo lembrete é: {top[:70]}."
                )
    except Exception:
        pass

    # Long-term memory (skip legacy bare-title import keys & include deep archive count)
    _stale_rx = _re.compile(r"^conversations-\d+\s+#\d+$", _re.I)
    stats = ltmem.get_archive_stats()
    all_facts = [f for f in ltmem.list_facts(limit=200) if not _stale_rx.match(str(f.get("key") or ""))]
    facts = all_facts[:3]
    mem_line = ""
    if facts or stats.get("conversations_count"):
        keys = ", ".join(str(f.get("key") or "") for f in facts if f.get("key"))
        conv_cnt = int(stats.get("conversations_count") or 0)
        parts_m = []
        if is_en:
            if all_facts:
                parts_m.append(f"{len(all_facts)} facts in local memory" + (f" (including {keys})" if keys else ""))
            if conv_cnt > 0:
                parts_m.append(f"{conv_cnt} imported conversations in memory archive")
            if parts_m:
                mem_line = " I have " + " and ".join(parts_m) + "."
        else:
            if all_facts:
                parts_m.append(f"{len(all_facts)} fatos na memória local" + (f" (incluindo {keys})" if keys else ""))
            if conv_cnt > 0:
                parts_m.append(f"{conv_cnt} conversas importadas no arquivo de memória")
            if parts_m:
                mem_line = " Tenho " + " e ".join(parts_m) + "."

    # Top headlines (fast RSS, non-blocking fallback)
    headlines = (
        (_fetch_top_news(is_en=True, max_items=3) if is_en else _fetch_top_news_ptbr(max_items=3))
        if include_news
        else []
    )
    news_line = ""
    if headlines:
        joined = ". ".join(headlines)
        news_line = f" Top headlines today: {joined}." if is_en else f" Principais notícias de hoje: {joined}."

    ram_tot, ram_avail = hw_auto._ram_info_gb()
    if is_en:
        ai_lbl = "Gemini Online" if cfg.has_gemini_api_key() else "initial mode without a Gemini key"
        rem_lbl = "1 active reminder" if rem_count == 1 else f"{rem_count} active reminders"
        note_lbl = "1 saved note" if note_count == 1 else f"{note_count} saved notes"
        text = (
            f"{greet}{who}. It is {time_str} on {date_str}. "
            f"Systems are ready in {ai_lbl}, with {ram_avail:.1f} gigabytes of RAM free out of {ram_tot:.1f}. "
            f"You have {rem_lbl} and {note_lbl}.{rem_preview}{mem_line}{news_line}"
        )
    else:
        ai_lbl = "Gemini Online" if cfg.has_gemini_api_key() else "modo inicial sem chave Gemini"
        rem_lbl = "1 lembrete ativo" if rem_count == 1 else f"{rem_count} lembretes ativos"
        note_lbl = "1 nota salva" if note_count == 1 else f"{note_count} notas salvas"
        text = (
            f"{greet}{who}. Agora são {time_str} do dia {date_str}. "
            f"Sistemas prontos em {ai_lbl}, com {ram_avail:.1f} gigabytes de memória RAM livres de {ram_tot:.1f}. "
            f"Você tem {rem_lbl} e {note_lbl}.{rem_preview}{mem_line}{news_line}"
        )
    today = now.strftime("%Y-%m-%d")
    if mark_shown:
        cfg.save_config({"morning_brief_last_date": today})

    return {
        "ok": True,
        "date": today,
        "time": time_str,
        "text": text,
        "headlines": headlines,
        "reminders_count": rem_count,
        "notes_count": note_count,
        "facts_count": len(all_facts),
        "conversations_count": int(stats.get("conversations_count") or 0),
    }
