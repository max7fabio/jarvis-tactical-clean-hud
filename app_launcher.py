"""
JARVIS Tactical Clean HUD v3.5.1 — Desktop App Launcher
Starts the standalone HTTP server and opens it in a native pywebview (WebView2) window
(or Edge/Chrome app window fallback). Cleanly stops the server when exited.
MIT License — MaxFabio Baére.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from http.server import ThreadingHTTPServer  # noqa: E402
from jarvis_core import config as cfg  # noqa: E402
from jarvis_core import plugin_runtime as prun  # noqa: E402
import server as hud_server  # noqa: E402

LAUNCHER_LOG = cfg.LOGS_DIR / "launcher.log"


def _log(msg: str) -> None:
    try:
        LAUNCHER_LOG.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with LAUNCHER_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) != 0


def _pick_port(host: str, preferred: int) -> int:
    for p in range(preferred, preferred + 20):
        if _port_free(host, p):
            return p
    return preferred


def _same_data_dir(reported_dir: str) -> bool:
    if not reported_dir:
        return False
    try:
        a = os.path.normcase(str(Path(reported_dir).resolve()))
        b = os.path.normcase(str(cfg.USER_DATA_DIR.resolve()))
        return a == b
    except Exception:
        return False


def _is_jarvis_running(host: str, port: int, *, require_same_data_dir: bool = True) -> bool:
    if _port_free(host, port):
        return False
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/ping", timeout=2.0) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not (bool(data.get("ok")) and "Tactical Clean" in str(data.get("app") or "")):
                return False
            if require_same_data_dir:
                return _same_data_dir(str(data.get("data_dir") or ""))
            return True
    except Exception:
        return False


def _wait_server_ready(host: str, port: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _is_jarvis_running(host, port, require_same_data_dir=False):
            return True
        time.sleep(0.15)
    return False


def _open_native_webview(url: str, title: str = "JARVIS Tactical Clean HUD v3.5.1") -> bool:
    """Open HUD in a dedicated native desktop WebView2 window (isolated from Edge/Chrome tabs & audio)."""
    try:
        import webview  # type: ignore
        webview.create_window(title, url, width=1360, height=820, min_size=(960, 620), background_color="#050911")
        webview.start(gui="edgechromium")
        return True
    except Exception as exc:
        _log(f"pywebview unavailable ({type(exc).__name__}: {exc}); falling back to Edge --app")
        return False


def _open_app_window(url: str) -> subprocess.Popen | None:
    if os.name == "nt":
        profile_dir = cfg.USER_DATA_DIR / "browser_profile"
        try:
            profile_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        for cand in (
            shutil.which("msedge"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            shutil.which("chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ):
            if cand and Path(cand).is_file():
                try:
                    return subprocess.Popen(
                        [
                            str(cand),
                            f"--app={url}",
                            f"--user-data-dir={profile_dir}",
                            "--window-size=1360,820",
                            "--no-first-run",
                            "--no-default-browser-check",
                            "--disable-sync",
                            "--disable-features=msImplicitSignIn",
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except Exception:
                    continue
    webbrowser.open(url)
    return None


def main(argv: list[str] | None = None) -> int:
    app_cfg = cfg.load_config()
    p = argparse.ArgumentParser(description="JARVIS Tactical Clean HUD Launcher")
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--edge", action="store_true", help="Forçar janela Edge/Chrome --app em vez de pywebview")
    p.add_argument("--port", type=int, default=int(app_cfg.get("port") or 11440))
    args = p.parse_args(argv)

    host = str(app_cfg.get("host") or "127.0.0.1")

    if not args.no_browser and _is_jarvis_running(host, args.port, require_same_data_dir=True):
        url = f"http://{host}:{args.port}"
        _log(f"Reusing existing Tactical Clean server at {url} (same data_dir)")
        print(f"[JARVIS Tactical Clean HUD v3.5.1] Já está online em {url} — abrindo janela.")
        if args.edge or not _open_native_webview(url):
            _open_app_window(url)
        return 0

    port = _pick_port(host, args.port)
    url = f"http://{host}:{port}"

    prun.discover_plugins(force=True)
    httpd = ThreadingHTTPServer((host, port), hud_server.TacticalHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True, name="jarvis-http")
    t.start()
    ready = _wait_server_ready(host, port, timeout=5.0)
    _log(f"Started server at {url} (ready={ready}, no_browser={args.no_browser})")
    print(f"[JARVIS Tactical Clean HUD v3.5.1] Online em {url}")

    if not args.no_browser:
        if not args.edge and _open_native_webview(url):
            _log(f"Native pywebview window closed for {url}; shutting down")
        else:
            t_launch = time.monotonic()
            proc = _open_app_window(url)
            if proc is not None:
                _log(f"Launched app window pid={proc.pid} for {url}")
                try:
                    rc = proc.wait()
                except KeyboardInterrupt:
                    rc = -1
                elapsed = time.monotonic() - t_launch
                if rc != -1 and elapsed < 4.0:
                    msg = (
                        f"[JARVIS] Janela entregue ao navegador principal — mantendo servidor online em {url} "
                        "(feche esta janela ou pressione Ctrl+C para encerrar)."
                    )
                    print(msg)
                    _log(f"Fast browser hand-off detected (rc={rc}, elapsed={elapsed:.2f}s); keeping server alive")
                    try:
                        while t.is_alive():
                            time.sleep(0.5)
                    except KeyboardInterrupt:
                        pass
                else:
                    _log(f"App window closed (rc={rc}, elapsed={elapsed:.2f}s); shutting down")
            else:
                _log("Opened default browser; keeping server alive until Ctrl+C")
                try:
                    while t.is_alive():
                        time.sleep(0.5)
                except KeyboardInterrupt:
                    pass
    else:
        try:
            while t.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    try:
        httpd.shutdown()
        httpd.server_close()
    except Exception:
        pass
    _log(f"Server stopped for {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
