"""
Clean-room Windows WASAPI audio mixer for JARVIS Tactical Clean HUD.
Strictly separates:
  - System Master Volume (EndpointVolume via pycaw, Win32 VK fallback)
  - Browser / App Session Volume (SimpleAudioVolume for Edge/Chrome/Brave/Firefox/Opera)
Thread-safe COM initialization/uninitialization on every call.
MIT License.
"""
from __future__ import annotations

import ctypes
import os
from typing import Any

_BROWSER_PROCS = ("msedge.exe", "chrome.exe", "brave.exe", "firefox.exe", "opera.exe", "opera_gx.exe")

_VK_VOLUME_MUTE = 0xAD
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_UP = 0xAF


def _clamp_pct(val: float) -> int:
    return max(0, min(100, int(round(val))))


def _tap_vk(vk: int, taps: int = 1) -> bool:
    if os.name != "nt":
        return False
    try:
        u32 = ctypes.windll.user32
        for _ in range(max(1, min(20, int(taps)))):
            u32.keybd_event(vk, 0, 0, 0)
            u32.keybd_event(vk, 0, 2, 0)
        return True
    except Exception:
        return False


def get_process_name_for_hwnd(hwnd: int) -> str:
    """Return lowercase executable name (e.g. 'msedge.exe') owning hwnd, or ''."""
    if os.name != "nt" or not hwnd:
        return ""
    try:
        pid = ctypes.c_ulong(0)
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        try:
            import psutil  # type: ignore
            return str(psutil.Process(int(pid.value)).name() or "").strip().lower()
        except Exception:
            pass
        k32 = ctypes.windll.kernel32
        hproc = k32.OpenProcess(0x1000, False, int(pid.value))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not hproc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(260)
            size = ctypes.c_ulong(260)
            if k32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).strip().lower()
        finally:
            k32.CloseHandle(hproc)
    except Exception:
        pass
    return ""


def _get_endpoint_volume():
    """Return pycaw EndpointVolume interface (Python 3.15 AudioDevice wrapper + legacy fallback)."""
    from pycaw.pycaw import AudioUtilities  # type: ignore
    dev = AudioUtilities.GetSpeakers()
    ep = getattr(dev, "EndpointVolume", None)
    if ep is not None:
        return ep
    from comtypes import CLSCTX_ALL  # type: ignore
    from pycaw.pycaw import IAudioEndpointVolume  # type: ignore
    iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return ctypes.cast(iface, ctypes.POINTER(IAudioEndpointVolume))


def adjust_system_volume(
    action: str,
    percent: int | None = None,
    step_pct: int = 10,
) -> dict[str, Any]:
    """Adjust Windows Master System Volume independently from per-app browser sessions."""
    act = str(action or "get").strip().lower()
    if os.name != "nt":
        return {"ok": False, "scope": "system", "volume_pct": None, "muted": None, "reply": "Controle de volume do sistema disponível apenas no Windows."}

    step = max(2, min(40, int(step_pct or 10)))
    try:
        import comtypes  # type: ignore
        comtypes.CoInitialize()
        try:
            ep = _get_endpoint_volume()
            cur = float(ep.GetMasterVolumeLevelScalar()) * 100.0
            muted = bool(ep.GetMute())

            if act == "get":
                return {
                    "ok": True,
                    "scope": "system",
                    "volume_pct": _clamp_pct(cur),
                    "muted": muted,
                    "reply": f"Volume do sistema Windows está em {_clamp_pct(cur)}%{' (silenciado)' if muted else ''}.",
                }
            if act == "mute":
                next_mute = not muted
                ep.SetMute(1 if next_mute else 0, None)
                return {
                    "ok": True,
                    "scope": "system",
                    "volume_pct": _clamp_pct(cur),
                    "muted": next_mute,
                    "reply": f"Volume do sistema Windows {'silenciado' if next_mute else 'reativado'} ({_clamp_pct(cur)}%).",
                }
            if act == "set" and percent is not None:
                tgt = _clamp_pct(float(percent))
            elif act == "up":
                tgt = _clamp_pct(cur + step)
            elif act == "down":
                tgt = _clamp_pct(cur - step)
            else:
                return {"ok": False, "scope": "system", "volume_pct": _clamp_pct(cur), "muted": muted, "reply": f"Ação de volume desconhecida: {act}."}

            if muted and tgt > 0 and act in ("up", "set"):
                ep.SetMute(0, None)
                muted = False
            ep.SetMasterVolumeLevelScalar(max(0.0, min(1.0, tgt / 100.0)), None)
            return {
                "ok": True,
                "scope": "system",
                "volume_pct": tgt,
                "muted": muted,
                "reply": f"Volume do sistema Windows ajustado para {tgt}%.",
            }
        finally:
            comtypes.CoUninitialize()
    except Exception:
        # Fallback to Win32 hardware volume keys (~2% per tap)
        if act == "mute":
            ok = _tap_vk(_VK_VOLUME_MUTE, 1)
            return {"ok": ok, "scope": "system", "volume_pct": None, "muted": None, "reply": "Volume do sistema Windows alternado (mudo/ativo)." if ok else "Falha ao mutar o sistema."}
        taps = max(1, min(18, int(round(step / 2.0))))
        if act == "up":
            ok = _tap_vk(_VK_VOLUME_UP, taps)
            return {"ok": ok, "scope": "system", "volume_pct": None, "muted": None, "reply": "Aumentei o volume do sistema Windows." if ok else "Falha ao aumentar o volume do sistema."}
        if act == "down":
            ok = _tap_vk(_VK_VOLUME_DOWN, taps)
            return {"ok": ok, "scope": "system", "volume_pct": None, "muted": None, "reply": "Diminuí o volume do sistema Windows." if ok else "Falha ao diminuir o volume do sistema."}
        return {"ok": False, "scope": "system", "volume_pct": None, "muted": None, "reply": "Não consegui ajustar o volume exato do sistema agora."}


def adjust_browser_volume(
    action: str,
    process_hint: str = "",
    percent: int | None = None,
    step_pct: int = 12,
) -> dict[str, Any]:
    """Adjust per-application WASAPI volume ONLY for browser sessions (never touches Windows master)."""
    act = str(action or "get").strip().lower()
    if os.name != "nt":
        return {"ok": False, "scope": "browser", "process": "", "volume_pct": None, "reply": "Controle de volume do navegador disponível apenas no Windows."}

    hint = str(process_hint or "").strip().lower()
    if hint and not hint.endswith(".exe"):
        if "edge" in hint:
            hint = "msedge.exe"
        elif "chrome" in hint:
            hint = "chrome.exe"
        elif "brave" in hint:
            hint = "brave.exe"
        elif "firefox" in hint:
            hint = "firefox.exe"
        elif "opera" in hint:
            hint = "opera.exe"

    step = max(2, min(40, int(step_pct or 12)))
    try:
        import comtypes  # type: ignore
        from pycaw.pycaw import AudioUtilities  # type: ignore
        comtypes.CoInitialize()
        try:
            sessions = AudioUtilities.GetAllSessions()
            matched_hint: list[tuple[str, Any]] = []
            matched_any: list[tuple[str, Any]] = []
            for s in sessions:
                proc = getattr(s, "Process", None)
                sav = getattr(s, "SimpleAudioVolume", None)
                if not proc or not sav:
                    continue
                pname = str(proc.name() or "").strip().lower()
                if hint and pname == hint:
                    matched_hint.append((pname, sav))
                if pname in _BROWSER_PROCS:
                    matched_any.append((pname, sav))

            targets = matched_hint if matched_hint else matched_any
            if not targets:
                return {
                    "ok": False,
                    "scope": "browser",
                    "process": hint or "",
                    "volume_pct": None,
                    "reply": "Não encontrei uma sessão de áudio ativa do navegador agora (verifique se o vídeo está reproduzindo).",
                }

            primary_name, primary_sav = targets[0]
            cur = float(primary_sav.GetMasterVolume()) * 100.0
            muted = bool(primary_sav.GetMute())

            if act == "get":
                return {
                    "ok": True,
                    "scope": "browser",
                    "process": primary_name,
                    "volume_pct": _clamp_pct(cur),
                    "muted": muted,
                    "reply": f"Volume do navegador ({primary_name}) está em {_clamp_pct(cur)}%{' (silenciado)' if muted else ''}.",
                }
            if act == "mute":
                next_mute = not muted
                for _, sav in targets:
                    sav.SetMute(1 if next_mute else 0, None)
                return {
                    "ok": True,
                    "scope": "browser",
                    "process": primary_name,
                    "volume_pct": _clamp_pct(cur),
                    "muted": next_mute,
                    "reply": f"Navegador ({primary_name}) {'silenciado' if next_mute else 'reativado'} sem alterar o volume do sistema.",
                }
            if act == "set" and percent is not None:
                tgt = _clamp_pct(float(percent))
            elif act == "up":
                tgt = _clamp_pct(cur + step)
            elif act == "down":
                tgt = _clamp_pct(cur - step)
            else:
                return {"ok": False, "scope": "browser", "process": primary_name, "volume_pct": _clamp_pct(cur), "reply": f"Ação de volume desconhecida: {act}."}

            scalar = max(0.0, min(1.0, tgt / 100.0))
            for _, sav in targets:
                if muted and tgt > 0 and act in ("up", "set"):
                    sav.SetMute(0, None)
                sav.SetMasterVolume(scalar, None)
            return {
                "ok": True,
                "scope": "browser",
                "process": primary_name,
                "volume_pct": tgt,
                "muted": False if (muted and tgt > 0 and act in ("up", "set")) else muted,
                "reply": f"Volume do navegador ({primary_name}) ajustado para {tgt}% (sem alterar o volume do sistema).",
            }
        finally:
            comtypes.CoUninitialize()
    except Exception as exc:
        return {
            "ok": False,
            "scope": "browser",
            "process": hint or "",
            "volume_pct": None,
            "reply": f"Erro ao ajustar volume do navegador: {type(exc).__name__}: {str(exc)[:120]}",
        }
