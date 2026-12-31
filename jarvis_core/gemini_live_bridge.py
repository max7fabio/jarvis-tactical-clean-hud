"""
100% original pure-stdlib RFC 6455 WebSocket relay for Gemini Live API.
Bridges the local Tactical Clean HUD browser (/api/live) to Google's
BidiGenerateContent WebSocket endpoint while keeping API keys strictly server-side.
Zero mandatory external dependencies. MIT License.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import re
import select
import socket
import ssl
import struct
import threading
import time
from typing import Any

from jarvis_core import central_executor as cexec
from jarvis_core import config as cfg
from jarvis_core import runtime_log as rlog
from jarvis_core import voice_engine as v_eng

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
LIVE_HOST = "generativelanguage.googleapis.com"
LIVE_PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
LIVE_MODELS = (
    "models/gemini-3.1-flash-live-preview",
    "models/gemini-2.5-flash-native-audio-preview-12-2025",
)

_COOLDOWN_LOCK = threading.Lock()
_LIVE_COOLDOWN: dict[str, float] = {}


def _is_cooling(model: str) -> bool:
    with _COOLDOWN_LOCK:
        until = _LIVE_COOLDOWN.get(model, 0.0)
        if until and time.monotonic() < until:
            return True
        _LIVE_COOLDOWN.pop(model, None)
        return False


def _set_cooldown(model: str, seconds: float) -> None:
    with _COOLDOWN_LOCK:
        _LIVE_COOLDOWN[model] = time.monotonic() + float(seconds)


def compute_ws_accept(ws_key: str) -> str:
    """Compute RFC 6455 Sec-WebSocket-Accept header value."""
    raw = (str(ws_key or "").strip() + WS_GUID).encode("ascii")
    return base64.b64encode(hashlib.sha1(raw).digest()).decode("ascii")


def xor_mask(data: bytes, mask: bytes) -> bytes:
    """Fast RFC 6455 byte-masking/unmasking using big-int XOR."""
    n = len(data)
    if n == 0:
        return b""
    if len(mask) != 4:
        raise ValueError("WebSocket mask must be exactly 4 bytes.")
    repeated = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "little") ^ int.from_bytes(repeated, "little")).to_bytes(n, "little")


def encode_ws_frame(opcode: int, payload: bytes = b"", *, masked: bool = False) -> bytes:
    """Encode a single FIN RFC 6455 WebSocket frame."""
    data = bytes(payload or b"")
    header = bytearray([0x80 | (opcode & 0x0F)])
    n = len(data)
    mask_bit = 0x80 if masked else 0x00
    if n < 126:
        header.append(mask_bit | n)
    elif n < 65536:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", n))
    if masked:
        mask = os.urandom(4)
        header.extend(mask)
        return bytes(header) + xor_mask(data, mask)
    return bytes(header) + data


def _recv_exact(sock: socket.socket, count: int, *, allow_idle_timeout: bool = False) -> bytes:
    if count <= 0:
        return b""
    buf = bytearray()
    mid_timeouts = 0
    while len(buf) < count:
        try:
            chunk = sock.recv(count - len(buf))
        except socket.timeout:
            if allow_idle_timeout and len(buf) == 0:
                raise
            mid_timeouts += 1
            if mid_timeouts <= 3:
                continue
            raise EOFError("WebSocket frame timed out mid-read.")
        if not chunk:
            raise EOFError("WebSocket connection closed.")
        buf.extend(chunk)
    return bytes(buf)


def _send_frame_safe(
    sock: socket.socket,
    opcode: int,
    payload: bytes,
    *,
    masked: bool,
    lock: threading.Lock | None = None,
) -> bool:
    frame = encode_ws_frame(opcode, payload, masked=masked)
    try:
        if lock is not None:
            with lock:
                sock.sendall(frame)
        else:
            sock.sendall(frame)
        return True
    except (OSError, ConnectionError, BrokenPipeError):
        return False


def recv_ws_message(
    sock: socket.socket,
    *,
    send_lock: threading.Lock | None = None,
    pong_masked: bool = False,
    pong_cb: Any = None,
    allow_idle_timeout: bool = False,
    max_message_bytes: int = 8 * 1024 * 1024,
) -> tuple[int, bytes]:
    """Read one complete RFC 6455 message, handling fragmentation and inline Ping frames."""
    chunks: list[bytes] = []
    msg_opcode: int | None = None
    total_len = 0

    while True:
        hdr = _recv_exact(sock, 2, allow_idle_timeout=(allow_idle_timeout and msg_opcode is None))
        fin = (hdr[0] >> 7) & 1
        opcode = hdr[0] & 0x0F
        is_masked = (hdr[1] >> 7) & 1
        length = hdr[1] & 0x7F

        if length == 126:
            length = struct.unpack("!H", _recv_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", _recv_exact(sock, 8))[0]

        if length > max_message_bytes:
            raise ValueError(f"WebSocket frame too large: {length} bytes")

        mask = _recv_exact(sock, 4) if is_masked else b""
        payload = _recv_exact(sock, length)
        if is_masked:
            payload = xor_mask(payload, mask)

        # Control frames (may appear interleaved between fragments)
        if opcode == 0x9:  # Ping -> automatic Pong
            if callable(pong_cb):
                pong_cb(0xA, payload[:125])
            else:
                _send_frame_safe(sock, 0xA, payload[:125], masked=pong_masked, lock=send_lock)
            continue
        if opcode == 0xA:  # Pong -> ignore
            continue
        if opcode == 0x8:  # Close
            return 0x8, payload

        if msg_opcode is None:
            msg_opcode = opcode
        chunks.append(payload)
        total_len += len(payload)
        if total_len > max_message_bytes:
            raise ValueError(f"WebSocket message exceeded {max_message_bytes} bytes")

        if fin:
            return (msg_opcode if msg_opcode is not None else opcode), (
                chunks[0] if len(chunks) == 1 else b"".join(chunks)
            )


def _close_socket_quiet(sock: socket.socket | None) -> None:
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def _parse_close_payload(payload: bytes) -> tuple[int, str]:
    if len(payload) >= 2:
        code = struct.unpack("!H", payload[:2])[0]
        reason = payload[2:].decode("utf-8", errors="replace")
        return code, reason
    return 1000, ""


def _resolve_live_voice(voice_key: str) -> tuple[str, str]:
    """Map any catalog voice key to a Gemini Live voice name and canonical voice_key."""
    vk = str(voice_key or "gemini_charon").strip().lower()
    spec = v_eng.VOICE_CATALOG.get(vk)
    if spec and spec.get("engine") == "gemini":
        return str(spec["voice"]), vk
    if spec and spec.get("gender") == "F":
        return "Aoede", "gemini_aoede"
    return "Charon", "gemini_charon"


def _classify_and_cool_model(model: str, code: int, reason: str) -> None:
    low = f"{code} {reason}".lower()
    if code == 1008 or "429" in low or "quota" in low or "resource_exhausted" in low:
        _set_cooldown(model, 300.0)
    elif "404" in low or "403" in low or "not found" in low or "permission" in low or "not supported" in low:
        _set_cooldown(model, 3600.0)


def connect_upstream_live(
    api_key: str,
    voice_name: str,
    system_instruction: str,
    *,
    include_tools: bool = True,
) -> tuple[ssl.SSLSocket, str]:
    """Open a TLS WebSocket session to Google Gemini Live and wait for setupComplete."""
    key = str(api_key or "").strip()
    if not key:
        raise RuntimeError("Chave gratuita Gemini não configurada.")

    candidates = [m for m in LIVE_MODELS if not _is_cooling(m)] or list(LIVE_MODELS)
    last_err = "Falha ao conectar à Gemini Live API."

    for model in candidates:
        attempts = (True, False)
        for use_compression in attempts:
            up_sock: ssl.SSLSocket | None = None
            try:
                raw_sock = socket.create_connection((LIVE_HOST, 443), timeout=12.0)
                ctx = ssl.create_default_context()
                up_sock = ctx.wrap_socket(raw_sock, server_hostname=LIVE_HOST)
                up_sock.settimeout(12.0)

                ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
                path = f"{LIVE_PATH}?key={key}"
                req = (
                    f"GET {path} HTTP/1.1\r\n"
                    f"Host: {LIVE_HOST}\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {ws_key}\r\n"
                    "Sec-WebSocket-Version: 13\r\n"
                    "\r\n"
                )
                up_sock.sendall(req.encode("ascii"))

                hdr = bytearray()
                while b"\r\n\r\n" not in hdr:
                    chunk = up_sock.recv(4096)
                    if not chunk:
                        raise EOFError("Handshake upstream encerrado.")
                    hdr.extend(chunk)
                    if len(hdr) > 16384:
                        raise RuntimeError("Cabeçalho HTTP upstream excedeu o limite.")

                status_line = bytes(hdr).split(b"\r\n", 1)[0].decode("utf-8", errors="replace")
                if " 101 " not in status_line:
                    last_err = f"{model}: {status_line}"
                    _classify_and_cool_model(model, 0, status_line)
                    _close_socket_quiet(up_sock)
                    break

                setup_payload: dict[str, Any] = {
                    "setup": {
                        "model": model,
                        "generationConfig": {
                            "responseModalities": ["AUDIO"],
                            "speechConfig": {
                                "voiceConfig": {
                                    "prebuiltVoiceConfig": {"voiceName": voice_name}
                                }
                            },
                        },
                        "systemInstruction": {"parts": [{"text": str(system_instruction or "")}]},
                        "inputAudioTranscription": {},
                        "outputAudioTranscription": {},
                    }
                }
                if use_compression:
                    setup_payload["setup"]["contextWindowCompression"] = {"slidingWindow": {}}
                if include_tools:
                    setup_payload["setup"]["tools"] = [
                        {"functionDeclarations": cexec.GEMINI_LIVE_TOOL_DECLARATIONS}
                    ]
                up_sock.sendall(
                    encode_ws_frame(0x1, json.dumps(setup_payload, ensure_ascii=False).encode("utf-8"), masked=True)
                )

                op, pl = recv_ws_message(up_sock, pong_masked=True)
                if op == 0x8:
                    code, reason = _parse_close_payload(pl)
                    last_err = f"{model}: CLOSE {code} {reason}".strip()
                    low_r = reason.lower()
                    if use_compression and code in (1007, 1008) and ("compression" in low_r or "invalid" in low_r or "unknown" in low_r):
                        _close_socket_quiet(up_sock)
                        continue
                    _classify_and_cool_model(model, code, reason)
                    _close_socket_quiet(up_sock)
                    break

                if op in (0x1, 0x2):
                    obj = json.loads(pl.decode("utf-8", errors="replace"))
                    if "setupComplete" in obj:
                        up_sock.settimeout(15.0)
                        return up_sock, model
                    last_err = f"{model}: resposta inesperada no setup: {str(obj)[:140]}"
                else:
                    last_err = f"{model}: opcode inesperado {op}"
                _close_socket_quiet(up_sock)
                break
            except Exception as exc:
                last_err = f"{model}: {type(exc).__name__}: {str(exc)[:140]}"
                _classify_and_cool_model(model, 0, last_err)
                _close_socket_quiet(up_sock)
                break

    raise RuntimeError(last_err)


_LIVE_TTS_SYSTEM = (
    "Você é um sintetizador de voz (TTS) em Português do Brasil. "
    "Sua ÚNICA função é ler em voz alta, exatamente palavra por palavra, o texto fornecido pelo usuário, "
    "com entonação natural, fluida e expressiva. "
    "NUNCA responda ao conteúdo, NUNCA cumprimente, NUNCA diga 'claro' ou 'entendido', e NUNCA adicione comentários."
)

_LIVE_TTS_SYSTEM_EN = (
    "You are an English text-to-speech (TTS) synthesizer. "
    "Your ONLY job is to read aloud, verbatim word for word, the text provided by the user "
    "with natural, fluid, and expressive intonation. "
    "NEVER reply to the content, NEVER greet, NEVER say 'sure' or 'understood', and NEVER add commentary."
)


def synthesize_live_oneshot_wav(
    text: str,
    voice_name: str,
    api_key: str,
    *,
    timeout_s: float = 12.0,
    lang: str = "",
) -> tuple[bytes | None, str]:
    """Synthesize native 24kHz Gemini voice audio via one-shot Live WebSocket session."""
    clean_text = str(text or "").strip()
    if not clean_text:
        return None, "live_tts:empty_text"
    is_en = str(lang or cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    sys_txt = _LIVE_TTS_SYSTEM_EN if is_en else _LIVE_TTS_SYSTEM
    prompt_prefix = "Read verbatim:\n" if is_en else "Leia exatamente:\n"
    up_sock: ssl.SSLSocket | None = None
    try:
        up_sock, model_used = connect_upstream_live(api_key, voice_name, sys_txt, include_tools=False)
        turn_payload = {
            "clientContent": {
                "turns": [{"role": "user", "parts": [{"text": f"{prompt_prefix}{clean_text}"}]}],
                "turnComplete": True,
            }
        }
        up_sock.sendall(
            encode_ws_frame(0x1, json.dumps(turn_payload, ensure_ascii=False).encode("utf-8"), masked=True)
        )
        pcm_buf = bytearray()
        mime_type = "audio/L16;rate=24000"
        deadline = time.monotonic() + max(3.0, float(timeout_s))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            up_sock.settimeout(min(6.0, max(0.5, remaining)))
            try:
                op, pl = recv_ws_message(up_sock, pong_masked=True)
            except socket.timeout:
                if time.monotonic() >= deadline:
                    break
                continue
            if op == 0x8:
                break
            if op not in (0x1, 0x2):
                continue
            try:
                obj = json.loads(pl.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                continue
            sc = obj.get("serverContent") or {}
            parts = ((sc.get("modelTurn") or {}).get("parts")) or []
            for part in parts:
                inl = part.get("inlineData") or part.get("inline_data")
                if not isinstance(inl, dict):
                    continue
                b64_data = inl.get("data") or ""
                if not b64_data:
                    continue
                raw_chunk = base64.b64decode(b64_data)
                if raw_chunk:
                    pcm_buf.extend(raw_chunk)
                    mt = str(inl.get("mimeType") or inl.get("mime_type") or "").strip()
                    if mt:
                        mime_type = mt
            if sc.get("turnComplete"):
                break
        if pcm_buf:
            return v_eng._pcm_to_wav(bytes(pcm_buf), mime_type), f"ok:live:{model_used}"
        return None, "live_tts:empty_audio"
    except Exception as exc:
        return None, f"live_tts:{type(exc).__name__}"
    finally:
        if up_sock is not None:
            _send_frame_safe(up_sock, 0x8, struct.pack("!H", 1000), masked=True)
            _close_socket_quiet(up_sock)


def _send_ws_json(
    sock: socket.socket,
    obj: dict[str, Any],
    *,
    lock: threading.Lock | None = None,
) -> bool:
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return _send_frame_safe(sock, 0x1, raw, masked=False, lock=lock)


def handle_websocket_client(
    handler: Any,
    *,
    voice_key: str,
    style: str,
    system_instruction: str,
    cwd: str = "",
) -> None:
    """Upgrade an incoming HTTP request to RFC 6455 WS and relay to Gemini Live."""
    ws_key = str(handler.headers.get("Sec-WebSocket-Key") or "").strip()
    upgrade = str(handler.headers.get("Upgrade") or "").strip().lower()
    if not ws_key or upgrade != "websocket":
        handler._send_json(400, {"ok": False, "error": "Requisição WebSocket inválida."})
        return

    accept = compute_ws_accept(ws_key)
    handshake = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n"
        "\r\n"
    ).encode("ascii")

    try:
        handler.wfile.flush()
    except Exception:
        pass
    client_sock: socket.socket = handler.connection
    try:
        client_sock.sendall(handshake)
    except (OSError, ConnectionError, BrokenPipeError):
        handler.close_connection = True
        return
    handler.close_connection = True

    cli_lock = threading.Lock()
    up_lock = threading.Lock()
    up_sock: ssl.SSLSocket | None = None

    api_key = cfg.get_gemini_api_key()
    if not api_key:
        _send_ws_json(
            client_sock,
            {
                "jarvis_error": "no_gemini_key",
                "message": "Chave gratuita Gemini não configurada. Cole sua chave em IA/PC.",
            },
            lock=cli_lock,
        )
        _send_frame_safe(client_sock, 0x8, struct.pack("!H", 1008), masked=False, lock=cli_lock)
        _close_socket_quiet(client_sock)
        return

    voice_name, resolved_vkey = _resolve_live_voice(voice_key)
    try:
        up_sock, model_used = connect_upstream_live(api_key, voice_name, system_instruction, include_tools=True)
    except Exception as exc:
        rlog.log_exception("live", f"upstream connect failed voice={voice_name}", exc)
        _send_ws_json(
            client_sock,
            {"jarvis_error": "upstream_failed", "message": str(exc)[:220]},
            lock=cli_lock,
        )
        _send_frame_safe(client_sock, 0x8, struct.pack("!H", 1011), masked=False, lock=cli_lock)
        _close_socket_quiet(client_sock)
        return

    rlog.log_event("live", f"connected model={model_used} voice={voice_name} ({resolved_vkey}) style={style}")
    _send_ws_json(
        client_sock,
        {
            "jarvis_ready": True,
            "model": model_used,
            "voice": voice_name,
            "voice_key": resolved_vkey,
            "style": style,
        },
        lock=cli_lock,
    )

    client_sock.settimeout(30.0)
    up_sock.settimeout(15.0)
    stop_ev = threading.Event()
    session_t0 = time.monotonic()
    close_info: dict[str, Any] = {"source": "unknown", "code": 1000, "reason": ""}
    close_lock = threading.Lock()

    def _record_close(source: str, code: int, reason: str = "") -> None:
        with close_lock:
            if close_info["source"] == "unknown":
                close_info["source"] = source
                close_info["code"] = int(code or 0)
                close_info["reason"] = str(reason or "")[:180]

    # Single-owner queue: ONLY _upstream_io_loop reads/writes up_sock (SSLSocket is NOT thread-safe!)
    up_tx_q: queue.Queue[tuple[int, bytes] | None] = queue.Queue(maxsize=256)

    def _enqueue_up(opcode: int, payload: bytes, *, droppable: bool = False) -> bool:
        if stop_ev.is_set():
            return False
        item = (opcode, payload)
        try:
            up_tx_q.put_nowait(item)
            return True
        except queue.Full:
            if droppable:
                # Drop newest audio chunk under backpressure so control/toolResponse never block
                return True
            try:
                up_tx_q.get_nowait()
            except queue.Empty:
                pass
            try:
                up_tx_q.put_nowait(item)
                return True
            except queue.Full:
                return False

    def _upstream_io_loop() -> None:
        last_tx = time.monotonic()
        while not stop_ev.is_set():
            # 1) Drain outbound frames to Gemini Live strictly from this owner thread
            drained = 0
            while drained < 32 and not stop_ev.is_set():
                try:
                    item = up_tx_q.get_nowait()
                except queue.Empty:
                    break
                if item is None:
                    stop_ev.set()
                    break
                op_tx, pl_tx = item
                if not _send_frame_safe(up_sock, op_tx, pl_tx, masked=True):
                    _record_close("upstream_write", 1011, "write_failed")
                    stop_ev.set()
                    break
                last_tx = time.monotonic()
                drained += 1
                if op_tx == 0x8:
                    stop_ev.set()
                    break
            if stop_ev.is_set():
                break

            # 2) Periodic upstream Ping keepalive when idle
            if time.monotonic() - last_tx >= 25.0:
                if not _send_frame_safe(up_sock, 0x9, b"keepalive", masked=True):
                    _record_close("upstream_ping", 1011, "ping_failed")
                    stop_ev.set()
                    break
                last_tx = time.monotonic()

            # 3) Check SSL buffered data or socket readability without blocking writes
            try:
                has_data = up_sock.pending() > 0
                if not has_data:
                    readable, _, _ = select.select([up_sock], [], [], 0.015)
                    has_data = bool(readable)
            except (OSError, ValueError) as exc:
                _record_close("upstream_select", 1011, str(exc)[:140])
                break
            if not has_data:
                continue

            try:
                op, pl = recv_ws_message(
                    up_sock,
                    pong_masked=True,
                    pong_cb=lambda opc, data: _enqueue_up(opc, data, droppable=True),
                    allow_idle_timeout=True,
                )
            except socket.timeout:
                continue
            except (EOFError, OSError, ConnectionError, BrokenPipeError) as exc:
                _record_close("upstream_eof", 1006, str(exc)[:140])
                break
            except Exception as exc:
                _record_close("upstream_err", 1011, str(exc)[:140])
                _send_ws_json(
                    client_sock,
                    {"jarvis_closed": True, "code": 1011, "reason": str(exc)[:160]},
                    lock=cli_lock,
                )
                break

            if op == 0x8:
                code, reason = _parse_close_payload(pl)
                _record_close("upstream_close", code, reason)
                _send_ws_json(
                    client_sock,
                    {"jarvis_closed": True, "code": code, "reason": reason[:180]},
                    lock=cli_lock,
                )
                _send_frame_safe(client_sock, 0x8, struct.pack("!H", 1000), masked=False, lock=cli_lock)
                break

            if op in (0x1, 0x2):
                if b'"goAway"' in pl:
                    rlog.log_event("live", f"upstream goAway voice={voice_name} payload={pl.decode('utf-8', errors='replace')[:180]}")
                    _send_ws_json(client_sock, {"jarvis_go_away": True}, lock=cli_lock)
                # Intercept Gemini Live function calls, execute locally, emit card to UI, enqueue toolResponse.
                try:
                    if b'"toolCall"' in pl:
                        parsed = json.loads(pl.decode("utf-8", errors="replace"))
                        tc = parsed.get("toolCall") if isinstance(parsed, dict) else None
                        fcs = tc.get("functionCalls") if isinstance(tc, dict) else None
                        if isinstance(fcs, list) and fcs:
                            threading.Thread(
                                target=_execute_live_tool_calls,
                                args=(fcs, client_sock, cli_lock, _enqueue_up),
                                kwargs={"cwd": cwd, "ai_mode": "cloud_free"},
                                daemon=True,
                                name="live-tool-exec",
                            ).start()
                            continue
                except Exception as exc:
                    rlog.log_exception("live_tool", "failed parsing toolCall frame", exc)
                # Google sends JSON inside binary frames (0x2); forward as text (0x1) so JS receives a string.
                if not _send_frame_safe(client_sock, 0x1, pl, masked=False, lock=cli_lock):
                    _record_close("browser_write", 1006, "client_write_failed")
                    break

        stop_ev.set()
        _close_socket_quiet(client_sock)
        _close_socket_quiet(up_sock)

    def _browser_to_upstream() -> None:
        while not stop_ev.is_set():
            try:
                op, pl = recv_ws_message(client_sock, send_lock=cli_lock, pong_masked=False, allow_idle_timeout=True)
            except socket.timeout:
                if stop_ev.is_set():
                    break
                continue
            except (EOFError, OSError, ConnectionError, BrokenPipeError) as exc:
                _record_close("browser_eof", 1006, str(exc)[:140])
                break
            except Exception as exc:
                _record_close("browser_err", 1011, str(exc)[:140])
                break

            if op == 0x8:
                code, reason = _parse_close_payload(pl)
                _record_close("browser_close", code, reason)
                _enqueue_up(0x8, struct.pack("!H", 1000))
                break

            if op in (0x1, 0x2):
                stripped = pl.lstrip()
                if stripped.startswith(b'{"jarvis_ping"'):
                    _send_ws_json(client_sock, {"jarvis_pong": True, "ts": time.time()}, lock=cli_lock)
                    continue
                is_audio = b'"realtimeInput"' in stripped[:64]
                if not _enqueue_up(0x1, pl, droppable=is_audio):
                    break

        stop_ev.set()
        try:
            up_tx_q.put_nowait(None)
        except queue.Full:
            pass
        _close_socket_quiet(client_sock)

    t_up = threading.Thread(target=_upstream_io_loop, daemon=True, name="live-up-io")
    t_cli = threading.Thread(target=_browser_to_upstream, daemon=True, name="live-cli-to-up")
    t_up.start()
    t_cli.start()

    try:
        while not stop_ev.is_set():
            stop_ev.wait(timeout=0.5)
    finally:
        stop_ev.set()
        try:
            up_tx_q.put_nowait(None)
        except queue.Full:
            pass
        _close_socket_quiet(client_sock)
        t_up.join(timeout=1.5)
        _close_socket_quiet(up_sock)
        t_cli.join(timeout=1.5)
        dur_s = time.monotonic() - session_t0
        rlog.log_event(
            "live",
            f"session closed voice={voice_name} source={close_info['source']} code={close_info['code']} reason={close_info['reason']!r} dur={dur_s:.1f}s",
        )


def _run_tool_with_timeout(
    fc_name: str,
    fc_args: dict[str, Any],
    *,
    cwd: str,
    ai_mode: str,
    timeout_s: float,
) -> dict[str, Any]:
    """Execute one Central Moderna tool inside a worker thread with hard timeout & exception guard."""
    holder: dict[str, Any] = {}

    def _worker() -> None:
        try:
            holder["result"] = cexec.execute_tool(fc_name, fc_args, cwd=cwd, ai_mode=ai_mode)
        except Exception as exc:
            holder["error"] = exc

    t = threading.Thread(target=_worker, daemon=True, name=f"tool-{fc_name[:16]}")
    t.start()
    t.join(timeout=max(1.0, float(timeout_s)))
    if t.is_alive():
        rlog.log_event("live_tool", f"TIMEOUT {fc_name} after {timeout_s:.1f}s args={fc_args}", level="ERROR")
        return {
            "ok": False,
            "blocked": False,
            "badge": "[⏱ TEMPO ESGOTADO]",
            "model": "central-guard",
            "action_type": "timeout",
            "reply": f"A ferramenta '{fc_name}' demorou mais de {int(timeout_s)}s e foi interrompida para evitar travamento.",
        }
    if "error" in holder:
        exc = holder["error"]
        rlog.log_exception("live_tool", f"exception in {fc_name} args={fc_args}", exc)
        return {
            "ok": False,
            "blocked": False,
            "badge": "[⚠ ERRO TOOL]",
            "model": "central-guard",
            "action_type": "error",
            "reply": f"Erro ao executar '{fc_name}': {type(exc).__name__}: {str(exc)[:180]}",
        }
    res = holder.get("result")
    if isinstance(res, dict):
        return res
    return {
        "ok": False,
        "blocked": False,
        "badge": "[⚠ ERRO TOOL]",
        "model": "central-guard",
        "action_type": "error",
        "reply": f"A ferramenta '{fc_name}' retornou um resultado inválido.",
    }


def _sanitize_tool_result_text(raw: Any, max_chars: int = 2400) -> str:
    txt = str(raw or "Ação processada.")
    txt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", txt)
    txt = re.sub(r"[ \t]{2,}", " ", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
    if len(txt) > max_chars:
        txt = txt[:max_chars].rstrip() + "..."
    return txt or "Ação processada."


def _execute_live_tool_calls(
    calls: list[dict[str, Any]],
    client_sock: socket.socket,
    cli_lock: threading.Lock,
    enqueue_up: Any,
    up_lock: threading.Lock | None = None,
    *,
    cwd: str = "",
    ai_mode: str = "cloud_free",
) -> None:
    """Safely execute Gemini Live tool calls and ALWAYS enqueue sanitized toolResponse upstream."""
    responses: list[dict[str, Any]] = []
    try:
        for fc in calls:
            fc_name = str(fc.get("name") or "")
            fc_args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
            fc_id = fc.get("id")
            timeout_s = 30.0 if fc_name in ("whatsapp_control", "inspect_screen") else (
                24.0 if fc_name in ("youtube_control", "desktop_and_browser_control") else 12.0
            )
            t0 = time.monotonic()
            rlog.log_event("live_tool", f"call {fc_name} args={fc_args}")
            res = _run_tool_with_timeout(fc_name, fc_args, cwd=cwd, ai_mode=ai_mode, timeout_s=timeout_s)
            dt_ms = int((time.monotonic() - t0) * 1000)
            rlog.log_event(
                "live_tool",
                f"done {fc_name} ok={res.get('ok')} blocked={res.get('blocked')} {dt_ms}ms",
                level="INFO" if res.get("ok") or res.get("blocked") else "WARNING",
            )
            clean_reply = _sanitize_tool_result_text(res.get("reply"), max_chars=2400)
            try:
                _send_ws_json(
                    client_sock,
                    {
                        "jarvis_tool_event": {
                            "name": fc_name,
                            "badge": str(res.get("badge") or "[⚡ CENTRAL]"),
                            "summary": clean_reply[:360],
                            "blocked": bool(res.get("blocked")),
                            "set_voice": str(res.get("set_voice") or ""),
                            "action_type": str(res.get("action_type") or ""),
                        }
                    },
                    lock=cli_lock,
                )
            except Exception as exc:
                rlog.log_exception("live_tool", f"failed notifying UI for {fc_name}", exc)
            responses.append({
                "id": fc_id,
                "name": fc_name,
                "response": {"result": clean_reply},
            })
    except Exception as exc:
        rlog.log_exception("live_tool", "unexpected error in _execute_live_tool_calls", exc)
        # Ensure every call without a response gets a fallback entry
        seen_ids = {r.get("id") for r in responses}
        for fc in calls:
            fc_id = fc.get("id")
            if fc_id not in seen_ids:
                responses.append({
                    "id": fc_id,
                    "name": str(fc.get("name") or ""),
                    "response": {"result": f"Erro interno ao executar ferramenta: {type(exc).__name__}"},
                })
    finally:
        if responses:
            try:
                tr_payload = json.dumps(
                    {"toolResponse": {"functionResponses": responses}},
                    ensure_ascii=False,
                ).encode("utf-8")
                if callable(enqueue_up):
                    enqueue_up(0x1, tr_payload)
                elif enqueue_up is not None:
                    _send_frame_safe(enqueue_up, 0x1, tr_payload, masked=True, lock=up_lock)
            except Exception as exc:
                rlog.log_exception("live_tool", "failed enqueueing toolResponse upstream", exc)
