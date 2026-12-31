"""
100% original unified TTS synthesizer for JARVIS Tactical Clean HUD v3.4.0.
Supports 12 unified voices across two clear tiers:
- Online Ultra-Fluid (Gemini Neural REST — 8 voices: Charon, Fenrir, Orus, Puck, Aoede, Kore, Leda, Zephyr)
- Basic / Local & Fallback (Edge Neural PT-BR: Antonio, Thalita, Francisca + Windows SAPI Offline 0 VRAM)
Includes clean_text_for_speech() so markdown symbols (*, #, `, etc.) are NEVER spoken aloud.
MIT License.
"""
from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg

VOICE_CATALOG: dict[str, dict[str, Any]] = {
    # 8 Ultra-Fluid Online Voices (Gemini Neural)
    "gemini_charon": {
        "label": "Charon (Grave · Executiva · Padrão JARVIS)",
        "label_en": "Charon (Deep · Executive · Default JARVIS)",
        "group": "online_gemini",
        "engine": "gemini",
        "voice": "Charon",
        "gender": "M",
        "desc": "Voz online ultra-fluida, grave e firme.",
        "desc_en": "Ultra-fluid online voice, deep and confident.",
    },
    "gemini_fenrir": {
        "label": "Fenrir (Profunda · Intensa)",
        "label_en": "Fenrir (Deep · Intense)",
        "group": "online_gemini",
        "engine": "gemini",
        "voice": "Fenrir",
        "gender": "M",
        "desc": "Voz online profunda, marcante e cinematográfica.",
        "desc_en": "Deep, bold, cinematic online voice.",
    },
    "gemini_orus": {
        "label": "Orus (Equilibrada · Técnica)",
        "label_en": "Orus (Balanced · Technical)",
        "group": "online_gemini",
        "engine": "gemini",
        "voice": "Orus",
        "gender": "M",
        "desc": "Voz online clara e natural para engenharia e análise.",
        "desc_en": "Clear, balanced online voice for engineering and analysis.",
    },
    "gemini_puck": {
        "label": "Puck (Ágil · Conversacional)",
        "label_en": "Puck (Agile · Conversational)",
        "group": "online_gemini",
        "engine": "gemini",
        "voice": "Puck",
        "gender": "M",
        "desc": "Voz online leve, rápida e espontânea.",
        "desc_en": "Light, fast, conversational online voice.",
    },
    "gemini_aoede": {
        "label": "Aoede (Feminina · Acolhedora)",
        "label_en": "Aoede (Female · Warm)",
        "group": "online_gemini",
        "engine": "gemini",
        "voice": "Aoede",
        "gender": "F",
        "desc": "Voz online feminina, natural e calorosa.",
        "desc_en": "Natural, warm female online voice.",
    },
    "gemini_kore": {
        "label": "Kore (Feminina · Nítida)",
        "label_en": "Kore (Female · Crisp)",
        "group": "online_gemini",
        "engine": "gemini",
        "voice": "Kore",
        "gender": "F",
        "desc": "Voz online feminina, objetiva e bem articulada.",
        "desc_en": "Crisp, articulate female online voice.",
    },
    "gemini_leda": {
        "label": "Leda (Feminina · Suave)",
        "label_en": "Leda (Female · Smooth)",
        "group": "online_gemini",
        "engine": "gemini",
        "voice": "Leda",
        "gender": "F",
        "desc": "Voz online calma, suave e fluida.",
        "desc_en": "Calm, smooth, flowing female online voice.",
    },
    "gemini_zephyr": {
        "label": "Zephyr (Feminina · Moderna)",
        "label_en": "Zephyr (Female · Modern)",
        "group": "online_gemini",
        "engine": "gemini",
        "voice": "Zephyr",
        "gender": "F",
        "desc": "Voz online moderna, vibrante e muito natural.",
        "desc_en": "Modern, vibrant, highly natural female online voice.",
    },
    "gemini_dani": {
        "label": "Dani (Online · Tom Suave Personalizado)",
        "label_en": "Custom Voice (Online · Smooth Profile)",
        "group": "online_gemini",
        "engine": "gemini",
        "voice": "Leda",
        "gender": "F",
        "desc": "Voz online ultra-fluida calibrada para o tom suave e acolhedor da Dani (~225 Hz).",
        "desc_en": "Custom smooth online voice profile.",
    },
    # 4 Basic / Local & Fallback Voices
    "edge_antonio": {
        "label": "Antonio (Local/Básica · Fallback Grátis)",
        "label_en": "Antonio (Local/Basic · Free Fallback)",
        "group": "local_basic",
        "engine": "edge",
        "voice": "pt-BR-AntonioNeural",
        "voice_en": "en-US-AndrewNeural",
        "gender": "M",
        "desc": "Alternativa masculina leve (sem chave Gemini); cai para SAPI se offline.",
        "desc_en": "Lightweight male fallback voice (no Gemini key required).",
    },
    "edge_thalita": {
        "label": "Thalita (Local/Básica · Fallback Grátis)",
        "label_en": "Thalita (Local/Basic · Free Fallback)",
        "group": "local_basic",
        "engine": "edge",
        "voice": "pt-BR-ThalitaMultilingualNeural",
        "voice_en": "en-US-EmmaNeural",
        "gender": "F",
        "desc": "Alternativa feminina leve (sem chave Gemini); cai para SAPI se offline.",
        "desc_en": "Lightweight female fallback voice (no Gemini key required).",
    },
    "edge_francisca": {
        "label": "Francisca (Local/Básica · Fallback Grátis)",
        "label_en": "Francisca (Local/Basic · Free Fallback)",
        "group": "local_basic",
        "engine": "edge",
        "voice": "pt-BR-FranciscaNeural",
        "voice_en": "en-US-JennyNeural",
        "gender": "F",
        "desc": "Alternativa feminina clara (sem chave Gemini); cai para SAPI se offline.",
        "desc_en": "Clear female fallback voice (no Gemini key required).",
    },
    "sapi_offline": {
        "label": "Windows SAPI (100% Local · Offline · 0 VRAM)",
        "label_en": "Windows SAPI (100% Local · Offline · 0 VRAM)",
        "group": "local_basic",
        "engine": "sapi",
        "voice": "",
        "gender": "M",
        "desc": "Voz nativa offline do Windows para quando não houver internet.",
        "desc_en": "Built-in offline Windows voice when there is no internet.",
    },
}

_GEMINI_TTS_MODELS = (
    "gemini-2.5-flash-preview-tts",
    "gemini-2.5-pro-preview-tts",
    "gemini-3.8-flash-lite-tts",
    "gemini-3.8-flash-tts",
)

_tts_cool_lock = threading.Lock()
_tts_cooldown: dict[str, float] = {}

_tts_cache_lock = threading.Lock()
_tts_cache: OrderedDict[tuple[str, str, str], tuple[bytes, str, str]] = OrderedDict()
_TTS_CACHE_MAX = 48
_TTS_CACHE_MAX_CHARS = 220

_VOICE_CMD_RE = re.compile(
    r"^(?:jarvis[,:\s]+)?(?:trocar?|mudar?|alterar?|usar?|ativar?|colocar?|selecionar?)?"
    r"\s*(?:a\s+)?voz(?:\s+(?:para|pro|pra))?\s+(.+?)[.!?]*$",
    re.I,
)


def _tts_is_cooling(model_id: str) -> bool:
    with _tts_cool_lock:
        until = _tts_cooldown.get(model_id, 0.0)
        if until and time.monotonic() < until:
            return True
        _tts_cooldown.pop(model_id, None)
        return False


def _tts_cool(model_id: str, seconds: float) -> None:
    with _tts_cool_lock:
        _tts_cooldown[model_id] = time.monotonic() + float(seconds)


def clear_tts_cache() -> None:
    """Clear in-memory synthesized short-phrase cache."""
    with _tts_cache_lock:
        _tts_cache.clear()


def _strip_accents(s: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower().strip()


def resolve_voice_command(text: str, ai_mode: str = "") -> str | None:
    """Match an explicit PT-BR voice switch command (e.g. 'voz aoede') to a VOICE_CATALOG key."""
    m = _VOICE_CMD_RE.match(str(text or "").strip())
    if not m:
        return None
    target = _strip_accents(m.group(1))
    # Remove trailing polite filler words
    target = re.sub(r"\b(por\s+favor|pfv|agora|online|local)\b", " ", target)
    target = re.sub(r"\s+", " ", target).strip()
    if not target:
        return None

    mode = (ai_mode or "").strip().lower()
    is_local = mode in ("local", "hybrid_light", "workstation_pro")

    name_map = {
        "charon": "gemini_charon",
        "caronte": "gemini_charon",
        "fenrir": "gemini_fenrir",
        "orus": "gemini_orus",
        "puck": "gemini_puck",
        "aoede": "gemini_aoede",
        "aoade": "gemini_aoede",
        "aode": "gemini_aoede",
        "kore": "gemini_kore",
        "core": "gemini_kore",
        "leda": "gemini_leda",
        "dani": "gemini_dani",
        "zephyr": "gemini_zephyr",
        "zefir": "gemini_zephyr",
        "antonio": "edge_antonio",
        "thalita": "edge_thalita",
        "talita": "edge_thalita",
        "francisca": "edge_francisca",
        "sapi": "sapi_offline",
        "windows": "sapi_offline",
        "offline": "sapi_offline",
    }
    for alias, vkey in name_map.items():
        if re.search(rf"\b{alias}\b", target):
            spec = VOICE_CATALOG[vkey]
            if is_local and spec["engine"] == "gemini":
                return "edge_thalita" if spec["gender"] == "F" else "edge_antonio"
            return vkey

    if re.search(r"\b(feminina|mulher|acolhedora|suave)\b", target):
        return "edge_thalita" if is_local else "gemini_aoede"
    if re.search(r"\b(masculina|homem|grave|executiva)\b", target):
        return "edge_antonio" if is_local else "gemini_charon"
    return None

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "]+",
    flags=re.UNICODE,
)


def _get_cloud_clone_cfg() -> tuple[str, str, str]:
    app_cfg = cfg.load_config()
    sec = cfg.load_secrets()
    prov = str(app_cfg.get("cloud_clone_provider") or "").strip().lower()
    vid = str(app_cfg.get("cloud_clone_voice_id") or "").strip()
    key = str(sec.get("cloud_clone_api_key") or "").strip()
    return prov, vid, key


def _cloud_clone_tts(text: str, *, timeout_s: float = 15.0) -> tuple[bytes | None, str, str, str]:
    """Synthesize cloned voice via ElevenLabs Flash v2.5 or Cartesia Sonic (stdlib urllib)."""
    prov, vid, key = _get_cloud_clone_cfg()
    if prov not in ("elevenlabs", "cartesia") or not vid or not key:
        return None, "", "", ""
    if prov == "elevenlabs":
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{vid}"
        payload = {
            "text": text,
            "model_id": "eleven_flash_v2_5",
            "voice_settings": {"stability": 0.45, "similarity_boost": 0.8},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "audio/mpeg",
                "xi-api-key": key,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = resp.read()
            if data and len(data) >= 256:
                return data, "audio/mpeg", "ElevenLabs Flash v2.5", "ok:elevenlabs"
            return None, "", "", "elevenlabs:empty"
        except urllib.error.HTTPError as he:
            return None, "", "", f"elevenlabs:HTTP_{he.code}"
        except Exception as exc:
            return None, "", "", f"elevenlabs:{type(exc).__name__}"

    # Cartesia Sonic
    url = "https://api.cartesia.ai/tts/bytes"
    payload = {
        "model_id": "sonic-2",
        "transcript": text,
        "voice": {"mode": "id", "id": vid},
        "language": "pt",
        "output_format": {
            "container": "wav",
            "encoding": "pcm_s16le",
            "sample_rate": 24000,
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-API-Key": key,
            "Cartesia-Version": "2024-06-10",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = resp.read()
        if data and len(data) >= 256:
            return data, "audio/wav", "Cartesia Sonic", "ok:cartesia"
        return None, "", "", "cartesia:empty"
    except urllib.error.HTTPError as he:
        return None, "", "", f"cartesia:HTTP_{he.code}"
    except Exception as exc:
        return None, "", "", f"cartesia:{type(exc).__name__}"


def list_voices(lang: str = "") -> list[dict[str, Any]]:
    """Return ordered metadata for all unified voices (dynamically flags VoiceStudio / cloud clones)."""
    is_en = str(lang or cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    try:
        from jarvis_core import voicestudio_clone as vs_clone
        dani_clone = vs_clone.is_available("dani")
    except Exception:
        dani_clone = False
    c_prov, c_vid, c_key = _get_cloud_clone_cfg()
    cloud_active = c_prov in ("elevenlabs", "cartesia") and bool(c_vid) and bool(c_key)
    is_public_frozen = bool(getattr(sys, "frozen", False))
    out: list[dict[str, Any]] = []
    for vid, spec in VOICE_CATALOG.items():
        is_dani = vid == "gemini_dani"
        if is_dani and is_public_frozen and not dani_clone and not cloud_active:
            continue
        is_clone = is_dani and dani_clone
        is_cloud = is_dani and cloud_active
        if is_cloud:
            prov_lbl = "ElevenLabs" if c_prov == "elevenlabs" else "Cartesia Sonic"
            label = f"Dani (Cloned · {prov_lbl} Cloud)" if is_en else f"Dani (Clonada · {prov_lbl} Nuvem)"
            desc = (
                f"Real cloned voice via {prov_lbl} cloud with Gemini Online brain."
                if is_en
                else f"Voz real da Dani via {prov_lbl} em nuvem com cérebro online Gemini."
            )
        elif is_clone:
            label = "Dani (Cloned · VoiceStudio GPU + Online)" if is_en else "Dani (Clonada · VoiceStudio GPU + Online)"
            desc = (
                "Real cloned voice via VoiceStudio Vulkan GPU with Gemini Online brain."
                if is_en
                else "Voz real da Dani clonada via VoiceStudio Vulkan GPU com cérebro online Gemini."
            )
        else:
            label = str(spec.get("label_en") if is_en else spec["label"])
            desc = str(spec.get("desc_en") if is_en else spec["desc"])
        out.append({
            "id": vid,
            "label": label,
            "label_en": str(spec.get("label_en") or spec["label"]),
            "group": str(spec["group"]),
            "engine": str(spec["engine"]),
            "voice": str(spec["voice"]),
            "gender": str(spec["gender"]),
            "desc": desc,
            "desc_en": str(spec.get("desc_en") or desc),
            "requires_gemini_key": spec["engine"] == "gemini",
            "clone_ready": is_clone,
            "cloud_clone_active": is_cloud,
        })
    return out


def clean_text_for_speech(text: str, max_chars: int = 900, lang: str = "") -> str:
    """Strip Markdown, code blocks, URLs, emojis and symbols so TTS never speaks 'asterisco'."""
    is_en = str(lang or cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    s = str(text or "")
    s = re.sub(r"<think>[\s\S]*?</think>", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"```[\s\S]*?```", " code shown on screen. " if is_en else " código exibido na tela. ", s)
    s = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", s)
    s = re.sub(r"https?://\S+|www\.\S+", " link on screen " if is_en else " link na tela ", s)
    s = _EMOJI_RE.sub(" ", s)
    s = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", s)
    s = re.sub(r"(?m)^\s*[-*•●◈▸►]+\s+", "", s)
    s = re.sub(r"(?m)^\s*\d+[.)]\s+", "", s)
    # Remove literal markdown / formatting punctuation completely
    s = re.sub(r"[*_`~|<>^\\\[\]{}#]", " ", s)
    s = s.replace("—", ", ").replace("–", ", ").replace(";", ", ")
    # Remove stray isolated dashes used as bullets/separators
    s = re.sub(r"(?<!\w)-(?!\w)", " ", s)
    s = re.sub(r"\s+([,.:!?])", r"\1", s)
    s = re.sub(r"([,.:!?]){2,}", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) <= max_chars:
        return s
    # Truncate cleanly on sentence boundary (or word boundary)
    cut = s[:max_chars]
    last_end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if last_end >= max_chars // 2:
        return cut[: last_end + 1].strip()
    last_sp = cut.rfind(" ")
    return (cut[:last_sp] if last_sp > 0 else cut).strip()


def _pcm_to_wav(raw_audio: bytes, mime_type: str) -> bytes:
    mt = str(mime_type or "").lower()
    if mt.startswith("audio/wav") or raw_audio[:4] == b"RIFF":
        return raw_audio
    sr = 24000
    if "rate=" in mt:
        try:
            sr = int(mt.split("rate=", 1)[1].split(";", 1)[0].strip())
        except Exception:
            sr = 24000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(raw_audio)
    return buf.getvalue()


def _gemini_tts_wav(text: str, voice_name: str) -> tuple[bytes | None, str]:
    """Synthesize fluent WAV audio via Gemini REST API (stdlib urllib, zero SDK requirement)."""
    api_key = cfg.get_gemini_api_key()
    if not api_key:
        return None, "no_gemini_key"
    payload = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": voice_name}
                }
            },
        },
    }
    raw_body = json.dumps(payload).encode("utf-8")
    candidates = [m for m in _GEMINI_TTS_MODELS if not _tts_is_cooling(m)]
    last_reason = "rest_tts_cooling" if not candidates else "gemini_tts_no_audio"
    for model_id in candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={api_key}"
        req = urllib.request.Request(
            url,
            data=raw_body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            cands = obj.get("candidates") or []
            if not cands:
                last_reason = f"{model_id}:empty_candidates"
                continue
            parts = ((cands[0].get("content") or {}).get("parts")) or []
            for part in parts:
                inline = part.get("inlineData") or part.get("inline_data")
                if not isinstance(inline, dict):
                    continue
                b64_data = inline.get("data") or ""
                if not b64_data:
                    continue
                audio_raw = base64.b64decode(b64_data)
                if audio_raw:
                    mime = str(inline.get("mimeType") or inline.get("mime_type") or "audio/L16;rate=24000")
                    return _pcm_to_wav(audio_raw, mime), f"ok:{model_id}"
        except urllib.error.HTTPError as he:
            last_reason = f"{model_id}:HTTP_{he.code}"
            if he.code in (401, 403):
                return None, last_reason
            if he.code == 429:
                _tts_cool(model_id, 300.0)
            elif he.code in (400, 404):
                _tts_cool(model_id, 3600.0)
            elif he.code in (503, 504):
                _tts_cool(model_id, 120.0)
            continue
        except Exception as exc:
            last_reason = f"{model_id}:{type(exc).__name__}"
            _tts_cool(model_id, 120.0)
            continue

    # Separate Gemini Live quota pool fallback: keeps native Gemini voice quality on REST 429
    try:
        from jarvis_core import gemini_live_bridge as glive
        cur_lang = str(cfg.load_config().get("language") or "pt-BR").strip()
        wav_live, live_reason = glive.synthesize_live_oneshot_wav(text, voice_name, api_key, lang=cur_lang)
        if wav_live:
            return wav_live, live_reason
        last_reason = f"{last_reason}|{live_reason}"
    except Exception as exc:
        last_reason = f"{last_reason}|live:{type(exc).__name__}"
    return None, last_reason


def _edge_tts_synth(text: str, voice_id: str, rate: str = "+6%") -> bytes:
    import time
    import edge_tts  # type: ignore

    async def _run() -> bytes:
        comm = edge_tts.Communicate(text, voice_id, rate=rate)
        chunks = bytearray()
        async for ev in comm.stream():
            if ev.get("type") == "audio" and ev.get("data"):
                chunks.extend(ev["data"])
        return bytes(chunks)

    last_err: Exception | None = None
    for attempt in range(2):
        try:
            data = asyncio.run(_run())
            if data:
                return data
        except Exception as exc:
            last_err = exc
            if attempt == 0:
                time.sleep(0.3)
    if last_err:
        raise last_err
    raise RuntimeError("edge-tts retornou áudio vazio.")


def _sapi_wav_synth(text: str, lang: str = "") -> bytes:
    if os.name != "nt":
        raise RuntimeError("Windows SAPI disponível apenas no Windows.")
    is_en = str(lang or cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    culture_like = "en*" if is_en else "pt*"
    safe_txt = (text or "").replace("'", "''").replace("\r", " ").replace("\n", " ")[:1200]
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wav_path = Path(tf.name)
    try:
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$v = $s.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Culture.Name -like '{culture_like}' }} | Select-Object -First 1; "
            "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; "
            f"$s.SetOutputToWaveFile('{str(wav_path).replace(chr(39), chr(39)*2)}'); "
            f"$s.Speak('{safe_txt}'); "
            "$s.Dispose();"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode != 0 or not wav_path.is_file() or wav_path.stat().st_size < 44:
            raise RuntimeError(f"SAPI falhou: {(r.stderr or r.stdout)[:160]}")
        return wav_path.read_bytes()
    finally:
        wav_path.unlink(missing_ok=True)


def synthesize_with_info(text: str, voice_key: str = "gemini_charon", ai_mode: str = "") -> tuple[bytes, str, str, bool, str]:
    """Returns (audio_bytes, mime_type, voice_used, fallback_used, reason)."""
    cur_lang = str(cfg.load_config().get("language") or "pt-BR").strip()
    is_en_tts = cur_lang.lower().startswith("en")
    clean = clean_text_for_speech(text, max_chars=900, lang=cur_lang)
    if not clean:
        raise ValueError("Texto vazio para síntese de voz.")

    mode = (ai_mode or "").strip().lower()
    if voice_key == "gemini_dani" and bool(getattr(sys, "frozen", False)):
        c_prov0, c_vid0, c_key0 = _get_cloud_clone_cfg()
        cloud_ok0 = c_prov0 in ("elevenlabs", "cartesia") and bool(c_vid0) and bool(c_key0)
        try:
            from jarvis_core import voicestudio_clone as _vs0
            local_ok0 = _vs0.is_available("dani")
        except Exception:
            local_ok0 = False
        if not cloud_ok0 and not local_ok0:
            voice_key = "gemini_aoede"
    spec = VOICE_CATALOG.get(voice_key) or VOICE_CATALOG["gemini_charon"]
    engine = str(spec["engine"])
    reason = ""

    # Mode-consistency guard: strict separation preserving voice gender
    if mode in ("local", "hybrid_light", "workstation_pro") and engine == "gemini":
        engine = "edge"
        spec = VOICE_CATALOG["edge_thalita"] if spec["gender"] == "F" else VOICE_CATALOG["edge_antonio"]
        reason = "forced_local_mode"
    elif mode in ("cloud_free", "online", "auto", "") and engine != "gemini" and cfg.has_gemini_api_key():
        engine = "gemini"
        spec = VOICE_CATALOG["gemini_aoede"] if spec["gender"] == "F" else VOICE_CATALOG["gemini_charon"]
        reason = "forced_online_mode"

    cache_key: tuple[str, str, str] | None = None
    if len(clean) <= _TTS_CACHE_MAX_CHARS:
        cache_key = (f"{engine}:{'en' if is_en_tts else 'pt'}", str(spec["voice"]), clean)
        with _tts_cache_lock:
            hit = _tts_cache.get(cache_key)
            if hit is not None:
                _tts_cache.move_to_end(cache_key)
                c_audio, c_mime, c_used = hit
                return c_audio, c_mime, c_used, (reason == "forced_local_mode"), "cache:hit"

    def _store_cache(a: bytes, m: str, u: str) -> None:
        if cache_key is None or len(a) < 512:
            return
        with _tts_cache_lock:
            _tts_cache[cache_key] = (a, m, u)
            _tts_cache.move_to_end(cache_key)
            while len(_tts_cache) > _TTS_CACHE_MAX:
                _tts_cache.popitem(last=False)

    # 0a) Optional ultra-low-latency cloud voice clone (ElevenLabs Flash v2.5 / Cartesia Sonic)
    if voice_key == "gemini_dani":
        c_prov, c_vid, c_key = _get_cloud_clone_cfg()
        if c_prov in ("elevenlabs", "cartesia") and c_vid and c_key:
            cc_key: tuple[str, str, str] | None = (
                ("cloud_clone", c_prov, clean) if len(clean) <= _TTS_CACHE_MAX_CHARS else None
            )
            if cc_key is not None:
                with _tts_cache_lock:
                    hit_cc = _tts_cache.get(cc_key)
                    if hit_cc is not None:
                        _tts_cache.move_to_end(cc_key)
                        c_audio, c_mime, c_used = hit_cc
                        return c_audio, c_mime, c_used, False, f"cache:cloud_clone_{c_prov}"
            cc_audio, cc_mime, cc_used, cc_reason = _cloud_clone_tts(clean)
            if cc_audio:
                if cc_key is not None and len(cc_audio) >= 512:
                    with _tts_cache_lock:
                        _tts_cache[cc_key] = (cc_audio, cc_mime, cc_used)
                        _tts_cache.move_to_end(cc_key)
                        while len(_tts_cache) > _TTS_CACHE_MAX:
                            _tts_cache.popitem(last=False)
                return cc_audio, cc_mime, cc_used, False, cc_reason
            from jarvis_core import runtime_log as rlog
            rlog.log_event("cloud_clone", f"{cc_reason} -> fallback para VoiceStudio/Gemini", level="WARNING")
            reason = cc_reason

    # 0b) Local GPU zero-shot cloned voice (VoiceStudio / OmniVoice Vulkan) when configured for gemini_dani
    if voice_key == "gemini_dani":
        try:
            from jarvis_core import voicestudio_clone as vs_clone
            if vs_clone.is_available("dani"):
                vs_cache_key: tuple[str, str, str] | None = (
                    ("voicestudio", "dani", clean) if len(clean) <= _TTS_CACHE_MAX_CHARS else None
                )
                if vs_cache_key is not None:
                    with _tts_cache_lock:
                        hit_vs = _tts_cache.get(vs_cache_key)
                        if hit_vs is not None:
                            _tts_cache.move_to_end(vs_cache_key)
                            c_audio, c_mime, c_used = hit_vs
                            return c_audio, c_mime, c_used, False, "cache:voicestudio_vulkan"
                wav_vs = vs_clone.synth_wav(clean, profile_id="dani", timeout_s=45.0)
                if wav_vs and wav_vs.startswith(b"RIFF"):
                    used_vs = "Dani Clonada (VoiceStudio Vulkan)"
                    if vs_cache_key is not None and len(wav_vs) >= 512:
                        with _tts_cache_lock:
                            _tts_cache[vs_cache_key] = (wav_vs, "audio/wav", used_vs)
                            _tts_cache.move_to_end(vs_cache_key)
                            while len(_tts_cache) > _TTS_CACHE_MAX:
                                _tts_cache.popitem(last=False)
                    return wav_vs, "audio/wav", used_vs, False, "ok:voicestudio_vulkan"
        except Exception as exc:
            from jarvis_core import runtime_log as rlog
            rlog.log_event("voicestudio", f"clone fallback to Gemini Leda: {exc}", level="WARNING")
            reason = f"vs_clone:{type(exc).__name__}"

    # 1) Gemini Neural Ultra-Fluid online voice (when API key is configured)
    if engine == "gemini":
        wav_g, gem_reason = _gemini_tts_wav(clean, str(spec["voice"]))
        reason = gem_reason
        if wav_g:
            used_lbl = f"Gemini Dani ({spec['voice']})" if voice_key == "gemini_dani" else f"Gemini {spec['voice']}"
            _store_cache(wav_g, "audio/wav", used_lbl)
            return wav_g, "audio/wav", used_lbl, False, reason
        # Smooth online fallback (gender-matched Edge Neural) — never robotic SAPI while online
        if importlib.util.find_spec("edge_tts") is not None:
            is_en_tts = str(cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
            if is_en_tts:
                fb_voice = "en-US-EmmaNeural" if spec["gender"] == "F" else "en-US-AndrewNeural"
            else:
                fb_voice = "pt-BR-ThalitaMultilingualNeural" if spec["gender"] == "F" else "pt-BR-AntonioNeural"
            try:
                mp3_fb = _edge_tts_synth(clean, fb_voice)
                if mp3_fb:
                    return mp3_fb, "audio/mpeg", f"{fb_voice} (fallback online)", True, reason
            except Exception as exc:
                reason = f"{reason}|edge:{type(exc).__name__}"

    # 2) Edge Neural (PT-BR or EN depending on configured language, no Gemini key required)
    if engine == "edge" and importlib.util.find_spec("edge_tts") is not None:
        try:
            is_en_tts = str(cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
            edge_name = str((spec.get("voice_en") if is_en_tts else spec["voice"]) or spec["voice"])
            mp3 = _edge_tts_synth(clean, edge_name)
            if mp3:
                used_lbl = edge_name
                _store_cache(mp3, "audio/mpeg", used_lbl)
                return mp3, "audio/mpeg", used_lbl, (reason == "forced_local_mode"), (reason or "ok:edge")
        except Exception as exc:
            reason = f"edge:{type(exc).__name__}"

    # 3) Guaranteed local offline fallback (Windows SAPI, already sanitized!)
    wav = _sapi_wav_synth(clean)
    return wav, "audio/wav", "Windows SAPI Offline", (engine != "sapi"), (reason or "sapi_selected")


def synthesize(text: str, voice_key: str = "gemini_charon") -> tuple[bytes, str, str, bool]:
    """Backwards-compatible 4-tuple wrapper."""
    audio, mime, used, fb, _reason = synthesize_with_info(text, voice_key)
    return audio, mime, used, fb


def get_or_create_voice_sample(
    voice_key: str = "gemini_charon",
    *,
    ai_mode: str = "",
    lang: str = "pt-BR",
) -> tuple[bytes, str, str]:
    """Return instant local disk-cached preview sample WAV/MP3 (0 ms after first generation)."""
    vk = str(voice_key or "gemini_charon").strip().lower()
    if vk not in VOICE_CATALOG:
        vk = "gemini_charon"
    is_en = str(lang or "pt-BR").strip().lower().startswith("en")
    suffix = "_en" if is_en else ""
    samples_dir = cfg.DATA_DIR / "voice_samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    wav_p = samples_dir / f"{vk}{suffix}.wav"
    mp3_p = samples_dir / f"{vk}{suffix}.mp3"
    if wav_p.is_file() and wav_p.stat().st_size > 1000:
        return wav_p.read_bytes(), "audio/wav", vk
    if mp3_p.is_file() and mp3_p.stat().st_size > 1000:
        return mp3_p.read_bytes(), "audio/mpeg", vk

    short_name = str(VOICE_CATALOG[vk]["label"]).split("(", 1)[0].strip()
    if is_en:
        phrase = f"Hello! I am {short_name}, ready to assist you in JARVIS Tactical Clean HUD."
    elif vk == "gemini_dani":
        phrase = "Oi! Agora minha voz está bem mais ágil, natural e pronta para conversar com você no Jarvis."
    else:
        phrase = f"Olá! Eu sou a voz {short_name}, pronta para operar no JARVIS Tactical."
    eff_mode = ai_mode or ("cloud_free" if VOICE_CATALOG[vk]["group"] == "online_gemini" else "local")
    audio, mime, _used, _fb, _reason = synthesize_with_info(phrase, vk, ai_mode=eff_mode)
    target = mp3_p if "mpeg" in mime else wav_p
    target.write_bytes(audio)
    return audio, mime, vk
