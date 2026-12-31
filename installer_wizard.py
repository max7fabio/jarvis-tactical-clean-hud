"""
JARVIS Tactical Clean HUD v3.4.0 — Branded Setup & Installer Wizard
Created by MaxFabio Baére (MIT License).

Detects the user's real CPU / RAM / GPU / VRAM, recommends Free Gemini Cloud
(for weak/everyday PCs) or Local Ollama + Hybrid (for strong GPUs), installs
shortcuts with our custom original icon, and optionally launches the HUD.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from jarvis_core import config as cfg  # noqa: E402
from jarvis_core import hardware_autonomy as hw_auto  # noqa: E402


def _get_windows_desktop() -> Path:
    if os.name == "nt":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_DESKTOP = 0x0000 (resolves OneDrive Desktop accurately)
            if ctypes.windll.shell32.SHGetFolderPathW(0, 0x0000, 0, 0, buf) == 0 and buf.value:
                cand = Path(buf.value)
                if cand.is_dir():
                    return cand
        except Exception:
            pass
    fallback = Path.home() / "Desktop"
    return fallback


def _create_windows_shortcut(target: str, args: str, lnk_path: Path, icon_path: Path, work_dir: str) -> bool:
    if os.name != "nt":
        return False
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
        f"$sc.TargetPath = '{target.replace(chr(39), chr(39)*2)}'; "
        f"$sc.Arguments = '{args.replace(chr(39), chr(39)*2)}'; "
        f"$sc.WorkingDirectory = '{work_dir.replace(chr(39), chr(39)*2)}'; "
        f"$sc.IconLocation = '{str(icon_path).replace(chr(39), chr(39)*2)}'; "
        "$sc.Description = 'JARVIS Tactical Clean HUD v3.4.0 — MaxFabio Baere'; "
        "$sc.Save();"
    )
    r = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return r.returncode == 0


def _run_gui() -> int:
    import tkinter as tk
    from tkinter import messagebox, ttk

    hw = hw_auto.detect_hardware()
    rec = hw["recommendation"]
    gpu = hw["gpu_primary"]

    root = tk.Tk()
    root.title("Instalador · JARVIS Tactical Clean HUD v3.4.0")
    root.geometry("640x610")
    root.configure(bg="#05080F")
    root.resizable(False, False)

    cur_cfg = cfg.load_config()

    ico = cfg.WEB_DIR / "assets" / "jarvis_tactical.ico"
    if ico.is_file():
        try:
            root.iconbitmap(str(ico))
        except Exception:
            pass

    # Header
    hdr = tk.Frame(root, bg="#0B1220", pady=16, padx=22, highlightbackground="#1E3148", highlightthickness=1)
    hdr.pack(fill="x", padx=16, pady=(16, 10))
    tk.Label(hdr, text="JARVIS // TACTICAL CLEAN HUD v3.4.0", fg="#00FF88", bg="#0B1220", font=("Segoe UI", 14, "bold")).pack(anchor="w")
    tk.Label(hdr, text="Assistente IA Autônomo · por MaxFabio Baére · Licença MIT (Open-Source)", fg="#84A0BC", bg="#0B1220", font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))

    # Hardware Detection Card
    card_hw = tk.Frame(root, bg="#0B1220", pady=12, padx=18, highlightbackground="#00E5FF", highlightthickness=1)
    card_hw.pack(fill="x", padx=16, pady=6)
    tk.Label(card_hw, text="HARDWARE DETECTADO AUTOMATICAMENTE", fg="#00E5FF", bg="#0B1220", font=("Segoe UI", 9, "bold")).pack(anchor="w")
    hw_txt = (
        f"CPU: {hw['cpu_name']} ({hw['cpu_cores']} threads)\n"
        f"RAM: {hw['ram_total_gb']} GB  |  Disco livre: {hw['free_disk_gb']} GB\n"
        f"GPU: {gpu['name']} ({gpu.get('vram_gb', 0)} GB VRAM)\n"
        f"Recomendação: {rec['label']}"
    )
    tk.Label(card_hw, text=hw_txt, fg="#ECF6FF", bg="#0B1220", justify="left", font=("Consolas", 9)).pack(anchor="w", pady=(6, 0))

    # Commander Name Card
    card_cmd = tk.Frame(root, bg="#0B1220", pady=10, padx=18, highlightbackground="#1E3148", highlightthickness=1)
    card_cmd.pack(fill="x", padx=16, pady=6)
    tk.Label(card_cmd, text="IDENTIFICAÇÃO DO COMANDANTE", fg="#00E5FF", bg="#0B1220", font=("Segoe UI", 9, "bold")).pack(anchor="w")
    cmd_row = tk.Frame(card_cmd, bg="#0B1220")
    cmd_row.pack(fill="x", pady=(6, 0))
    tk.Label(cmd_row, text="Seu nome no comando do HUD:", fg="#84A0BC", bg="#0B1220", font=("Segoe UI", 9)).pack(side="left")
    commander_var = tk.StringVar(value=str(cur_cfg.get("commander_name") or ""))
    tk.Entry(cmd_row, textvariable=commander_var, bg="#05080F", fg="#ECF6FF", insertbackground="#00FF88", relief="flat", highlightbackground="#1E3148", highlightthickness=1).pack(side="left", fill="x", expand=True, padx=(8, 0), ipady=3)

    # AI Mode Selection
    card_ai = tk.Frame(root, bg="#0B1220", pady=12, padx=18, highlightbackground="#1E3148", highlightthickness=1)
    card_ai.pack(fill="x", padx=16, pady=6)
    tk.Label(card_ai, text="ESCOLHA O MOTOR DE IA INICIAL", fg="#00FF88", bg="#0B1220", font=("Segoe UI", 9, "bold")).pack(anchor="w")
    mode_var = tk.StringVar(value="cloud_free")
    tk.Radiobutton(
        card_ai, text="☁ Nuvem Gratuita (Gemini API — roda leve em qualquer PC, 0 MB VRAM)",
        variable=mode_var, value="cloud_free", fg="#ECF6FF", bg="#0B1220", selectcolor="#05080F",
        activebackground="#0B1220", activeforeground="#00FF88", font=("Segoe UI", 9),
    ).pack(anchor="w", pady=(6, 2))
    tk.Radiobutton(
        card_ai, text="⚡ Instalar IA Local + Híbrido (Ollama — usa GPU/RAM do seu PC)",
        variable=mode_var, value=rec["tier"] if rec["supports_local"] else "hybrid_light",
        fg="#ECF6FF", bg="#0B1220", selectcolor="#05080F",
        activebackground="#0B1220", activeforeground="#00E5FF", font=("Segoe UI", 9),
    ).pack(anchor="w", pady=(0, 8))

    key_row = tk.Frame(card_ai, bg="#0B1220")
    key_row.pack(fill="x", pady=(2, 0))
    tk.Label(key_row, text="Chave Gemini (opcional agora):", fg="#84A0BC", bg="#0B1220", font=("Segoe UI", 9)).pack(side="left")
    key_entry = tk.Entry(key_row, show="•", bg="#05080F", fg="#ECF6FF", insertbackground="#00FF88", relief="flat", highlightbackground="#1E3148", highlightthickness=1)
    key_entry.pack(side="left", fill="x", expand=True, padx=8, ipady=3)
    tk.Button(
        key_row, text="Obter Grátis", command=lambda: webbrowser.open("https://aistudio.google.com/apikey"),
        bg="#1E3148", fg="#00E5FF", relief="flat", padx=8, pady=2, cursor="hand2",
    ).pack(side="right")

    # Shortcut Option
    card_opt = tk.Frame(root, bg="#0B1220", pady=10, padx=18, highlightbackground="#1E3148", highlightthickness=1)
    card_opt.pack(fill="x", padx=16, pady=6)
    shortcut_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)
    tk.Checkbutton(
        card_opt, text="Criar atalho na Área de Trabalho ('JARVIS Tactical Clean')",
        variable=shortcut_var, fg="#ECF6FF", bg="#0B1220", selectcolor="#05080F",
        activebackground="#0B1220", activeforeground="#00FF88", font=("Segoe UI", 9),
    ).pack(anchor="w")
    tk.Checkbutton(
        card_opt, text="Abrir o JARVIS Tactical Clean HUD ao finalizar",
        variable=launch_var, fg="#ECF6FF", bg="#0B1220", selectcolor="#05080F",
        activebackground="#0B1220", activeforeground="#00FF88", font=("Segoe UI", 9),
    ).pack(anchor="w")

    status_lbl = tk.Label(root, text="Pronto para concluir a instalação.", fg="#84A0BC", bg="#05080F", font=("Segoe UI", 9))
    status_lbl.pack(anchor="w", padx=18, pady=(4, 0))

    def _finish() -> None:
        chosen = mode_var.get()
        cmd_name = commander_var.get().strip()
        gkey = key_entry.get().strip()
        if gkey:
            cfg.save_secret("gemini_api_key", gkey)
        cfg.save_config({
            "ai_mode": chosen,
            "commander_name": cmd_name,
            "first_run_completed": bool(cmd_name),
            "setup_completed": True,
            "last_hardware_tier": rec["tier"],
        })
        if chosen in ("hybrid_light", "workstation_pro"):
            hw_auto.start_local_ai_install(chosen)
            status_lbl.config(text="Instalação de IA local iniciada em segundo plano...", fg="#00E5FF")
        if shortcut_var.get():
            desktop = _get_windows_desktop()
            lnk = desktop / "JARVIS Tactical Clean HUD.lnk"
            if getattr(sys, "frozen", False):
                ok_sc = _create_windows_shortcut(sys.executable, "", lnk, ico, str(Path(sys.executable).parent))
            else:
                bat = ROOT_DIR / "START_JARVIS_TACTICAL.bat"
                ok_sc = _create_windows_shortcut(str(bat), "", lnk, ico, str(ROOT_DIR))
            if ok_sc:
                status_lbl.config(text="Atalho criado na Área de Trabalho!", fg="#00FF88")
        if launch_var.get():
            subprocess.Popen(
                [sys.executable, str(ROOT_DIR / "app_launcher.py")],
                cwd=str(ROOT_DIR),
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
            )
        welcome_nm = f", {cmd_name}" if cmd_name else ""
        messagebox.showinfo("JARVIS Tactical Clean HUD", f"Configuração concluída com sucesso{welcome_nm}!\nAproveite seu assistente — base criada por MaxFabio Baére (MIT).")
        root.destroy()

    btns = tk.Frame(root, bg="#05080F", pady=12)
    btns.pack(fill="x", padx=16)
    tk.Button(btns, text="FECHAR", command=root.destroy, bg="#1E3148", fg="#ECF6FF", relief="flat", padx=18, pady=7, cursor="hand2").pack(side="left")
    tk.Button(btns, text="CONCLUIR E INICIAR", command=_finish, bg="#00FF88", fg="#05080F", font=("Segoe UI", 10, "bold"), relief="flat", padx=22, pady=7, cursor="hand2").pack(side="right")

    root.mainloop()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="JARVIS Tactical Clean HUD Setup Wizard")
    ap.add_argument("--check", action="store_true", help="Print hardware detection JSON without opening GUI")
    args = ap.parse_args()
    if args.check:
        hw = hw_auto.detect_hardware()
        print(json.dumps({"ok": True, "hardware": hw}, indent=2, ensure_ascii=False))
        return 0
    return _run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
