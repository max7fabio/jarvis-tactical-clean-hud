"""
Hardware Autonomy & Zero-Friction AI Setup Engine for JARVIS Tactical Clean HUD.
Detects CPU, RAM, GPU/VRAM, disk, Ollama, agy CLI, CAD apps, and FFmpeg — then
recommends either Free Gemini Cloud (works on ANY PC) or Local Ollama + Hybrid.
100% original MIT-licensed code.
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg

_cache_lock = threading.Lock()
_ollama_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_gpu_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])

_install_lock = threading.Lock()
_install_state: dict[str, Any] = {
    "status": "idle",  # idle | running | done | error
    "progress_pct": 0,
    "stage": "Pronto para configurar IA.",
    "tier": "",
    "models_target": [],
    "models_done": [],
    "log": [],
    "error": "",
    "started_at": 0.0,
    "finished_at": 0.0,
}


def _ram_info_gb() -> tuple[float, float]:
    try:
        import psutil  # type: ignore
        vm = psutil.virtual_memory()
        return round(vm.total / (1024 ** 3), 1), round(vm.available / (1024 ** 3), 1)
    except Exception:
        pass
    if os.name == "nt":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return round(st.ullTotalPhys / (1024 ** 3), 1), round(st.ullAvailPhys / (1024 ** 3), 1)
        except Exception:
            pass
    return 0.0, 0.0


def _detect_cpu_name() -> str:
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                name, _ = winreg.QueryValueEx(k, "ProcessorNameString")
                return " ".join(str(name).split())
        except Exception:
            pass
    return platform.processor() or "CPU desconhecida"


def _detect_gpus() -> list[dict[str, Any]]:
    gpus: list[dict[str, Any]] = []
    # 1) Try nvidia-smi (most accurate VRAM reading for NVIDIA)
    nvsmi = shutil.which("nvidia-smi")
    if nvsmi:
        try:
            r = subprocess.run(
                [nvsmi, "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=4, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if r.returncode == 0:
                for ln in (r.stdout or "").splitlines():
                    parts = [x.strip() for x in ln.split(",")]
                    if len(parts) >= 2:
                        total_gb = round(float(parts[1]) / 1024.0, 1)
                        used_gb = round(float(parts[2]) / 1024.0, 1) if len(parts) >= 3 else 0.0
                        gpus.append({
                            "name": parts[0],
                            "vendor": "nvidia",
                            "vram_gb": total_gb,
                            "vram_used_gb": used_gb,
                            "dedicated": total_gb >= 2.0,
                        })
        except Exception:
            pass

    # 2) Windows registry 64-bit AdapterMemorySize fallback (handles AMD RX 9070 XT >4GB accurately!)
    if os.name == "nt":
        try:
            import winreg
            base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
                for i in range(16):
                    try:
                        sub_name = f"{i:04d}"
                        with winreg.OpenKey(root, sub_name) as sk:
                            try:
                                gname, _ = winreg.QueryValueEx(sk, "DriverDesc")
                            except OSError:
                                continue
                            gname_s = str(gname).strip()
                            if not gname_s or any(g["name"].lower() == gname_s.lower() for g in gpus):
                                continue
                            vram_bytes = 0
                            for val_name in ("HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
                                try:
                                    raw, _ = winreg.QueryValueEx(sk, val_name)
                                    if isinstance(raw, int) and raw > 0:
                                        vram_bytes = raw
                                        break
                                    if isinstance(raw, (bytes, bytearray)) and len(raw) >= 4:
                                        vram_bytes = int.from_bytes(raw[:8] if len(raw) >= 8 else raw[:4], "little")
                                        if vram_bytes > 0:
                                            break
                                except OSError:
                                    continue
                            vram_gb = round(vram_bytes / (1024 ** 3), 1) if vram_bytes > 0 else 0.0
                            low = gname_s.lower()
                            vendor = "amd" if ("amd" in low or "radeon" in low) else ("nvidia" if "nvidia" in low else ("intel" if "intel" in low else "other"))
                            if "virtual" in low or "basic display" in low or "parsec" in low:
                                continue
                            gpus.append({
                                "name": gname_s,
                                "vendor": vendor,
                                "vram_gb": vram_gb,
                                "vram_used_gb": 0.0,
                                "dedicated": vram_gb >= 3.5 or (vendor in ("nvidia", "amd") and "radeon(tm) graphics" not in low),
                            })
                    except OSError:
                        break
        except Exception:
            pass
    gpus.sort(key=lambda g: (1 if g.get("dedicated") else 0, float(g.get("vram_gb") or 0.0)), reverse=True)
    return gpus


def _detect_gpus_cached(ttl_s: float = 60.0, force: bool = False) -> list[dict[str, Any]]:
    global _gpu_cache
    now = time.monotonic()
    with _cache_lock:
        ts, data = _gpu_cache
        if not force and data and (now - ts) < ttl_s:
            return list(data)
    fresh = _detect_gpus()
    with _cache_lock:
        _gpu_cache = (now, fresh)
    return list(fresh)


def invalidate_ollama_cache() -> None:
    with _cache_lock:
        _ollama_cache.clear()


def _tcp_port_open(base_url: str, timeout: float = 0.2) -> bool:
    try:
        parsed = urllib.parse.urlparse(base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 11434)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _detect_ollama_disk_models() -> list[str]:
    roots: list[Path] = []
    env_dir = os.environ.get("OLLAMA_MODELS", "").strip()
    if env_dir:
        roots.append(Path(env_dir).expanduser())
    default_dir = Path.home() / ".ollama" / "models"
    if default_dir not in roots:
        roots.append(default_dir)
    found: set[str] = set()
    for root in roots:
        lib = root / "manifests" / "registry.ollama.ai" / "library"
        if not lib.is_dir():
            continue
        try:
            for model_dir in lib.iterdir():
                if not model_dir.is_dir():
                    continue
                for tag_file in model_dir.iterdir():
                    if tag_file.is_file():
                        found.add(f"{model_dir.name}:{tag_file.name}")
        except Exception:
            continue
    return sorted(found)


def _ollama_status(base_url: str = "http://127.0.0.1:11434") -> dict[str, Any]:
    ollama_bin = shutil.which("ollama")
    if not ollama_bin and os.name == "nt":
        cand = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")
        if os.path.isfile(cand):
            ollama_bin = cand
    disk_models = _detect_ollama_disk_models()
    out: dict[str, Any] = {
        "installed": bool(ollama_bin),
        "binary": ollama_bin or "",
        "running": False,
        "models": [],
        "disk_models": disk_models,
        "loaded_models": [],
        "vram_used_gb": 0.0,
    }
    if not _tcp_port_open(base_url, timeout=0.2):
        return out
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/api/tags", timeout=1.5) as r:
            d = json.loads(r.read().decode("utf-8", errors="replace"))
            out["running"] = True
            out["models"] = [str(m.get("name") or "") for m in (d.get("models") or []) if m.get("name")]
    except Exception:
        return out
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/api/ps", timeout=1.5) as r:
            d = json.loads(r.read().decode("utf-8", errors="replace"))
            loaded = []
            tot_vram = 0.0
            for m in (d.get("models") or []):
                v_gb = round(float(m.get("size_vram") or 0) / (1024 ** 3), 2)
                tot_vram += v_gb
                loaded.append({"name": str(m.get("name") or ""), "vram_gb": v_gb})
            out["loaded_models"] = loaded
            out["vram_used_gb"] = round(tot_vram, 2)
    except Exception:
        pass
    return out


def _ollama_status_cached(
    base_url: str = "http://127.0.0.1:11434",
    ttl_s: float = 4.0,
    force: bool = False,
) -> dict[str, Any]:
    key = base_url.rstrip("/")
    now = time.monotonic()
    with _cache_lock:
        hit = _ollama_cache.get(key)
        if not force and hit is not None and (now - hit[0]) < ttl_s:
            return dict(hit[1])
    fresh = _ollama_status(key)
    with _cache_lock:
        _ollama_cache[key] = (now, fresh)
    return dict(fresh)


def is_local_ai_ready(app_cfg: dict[str, Any], ol: dict[str, Any] | None = None) -> bool:
    if not bool(app_cfg.get("local_ai_installed")):
        return False
    ol_info = ol if isinstance(ol, dict) else _ollama_status(str(app_cfg.get("ollama_url") or "http://127.0.0.1:11434"))
    if not bool(ol_info.get("installed")):
        return False
    if bool(ol_info.get("running")) and len(ol_info.get("models") or []) > 0:
        return True
    if len(ol_info.get("disk_models") or []) > 0:
        return True
    return False


def find_agy_cli() -> str | None:
    for name in ("agy", "agy.exe", "agy.cmd"):
        f = shutil.which(name)
        if f:
            return f
    for cand in (
        os.path.expandvars(r"%LOCALAPPDATA%\agy\bin\agy.EXE"),
        os.path.expandvars(r"%LOCALAPPDATA%\agy\bin\agy.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Antigravity\bin\agy.cmd"),
    ):
        if cand and os.path.isfile(cand):
            return cand
    return None


def detect_hardware() -> dict[str, Any]:
    app_cfg = cfg.load_config()
    ram_total, ram_avail = _ram_info_gb()
    gpus = _detect_gpus()
    primary_gpu = gpus[0] if gpus else {"name": "Gráficos integrados / desconhecida", "vendor": "other", "vram_gb": 0.0, "dedicated": False}
    try:
        disk = shutil.disk_usage(str(cfg.USER_DATA_DIR))
        free_disk_gb = round(disk.free / (1024 ** 3), 1)
    except Exception:
        free_disk_gb = 0.0
    ollama = _ollama_status(str(app_cfg.get("ollama_url") or "http://127.0.0.1:11434"))
    hw: dict[str, Any] = {
        "os": f"{platform.system()} {platform.release()}",
        "cpu_name": _detect_cpu_name(),
        "cpu_cores": os.cpu_count() or 1,
        "ram_total_gb": ram_total,
        "ram_avail_gb": ram_avail,
        "gpu_primary": primary_gpu,
        "gpus": gpus,
        "free_disk_gb": free_disk_gb,
        "ollama": ollama,
        "agy_cli": find_agy_cli() or "",
        "ffmpeg": shutil.which("ffmpeg") or "",
        "gemini_key_configured": cfg.has_gemini_api_key(),
    }
    hw["recommendation"] = recommend_ai_profile(hw)
    return hw


def recommend_ai_profile(hw: dict[str, Any], lang: str = "") -> dict[str, Any]:
    is_en = str(lang or cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    gpu = hw.get("gpu_primary") or {}
    vram = float(gpu.get("vram_gb") or 0.0)
    dedicated = bool(gpu.get("dedicated"))
    ram = float(hw.get("ram_total_gb") or 0.0)

    if dedicated and vram >= 12.0 and ram >= 24.0:
        return {
            "tier": "workstation_pro",
            "label": "Workstation Pro (Full Local AI + Hybrid)" if is_en else "Workstation Pro (IA Local Completa + Híbrido)",
            "badge": "WORKSTATION PRO",
            "summary": (
                f"GPU {gpu.get('name')} ({vram:.0f} GB VRAM) + {ram:.0f} GB RAM easily supports 14B local models, Gaming Mode, and optional Free Cloud."
                if is_en
                else f"GPU {gpu.get('name')} ({vram:.0f} GB VRAM) + {ram:.0f} GB RAM suporta modelos 14B locais com folga, Modo Jogo e Nuvem Gratuita opcional."
            ),
            "recommended_models": ["qwen2.5:3b", "qwen3:14b", "qwen2.5-coder:14b"],
            "supports_local": True,
            "default_ai_mode": "cloud_free",
            "estimated_disk_gb": 20.5,
        }
    if (dedicated and vram >= 4.0) or ram >= 12.0:
        return {
            "tier": "hybrid_light",
            "label": "Light Hybrid (Free Cloud + optional Ollama 3B)" if is_en else "Híbrido Leve (Nuvem Gratuita + Ollama 3B opcional)",
            "badge": "LIGHT HYBRID" if is_en else "HÍBRIDO LEVE",
            "summary": (
                f"Mid-range hardware ({vram:.0f} GB VRAM / {ram:.0f} GB RAM). Ideal for Free Cloud (Gemini) or the lightweight qwen2.5:3b offline model."
                if is_en
                else f"Hardware intermediário ({vram:.0f} GB VRAM / {ram:.0f} GB RAM). Ideal rodar na Nuvem Gratuita (Gemini) ou instalar o modelo leve qwen2.5:3b offline."
            ),
            "recommended_models": ["qwen2.5:3b"],
            "supports_local": True,
            "default_ai_mode": "cloud_free",
            "estimated_disk_gb": 2.4,
        }
    return {
        "tier": "cloud_free",
        "label": "Free Cloud (Gemini API · 0 MB VRAM)" if is_en else "Nuvem Gratuita (Gemini API · 0 MB VRAM)",
        "badge": "FREE CLOUD" if is_en else "NUVEM GRATUITA",
        "summary": (
            "Recommended for this PC: zero GPU/VRAM usage and instant setup with your free Google AI Studio key."
            if is_en
            else "Recomendado para este PC: zero uso de GPU/VRAM e instalação instantânea usando sua chave gratuita do Google AI Studio."
        ),
        "recommended_models": [],
        "supports_local": False,
        "default_ai_mode": "cloud_free",
        "estimated_disk_gb": 0.1,
    }


LOCAL_MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "qwen2.5:3b",
        "label": "Qwen 2.5 3B (Leve · Conversa Rápida)",
        "label_en": "Qwen 2.5 3B (Light · Fast Chat)",
        "size_gb": 2.4,
        "min_vram_gb": 4.0,
        "min_ram_gb": 8.0,
        "role": "Rápido / dia-a-dia",
        "role_en": "Fast / everyday",
    },
    {
        "id": "qwen3:8b",
        "label": "Qwen 3 8B (Equilibrado · Geral)",
        "label_en": "Qwen 3 8B (Balanced · General)",
        "size_gb": 5.2,
        "min_vram_gb": 6.0,
        "min_ram_gb": 12.0,
        "role": "Equilibrado",
        "role_en": "Balanced",
    },
    {
        "id": "qwen3:14b",
        "label": "Qwen 3 14B (Avançado · Raciocínio)",
        "label_en": "Qwen 3 14B (Advanced · Reasoning)",
        "size_gb": 9.3,
        "min_vram_gb": 12.0,
        "min_ram_gb": 24.0,
        "role": "Avançado",
        "role_en": "Advanced",
    },
    {
        "id": "qwen2.5-coder:14b",
        "label": "Qwen 2.5 Coder 14B (Engenharia · Código · CAD)",
        "label_en": "Qwen 2.5 Coder 14B (Engineering · Code · CAD)",
        "size_gb": 9.0,
        "min_vram_gb": 12.0,
        "min_ram_gb": 24.0,
        "role": "Código / CAD",
        "role_en": "Code / CAD",
    },
]


def get_selectable_local_models(hw: dict[str, Any] | None = None, lang: str = "") -> list[dict[str, Any]]:
    is_en = str(lang or cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    info = hw if isinstance(hw, dict) else detect_hardware()
    gpu = info.get("gpu_primary") or {}
    vram = float(gpu.get("vram_gb") or 0.0) if gpu.get("dedicated") else 0.0
    ram = float(info.get("ram_total_gb") or 0.0)
    ol = info.get("ollama") or {}
    installed = set(ol.get("models") or []) | set(ol.get("disk_models") or [])
    local_ai_opted_in = bool(cfg.load_config().get("local_ai_installed"))
    rec = info.get("recommendation") or recommend_ai_profile(info, lang=lang)
    rec_set = set(rec.get("recommended_models") or [])
    out: list[dict[str, Any]] = []
    for item in LOCAL_MODEL_CATALOG:
        compat = (vram >= float(item["min_vram_gb"])) or (ram >= float(item["min_ram_gb"]))
        is_rec = item["id"] in rec_set
        present_in_ollama = item["id"] in installed
        if is_en:
            badge = "✅ Recommended" if is_rec else ("✅ Compatible" if compat else "⚠️ Needs more RAM/VRAM")
        else:
            badge = "✅ Recomendado" if is_rec else ("✅ Compatível" if compat else "⚠️ Exige mais RAM/VRAM")
        out.append({
            **item,
            "label": str(item.get("label_en") if is_en else item["label"]),
            "role": str(item.get("role_en") if is_en else item["role"]),
            "compatible": compat,
            "recommended": is_rec,
            "ollama_present": present_in_ollama,
            "installed": local_ai_opted_in and present_in_ollama,
            "badge": badge,
        })
    return out


def detect_executors() -> list[dict[str, Any]]:
    """Detect installed autonomous coding/task executors for future multi-executor routing."""
    checks = [
        ("agy", "Antigravity CLI", find_agy_cli()),
        ("claude", "Claude Code CLI", shutil.which("claude") or ""),
        ("opencode", "OpenCode CLI", shutil.which("opencode") or ""),
        ("codex", "Codex CLI", shutil.which("codex") or ""),
    ]
    return [
        {"id": cid, "label": lbl, "installed": bool(path), "path": str(path or "")}
        for cid, lbl, path in checks
    ]


def configure_free_cloud(gemini_api_key: str, test_live: bool = True) -> dict[str, Any]:
    key = (gemini_api_key or "").strip()
    if not key:
        key = cfg.get_gemini_api_key()
    if not key:
        return {"ok": False, "error": "Informe sua chave gratuita da API Gemini (Google AI Studio)."}

    tested_model = ""
    soft_notice = ""
    if test_live:
        last_err = ""
        rate_limited = False
        for model in ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3-flash-preview"):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
            payload = {"contents": [{"role": "user", "parts": [{"text": "Responda apenas: OK"}]}]}
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=12) as resp:
                    if resp.status == 200:
                        tested_model = model
                        break
            except urllib.error.HTTPError as he:
                if he.code in (400, 401, 403):
                    return {"ok": False, "error": f"Chave Gemini recusada (HTTP {he.code}). Verifique no Google AI Studio."}
                if he.code == 429:
                    rate_limited = True
                last_err = f"HTTP {he.code}"
            except Exception as exc:
                last_err = str(exc)[:140]
        if not tested_model:
            if len(key) >= 20 and (rate_limited or last_err):
                soft_notice = f"Nota: API em limite temporário ou sem resposta rápida ({last_err}). Tente conversar em instantes."
            else:
                return {"ok": False, "error": f"Não foi possível validar a chave online ({last_err or 'sem resposta'})."}

    cfg.save_secret("gemini_api_key", key)
    cfg.save_config({"ai_mode": "cloud_free", "setup_completed": True})
    msg = f"Gemini Online (Free{' · ' + tested_model if tested_model else ''}) ativado! Zero uso de GPU."
    if soft_notice:
        msg = f"Chave Gemini salva e modo Gemini Online (Free) ativado! ({soft_notice})"
    return {
        "ok": True,
        "message": msg,
        "model": tested_model,
        "ai_mode": "cloud_free",
        "gemini_key_mask": cfg.get_gemini_key_mask(),
    }


def get_local_ai_install_status() -> dict[str, Any]:
    with _install_lock:
        return {
            **_install_state,
            "models_target": list(_install_state.get("models_target") or []),
            "models_done": list(_install_state.get("models_done") or []),
            "log": list(_install_state.get("log") or [])[-20:],
        }


def _append_install_log(msg: str, pct: int | None = None, stage: str | None = None) -> None:
    with _install_lock:
        if stage is not None:
            _install_state["stage"] = stage
        if pct is not None:
            _install_state["progress_pct"] = max(0, min(100, int(pct)))
        _install_state["log"].append(msg)
        if len(_install_state["log"]) > 40:
            _install_state["log"] = _install_state["log"][-40:]


def start_local_ai_install(profile_tier: str = "auto", selected_models: list[str] | None = None) -> dict[str, Any]:
    with _install_lock:
        if _install_state["status"] == "running":
            return {"started": False, "already_running": True, "state": dict(_install_state)}
        hw = detect_hardware()
        rec = hw["recommendation"]
        tier = rec["tier"] if profile_tier in ("", "auto") else profile_tier
        valid_ids = {m["id"] for m in LOCAL_MODEL_CATALOG}
        chosen = [str(m).strip() for m in (selected_models or []) if str(m).strip() in valid_ids]
        if chosen:
            models = chosen
            if tier not in ("hybrid_light", "workstation_pro"):
                tier = "workstation_pro" if any("14b" in m for m in models) else "hybrid_light"
        elif tier == "workstation_pro":
            models = ["qwen2.5:3b", "qwen3:14b", "qwen2.5-coder:14b"]
        else:
            models = ["qwen2.5:3b"]
            tier = "hybrid_light"
        _install_state.update({
            "status": "running",
            "progress_pct": 5,
            "stage": "Preparando instalação de IA local...",
            "tier": tier,
            "models_target": models,
            "models_done": [],
            "log": [f"Perfil selecionado: {tier} -> {', '.join(models)}"],
            "error": "",
            "started_at": time.time(),
            "finished_at": 0.0,
        })

    def _worker() -> None:
        try:
            ol = _ollama_status()
            if not ol["installed"]:
                _append_install_log("Ollama não encontrado — tentando instalar via winget...", 12, "Instalando Ollama via winget...")
                if not shutil.which("winget"):
                    raise RuntimeError("winget não disponível. Instale o Ollama manualmente em https://ollama.com/download e clique novamente.")
                r = subprocess.run(
                    ["winget", "install", "-e", "--id", "Ollama.Ollama", "--accept-package-agreements", "--accept-source-agreements"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if r.returncode != 0:
                    raise RuntimeError(f"winget falhou (código {r.returncode}): {(r.stderr or r.stdout)[:240]}")
                _append_install_log("Ollama instalado com sucesso.", 28, "Iniciando servidor Ollama...")
            else:
                _append_install_log(f"Ollama detectado: {ol['binary']}", 24, "Verificando servidor Ollama...")

            ol = _ollama_status()
            if not ol["running"]:
                ol_bin = ol["binary"] or "ollama"
                subprocess.Popen(
                    [ol_bin, "serve"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0),
                )
                for _ in range(15):
                    time.sleep(1.0)
                    ol = _ollama_status()
                    if ol["running"]:
                        break
                if not ol["running"]:
                    raise RuntimeError("Ollama não iniciou na porta 11434.")

            ol_bin = ol["binary"] or shutil.which("ollama") or "ollama"
            existing = set(ol.get("models") or [])
            total = len(models)
            for idx, mname in enumerate(models, start=1):
                base_pct = 30 + int(((idx - 1) / max(1, total)) * 65)
                if mname in existing:
                    _append_install_log(f"Modelo {mname} já instalado (pulando download).", base_pct + 15, f"Verificado: {mname}")
                else:
                    _append_install_log(f"Baixando modelo {mname} ({idx}/{total})...", base_pct, f"Baixando {mname} ({idx}/{total})...")
                    rp = subprocess.run(
                        [ol_bin, "pull", mname],
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if rp.returncode != 0:
                        raise RuntimeError(f"Falha ao baixar {mname}: {(rp.stderr or rp.stdout)[:240]}")
                    _append_install_log(f"Modelo {mname} pronto!", base_pct + int(65 / max(1, total)), f"Concluído: {mname}")
                with _install_lock:
                    _install_state["models_done"].append(mname)

            cfg.save_config({
                "ai_mode": tier,
                "local_ai_installed": True,
                "fast_local_model": "qwen2.5:3b",
                "preferred_local_model": "qwen3:14b" if tier == "workstation_pro" else "qwen2.5:3b",
                "coder_local_model": "qwen2.5-coder:14b" if tier == "workstation_pro" else "qwen2.5:3b",
                "setup_completed": True,
                "last_hardware_tier": tier,
            })
            with _install_lock:
                _install_state.update({
                    "status": "done",
                    "progress_pct": 100,
                    "stage": f"IA Local ({tier}) instalada e pronta!",
                    "finished_at": time.time(),
                })
                _install_state["log"].append("Configuração concluída com sucesso!")
        except Exception as exc:
            with _install_lock:
                _install_state.update({
                    "status": "error",
                    "error": str(exc)[:300],
                    "stage": f"Erro: {str(exc)[:100]}",
                    "finished_at": time.time(),
                })
                _install_state["log"].append(f"ERRO: {exc}")

    threading.Thread(target=_worker, daemon=True, name="local-ai-installer").start()
    return {"started": True, "already_running": False, "state": get_local_ai_install_status()}
