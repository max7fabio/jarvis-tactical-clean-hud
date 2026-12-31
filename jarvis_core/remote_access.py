"""
Opt-in LAN Remote Access Manager with QR Code & Expiring Pairing Key.
Runs a companion HTTP listener on 0.0.0.0:<port+1> ONLY while enabled by the user.
All non-localhost requests must pair using the temporary 8-char key (via QR URL
`/?pair=KEY` or manual login page `/remote-login`), issuing a 12-hour HttpOnly cookie.
100% original MIT-licensed clean-room code.
"""
from __future__ import annotations

import html as _html
import io
import secrets
import socket
import threading
import time
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
from typing import Any

from jarvis_core import runtime_log as rlog

_LOCK = threading.Lock()
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_KEY_TTL_S = 600.0        # 10 minutes
_SESSION_TTL_S = 43200.0  # 12 hours

_SERVER: ThreadingHTTPServer | None = None
_THREAD: threading.Thread | None = None
_LAN_PORT: int = 11441
_LAN_IP: str = "127.0.0.1"
_PAIR_KEY: str = ""
_KEY_EXPIRES_AT: float = 0.0
_SESSIONS: dict[str, float] = {}


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = str(s.getsockname()[0])
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip:
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def _gen_key() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(8))


def _ensure_key_locked() -> tuple[str, int]:
    global _PAIR_KEY, _KEY_EXPIRES_AT
    now = time.time()
    if not _PAIR_KEY or now >= _KEY_EXPIRES_AT:
        _PAIR_KEY = _gen_key()
        _KEY_EXPIRES_AT = now + _KEY_TTL_S
    rem = max(0, int(_KEY_EXPIRES_AT - now))
    return _PAIR_KEY, rem


def _matrix_to_svg(matrix: list[list[bool]]) -> str:
    """Dependency-free crisp SVG QR renderer directly from qrcode boolean matrix."""
    n = len(matrix)
    parts: list[str] = []
    for y, row in enumerate(matrix):
        for x, cell in enumerate(row):
            if cell:
                parts.append(f"M{x},{y}h1v1h-1z")
    d_attr = "".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" '
        f'width="210" height="210" shape-rendering="crispEdges">'
        f'<rect width="{n}" height="{n}" fill="#FFFFFF"/>'
        f'<path d="{d_attr}" fill="#000000"/>'
        "</svg>"
    )


def _make_qr_svg(url: str) -> str:
    try:
        import qrcode  # type: ignore

        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=2,
        )
        qr.add_data(url)
        qr.make(fit=True)
        try:
            import qrcode.image.svg  # type: ignore

            img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
            buf = io.BytesIO()
            img.save(buf)
            svg_txt = buf.getvalue().decode("utf-8", errors="ignore")
            if "<svg" in svg_txt and "<path" in svg_txt:
                return svg_txt
        except Exception:
            pass
        return _matrix_to_svg(qr.get_matrix())
    except Exception:
        safe = _html.escape(url)
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 80" width="220" height="80">'
            '<rect width="220" height="80" rx="10" fill="#0B1220" stroke="#00E5FF"/>'
            f'<text x="110" y="34" fill="#00FF88" font-family="monospace" font-size="11" text-anchor="middle">QR indisponível</text>'
            f'<text x="110" y="54" fill="#ECF6FF" font-family="monospace" font-size="9" text-anchor="middle">{safe[:36]}</text>'
            "</svg>"
        )


def is_localhost_ip(client_ip: str) -> bool:
    ip = str(client_ip or "").strip().lower()
    return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost")


def _prune_sessions_locked() -> None:
    now = time.time()
    for tok, exp in list(_SESSIONS.items()):
        if now >= exp:
            _SESSIONS.pop(tok, None)


def validate_and_create_session(pair_key: str) -> str | None:
    cand = str(pair_key or "").strip().upper().replace(" ", "").replace("-", "")
    if not cand:
        return None
    with _LOCK:
        _prune_sessions_locked()
        active_key, rem = _ensure_key_locked()
        if rem <= 0 or not secrets.compare_digest(cand, active_key):
            return None
        tok = secrets.token_urlsafe(24)
        _SESSIONS[tok] = time.time() + _SESSION_TTL_S
        return tok


def is_authorized(client_ip: str, cookie_hdr: str = "", query_pair: str = "") -> tuple[bool, str | None]:
    """Return (authorized, new_session_token_if_paired_via_query)."""
    if is_localhost_ip(client_ip):
        return True, None
    if query_pair:
        tok = validate_and_create_session(query_pair)
        if tok:
            return True, tok
    if cookie_hdr:
        try:
            ck = SimpleCookie()
            ck.load(cookie_hdr)
            morsel = ck.get("jarvis_pair")
            if morsel and morsel.value:
                with _LOCK:
                    _prune_sessions_locked()
                    if morsel.value in _SESSIONS:
                        return True, None
        except Exception:
            pass
    return False, None


def get_status() -> dict[str, Any]:
    with _LOCK:
        enabled = _SERVER is not None
        lan_ip = _LAN_IP if enabled else _detect_lan_ip()
        lan_port = _LAN_PORT
        key, rem_s = _ensure_key_locked() if enabled or _PAIR_KEY else ("", 0)
        _prune_sessions_locked()
        active_sessions = len(_SESSIONS)
    base_url = f"http://{lan_ip}:{lan_port}"
    pair_url = f"{base_url}/?pair={key}" if key else base_url
    qr_svg = _make_qr_svg(pair_url) if key else ""
    return {
        "ok": True,
        "enabled": enabled,
        "lan_ip": lan_ip,
        "lan_port": lan_port,
        "base_url": base_url,
        "pair_url": pair_url,
        "pair_key": key,
        "expires_in_s": rem_s,
        "qr_svg": qr_svg,
        "active_sessions": active_sessions,
    }


def enable(handler_cls: Any, base_port: int = 11440) -> dict[str, Any]:
    global _SERVER, _THREAD, _LAN_PORT, _LAN_IP, _PAIR_KEY, _KEY_EXPIRES_AT
    with _LOCK:
        if _SERVER is not None:
            _ensure_key_locked()
        else:
            _LAN_IP = _detect_lan_ip()
            target_port = int(base_port) + 1 if int(base_port) > 0 else 11441
            srv = None
            chosen_port = target_port
            for offset in range(0, 6):
                try:
                    cand = ThreadingHTTPServer(("0.0.0.0", target_port + offset), handler_cls)
                    srv = cand
                    chosen_port = target_port + offset
                    break
                except OSError:
                    continue
            if srv is None:
                return {"ok": False, "error": "Não consegui abrir uma porta LAN para Acesso Remoto."}
            _SERVER = srv
            _LAN_PORT = chosen_port
            _THREAD = threading.Thread(target=srv.serve_forever, daemon=True, name="jarvis-lan-remote")
            _THREAD.start()
            _PAIR_KEY = _gen_key()
            _KEY_EXPIRES_AT = time.time() + _KEY_TTL_S
            rlog.log_event("remote", f"enabled LAN remote access on http://{_LAN_IP}:{_LAN_PORT}")
    return get_status()


def rotate_key() -> dict[str, Any]:
    global _PAIR_KEY, _KEY_EXPIRES_AT
    with _LOCK:
        _PAIR_KEY = _gen_key()
        _KEY_EXPIRES_AT = time.time() + _KEY_TTL_S
        rlog.log_event("remote", "rotated remote pairing key")
    return get_status()


def disable() -> dict[str, Any]:
    global _SERVER, _THREAD, _PAIR_KEY, _KEY_EXPIRES_AT
    with _LOCK:
        srv = _SERVER
        _SERVER = None
        _THREAD = None
        _PAIR_KEY = ""
        _KEY_EXPIRES_AT = 0.0
        _SESSIONS.clear()
    if srv is not None:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass
        rlog.log_event("remote", "disabled LAN remote access")
    return get_status()


def render_login_html(error_msg: str = "") -> bytes:
    from jarvis_core import config as _cfg
    is_en = str(_cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    err_html = (
        f'<div style="color:#FCA5A5;font-size:12px;margin-bottom:10px;">{_html.escape(error_msg)}</div>'
        if error_msg
        else ""
    )
    html_lang = "en" if is_en else "pt-BR"
    title_txt = "JARVIS — Remote Access" if is_en else "JARVIS — Acesso Remoto"
    h1_txt = "📱 JARVIS REMOTE ACCESS" if is_en else "📱 ACESSO REMOTO JARVIS"
    p_txt = (
        "Enter the 8-character key shown on your PC HUD or scan the QR Code."
        if is_en
        else "Digite a chave de 8 caracteres exibida no HUD do PC ou escaneie o QR Code."
    )
    btn_txt = "CONNECT" if is_en else "CONECTAR"
    err_alert = "Invalid or expired key." if is_en else "Chave inválida ou expirada."
    page = f"""<!DOCTYPE html>
<html lang="{html_lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title_txt}</title>
<style>
  body{{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#05080F;color:#ECF6FF;font-family:"Segoe UI",sans-serif;}}
  .card{{width:min(360px,90vw);padding:24px;border-radius:16px;background:#0B1220;border:1px solid #1E3148;box-shadow:0 16px 40px rgba(0,0,0,.6);text-align:center;}}
  h1{{font-size:15px;letter-spacing:.08em;color:#00E5FF;margin:0 0 8px;}}
  p{{font-size:12px;color:#84A0BC;margin:0 0 16px;}}
  input{{width:100%;box-sizing:border-box;padding:12px;border-radius:10px;border:1px solid #1E3148;background:#05080F;color:#FFB74D;font-size:20px;font-family:monospace;letter-spacing:.22em;text-align:center;text-transform:uppercase;}}
  button{{margin-top:12px;width:100%;padding:11px;border-radius:10px;border:1px solid rgba(0,255,136,.6);background:rgba(0,255,136,.16);color:#ECF6FF;font-weight:700;cursor:pointer;}}
</style></head><body><div class="card">
  <h1>{h1_txt}</h1>
  <p>{p_txt}</p>
  {err_html}
  <form onsubmit="go(event)"><input id="k" maxlength="8" autocomplete="off" placeholder="XXXXXXXX" required><button type="submit">{btn_txt}</button></form>
</div>
<script>
async function go(e){{e.preventDefault();const key=document.getElementById('k').value.trim();
const r=await fetch('/api/remote/auth',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{key}})}});
if(r.ok)location.href='/';else alert('{err_alert}');}}
</script></body></html>"""
    return page.encode("utf-8")
