"""
Clean-room multimodal video & raw-audio senses engine for
JARVIS Tactical Clean HUD v3.5.0 (MIT License).

Capabilities:
  - Video watching with sound: accepts local file path, "latest" (Downloads/Desktop/Videos),
    or uploaded bytes; compresses via ffmpeg when available or ships compact MP4 directly to
    Gemini Files API / inlineData, returning structured JSON {title, summary, spoken, moments:[{t,label,detail}]}.
  - Follow-up questions on a watched video extracting `[t=SECONDS]` jump tags.
  - Raw audio listening (no STT stripping): sends audio bytes directly to Gemini so tone,
    emotion, hesitation, music, background sounds, and speaker count are preserved.
  - Safe YouTube link fetcher via yt_dlp Python API (strict 11-char ID extraction, duration cap,
    no live streams, zero shell interpolation, 48h auto-cleanup).
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg
from jarvis_core import gemini_client as gclient
from jarvis_core import permissions as perms_mod
from jarvis_core import runtime_log as rlog

MEDIA_DIR: Path = cfg.DATA_DIR / "media"
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".opus", ".webm", ".flac"}
_YT_ID_RE = re.compile(r"(?:youtu\.be/|youtube\.com/(?:watch\?.*?v=|shorts/|embed/|live/))([a-zA-Z0-9_-]{11})")
_RAW_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")
_JUMP_TAG_RE = re.compile(r"\[t=(\d+(?:\.\d+)?)\]", re.I)


def _ensure_media_dir() -> Path:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    return MEDIA_DIR


def cleanup_old_media(max_age_hours: float = 48.0) -> int:
    """Delete cached YouTube/temp media older than max_age_hours."""
    d = _ensure_media_dir()
    cutoff = time.time() - max(1.0, float(max_age_hours)) * 3600.0
    removed = 0
    for fp in d.iterdir():
        if not fp.is_file() or not fp.name.startswith(("yt_", "tmp_")):
            continue
        try:
            if fp.stat().st_mtime < cutoff:
                fp.unlink(missing_ok=True)
                removed += 1
        except Exception:
            pass
    return removed


def extract_youtube_id(url_or_id: str) -> str:
    raw = str(url_or_id or "").strip()
    if _RAW_ID_RE.fullmatch(raw):
        return raw
    m = _YT_ID_RE.search(raw)
    return m.group(1) if m else ""


def find_latest_media(kind: str = "video") -> Path | None:
    exts = VIDEO_EXTS if kind == "video" else AUDIO_EXTS
    candidates: list[Path] = []
    home = Path.home()
    search_dirs = [
        home / "Downloads",
        home / "Desktop",
        home / ("Videos" if kind == "video" else "Music"),
    ]
    for folder in search_dirs:
        if not folder.is_dir():
            continue
        try:
            for item in folder.iterdir():
                if item.is_file() and item.suffix.lower() in exts:
                    candidates.append(item)
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def safe_media_path(name: str) -> Path | None:
    clean = os.path.basename(str(name or "").strip())
    if not clean or clean in (".", ".."):
        return None
    fp = (_ensure_media_dir() / clean).resolve()
    try:
        fp.relative_to(_ensure_media_dir().resolve())
    except ValueError:
        return None
    return fp if fp.is_file() else None


def prepare_video_for_gemini(src_path: Path, *, max_mb: float = 16.0) -> Path:
    """Copy small MP4 into MEDIA_DIR or compress via ffmpeg when available."""
    d = _ensure_media_dir()
    src = Path(src_path)
    if not src.is_file():
        raise FileNotFoundError(f"Vídeo não encontrado: {src}")
    if src.suffix.lower() not in VIDEO_EXTS:
        raise ValueError(f"Formato não suportado para vídeo: {src.suffix}")

    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", src.stem)[:48].strip("_") or "video"
    size_mb = src.stat().st_size / (1024 * 1024)
    if src.resolve().parent == d.resolve() and src.suffix.lower() == ".mp4" and size_mb <= max_mb:
        return src

    dst = d / f"vid_{safe_stem}_{int(time.time())}.mp4"
    if src.suffix.lower() == ".mp4" and size_mb <= max_mb:
        shutil.copy2(src, dst)
        return dst

    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        scale = "scale='min(960,iw)':-2" if size_mb > 120 else "scale='min(1280,iw)':-2"
        fps = "12" if size_mb > 120 else "15"
        cmd = [
            ffmpeg_bin, "-y", "-i", str(src),
            "-vf", f"{scale},fps={fps}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
            "-c:a", "aac", "-b:a", "64k", "-ac", "1",
            "-movflags", "+faststart",
            str(dst),
        ]
        r = subprocess.run(
            cmd, capture_output=True, text=True, timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0 and dst.is_file() and dst.stat().st_size > 1000:
            return dst

    # No ffmpeg available: copy as-is so Gemini Files API can still process it
    dst_raw = d / f"vid_{safe_stem}_{int(time.time())}{src.suffix.lower()}"
    shutil.copy2(src, dst_raw)
    return dst_raw


def read_clipboard_youtube_url() -> str:
    """Read a YouTube video link from the Windows clipboard without touching files."""
    if os.name != "nt":
        return ""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
            capture_output=True, text=True, timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = (r.stdout or "").strip()
        vid = extract_youtube_id(raw)
        return f"https://www.youtube.com/watch?v={vid}" if vid else ""
    except Exception:
        return ""


def read_open_browser_youtube_url() -> str:
    """Detect the frontmost open YouTube video URL via local CDP debug port or clipboard fallback."""
    import urllib.request as _ureq
    for port in (9222, 9223):
        try:
            with _ureq.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1.2) as resp:
                tabs = json.loads(resp.read().decode("utf-8", errors="replace"))
            for t in (tabs if isinstance(tabs, list) else []):
                u = str(t.get("url") or "")
                vid = extract_youtube_id(u)
                if vid and "youtube" in u.lower():
                    return f"https://www.youtube.com/watch?v={vid}"
        except Exception:
            continue
    # Fallback: check clipboard if user copied URL, otherwise inspect active browser window title
    clip_url = read_clipboard_youtube_url()
    if clip_url:
        return clip_url
    if os.name == "nt":
        try:
            ps = (
                "Get-Process | Where-Object { $_.MainWindowTitle -match 'YouTube' } | "
                "Select-Object -First 1 -ExpandProperty MainWindowTitle"
            )
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, text=True, timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            title = re.sub(r"\s*-\s*YouTube.*$", "", (r.stdout or "").strip(), flags=re.I).strip()
            if title:
                from jarvis_plugins import youtube_controller as ytc
                resolved = ytc._resolve_youtube_watch_url(title)
                if resolved:
                    return resolved
        except Exception:
            pass
    return ""


def fetch_youtube_video(
    url_or_id: str,
    *,
    max_minutes: int = 20,
    allowed_channels: list[str] | None = None,
) -> dict[str, Any]:
    """Fetch a safe non-live YouTube video using yt_dlp Python API (optional UC... channel allowlist)."""
    if not perms_mod.is_allowed("internet"):
        return {"ok": False, "reply": "Ative a permissão 'Internet' para buscar vídeos do YouTube."}
    vid = extract_youtube_id(url_or_id)
    if not vid:
        return {"ok": False, "reply": "Não encontrei um ID válido de vídeo do YouTube nesse link."}
    raw_allowed = (
        allowed_channels
        if allowed_channels is not None
        else list(cfg.load_config().get("youtube_channels") or [])
    )
    allowed_set = {str(c).strip() for c in raw_allowed if str(c).strip().startswith("UC")}
    cleanup_old_media(48.0)
    d = _ensure_media_dir()
    cached = d / f"yt_{vid}.mp4"
    if cached.is_file() and cached.stat().st_size > 50_000 and not allowed_set:
        return {"ok": True, "path": str(cached), "video_id": vid, "title": f"YouTube {vid}", "cached": True}

    url = f"https://www.youtube.com/watch?v={vid}"
    try:
        import yt_dlp  # type: ignore
    except Exception:
        return {"ok": False, "reply": "Biblioteca yt-dlp não está instalada neste ambiente."}

    max_secs = max(60, int(max_minutes) * 60)
    info_opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(info_opts) as ydl:
            info = ydl.extract_info(url, download=False)
        ch_id = str(info.get("channel_id") or "").strip()
        if allowed_set and ch_id not in allowed_set:
            return {
                "ok": False,
                "refused": True,
                "channel_id": ch_id,
                "reply": "Esse vídeo não pertence aos seus canais autorizados em youtube_channels.",
            }
        if info.get("is_live"):
            return {"ok": False, "reply": "Transmissões ao vivo não são suportadas para análise."}
        dur = float(info.get("duration") or 0)
        if dur > max_secs:
            return {"ok": False, "reply": f"Vídeo longo demais ({int(dur//60)} min; limite {max_minutes} min)."}
        title = str(info.get("title") or f"YouTube {vid}")
        if cached.is_file() and cached.stat().st_size > 50_000:
            return {"ok": True, "path": str(cached), "video_id": vid, "title": title, "cached": True}
        dl_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "best[ext=mp4][height<=720]/best[height<=720]/best",
            "outtmpl": str(d / f"yt_{vid}.%(ext)s"),
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(dl_opts) as ydl:
            ydl.download([url])
        if cached.is_file() and cached.stat().st_size > 10_000:
            return {"ok": True, "path": str(cached), "video_id": vid, "title": title, "cached": False}
        # Find alternate downloaded extension
        for alt in d.glob(f"yt_{vid}.*"):
            if alt.is_file() and alt.suffix.lower() in VIDEO_EXTS:
                return {"ok": True, "path": str(alt), "video_id": vid, "title": title, "cached": False}
        return {"ok": False, "reply": "Download do vídeo concluído mas o arquivo não foi encontrado."}
    except Exception as exc:
        rlog.log_event("media_senses", f"yt_dlp error for {vid}: {exc}", level="WARNING")
        return {"ok": False, "reply": f"Não consegui baixar o vídeo do YouTube ({type(exc).__name__})."}


def _upload_gemini_file(file_path: Path, mime_type: str, api_key: str) -> tuple[str, str]:
    """Upload media file to Gemini Files API using resumable/multipart HTTP (stdlib only)."""
    data = file_path.read_bytes()
    init_url = f"https://generativelanguage.googleapis.com/upload/v1beta/files?key={api_key}"
    meta = json.dumps({"file": {"display_name": file_path.name}}).encode("utf-8")
    init_req = urllib.request.Request(
        init_url,
        data=meta,
        method="POST",
        headers={
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(len(data)),
            "X-Goog-Upload-Header-Content-Type": mime_type,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(init_req, timeout=30) as resp:
        upload_url = resp.headers.get("X-Goog-Upload-URL") or ""
    if not upload_url:
        raise RuntimeError("Gemini Files API não retornou URL de upload.")

    up_req = urllib.request.Request(
        upload_url,
        data=data,
        method="POST",
        headers={
            "Content-Length": str(len(data)),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        },
    )
    with urllib.request.urlopen(up_req, timeout=120) as resp:
        obj = json.loads(resp.read().decode("utf-8", errors="replace"))
    finfo = obj.get("file") or {}
    fname = str(finfo.get("name") or "")
    furi = str(finfo.get("uri") or "")
    state = str(finfo.get("state") or "ACTIVE").upper()

    deadline = time.monotonic() + 90.0
    while state == "PROCESSING" and fname and time.monotonic() < deadline:
        time.sleep(2.0)
        chk = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/{fname}?key={api_key}", method="GET")
        with urllib.request.urlopen(chk, timeout=15) as cr:
            cobj = json.loads(cr.read().decode("utf-8", errors="replace"))
        state = str(cobj.get("state") or "").upper()
        furi = str(cobj.get("uri") or furi)
    if state == "FAILED":
        raise RuntimeError("Gemini não conseguiu processar o arquivo de mídia.")
    return furi, mime_type


def _call_gemini_media(
    file_path: Path,
    prompt: str,
    *,
    mime_type: str = "",
    temperature: float = 0.2,
    timeout_s: float = 90.0,
) -> tuple[bool, str, str]:
    api_key = cfg.get_gemini_api_key()
    if not api_key:
        return False, "Chave gratuita Gemini não configurada.", ""
    mt = mime_type or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
    size_mb = file_path.stat().st_size / (1024 * 1024)

    media_part: dict[str, Any]
    try:
        if size_mb <= 14.0:
            b64 = base64.b64encode(file_path.read_bytes()).decode("ascii")
            media_part = {"inlineData": {"mimeType": mt, "data": b64}}
        else:
            furi, fmt = _upload_gemini_file(file_path, mt, api_key)
            media_part = {"fileData": {"mimeType": fmt, "fileUri": furi}}
    except Exception as exc:
        return False, f"Falha ao preparar mídia para o Gemini: {type(exc).__name__}: {str(exc)[:140]}", ""

    payload = {
        "contents": [{"role": "user", "parts": [media_part, {"text": prompt}]}],
        "generationConfig": {"temperature": float(temperature)},
    }
    raw = json.dumps(payload).encode("utf-8")
    last_err = "Sem resposta multimodal do Gemini."
    for model in gclient._active_models(gclient.FALLBACK_MODELS):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=raw, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            cands = obj.get("candidates") or []
            if cands:
                parts = ((cands[0].get("content") or {}).get("parts")) or []
                txt = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                if txt:
                    return True, txt, model
        except urllib.error.HTTPError as he:
            if he.code in (400, 401, 403):
                return False, f"Requisição recusada pelo Gemini (HTTP {he.code}).", ""
            last_err = f"HTTP {he.code} em {model}"
            continue
        except Exception as exc:
            last_err = str(exc)[:140]
            continue
    return False, last_err, ""


def parse_json_block(raw: str) -> dict[str, Any] | None:
    txt = str(raw or "").strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I).strip()
    jm = re.search(r"\{[\s\S]*\}", txt)
    if not jm:
        return None
    try:
        obj = json.loads(jm.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def extract_jump_tag(text: str) -> tuple[str, float | None]:
    """Strip `[t=SEGUNDOS]` tag from reply text and return `(clean_text, seconds_or_None)`."""
    m = _JUMP_TAG_RE.search(str(text or ""))
    if not m:
        return str(text or "").strip(), None
    sec = float(m.group(1))
    clean = re.sub(r"\s{2,}", " ", _JUMP_TAG_RE.sub("", str(text or ""))).strip()
    return clean, sec


def analyze_video(path_or_latest: str, question: str = "") -> dict[str, Any]:
    """Watch a video (with its audio track) and return a structured clickable timeline."""
    target_str = str(path_or_latest or "latest").strip()
    if target_str.lower() == "open_tab":
        tab_url = read_open_browser_youtube_url()
        if not tab_url:
            return {"ok": False, "reply": "Não encontrei nenhuma aba do YouTube aberta nem link copiado. Cole o link no campo acima."}
        target_str = tab_url
    elif target_str.lower() == "clipboard":
        clip_url = read_clipboard_youtube_url()
        if not clip_url:
            return {"ok": False, "reply": "Não encontrei um link do YouTube na área de transferência."}
        target_str = clip_url
    if target_str.lower() == "latest":
        found = find_latest_media("video")
        if not found:
            return {"ok": False, "reply": "Não encontrei nenhum vídeo recente em Downloads, Desktop ou Vídeos."}
        src = found
    elif extract_youtube_id(target_str) and not Path(target_str).is_file():
        yt_res = fetch_youtube_video(target_str)
        if not yt_res.get("ok"):
            return yt_res
        src = Path(str(yt_res["path"]))
    else:
        src = Path(target_str)
        if not src.is_file():
            safe = safe_media_path(target_str)
            if not safe:
                return {"ok": False, "reply": f"Vídeo não encontrado: {target_str}"}
            src = safe

    try:
        prepared = prepare_video_for_gemini(src)
    except Exception as exc:
        return {"ok": False, "reply": f"Erro ao preparar vídeo: {exc}"}

    q_extra = f"\nPergunta específica do usuário: {question.strip()}" if question.strip() else ""
    prompt = (
        "Assista a este vídeo inteiro com imagem e som em português do Brasil. "
        "Responda APENAS um JSON válido sem texto extra com este formato exato:\n"
        '{"title": "2 a 6 palavras", "summary": "2 a 3 frases objetivas", '
        '"spoken": "2 frases curtas naturais para falar em voz alta, sem listas nem markdown", '
        '"moments": [{"t": 0, "label": "até 6 palavras", "detail": "1 frase do que é dito/mostrado"}]}\n'
        "Liste entre 4 e 10 momentos principais em ordem cronológica."
        + q_extra
    )
    ok, raw, mod = _call_gemini_media(prepared, prompt)
    if not ok:
        return {"ok": False, "reply": raw}
    parsed = parse_json_block(raw)
    if not parsed:
        return {
            "ok": True,
            "media_name": prepared.name,
            "media_url": f"/api/media/stream?name={prepared.name}",
            "title": prepared.stem,
            "summary": raw[:600],
            "spoken": raw[:220],
            "moments": [],
            "model": mod,
        }
    moments = []
    for m in (parsed.get("moments") or [])[:12]:
        if isinstance(m, dict):
            moments.append({
                "t": max(0.0, float(m.get("t") or 0)),
                "label": str(m.get("label") or "Momento")[:80],
                "detail": str(m.get("detail") or "")[:240],
            })
    return {
        "ok": True,
        "media_name": prepared.name,
        "media_url": f"/api/media/stream?name={prepared.name}",
        "title": str(parsed.get("title") or prepared.stem)[:90],
        "summary": str(parsed.get("summary") or "")[:800],
        "spoken": str(parsed.get("spoken") or parsed.get("summary") or "")[:360],
        "moments": moments,
        "model": mod,
    }


def ask_about_video(media_name: str, question: str) -> dict[str, Any]:
    fp = safe_media_path(media_name)
    if not fp:
        return {"ok": False, "reply": "Vídeo de referência não encontrado."}
    q = str(question or "").strip()
    if not q:
        return {"ok": False, "reply": "Faça uma pergunta sobre o vídeo."}
    prompt = (
        f"Responda em português do Brasil, em 1 a 3 frases curtas e diretas sem markdown, "
        f"à pergunta sobre este vídeo: {q}\n"
        "Se a resposta apontar para um momento específico do vídeo, termine com a tag exata [t=SEGUNDOS] (ex: [t=42])."
    )
    ok, raw, mod = _call_gemini_media(fp, prompt)
    if not ok:
        return {"ok": False, "reply": raw}
    clean, jump_t = extract_jump_tag(raw)
    return {"ok": True, "reply": clean, "jump_t": jump_t, "model": mod}


def analyze_raw_audio(audio_path: Path, *, question: str = "", mime_type: str = "") -> dict[str, Any]:
    """Listen directly to raw sound (preserving tone, emotion, music, pauses, speaker count)."""
    if not audio_path.is_file():
        return {"ok": False, "reply": "Arquivo de áudio não encontrado."}
    q_extra = f"\nPergunta do usuário: {question.strip()}" if question.strip() else ""
    prompt = (
        "OUÇA este áudio como SOM bruto, não apenas transcrição! Analise tom de voz, emoção, "
        "hesitações, ritmo, música, ruídos de fundo e quantas pessoas falam. "
        "Responda APENAS um JSON válido sem texto extra:\n"
        '{"title": "2 a 6 palavras", "summary": "2 a 3 frases descrevendo o que foi dito E como soou", '
        '"spoken": "1 a 2 frases naturais para responder em voz alta", '
        '"moments": [{"t": 0, "label": "até 6 palavras", "detail": "o que acontece e o tom"}]}\n'
        + q_extra
    )
    ok, raw, mod = _call_gemini_media(audio_path, prompt, mime_type=mime_type)
    if not ok:
        return {"ok": False, "reply": raw}
    parsed = parse_json_block(raw)
    if not parsed:
        return {"ok": True, "title": audio_path.stem, "summary": raw[:600], "spoken": raw[:220], "moments": [], "model": mod}
    return {
        "ok": True,
        "title": str(parsed.get("title") or audio_path.stem)[:90],
        "summary": str(parsed.get("summary") or "")[:800],
        "spoken": str(parsed.get("spoken") or parsed.get("summary") or "")[:360],
        "moments": list(parsed.get("moments") or [])[:10],
        "model": mod,
    }
