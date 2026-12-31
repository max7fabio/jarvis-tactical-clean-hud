"""
Network Diagnostics plugin for JARVIS Tactical Clean HUD.
Provides safe, stdlib-only local IP detection, DNS lookup, TCP port check, and ping.
100% original MIT-licensed clean-room code (Python stdlib only).
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
from typing import Any

from jarvis_core import permissions as perms_mod

PLUGIN = {
    "name": "network_tools",
    "tier": "standard",
    "brief": "Diagnóstico de rede: IP local, ping, DNS e checagem de porta TCP.",
    "description": (
        "Executa testes rápidos e seguros de conectividade (local_ip, ping, port_check, dns_lookup) "
        "com validação estrita de host e timeout curto."
    ),
}

_SAFE_HOST_RE = re.compile(r"^[a-zA-Z0-9.\-]{1,120}$")


def _get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


def run(params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    if not perms_mod.is_allowed("internet"):
        return "A permissão 'Abrir sites, pesquisar e Web Read' está desativada na Central Moderna."
    p = dict(params or {})
    p.update(kwargs)
    action = str(p.get("action") or "local_ip").strip().lower()

    if action == "local_ip":
        return f"Seu IP local na rede é {_get_local_ip()} (host: {socket.gethostname()})."

    host = str(p.get("host") or p.get("target") or "").strip()
    if not host or not _SAFE_HOST_RE.match(host):
        return f"Host inválido ou inseguro: '{host}'."

    if action == "dns_lookup":
        try:
            ip = socket.gethostbyname(host)
            return f"DNS de {host}: {ip}"
        except OSError as exc:
            return f"Não consegui resolver DNS para '{host}': {exc}"

    if action == "port_check":
        try:
            port = int(p.get("port") or 80)
        except (TypeError, ValueError):
            return "Porta inválida."
        if port < 1 or port > 65535:
            return "Porta fora da faixa (1-65535)."
        try:
            with socket.create_connection((host, port), timeout=3.0):
                return f"Porta {port} em {host} está ABERTA."
        except OSError:
            return f"Porta {port} em {host} está fechada ou inacessível."

    if action == "ping":
        count_flag = "-n" if os.name == "nt" else "-c"
        cmd = ["ping", count_flag, "2", host]
        try:
            r = subprocess.run(
                cmd,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=6, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = (r.stdout or r.stderr or "").strip()
            last_lines = " | ".join(ln.strip() for ln in out.splitlines()[-3:] if ln.strip())
            status = "OK" if r.returncode == 0 else "FALHA"
            return f"Ping {host} ({status}): {last_lines[:240]}"
        except Exception as exc:
            return f"Erro no ping para {host}: {exc}"

    return f"Ação de rede desconhecida: {action}."
