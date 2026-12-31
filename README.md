# JARVIS // Tactical Clean HUD v3.5.1

**© 2026–2027 MaxFabio Baére** · **License:** [MIT (Open-Core)](LICENSE) · **Languages:** English & Português (BR)

A clean-room, open-core tactical desktop AI assistant for Windows. Runs effortlessly on lightweight PCs using the **free Google Gemini API** (0 MB VRAM) or scales up to local GPUs via **Ollama** and optional custom voice cloning.

---

## Download (Windows Installer)

Grab **`Setup_JarvisTacticalClean_v3.5.1.exe`** (~58.5 MB) from [GitHub Releases](https://github.com/max7fabio/jarvis-tactical-clean-hud/releases).

> **Note on Windows SmartScreen:** Because this is a free community MIT build without an annual code-signing certificate, Windows SmartScreen may show *"Windows protected your PC"* on first launch. Click **More info → Run anyway** only when downloading directly from the official GitHub Releases page and verify the SHA-256 checksum listed in the release notes.

---

## Key Features (v3.5.1)

| Module | Description |
|---|---|
| **100% Bilingual (EN / PT-BR)** | Full localization across UI, all 9 drawers, modals, AI system prompts, Gemini Live WS, TTS, all 23 built-in plugins + narrated help, CAD catalog, Remote Access HTML, and Morning Brief — with a restart prompt on language switch. |
| **10 Holographic Visuals · 9 Meshes · 5 Skins** | Voice-reactive procedural visuals (including Holographic Sphere and Neural Face), 9 warp-grid backgrounds, and 5 HUD color themes. |
| **12 Built-In Voices + Optional Cloning** | 8 ultra-fluid Gemini Live online voices, 3 Edge Neural fallbacks (`en-US` / `pt-BR`), and offline Windows SAPI — plus an optional custom voice panel (local GPU or cloud API key). |
| **Hardware Autonomy (Free Cloud or Local)** | Automatically detects GPU/VRAM/RAM; starts in free Gemini Cloud mode and keeps local Ollama AI locked until explicitly installed. |
| **Hands-Free Voice & Hard Mute** | Continuous microphone ON by default, strict `🔊 / 🔇` text-only mute toggle, optional `"Jarvis"` Wake-Word, pause buffer, and `isOwnVoice()` anti-echo. |
| **3 Density Modes & 5-Step Wizard** | Switch instantly between `Simple · Minimal · Full` and configure language, key, audio, visual, and permissions on first run (auto-skips saved Gemini key). |
| **3D Memory Graph (Orbital / Neural)** | Real Three.js WebGL interactive knowledge graph backed by local Markdown notes and multiple Obsidian vaults, with live auto-hint banner. |
| **Senses & Safe Hands** | Analyze videos with audio (clickable timeline), record raw unfiltered audio, and replay saved screen lessons with **5 safety brakes** (voice stop, mouse-grab `> 90 px`, turn/time caps, Never-Click guard, receipts). |
| **23 Plugins & Optional 3D/CAD** | YouTube 4-layer video click automation, WASAPI system vs. browser volume separation, Word/Excel/PowerPoint automation, reminders, web reader (anti-SSRF), and optional SolidCraft/CATIA/AutoCAD/CADCraft/Blender module. |
| **LAN Remote Access & Morning Brief** | Pair a phone on the same Wi-Fi via crisp SVG QR Code and expiring single-line `XXXX · XXXX` PIN, plus optional spoken Morning Brief on launch. |

---

## Quick Start (From Source)

```powershell
# Optional: install neural voice, native desktop window, Office, QR & media packages
pip install -r requirements.txt

# Launch HUD (native pywebview window or Edge --app fallback)
.\START_JARVIS_TACTICAL.bat
```

Useful flags:
- `--edge` — force Edge `--app` window instead of `pywebview`.
- `?mute=1` — silent mode for automated testing.
- `?lang=en` / `?lang=pt-BR` — force initial UI language.

---

## Verification & Open-Source Audit

```powershell
python scripts/audit_oss_clean.py
python -m unittest tests.test_hud_smoke tests.test_intent_and_echo -v
python scripts/preflight.py
```

## Build Standalone `.exe` & Installer

```powershell
powershell -ExecutionPolicy Bypass -File .\packaging\build_exe.ps1
```

## Security, Contributing & License
- **Privacy & Safety:** See [SECURITY.md](SECURITY.md). All API keys live exclusively in `config/local_secrets.json` (gitignored and blocked over HTTP).
- **Contributing:** See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).
- **Third-Party Notices:** See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **License:** [MIT License](LICENSE) — © 2026–2027 MaxFabio Baére.

---

### Resumo em Português (BR)
**JARVIS // Tactical Clean HUD v3.5.1** é um assistente pessoal desktop em licença **MIT (Open-Core)**, 100% bilíngue (**Português do Brasil e Inglês**). Baixe o instalador `Setup_JarvisTacticalClean_v3.5.1.exe` na aba *Releases*, informe sua chave gratuita do Google Gemini (0 MB de VRAM) ou instale IA local via Ollama conforme seu hardware. Todas as chaves ficam salvas somente localmente em `config/local_secrets.json`.
