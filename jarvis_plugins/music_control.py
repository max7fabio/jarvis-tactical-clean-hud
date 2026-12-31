"""
Native Windows media/music playback controller plugin.
Sends standard Win32 VK_MEDIA_* and VK_VOLUME_* hardware keys to control Spotify,
YouTube Music, VLC, or any active media player.
100% original MIT-licensed clean-room code (Python stdlib only).
"""
from __future__ import annotations

import ctypes
import os
from typing import Any

from jarvis_core import permissions as perms_mod

PLUGIN = {
    "name": "music_control",
    "tier": "standard",
    "brief": "Controles globais de música e mídia do Windows (play/pause, próxima, anterior, parar, volume, mudo).",
    "description": (
        "Envia teclas nativas de mídia do Windows (VK_MEDIA_* e VK_VOLUME_*) "
        "para controlar Spotify, YouTube Music, VLC e players em execução."
    ),
}

_MEDIA_KEYS: dict[str, tuple[int, int, str]] = {
    "play_pause": (0xB3, 1, "Play/pause de mídia alternado."),
    "play": (0xB3, 1, "Reprodução de mídia acionada."),
    "pause": (0xB3, 1, "Mídia pausada/retomada."),
    "next": (0xB0, 1, "Avançado para a próxima faixa."),
    "previous": (0xB1, 1, "Voltado para a faixa anterior."),
    "prev": (0xB1, 1, "Voltado para a faixa anterior."),
    "stop": (0xB2, 1, "Reprodução de mídia parada."),
    "volume_up": (0xAF, 3, "Volume aumentado."),
    "volume_down": (0xAE, 3, "Volume diminuído."),
    "mute": (0xAD, 1, "Mudo alternado."),
}


def _tap_vk(vk: int, taps: int = 1) -> bool:
    if os.name != "nt":
        return False
    try:
        u32 = ctypes.windll.user32
        for _ in range(max(1, taps)):
            u32.keybd_event(vk, 0, 0, 0)
            u32.keybd_event(vk, 0, 2, 0)
        return True
    except Exception:
        return False


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    if not perms_mod.is_allowed("dia_a_dia"):
        return "A permissão 'Lembretes, notas, Office e som' está desativada na Central Moderna."
    p = dict(params or {})
    p.update(kwargs)
    action = str(p.get("action") or "play_pause").strip().lower()
    spec = _MEDIA_KEYS.get(action)
    if not spec:
        return f"Ação de mídia desconhecida: {action}."
    vk, taps, msg = spec
    if not _tap_vk(vk, taps):
        return "Controle de mídia nativo indisponível neste sistema operacional."
    return msg
