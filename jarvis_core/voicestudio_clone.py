"""
Clean-room resident VoiceStudio / OmniVoice GGUF TTS clone manager for
JARVIS Tactical Clean HUD (100% Python stdlib, MIT License).

Keeps a single loopback tts-server-windows-x86_64.exe process warm in GPU VRAM
(Vulkan) so cloned-voice responses stream sentence-by-sentence with low latency.
Profiles live exclusively under user data (`data/voice_clone/<profile_id>/`),
so personal audio files are never committed to the open-source repository.
"""
from __future__ import annotations

import atexit
import base64
import hashlib
import io
import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg
from jarvis_core import runtime_log as rlog


def _trim_silence_pcm(x: Any, sr: int, *, pad_ms: float = 45.0, thresh_ratio: float = 0.04) -> Any:
    """Trim excess leading/trailing silence while keeping a tiny natural breath margin."""
    import numpy as np
    if x.size < int(sr * 0.12):
        return x
    win = max(1, int(sr * 0.015))
    nf = x.size // win
    if nf < 4:
        return x
    f_rms = np.sqrt(np.mean(x[: nf * win].reshape(nf, win) ** 2, axis=1))
    pk = float(np.max(f_rms)) if f_rms.size else 0.0
    if pk < 1e-4:
        return x
    act = np.where(f_rms > max(0.004, pk * thresh_ratio))[0]
    if act.size == 0:
        return x
    pad = int(sr * pad_ms / 1000.0)
    s = max(0, int(act[0]) * win - pad)
    e = min(x.size, (int(act[-1]) + 1) * win + pad)
    return x[s:e] if (e - s) >= int(sr * 0.08) else x


def wsola_time_scale(x: Any, sr: int, tempo: float = 1.14) -> Any:
    """
    Pure-NumPy WSOLA (Waveform Similarity Overlap-Add) time-scale modification.
    Changes speech cadence (1.00..1.30x) while preserving exact vocal pitch & warmth.
    """
    import numpy as np
    t = float(max(0.85, min(1.35, tempo)))
    if abs(t - 1.0) < 0.015 or x.size < int(sr * 0.18):
        return x
    x = np.asarray(x, dtype=np.float32)
    win = int(round(sr * 0.032))  # 32 ms window (ideal for female speech ~225 Hz)
    if win % 2 == 1:
        win += 1
    hop_s = win // 2  # 50% overlap synthesis hop
    hop_a = int(round(hop_s * t))
    tol = int(round(sr * 0.012))  # +/-12 ms similarity search tolerance
    window = np.hanning(win).astype(np.float32)

    out_len = int(round(x.size / t)) + win * 2
    out = np.zeros(out_len, dtype=np.float32)
    norm = np.zeros(out_len, dtype=np.float32)

    # First frame verbatim
    first = x[:win] if x.size >= win else np.pad(x, (0, win - x.size))
    out[:win] += first * window
    norm[:win] += window * window
    prev_end = win

    pos_s = hop_s
    pos_a_nom = hop_a
    while pos_a_nom + win <= x.size:
        # Reference tail from natural continuation of previous chosen frame
        ref_start = prev_end - hop_s
        if ref_start >= 0 and ref_start + hop_s <= x.size:
            ref = x[ref_start : ref_start + hop_s]
            lo = max(0, pos_a_nom - tol)
            hi = min(x.size - win, pos_a_nom + tol)
            if hi > lo:
                # Vectorized normalized cross-correlation over search offsets (step 2 for speed)
                best_off = pos_a_nom
                best_score = -1e18
                ref_norm = float(np.linalg.norm(ref)) + 1e-6
                for cand in range(lo, hi + 1, 2):
                    seg = x[cand : cand + hop_s]
                    seg_norm = float(np.linalg.norm(seg)) + 1e-6
                    sc = float(np.dot(ref, seg)) / (ref_norm * seg_norm)
                    if sc > best_score:
                        best_score = sc
                        best_off = cand
            else:
                best_off = pos_a_nom
        else:
            best_off = pos_a_nom

        if pos_s + win > out.size:
            break
        frame = x[best_off : best_off + win]
        out[pos_s : pos_s + win] += frame * window
        norm[pos_s : pos_s + win] += window * window
        prev_end = best_off + win
        pos_s += hop_s
        pos_a_nom += hop_a

    valid_len = min(out.size, pos_s + hop_s)
    y = out[:valid_len] / np.maximum(norm[:valid_len], 1e-4)
    return np.clip(y, -0.99, 0.99).astype(np.float32)


def postprocess_wav_speed(wav_bytes: bytes, tempo: float = 1.14) -> bytes:
    """Trim silence edges and apply pitch-preserving WSOLA speed adjustment to a PCM_16 WAV."""
    try:
        import numpy as np
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        if sw != 2 or not raw:
            return wav_bytes
        arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if ch > 1:
            arr = arr.reshape(-1, ch).mean(axis=1)
        arr = _trim_silence_pcm(arr, sr, pad_ms=45.0)
        if abs(float(tempo) - 1.0) >= 0.015:
            arr = wsola_time_scale(arr, sr, tempo=float(tempo))
        # Tiny 12 ms edge fade to guarantee zero clicks
        fade = min(int(sr * 0.012), arr.size // 8)
        if fade > 2:
            arr = arr.copy()
            arr[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
            arr[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
        pcm16 = np.clip(arr * 32767.0, -32768, 32767).astype("<i2").tobytes()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf_out:
            wf_out.setnchannels(1)
            wf_out.setsampwidth(2)
            wf_out.setframerate(sr)
            wf_out.writeframes(pcm16)
        return buf.getvalue()
    except Exception:
        return wav_bytes


def get_profile_path(profile_id: str = "dani") -> Path:
    safe_id = "".join(ch for ch in str(profile_id or "dani").lower() if ch.isalnum() or ch in ("_", "-")) or "dani"
    return cfg.DATA_DIR / "voice_clone" / safe_id / "voice_profile.json"


def load_profile(profile_id: str = "dani") -> dict[str, Any] | None:
    """Load voice profile JSON and verify all referenced binaries/models/WAV exist."""
    fp = get_profile_path(profile_id)
    if not fp.is_file():
        return None
    try:
        prof = json.loads(fp.read_text(encoding="utf-8"))
        if not isinstance(prof, dict):
            return None
        for key in ("tts_server_exe", "base_gguf", "tokenizer_gguf", "master_ref_wav"):
            val = str(prof.get(key) or "").strip()
            if not val or not Path(val).is_file():
                return None
        if not str(prof.get("ref_text") or "").strip():
            return None
        return prof
    except Exception:
        return None


def is_available(profile_id: str = "dani") -> bool:
    return load_profile(profile_id) is not None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http_json(url: str, payload: dict[str, Any] | None = None, timeout: float = 10.0) -> tuple[int, bytes]:
    if payload is None:
        req = urllib.request.Request(url, method="GET")
    else:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status), resp.read()


class _ResidentVoiceStudioServer:
    """Manages one warm loopback tts-server-windows-x86_64.exe instance (Vulkan GPU or CPU)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._port: int | None = None
        self._runtime_key: str = ""
        self._registered: dict[str, str] = {}  # profile_id -> (voice_name stored with digest)
        self._registered_sha: dict[str, str] = {}
        self._log_fh: Any = None
        self._warming: bool = False
        self._last_error: str = ""
        self._startup_s: float = 0.0
        atexit.register(self.stop)

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        with self._lock:
            p, self._proc = self._proc, None
            self._port = None
            self._runtime_key = ""
            self._registered.clear()
            self._registered_sha.clear()
            if p is not None:
                try:
                    p.terminate()
                    p.wait(timeout=4)
                except Exception:
                    try:
                        p.kill()
                        p.wait(timeout=3)
                    except Exception:
                        pass
            if self._log_fh is not None:
                try:
                    self._log_fh.close()
                except Exception:
                    pass
                self._log_fh = None

    def ensure_ready(self, profile: dict[str, Any]) -> tuple[str, str]:
        """Start loopback server if needed and register cloned voice reference."""
        with self._lock:
            profile_id = str(profile.get("profile_id") or "dani").strip().lower()
            bin_path = Path(str(profile["tts_server_exe"]))
            base_gguf = Path(str(profile["base_gguf"]))
            tok_gguf = Path(str(profile["tokenizer_gguf"]))
            wav_path = Path(str(profile["master_ref_wav"]))
            ref_text = str(profile["ref_text"]).strip()
            compute = str(profile.get("compute") or "auto").strip().lower()

            rt_key = f"{bin_path}|{base_gguf}|{tok_gguf}|{compute}"
            wav_bytes = wav_path.read_bytes()
            digest = hashlib.sha256(wav_bytes + b"\0" + ref_text.encode("utf-8")).hexdigest()[:16]

            if (
                self.alive()
                and self._runtime_key == rt_key
                and self._port
                and self._registered_sha.get(profile_id) == digest
                and self._registered.get(profile_id)
            ):
                return f"http://127.0.0.1:{self._port}", self._registered[profile_id]

            # Start server if not running or runtime binary/model changed
            if not (self.alive() and self._runtime_key == rt_key and self._port):
                self.stop()
                t0 = time.monotonic()
                port = _free_port()
                env = dict(os.environ)
                if compute == "cpu":
                    env["GGML_BACKEND"] = "CPU"
                else:
                    env.pop("GGML_BACKEND", None)

                cfg.LOGS_DIR.mkdir(parents=True, exist_ok=True)
                log_path = cfg.LOGS_DIR / "voicestudio_tts.log"
                self._log_fh = log_path.open("ab")
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self._proc = subprocess.Popen(
                    [
                        str(bin_path),
                        "--model", str(base_gguf),
                        "--codec", str(tok_gguf),
                        "--host", "127.0.0.1",
                        "--port", str(port),
                    ],
                    cwd=str(bin_path.parent),
                    env=env,
                    stdout=self._log_fh,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    creationflags=flags,
                )
                self._port = port
                self._runtime_key = rt_key
                base_url = f"http://127.0.0.1:{port}"

                deadline = time.monotonic() + 90.0
                ready = False
                while time.monotonic() < deadline:
                    if not self.alive():
                        err = f"tts-server exited early (code={self._proc.returncode if self._proc else '?'})"
                        self._last_error = err
                        self.stop()
                        raise RuntimeError(err)
                    try:
                        code, _ = _http_json(f"{base_url}/v1/models", timeout=2.5)
                        if code == 200:
                            ready = True
                            break
                    except Exception:
                        time.sleep(0.30)
                if not ready:
                    self._last_error = "tts-server timed out waiting for /v1/models"
                    self.stop()
                    raise TimeoutError(self._last_error)
                self._startup_s = round(time.monotonic() - t0, 2)
                rlog.log_event("voicestudio", f"tts-server ready on {base_url} in {self._startup_s:.2f}s (compute={compute})")

            base_url = f"http://127.0.0.1:{self._port}"
            voice_name = f"jarvis-{profile_id}-{digest}"
            if self._registered_sha.get(profile_id) != digest:
                code, _ = _http_json(
                    f"{base_url}/v1/audio/voices",
                    {
                        "name": voice_name,
                        "ref_text": ref_text,
                        "wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
                    },
                    timeout=120.0,
                )
                if code not in (200, 201):
                    raise RuntimeError(f"Failed registering voice {voice_name}: HTTP {code}")
                self._registered[profile_id] = voice_name
                self._registered_sha[profile_id] = digest
                self._last_error = ""
                rlog.log_event("voicestudio", f"registered cloned voice={voice_name} ref={wav_path.name}")

            return base_url, voice_name

    def synth_wav(self, text: str, profile_id: str = "dani", timeout_s: float = 45.0) -> bytes:
        prof = load_profile(profile_id)
        if not prof:
            raise FileNotFoundError(f"Voice clone profile '{profile_id}' is not configured.")
        clean = str(text or "").strip()
        if not clean:
            raise ValueError("Empty text for cloned voice synthesis.")
        base_url, voice_name = self.ensure_ready(prof)
        payload = {
            "input": clean,
            "voice": voice_name,
            "language": str(prof.get("language") or "pt"),
            "response_format": "wav",
        }
        code, data = _http_json(f"{base_url}/v1/audio/speech", payload, timeout=timeout_s)
        if code != 200 or not data.startswith(b"RIFF"):
            raise ValueError(f"tts-server returned invalid WAV (HTTP {code}, {len(data)} B)")
        try:
            cfg_tempo = cfg.load_config().get("dani_voice_tempo")
            tempo = float(cfg_tempo) if cfg_tempo is not None else float(prof.get("playback_tempo") or 1.14)
        except (TypeError, ValueError):
            tempo = float(prof.get("playback_tempo") or 1.14)
        tempo = max(1.00, min(1.30, tempo))
        return postprocess_wav_speed(data, tempo=tempo)

    def warmup_async(self, profile_id: str = "dani") -> bool:
        prof = load_profile(profile_id)
        if not prof:
            return False
        with self._lock:
            if self._warming or (self.alive() and profile_id in self._registered):
                return True
            self._warming = True

        def _worker() -> None:
            try:
                self.ensure_ready(prof)
            except Exception as exc:
                self._last_error = str(exc)[:180]
                rlog.log_event("voicestudio", f"warmup failed ({profile_id}): {exc}", level="WARNING")
            finally:
                with self._lock:
                    self._warming = False

        threading.Thread(target=_worker, daemon=True, name=f"vs-warmup-{profile_id}").start()
        return True

    def status(self, profile_id: str = "dani") -> dict[str, Any]:
        avail = is_available(profile_id)
        with self._lock:
            return {
                "available": avail,
                "running": self.alive(),
                "warming": self._warming,
                "registered": profile_id in self._registered,
                "startup_s": self._startup_s,
                "last_error": self._last_error,
            }


_SERVER = _ResidentVoiceStudioServer()


def ensure_ready(profile_id: str = "dani") -> tuple[str, str]:
    prof = load_profile(profile_id)
    if not prof:
        raise FileNotFoundError(f"Voice clone profile '{profile_id}' not found.")
    return _SERVER.ensure_ready(prof)


def synth_wav(text: str, profile_id: str = "dani", timeout_s: float = 45.0) -> bytes:
    return _SERVER.synth_wav(text, profile_id=profile_id, timeout_s=timeout_s)


def warmup_async(profile_id: str = "dani") -> bool:
    return _SERVER.warmup_async(profile_id)


def get_status(profile_id: str = "dani") -> dict[str, Any]:
    return _SERVER.status(profile_id)


def shutdown() -> None:
    _SERVER.stop()
