"""
Clean-room YouTube active tab controller plugin for JARVIS Tactical Clean HUD.
Focuses an open non-HUD browser tab with YouTube, blurs the address/search bar
via a safe left-gutter click so hotkeys (fullscreen 'f', pause 'k', mute 'm')
work on the FIRST attempt, separates Windows System Volume from Browser/YouTube
Volume (via WASAPI audio_mixer + player 'm'/slider), and plays/switches videos
deterministically via 4 layers:
  1) Windows-MCP DOM Accessibility Tree (JSON-unwrapped, multi-monitor safe)
  2) Multimodal Gemini Vision click on the exact YouTube window screenshot
  3) Direct YouTube watch URL resolution (watch?v=<id>, full 2.2 MB chunked read)
  4) Calibrated grid coordinates fallback (1..6) ONLY when no title query was given.
100% original MIT-licensed clean-room code.
"""
from __future__ import annotations

import ctypes
import io
import json
import os
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from typing import Any

from jarvis_core import audio_mixer as amix
from jarvis_core import browser_control as bctrl
from jarvis_core import config as cfg
from jarvis_core import gemini_client as gclient
from jarvis_core import mcp_client
from jarvis_core import permissions as perms_mod
from jarvis_core import runtime_log as rlog
from jarvis_plugins import desktop_automation as dauto

PLUGIN = {
    "name": "youtube_controller",
    "tier": "standard",
    "brief": "Controla a aba ativa do YouTube: escolher/dar play no vídeo da tela, trocar vídeo, tela cheia, volume real, scroll, legendas e velocidade.",
    "description": (
        "Localiza e foca a janela do navegador com YouTube (ignorando o HUD), escolhe e dá play "
        "em vídeos visíveis na tela via Windows-MCP DOM (por título ou posição 1º/2º/3º), "
        "resolve URLs watch?v= diretas, troca vídeos com fallback na barra lateral e controla "
        "volume global real do Windows sem rolar a página."
    ),
}

_VK_VOLUME_MUTE = 0xAD
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_UP = 0xAF

# (modifier_vk_or_0, main_vk, taps, label_pt)
_YT_ACTIONS: dict[str, tuple[int, int, int, str]] = {
    "play_pause": (0, 0x4B, 1, "Alternado play/pause no YouTube."),
    "pause": (0, 0x4B, 1, "Pausado no YouTube."),
    "resume": (0, 0x4B, 1, "Retomado no YouTube."),
    "play": (0, 0x4B, 1, "Reprodução retomada no YouTube."),
    "next": (0x10, 0x4E, 1, "Avançado para o próximo vídeo no YouTube."),
    "previous": (0x10, 0x50, 1, "Voltado para o vídeo anterior no YouTube."),
    "prev": (0x10, 0x50, 1, "Voltado para o vídeo anterior no YouTube."),
    "forward": (0, 0x4C, 1, "Avançado 10 segundos no YouTube."),
    "rewind": (0, 0x4A, 1, "Voltado 10 segundos no YouTube."),
    "forward_5": (0, 0x27, 1, "Avançado 5 segundos no YouTube."),
    "rewind_5": (0, 0x25, 1, "Voltado 5 segundos no YouTube."),
    "captions": (0, 0x43, 1, "Legendas alternadas no YouTube."),
    "fullscreen": (0, 0x46, 1, "Tela cheia alternada no YouTube."),
    "theater": (0, 0x54, 1, "Modo teatro alternado no YouTube."),
    "miniplayer": (0, 0x49, 1, "Miniplayer alternado no YouTube."),
    "restart": (0, 0x30, 1, "Vídeo reiniciado do começo no YouTube."),
    "page_down": (0, 0x22, 1, "Rolei uma página para baixo no YouTube."),
    "page_up": (0, 0x21, 1, "Rolei uma página para cima no YouTube."),
}

_NAV_NOISE_EXACT = {
    "youtube", "youtube home", "inicio", "shorts", "inscricoes", "voce", "historico",
    "pesquisar", "search", "fazer login", "sign in", "menu", "guia", "notificacoes",
    "criar", "pular navegacao", "skip navigation", "limpar", "clear", "filtros",
    "todos", "ao vivo", "musica", "jogos", "noticias", "esportes", "podcasts",
    "mais", "mostrar mais", "enviar", "comentar", "compartilhar", "salvar",
    "gostei", "nao gostei", "inscrever-se", "subscribe", "configuracoes", "settings",
    "playlist", "mix", "reproduzir tudo", "play all", "enviar feedback", "ajuda",
    "em alta", "explorar", "biblioteca", "assistir mais tarde", "videos com gostei",
    "pesquisar com sua voz", "voice search", "fechar", "close", "voltar", "back",
    "nova guia", "new tab", "recarregar", "reload", "avancar", "forward",
}

_STOP_WORDS = {
    "de", "da", "do", "das", "dos", "e", "em", "no", "na", "nos", "nas", "o", "a",
    "os", "as", "um", "uma", "por", "para", "com", "que", "sobre", "esse", "essa",
    "aquele", "aquela", "video", "youtube", "play", "clica", "clicar", "abre", "abrir",
    "primeiro", "segundo", "terceiro", "quarto", "quinto", "sexto",
}

_GRID_SLOTS = (
    (0.30, 0.42),
    (0.56, 0.42),
    (0.80, 0.42),
    (0.30, 0.76),
    (0.56, 0.76),
    (0.80, 0.76),
)


def _norm_text(s: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(s or ""))
    clean = "".join(ch for ch in nfkd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", clean).strip().lower()


def _send_vk_combo(mod_vk: int, key_vk: int, taps: int = 1) -> None:
    u32 = ctypes.windll.user32
    for _ in range(max(1, taps)):
        if mod_vk:
            u32.keybd_event(mod_vk, 0, 0, 0)
            time.sleep(0.02)
        u32.keybd_event(key_vk, 0, 0, 0)
        time.sleep(0.02)
        u32.keybd_event(key_vk, 0, 2, 0)
        if mod_vk:
            time.sleep(0.02)
            u32.keybd_event(mod_vk, 0, 2, 0)
        time.sleep(0.04)


def _focus_youtube_viewport(hwnd: int) -> bool:
    """Click safe left margin gutter inside the YouTube browser client area to blur address/search bar."""
    rect = dauto.get_client_rect_screen(hwnd)
    if not rect:
        return False
    left, top, w, h = rect
    gx = left + max(8, min(20, int(w * 0.015)))
    gy = top + max(130, min(240, int(h * 0.30)))
    ok = dauto.click_screen(gx, gy)
    if ok:
        time.sleep(0.08)
    return ok


def _is_youtube_listing_title(title: str) -> bool:
    """True when the YouTube tab appears to be on the Home feed or Search Results instead of watching a video."""
    t = re.sub(r"^\(\d+\+?\)\s*", "", str(title or "").strip())
    low = _norm_text(t)
    # Strip trailing browser suffix (Edge / Chrome / Brave / Firefox / Opera)
    low = re.sub(r"\s*[—\-–]\s*(?:microsoft\s+edge|google\s+chrome|brave|mozilla\s+firefox|opera|pessoal|personal).*$", "", low).strip()
    low = re.sub(r"\s+e\s+mais\s+\d+\s+paginas?.*$", "", low).strip()
    low = re.sub(r"\s*[—\-–]\s*pessoal.*$", "", low).strip()
    if low in ("youtube", "inicio - youtube", "home - youtube"):
        return True
    if "results?search_query" in low or " - pesquisa" in low or " - search" in low:
        return True
    return False


def _unwrap_snapshot_text(snapshot_text: Any) -> str:
    """Unwrap JSON-escaped string or list-of-strings returned by windows-mcp Snapshot."""
    raw = str(snapshot_text or "")
    stripped = raw.lstrip()
    if stripped.startswith(("[", '"')):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return "\n".join(str(item) for item in parsed)
            if isinstance(parsed, str):
                return parsed
        except Exception:
            pass
    return raw


def _parse_dom_candidates(
    snapshot_text: str,
    rect: tuple[int, int, int, int] | None = None,
) -> list[dict[str, Any]]:
    """
    Parse interactive DOM/UIA elements from windows-mcp Snapshot(use_dom=True) text.
    Unwraps JSON-escaped payloads and supports negative X coordinates (multi-monitor).
    """
    candidates: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, int, int]] = set()
    raw = _unwrap_snapshot_text(snapshot_text)
    min_y = (int(rect[1]) + 95) if rect else 95

    for ln in raw.splitlines():
        line = ln.strip()
        if not line:
            continue
        # Extract coordinate tuple (x, y) — allows negative X on secondary monitors
        coord_m = re.search(r"\((-?\d{1,5})\s*,\s*(-?\d{1,5})\)", line)
        cx = int(coord_m.group(1)) if coord_m else -99999
        cy = int(coord_m.group(2)) if coord_m else -99999

        label_num: int | None = None
        name = ""

        # Pattern A: Label: 12 ... Name: "Some Video Title"
        lbl_m = re.search(r"\blabel\s*[:=]\s*(\d+)\b", line, re.I)
        nm_m = re.search(r"\bname\s*[:=]\s*['\"]([^'\"]{4,180})['\"]", line, re.I)
        if not nm_m:
            nm_m = re.search(r"\bname\s*[:=]\s*([^|,\[\(\n]{4,160})", line, re.I)
        if lbl_m:
            label_num = int(lbl_m.group(1))
        if nm_m:
            name = nm_m.group(1).strip()

        # Pattern B: Markdown/ASCII table row:  12 | Hyperlink | Video Title | (450, 320)
        if not name and "|" in line:
            cols = [c.strip() for c in line.split("|") if c.strip()]
            if len(cols) >= 3 and cols[0].isdigit():
                label_num = int(cols[0])
                name = cols[2] if len(cols) >= 3 else cols[1]
            elif len(cols) >= 2 and re.match(r"^\d+$", cols[0]):
                label_num = int(cols[0])
                name = cols[1]

        # Pattern C: "12. Video Title ... (x, y)" or "[12] Video Title (x, y)"
        if not name:
            p_m = re.match(r"^\[?(\d{1,4})\]?[.)]?\s+(.+?)(?:\s+\(-?\d{1,5}\s*,\s*-?\d{1,5}\))?$", line)
            if p_m:
                label_num = int(p_m.group(1))
                name = p_m.group(2).strip(" -|\"'")

        if not name:
            continue
        name = re.sub(r"\s*(?:ControlType|Role|Handle|Depth|Status|Coords)\s*[:=].*$", "", name, flags=re.I).strip()
        if len(name) < 8:
            continue
        norm = _norm_text(name)
        if norm in _NAV_NOISE_EXACT or norm.startswith(("http://", "https://")):
            continue
        if re.fullmatch(r"[\d:.,\s]+", norm):
            continue
        if any(bad in norm for bad in ("microsoft edge", "google chrome", "jarvis tactical", "explorador de arquivos", "programas", "pesquisar na web", "digitar endereco")):
            continue
        # Ignore browser chrome / address bar items relative to window top when known
        if cy != -99999 and cy < min_y:
            continue
        key = (norm[:60], cx, cy)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        candidates.append({
            "label": label_num,
            "name": name,
            "norm": norm,
            "x": cx,
            "y": cy,
        })
    return candidates


def _capture_window_jpeg(rect: tuple[int, int, int, int]) -> bytes:
    """Capture only the YouTube browser window area (supports negative X on secondary monitors)."""
    left, top, w, h = rect
    if w < 100 or h < 100:
        return b""
    try:
        from PIL import ImageGrab  # type: ignore
        img = ImageGrab.grab(bbox=(left, top, left + w, top + h), all_screens=True)
        if img.width > 1280:
            ratio = 1280.0 / img.width
            img = img.resize((1280, max(1, int(img.height * ratio))))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=78)
        return buf.getvalue()
    except Exception as exc:
        rlog.log_event("youtube", f"window capture failed for rect={rect}: {exc}", level="WARNING")
        return b""


def _vision_find_video_click(
    hwnd: int,
    rect: tuple[int, int, int, int],
    query: str,
) -> dict[str, Any] | None:
    """Use Gemini Vision on the YouTube window capture to locate exact [x, y] of a visible video."""
    q = str(query or "").strip()
    if not q or not rect or not cfg.has_gemini_api_key() or not perms_mod.is_allowed("tela"):
        return None
    jpeg = _capture_window_jpeg(rect)
    if not jpeg:
        return None
    prompt = (
        f"Esta é a captura exata da janela do navegador no YouTube. "
        f"Encontre o card/miniatura ou título de vídeo VISÍVEL nesta tela que melhor corresponde a: '{q}'. "
        "Ignore barra de endereço, menu lateral e anúncios. "
        'Responda APENAS um JSON válido sem texto extra: {"found": true, "x": <0..1000>, "y": <0..1000>, "title": "<título visível>"} ou {"found": false}.'
    )
    try:
        ok, raw, mod = gclient.analyze_image(jpeg, prompt, mime_type="image/jpeg")
        if not ok or not raw:
            return None
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I)
        jm = re.search(r"\{[\s\S]*\}", cleaned)
        if not jm:
            return None
        data = json.loads(jm.group(0))
        if not isinstance(data, dict) or data.get("found") is not True:
            return None
        nx = float(data.get("x"))
        ny = float(data.get("y"))
        if not (30.0 <= nx <= 970.0 and 115.0 <= ny <= 980.0):
            return None
        left, top, w, h = rect
        vx = left + int(round(w * (nx / 1000.0)))
        vy = top + int(round(h * (ny / 1000.0)))
        matched_title = str(data.get("title") or q).strip()[:100]
        rlog.log_event("youtube", f"vision match ({nx:.0f},{ny:.0f})->({vx},{vy}) mod={mod} title={matched_title!r}")
        return {"x": vx, "y": vy, "norm_x": nx, "norm_y": ny, "title": matched_title}
    except Exception as exc:
        rlog.log_event("youtube", f"vision_find_video_click failed: {exc}", level="WARNING")
        return None


def _resolve_youtube_watch_url(query: str, timeout_s: float = 7.0) -> str:
    """Resolve the top YouTube watch URL (`https://www.youtube.com/watch?v=...`) reading up to 2.2 MB."""
    q = str(query or "").strip()
    if not q:
        return ""
    search_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
    try:
        req = urllib.request.Request(
            search_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
                "Accept-Encoding": "identity",
                "Cookie": "SOCS=CAI",
            },
        )
        chunks: list[bytes] = []
        total = 0
        max_bytes = 2_200_000
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            while total < max_bytes:
                blk = resp.read(131_072)
                if not blk:
                    break
                chunks.append(blk)
                total += len(blk)
                tail = b"".join(chunks[-2:]).decode("utf-8", errors="ignore")
                m_vr = re.search(r'"videoRenderer"\s*:\s*\{\s*"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"', tail)
                if m_vr:
                    return f"https://www.youtube.com/watch?v={m_vr.group(1)}"
        html = b"".join(chunks).decode("utf-8", errors="ignore")
        m_vr = re.search(r'"videoRenderer"\s*:\s*\{\s*"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"', html)
        if m_vr:
            return f"https://www.youtube.com/watch?v={m_vr.group(1)}"
        m_any = re.search(r'"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"', html)
        if m_any:
            return f"https://www.youtube.com/watch?v={m_any.group(1)}"
    except Exception as exc:
        rlog.log_event("youtube", f"watch URL resolution failed for {q!r}: {exc}", level="WARNING")
    return ""


def _pick_best_candidate(
    candidates: list[dict[str, Any]],
    query: str = "",
    index: int = 1,
    *,
    sidebar_only: bool = False,
    rect: tuple[int, int, int, int] | None = None,
) -> dict[str, Any] | None:
    pool = candidates
    if sidebar_only and rect:
        left, top, w, h = rect
        sb = [c for c in candidates if c["x"] >= left + int(w * 0.62) and c["y"] >= top + int(h * 0.18)]
        if sb:
            pool = sb
    if not pool:
        return None
    q_norm = _norm_text(query)
    if q_norm:
        q_toks = [t for t in re.findall(r"[a-z0-9]{2,}", q_norm) if t not in _STOP_WORDS]
        if q_toks:
            scored: list[tuple[float, dict[str, Any]]] = []
            for c in pool:
                hits = sum(1 for t in q_toks if t in c["norm"])
                if hits > 0:
                    bonus = 2.0 if q_norm in c["norm"] else 0.0
                    scored.append((hits + bonus, c))
            if scored:
                scored.sort(key=lambda pair: pair[0], reverse=True)
                return scored[0][1]
            return None
    idx = max(1, int(index or 1)) - 1
    if 0 <= idx < len(pool):
        return pool[idx]
    return pool[0]


def _click_dom_candidate(cand: dict[str, Any]) -> bool:
    if cand.get("label") is not None:
        click_res = mcp_client.call_server_tool(
            "windows-mcp",
            ["Click", "Click-Tool"],
            {"label": int(cand["label"])},
            timeout=15.0,
        )
        if click_res.get("ok"):
            return True
    cx = int(cand.get("x", -99999))
    cy = int(cand.get("y", -99999))
    if cx != -99999 and cy != -99999:
        return dauto.click_screen(cx, cy)
    return False


def _try_focus_yt_volume_slider(rect: tuple[int, int, int, int] | None, action: str, taps: int) -> bool:
    """Try focusing the YouTube player volume control via DOM and tapping ArrowUp/ArrowDown (±5% each)."""
    try:
        snap = mcp_client.call_server_tool(
            "windows-mcp",
            ["Snapshot", "State-Tool", "State"],
            {"use_dom": True, "use_vision": False},
            timeout=10.0,
        )
        if not (snap.get("ok") and snap.get("text")):
            return False
        raw = _unwrap_snapshot_text(snap.get("text"))
        min_y = (int(rect[1]) + int(rect[3] * 0.45)) if rect else 260
        for ln in raw.splitlines():
            low = _norm_text(ln)
            if not any(k in low for k in ("volume", "silenciar", "ativar som", "mute", "unmute")):
                continue
            if "windows" in low or "sistema" in low or "pesquisar" in low:
                continue
            coord_m = re.search(r"\((-?\d{1,5})\s*,\s*(-?\d{1,5})\)", ln)
            if coord_m:
                cy = int(coord_m.group(2))
                if cy < min_y:
                    continue
            lbl_m = re.search(r"\blabel\s*[:=]\s*(\d+)\b", ln, re.I)
            if lbl_m:
                # Hover/focus via click? Only for slider — avoid clicking Mute!
                if "silenciar" in low or "ativar som" in low or "mute" in low or "unmute" in low:
                    continue
                mcp_client.call_server_tool("windows-mcp", ["Click", "Click-Tool"], {"label": int(lbl_m.group(1))}, timeout=8.0)
                vk = 0x26 if action == "up" else 0x28  # ArrowUp / ArrowDown
                _send_vk_combo(0, vk, max(1, min(10, taps)))
                return True
    except Exception:
        pass
    return False


def play_video(query: str = "", index: int = 1, *, hwnd: int | None = None, title: str = "") -> dict[str, Any]:
    """
    Click/open and start playing a video on the active YouTube tab.
    Priority (4 layers):
      1) Windows-MCP DOM tree match (JSON-unwrapped, multi-monitor safe)
      2) Multimodal Gemini Vision match on the YouTube window screenshot (when query given)
      3) Direct YouTube watch?v=... URL resolution (2.2 MB chunked read, when query given)
      4) Calibrated card grid click fallback ONLY when no query was specified (index 1..6).
    """
    if hwnd is None:
        hit = bctrl.find_browser_window("default", prefer_title_hint="youtube")
        if not hit or "youtube" not in hit[1].lower():
            if query:
                watch_url = _resolve_youtube_watch_url(query)
                if watch_url:
                    bctrl.open_url(watch_url, new_tab=False, prefer_site_hint="youtube")
                    rlog.log_event("youtube", f"play_video direct watch opened url={watch_url}")
                    return {"ok": True, "blocked": False, "reply": f"Abri e iniciei o vídeo '{query}' direto no YouTube."}
            return {"ok": False, "blocked": False, "reply": "Não encontrei uma aba do YouTube aberta no navegador agora."}
        hwnd, title = hit

    bctrl.bring_window_to_foreground(hwnd)
    time.sleep(0.10)
    rect = dauto.get_client_rect_screen(hwnd)
    q = str(query or "").strip()
    idx = max(1, min(6, int(index or 1)))

    # Layer 1: Windows-MCP DOM Snapshot (JSON-unwrapped, supports negative X)
    try:
        snap = mcp_client.call_server_tool(
            "windows-mcp",
            ["Snapshot", "State-Tool", "State"],
            {"use_dom": True, "use_vision": False},
            timeout=14.0,
        )
        if snap.get("ok") and snap.get("text"):
            cands = _parse_dom_candidates(str(snap.get("text") or ""), rect=rect)
            picked = _pick_best_candidate(cands, query=q, index=idx, rect=rect)
            if picked and _click_dom_candidate(picked):
                rlog.log_event("youtube", f"play_video DOM clicked label={picked.get('label')} name={picked.get('name')[:60]!r}")
                return {
                    "ok": True,
                    "blocked": False,
                    "reply": f"Cliquei e iniciei o vídeo '{picked['name'][:70]}' no YouTube.",
                }
    except Exception as exc:
        rlog.log_event("youtube", f"DOM play_video fallback triggered: {exc}", level="WARNING")

    # Layer 2: Multimodal Vision-Grounded Click on the visible YouTube window
    if q and rect:
        vis = _vision_find_video_click(hwnd, rect, q)
        if vis:
            ok = dauto.click_screen(int(vis["x"]), int(vis["y"]))
            rlog.log_event("youtube", f"play_video VISION ({vis['x']},{vis['y']}) ok={ok} title={vis['title'][:60]!r}")
            if ok:
                return {
                    "ok": True,
                    "blocked": False,
                    "reply": f"Encontrei e cliquei no vídeo '{vis['title'][:70]}' na tela do YouTube.",
                }

    # Layer 3: Direct watch URL resolution when a title/topic query was asked
    if q:
        watch_url = _resolve_youtube_watch_url(q)
        if watch_url:
            if bctrl._navigate_window_same_tab(hwnd, watch_url):
                rlog.log_event("youtube", f"play_video watch URL navigated {watch_url} for q={q!r}")
                return {
                    "ok": True,
                    "blocked": False,
                    "reply": f"Abri e dei play direto no vídeo sobre '{q}' no YouTube.",
                }
        rlog.log_event("youtube", f"play_video query={q!r} not found in DOM/Vision/WatchURL", level="WARNING")
        return {
            "ok": False,
            "blocked": False,
            "reply": f"Não encontrei o vídeo '{q}' visível na tela nem na busca direta do YouTube.",
        }

    # Layer 4: Calibrated card grid click fallback ONLY when no specific query was requested
    if not rect:
        return {"ok": False, "blocked": False, "reply": "Não consegui localizar a área de vídeos do YouTube."}
    left, top, w, h = rect
    rx, ry = _GRID_SLOTS[idx - 1]
    vx = left + int(w * rx)
    vy = top + int(h * ry)
    ok = dauto.click_screen(vx, vy)
    rlog.log_event("youtube", f"play_video grid[{idx}] ({vx},{vy}) ok={ok} on {title[:50]}")
    return {
        "ok": ok,
        "blocked": False,
        "reply": f"Cliquei no {idx}º vídeo visível na página do YouTube." if ok else "Falha ao clicar no vídeo.",
    }


def _switch_to_next_video(hwnd: int, title_before: str) -> dict[str, Any]:
    """Try Shift+N first; if the tab title doesn't change (no playlist/autoplay), click first right-sidebar recommendation."""
    _focus_youtube_viewport(hwnd)
    _send_vk_combo(0x10, 0x4E, 1)  # Shift+N
    time.sleep(0.75)
    title_after = bctrl._get_window_title(hwnd)
    if title_after and title_after.strip().lower() != title_before.strip().lower():
        rlog.log_event("youtube", f"next via Shift+N ok -> {title_after[:50]}")
        return {"ok": True, "blocked": False, "reply": "Troquei para o próximo vídeo no YouTube."}

    # Fallback: pick first recommendation in right sidebar via DOM or calibrated position
    rect = dauto.get_client_rect_screen(hwnd)
    try:
        snap = mcp_client.call_server_tool(
            "windows-mcp",
            ["Snapshot", "State-Tool", "State"],
            {"use_dom": True, "use_vision": False},
            timeout=16.0,
        )
        if snap.get("ok") and snap.get("text"):
            cands = _parse_dom_candidates(str(snap.get("text") or ""), rect=rect)
            picked = _pick_best_candidate(cands, index=1, sidebar_only=True, rect=rect)
            if picked and _click_dom_candidate(picked):
                rlog.log_event("youtube", f"next via DOM sidebar clicked name={picked['name'][:50]!r}")
                return {"ok": True, "blocked": False, "reply": f"Troquei para o vídeo '{picked['name'][:70]}' no YouTube."}
    except Exception:
        pass

    if rect:
        left, top, w, h = rect
        vx = left + int(w * 0.78)
        vy = top + int(h * 0.30)
        ok = dauto.click_screen(vx, vy)
        rlog.log_event("youtube", f"next via sidebar fallback ({vx},{vy}) ok={ok}")
        return {
            "ok": ok,
            "blocked": False,
            "reply": "Troquei para o próximo vídeo recomendado no YouTube." if ok else "Não consegui trocar o vídeo no YouTube.",
        }
    return {"ok": False, "blocked": False, "reply": "Não consegui trocar o vídeo no YouTube agora."}


def control(
    action: str,
    percent: int | None = None,
    amount: int = 6,
    query: str = "",
    index: int = 1,
) -> dict[str, Any]:
    if not (perms_mod.is_allowed("internet") or perms_mod.is_allowed("apps")):
        return {
            "ok": False,
            "blocked": True,
            "reply": "Ative 'Abrir sites / Internet' ou 'Abrir programas' na Central Moderna para controlar o YouTube.",
        }
    act = str(action or "play_pause").strip().lower()

    if os.name != "nt":
        return {"ok": False, "blocked": False, "reply": "Controle de teclado/mouse do YouTube disponível apenas no Windows."}

    # Explicit system volume vs. browser/YouTube volume (NEVER conflate!)
    if act in ("system_volume_up", "system_volume_down", "system_volume_mute", "system_volume_set"):
        sys_act = act.replace("system_volume_", "")
        step = max(2, min(40, int(amount or 10))) if amount != 6 else 10
        res_sys = amix.adjust_system_volume(sys_act, percent=percent, step_pct=step)
        rlog.log_event("youtube", f"{act} -> {res_sys.get('reply')}")
        return {"ok": bool(res_sys.get("ok")), "blocked": False, "reply": str(res_sys.get("reply") or "")}

    if act in ("browser_volume_up", "browser_volume_down", "browser_volume_mute", "browser_volume_set"):
        br_act = act.replace("browser_volume_", "")
        hit_br = bctrl.find_browser_window("default", prefer_title_hint="youtube")
        proc_hint = amix.get_process_name_for_hwnd(hit_br[0]) if hit_br else ""
        step = max(2, min(40, int(amount or 12))) if amount != 6 else 12
        res_br = amix.adjust_browser_volume(br_act, process_hint=proc_hint, percent=percent, step_pct=step)
        rlog.log_event("youtube", f"{act} proc={proc_hint} -> {res_br.get('reply')}")
        return {"ok": bool(res_br.get("ok")), "blocked": False, "reply": str(res_br.get("reply") or "")}

    if act in ("volume_up", "volume_down", "mute", "youtube_volume_up", "youtube_volume_down", "youtube_mute", "youtube_volume_set"):
        yt_act = act.replace("youtube_volume_", "").replace("volume_", "").replace("youtube_", "")
        hit_yt = bctrl.find_browser_window("default", prefer_title_hint="youtube")
        if hit_yt and "youtube" in hit_yt[1].lower():
            hwnd_yt, title_yt = hit_yt
            if yt_act == "mute":
                bctrl.bring_window_to_foreground(hwnd_yt)
                time.sleep(0.06)
                _focus_youtube_viewport(hwnd_yt)
                _send_vk_combo(0, 0x4D, 1)  # 'm' mutes ONLY YouTube player!
                rlog.log_event("youtube", f"player mute via 'm' on {title_yt[:50]}")
                return {"ok": True, "blocked": False, "reply": "Áudio do player do YouTube silenciado/ativado (sem alterar o volume do sistema)."}
            if yt_act in ("up", "down") and percent is None and not _is_youtube_listing_title(title_yt):
                bctrl.bring_window_to_foreground(hwnd_yt)
                time.sleep(0.06)
                rect_yt = dauto.get_client_rect_screen(hwnd_yt)
                taps = max(1, min(8, int(round((amount if amount != 6 else 10) / 5.0))))
                if _try_focus_yt_volume_slider(rect_yt, yt_act, taps):
                    rlog.log_event("youtube", f"player slider {yt_act} x{taps} on {title_yt[:50]}")
                    return {"ok": True, "blocked": False, "reply": f"{'Aumentei' if yt_act == 'up' else 'Diminuí'} apenas o volume do player do YouTube (sem mexer no Windows)."}
            proc_hint = amix.get_process_name_for_hwnd(hwnd_yt)
        else:
            proc_hint = ""
        step = max(2, min(40, int(amount or 12))) if amount != 6 else 12
        res_br = amix.adjust_browser_volume(yt_act, process_hint=proc_hint, percent=percent, step_pct=step)
        rlog.log_event("youtube", f"yt_vol={act} proc={proc_hint} ok={res_br.get('ok')} -> {res_br.get('reply')}")
        return {"ok": bool(res_br.get("ok")), "blocked": False, "reply": str(res_br.get("reply") or "")}

    # Explicit video playback by title or index
    if act in ("play_video", "click_video", "open_first_video"):
        return play_video(query=query, index=index)

    hit = bctrl.find_browser_window("default", prefer_title_hint="youtube")
    if not hit or "youtube" not in hit[1].lower():
        if act in ("play", "resume") and query:
            return play_video(query=query, index=index)
        rlog.log_event("youtube", f"no open YouTube tab found for action={act}", level="WARNING")
        return {
            "ok": False,
            "blocked": False,
            "reply": "Não encontrei uma aba do YouTube aberta no navegador agora.",
        }
    hwnd, title = hit
    if not bctrl.bring_window_to_foreground(hwnd):
        return {"ok": False, "blocked": False, "reply": "Não consegui focar a janela do YouTube."}
    time.sleep(0.08)

    # Smart routing: if user asks to 'play' while on YouTube Home/Search list (or gave query/index), click the video!
    if act in ("play", "resume", "play_pause") and (query or _is_youtube_listing_title(title)):
        return play_video(query=query, index=index, hwnd=hwnd, title=title)

    if act in ("next", "switch_video"):
        return _switch_to_next_video(hwnd, title)

    if act in ("scroll_down", "scroll_up"):
        sign = 1 if act == "scroll_up" else -1
        steps = max(1, min(25, abs(int(amount or 6))))
        rect = dauto.get_client_rect_screen(hwnd)
        if not rect:
            return {"ok": False, "blocked": False, "reply": "Não consegui obter a área visível da janela do YouTube."}
        left, top, w, h = rect
        cx = left + int(w * 0.5)
        cy = top + int(h * 0.55)
        ok = dauto.wheel_screen(cx, cy, sign * steps)
        dir_pt = "cima" if sign > 0 else "baixo"
        rlog.log_event("youtube", f"{act} x{steps} ok={ok} on {title[:50]}")
        return {
            "ok": ok,
            "blocked": False,
            "reply": f"Rolei a página do YouTube para {dir_pt}." if ok else "Falha ao rolar a página do YouTube.",
        }

    # For all hotkeys (especially fullscreen 'f'), blur address/search bar first!
    _focus_youtube_viewport(hwnd)

    if act == "seek_percent":
        pct = max(0, min(99, int(percent if percent is not None else 0)))
        digit = min(9, max(0, int(round(pct / 10.0))))
        _send_vk_combo(0, 0x30 + digit, 1)
        rlog.log_event("youtube", f"seek_percent {pct}% (key {digit}) on {title[:50]}")
        return {"ok": True, "blocked": False, "reply": f"Vídeo posicionado em aproximadamente {digit * 10}% no YouTube."}

    if act == "skip_ad":
        _send_vk_combo(0, 0x09, 1)  # Tab
        time.sleep(0.06)
        _send_vk_combo(0, 0x0D, 1)  # Enter
        rlog.log_event("youtube", f"skip_ad attempted on {title[:50]}")
        return {
            "ok": True,
            "blocked": False,
            "reply": "Tentei acionar o botão Pular anúncio via teclado na aba do YouTube.",
        }

    spec = _YT_ACTIONS.get(act)
    if not spec:
        return {"ok": False, "blocked": False, "reply": f"Ação de controle do YouTube desconhecida: {act}."}

    mod_vk, key_vk, taps, label = spec
    _send_vk_combo(mod_vk, key_vk, taps)
    rlog.log_event("youtube", f"action={act} ok on {title[:50]}")
    return {"ok": True, "blocked": False, "reply": label}


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    p = dict(params or {})
    p.update(kwargs)
    pct_raw = p.get("percent")
    pct = None
    if pct_raw is not None:
        try:
            pct = int(pct_raw)
        except (TypeError, ValueError):
            pct = 0
    amt = 6
    if p.get("amount") is not None:
        try:
            amt = int(p.get("amount"))
        except (TypeError, ValueError):
            amt = 6
    idx = 1
    if p.get("index") is not None:
        try:
            idx = max(1, int(p.get("index")))
        except (TypeError, ValueError):
            idx = 1
    return str(
        control(
            str(p.get("action") or "play_pause"),
            percent=pct,
            amount=amt,
            query=str(p.get("query") or ""),
            index=idx,
        ).get("reply")
        or ""
    )
