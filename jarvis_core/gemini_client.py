"""
100% original lightweight Google Gemini REST API client (MIT License).
Zero SDK dependencies; works with free-tier Google AI Studio API keys.
"""
from __future__ import annotations

import base64
import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Iterator

from jarvis_core import config as cfg

FAST = "gemini-3.5-flash-lite"
SMART = "gemini-3.5-flash"
FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.8-flash",
    "gemini-flash-lite-latest",
    "gemini-2.5-flash",
    "gemini-3-flash-preview",
    "gemini-flash-latest",
)

_cool_lock = threading.Lock()
_model_cooldown: dict[str, float] = {}


def _is_cooling(model: str) -> bool:
    with _cool_lock:
        until = _model_cooldown.get(model, 0.0)
        if until and time.monotonic() < until:
            return True
        _model_cooldown.pop(model, None)
        return False


def _cool_model(model: str, seconds: float) -> None:
    with _cool_lock:
        _model_cooldown[model] = time.monotonic() + float(seconds)


def _active_models(models: tuple[str, ...] | list[str]) -> list[str]:
    ordered = list(models)
    ready = [m for m in ordered if not _is_cooling(m)]
    return ready or ordered


def text(
    prompt: str,
    *,
    tier: str = SMART,
    system_instruction: str = "",
    timeout_ms: int = 30000,
    temperature: float = 0.25,
) -> str:
    api_key = cfg.get_gemini_api_key()
    if not api_key:
        return ""
    models: list[str] = [tier] if tier else []
    for m in FALLBACK_MODELS:
        if m not in models:
            models.append(m)
    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": str(prompt or "")}]}],
        "generationConfig": {"temperature": float(temperature)},
    }
    if system_instruction:
        body["systemInstruction"] = {"parts": [{"text": str(system_instruction)}]}
    data = json.dumps(body).encode("utf-8")
    timeout_s = max(5.0, float(timeout_ms) / 1000.0)
    active = _active_models(models)
    for idx, model in enumerate(active):
        per_timeout = min(timeout_s, 18.0) if idx < len(active) - 1 else timeout_s
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=per_timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            cands = obj.get("candidates") or []
            if cands:
                parts = ((cands[0].get("content") or {}).get("parts")) or []
                txt = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                if txt:
                    return txt
        except urllib.error.HTTPError as he:
            if he.code in (400, 401, 403):
                return ""
            if he.code == 429:
                _cool_model(model, 300.0)
            elif he.code == 404:
                _cool_model(model, 3600.0)
            elif he.code in (503, 504):
                _cool_model(model, 120.0)
            continue
        except Exception:
            _cool_model(model, 120.0)
            continue
    return ""


def _build_chat_payload(messages: list[dict[str, Any]], system_instruction: str = "") -> bytes:
    contents = [
        {
            "role": "model" if m.get("role") == "assistant" else "user",
            "parts": [{"text": str(m.get("content") or "")}],
        }
        for m in messages
        if m.get("role") != "system" and str(m.get("content") or "").strip()
    ]
    if not contents:
        contents = [{"role": "user", "parts": [{"text": "Olá"}]}]
    payload: dict[str, Any] = {"contents": contents}
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    return json.dumps(payload).encode("utf-8")


def stream_chat(
    messages: list[dict[str, Any]],
    *,
    system_instruction: str = "",
    models: tuple[str, ...] = FALLBACK_MODELS,
    timeout_s: float = 35.0,
) -> Iterator[tuple[str, str]]:
    """Stream Gemini chat deltas via SSE, yielding (delta_text, model_used)."""
    api_key = cfg.get_gemini_api_key()
    if not api_key:
        return
    raw = _build_chat_payload(messages, system_instruction)
    active = _active_models(models)
    for idx, model in enumerate(active):
        per_timeout = min(timeout_s, 18.0) if idx < len(active) - 1 else timeout_s
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse&key={api_key}"
        req = urllib.request.Request(url, data=raw, method="POST", headers={"Content-Type": "application/json"})
        emitted = False
        try:
            with urllib.request.urlopen(req, timeout=per_timeout) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        obj = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    cands = obj.get("candidates") or []
                    if not cands:
                        continue
                    parts = ((cands[0].get("content") or {}).get("parts")) or []
                    delta = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                    if delta:
                        emitted = True
                        yield delta, model
            if emitted:
                return
        except urllib.error.HTTPError as he:
            if emitted:
                return
            if he.code in (400, 401, 403):
                return
            if he.code == 429:
                _cool_model(model, 300.0)
            elif he.code == 404:
                _cool_model(model, 3600.0)
            elif he.code in (503, 504):
                _cool_model(model, 120.0)
        except Exception:
            if emitted:
                return
            _cool_model(model, 120.0)


def generate_chat(
    messages: list[dict[str, Any]],
    *,
    system_instruction: str = "",
    models: tuple[str, ...] = FALLBACK_MODELS,
    timeout_s: float = 35.0,
) -> tuple[bool, str, str, str]:
    """Multi-turn Gemini REST call returning (ok, reply, model_used, error)."""
    api_key = cfg.get_gemini_api_key()
    if not api_key:
        return False, "", "", "Chave gratuita Gemini não configurada."
    raw = _build_chat_payload(messages, system_instruction)
    last_err = "Sem resposta da API Gemini"
    active = _active_models(models)
    for idx, model in enumerate(active):
        per_timeout = min(timeout_s, 18.0) if idx < len(active) - 1 else timeout_s
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=raw, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=per_timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            cands = obj.get("candidates") or []
            if cands:
                parts = ((cands[0].get("content") or {}).get("parts")) or []
                reply = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                if reply:
                    return True, reply, model, ""
        except urllib.error.HTTPError as he:
            if he.code in (400, 401, 403):
                return False, "", "", f"Chave Gemini inválida/recusada (HTTP {he.code})"
            if he.code == 429:
                _cool_model(model, 300.0)
            elif he.code == 404:
                _cool_model(model, 3600.0)
            elif he.code in (503, 504):
                _cool_model(model, 120.0)
            last_err = f"HTTP {he.code} em {model}"
        except Exception as exc:
            _cool_model(model, 120.0)
            last_err = str(exc)[:140]
    return False, "", "", last_err


def analyze_image(
    image_bytes: bytes,
    prompt: str,
    *,
    mime_type: str = "image/jpeg",
    timeout_s: float = 25.0,
) -> tuple[bool, str, str]:
    """Multimodal Gemini REST call returning (ok, analysis_text_or_error, model_used)."""
    api_key = cfg.get_gemini_api_key()
    if not api_key:
        return False, "Chave gratuita Gemini não configurada para análise visual.", ""
    if not image_bytes:
        return False, "Imagem vazia para análise.", ""
    b64 = base64.b64encode(image_bytes).decode("ascii")
    payload: dict[str, Any] = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": str(prompt or "Descreva objetivamente o que está visível na tela em português do Brasil.")},
                    {"inlineData": {"mimeType": str(mime_type or "image/jpeg"), "data": b64}},
                ],
            }
        ],
        "generationConfig": {"temperature": 0.2},
    }
    raw = json.dumps(payload).encode("utf-8")
    last_err = "Sem resposta visual da API Gemini."
    active = _active_models(FALLBACK_MODELS)
    for idx, model in enumerate(active):
        per_timeout = min(timeout_s, 18.0) if idx < len(active) - 1 else timeout_s
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=raw, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=per_timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            cands = obj.get("candidates") or []
            if cands:
                parts = ((cands[0].get("content") or {}).get("parts")) or []
                reply = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                if reply:
                    return True, reply, model
        except urllib.error.HTTPError as he:
            if he.code in (400, 401, 403):
                return False, f"Chave Gemini inválida/recusada (HTTP {he.code}).", ""
            if he.code == 429:
                _cool_model(model, 300.0)
            elif he.code == 404:
                _cool_model(model, 3600.0)
            elif he.code in (503, 504):
                _cool_model(model, 120.0)
            last_err = f"HTTP {he.code} em {model}"
        except Exception as exc:
            _cool_model(model, 120.0)
            last_err = str(exc)[:140]
    return False, last_err, ""
