"""
Portable configuration, secret storage, and path resolver for JARVIS Tactical Clean HUD.
100% original MIT-licensed code — zero personal hardcoded paths or secrets.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

_lock = threading.Lock()


def _detect_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _detect_user_data_dir(app_dir: Path) -> Path:
    env_dir = os.environ.get("JARVIS_TACTICAL_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return (Path(base) / "JarvisTacticalClean").resolve()
    return app_dir


APP_DIR: Path = _detect_app_dir()
USER_DATA_DIR: Path = _detect_user_data_dir(APP_DIR)
WEB_DIR: Path = APP_DIR / "web"
CONFIG_DIR: Path = USER_DATA_DIR / "config"
DATA_DIR: Path = USER_DATA_DIR / "data"
NOTES_DIR: Path = DATA_DIR / "notes"
LOGS_DIR: Path = USER_DATA_DIR / "logs"
PLUGINS_DIR: Path = APP_DIR / "jarvis_plugins"

CONFIG_FILE: Path = CONFIG_DIR / "config.json"
SECRETS_FILE: Path = CONFIG_DIR / "local_secrets.json"
BRAIN_ROUTING_FILE: Path = CONFIG_DIR / "brain_routing.json"
ACTIVE_CAD_FILE: Path = CONFIG_DIR / "active_cad_context.json"
ANTIGRAVITY_JOB_FILE: Path = CONFIG_DIR / "antigravity_live_job.json"
SOLIDCRAFT_STAGE_FILE: Path = CONFIG_DIR / "solidcraft_live_stage.json"
PLUGINS_STATE_FILE: Path = CONFIG_DIR / "plugins_state.json"
PERMISSIONS_FILE: Path = CONFIG_DIR / "permissions.json"
CONTACTS_FILE: Path = CONFIG_DIR / "contacts.json"
LONG_TERM_MEMORY_FILE: Path = DATA_DIR / "long_term_memory.json"

for _d in (CONFIG_DIR, DATA_DIR, NOTES_DIR, LOGS_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

DEFAULT_CONFIG: dict[str, Any] = {
    "app_name": "JARVIS Tactical Clean HUD",
    "version": "3.5.1",
    "author": "MaxFabio Baére",
    "commander_name": "",
    "first_run_completed": False,
    "host": "127.0.0.1",
    "port": 11440,
    "ai_mode": "cloud_free",  # cloud_free | local | hybrid_light | workstation_pro
    "local_ai_installed": False,
    "preferred_local_model": "qwen3:14b",
    "fast_local_model": "qwen2.5:3b",
    "coder_local_model": "qwen2.5-coder:14b",
    "brain_mode": "antigravity_total",  # jarvis | antigravity_cad | antigravity_total
    "chat_style": "auto",
    "voice_engine": "gemini_charon",
    "dani_voice_tempo": 1.14,
    "hud_density": "completo",  # simples | minimo | completo
    "wake_word_enabled": False,
    "speech_finish_ms": 780,
    "cloud_clone_provider": "",
    "cloud_clone_voice_id": "",
    "voice_clone_source_dir": "",
    "github_repo": "max7fabio/jarvis-tactical-clean-hud",
    "mic_continuous": True,
    "warp_mesh": "hyperspace",
    "avatar_name": "esfera",
    "hud_skin": "tactical_emerald",
    "ui_sfx_enabled": True,
    "cad_module_enabled": False,
    "music_library_dir": "",
    "preferred_browser": "default",
    "browser_reuse_tab": True,
    "audio_input_id": "",
    "audio_output_id": "",
    "voice_output_volume": 0.90,
    "language": "pt-BR",
    "morning_brief_enabled": True,
    "morning_brief_last_date": "",
    "remote_access_enabled": False,
    "gemini_memory_dir": "",
    "workspace_dir": "",
    "projects_dir": "",
    "notes_dir": "",
    "ollama_url": "http://127.0.0.1:11434",
    "obsidian_vaults": [],
    "youtube_channels": [],
}


def get_workspace_dir(cfg: dict[str, Any] | None = None) -> Path:
    c = cfg if cfg is not None else load_config()
    raw = str(c.get("workspace_dir") or os.environ.get("JARVIS_WORKSPACE") or "").strip()
    if raw:
        p = Path(raw).expanduser()
        if p.is_dir():
            return p.resolve()
    return USER_DATA_DIR


def get_projects_dir(subdir: str = "Projects", cfg: dict[str, Any] | None = None) -> Path:
    c = cfg if cfg is not None else load_config()
    raw = str(c.get("projects_dir") or os.environ.get("JARVIS_PROJECTS_DIR") or "").strip()
    base = Path(raw).expanduser() if raw else (USER_DATA_DIR / "projects")
    out = base / subdir if subdir else base
    try:
        out.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return out


def load_config() -> dict[str, Any]:
    out = dict(DEFAULT_CONFIG)
    with _lock:
        if CONFIG_FILE.is_file():
            try:
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    out.update(raw)
            except Exception:
                pass
    return out


def save_config(updates: dict[str, Any]) -> dict[str, Any]:
    cur = load_config()
    if isinstance(updates, dict):
        for k, v in updates.items():
            if k in DEFAULT_CONFIG or k in ("setup_completed", "last_hardware_tier"):
                cur[k] = v
    with _lock:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(CONFIG_FILE)
    return cur


def load_secrets() -> dict[str, str]:
    out: dict[str, str] = {}
    with _lock:
        if SECRETS_FILE.is_file():
            try:
                raw = json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if isinstance(v, str) and v.strip():
                            out[str(k)] = v.strip()
            except Exception:
                pass
    return out


def save_secret(key: str, value: str) -> None:
    cur = load_secrets()
    val = (value or "").strip()
    if val:
        cur[str(key)] = val
    else:
        cur.pop(str(key), None)
    with _lock:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SECRETS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(SECRETS_FILE)


def get_gemini_api_key() -> str:
    env_k = os.environ.get("GEMINI_API_KEY", "").strip() or os.environ.get("GOOGLE_API_KEY", "").strip()
    if env_k:
        return env_k
    sec = load_secrets()
    return str(sec.get("gemini_api_key") or "").strip()


def has_gemini_api_key() -> bool:
    return bool(get_gemini_api_key())


def get_gemini_key_mask() -> str:
    k = get_gemini_api_key()
    if not k:
        return ""
    if len(k) >= 12:
        return f"{k[:4]}{'•' * 12}{k[-4:]}"
    return "•" * 12
