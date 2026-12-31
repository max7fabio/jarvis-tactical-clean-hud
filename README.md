# JARVIS // Tactical Clean HUD v3.5.1

[![CI](https://github.com/max7fabio/jarvis-tactical-clean-hud/actions/workflows/ci.yml/badge.svg)](https://github.com/max7fabio/jarvis-tactical-clean-hud/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/max7fabio/jarvis-tactical-clean-hud?color=00E5FF)](https://github.com/max7fabio/jarvis-tactical-clean-hud/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-00FF88.svg)](LICENSE)

**© 2026–2027 MaxFabio Baére** · **License:** [MIT (Open-Core)](LICENSE) · **Languages:** English & Português (BR)

A clean-room, open-core tactical desktop AI assistant for Windows. Runs effortlessly on lightweight PCs using the **free Google Gemini API** (0 MB VRAM) or scales up to local GPUs via **Ollama** and optional custom voice cloning.

---

## Screenshots / Prévia do HUD

<p align="center">
  <img src="https://github.com/user-attachments/assets/7008729f-ede9-4804-9f22-09988cc36278" alt="JARVIS Tactical Clean HUD v3.5.1 — Main Interface" width="100%" />
</p>

<table>
  <tr>
    <td width="50%"><img src="https://github.com/user-attachments/assets/258fc791-7972-4203-9228-3f12f5aaec8f" alt="JARVIS Tactical Clean HUD — View 2" width="100%" /></td>
    <td width="50%"><img src="https://github.com/user-attachments/assets/1f46bb37-fd65-429c-900b-90561a327ad6" alt="JARVIS Tactical Clean HUD — View 3" width="100%" /></td>
  </tr>
</table>

<details>
  <summary><strong>📸 View all 9 panels, drawers &amp; modal previews / Ver todos os painéis e menus</strong></summary>
  <br />
  <table>
    <tr>
      <td align="center"><img src="https://github.com/user-attachments/assets/a69f7c51-cd6a-4dcb-aa55-7f2265fe3ef2" alt="Side Drawer 1" height="360" /></td>
      <td align="center"><img src="https://github.com/user-attachments/assets/19cff2b5-52fa-4000-b0d8-f7edbac2ed2d" alt="Side Drawer 2" height="360" /></td>
      <td align="center"><img src="https://github.com/user-attachments/assets/ec4451ea-eb35-4635-9f4d-b9562d955db8" alt="Side Drawer 3" height="360" /></td>
      <td align="center"><img src="https://github.com/user-attachments/assets/dbe31184-b4ba-4f0e-a3dc-66a102d4e1c5" alt="Side Drawer 4" height="360" /></td>
      <td align="center"><img src="https://github.com/user-attachments/assets/8362a9ad-47dc-471d-b854-0c1aa5514fd9" alt="Side Drawer 5" height="360" /></td>
    </tr>
  </table>
  <table>
    <tr>
      <td align="center"><img src="https://github.com/user-attachments/assets/d32fad82-c426-4b60-b81a-26d4c194606b" alt="Modal Preview" height="220" /></td>
      <td align="center"><img src="https://github.com/user-attachments/assets/d17767ab-0e30-4d0c-b86f-3152e10fd251" alt="UI Detail 1" height="160" /></td>
      <td align="center"><img src="https://github.com/user-attachments/assets/23888df3-b2bb-42ce-bd2b-fbf6ab005fc1" alt="UI Detail 2" height="220" /></td>
      <td align="center"><img src="https://github.com/user-attachments/assets/67a3c954-8eda-4e62-9080-da13984f2b13" alt="UI Detail 3" height="220" /></td>
    </tr>
  </table>
</details>

### 3D CAD & Engineering Showcase (SolidCraft · Aerospace & Furniture)

> *Illustrative showcase models generated via **Antigravity / OpenCode** connected to **JARVIS** + SolidCraft. / Modelos meramente ilustrativos gerados via **Antigravity / OpenCode** conectado ao **JARVIS** + SolidCraft.*

<p align="center">
  <img src="docs/images/cad/solidcraft_dining_table_set.jpg" alt="SolidCraft 3D CAD — Square Glass Dining Table &amp; Chairs Assembly" width="100%" />
</p>

<table>
  <tr>
    <td align="center" width="33%"><img src="docs/images/cad/galley_fuselage_curve.jpg" alt="Aircraft Galley CAD — Fuselage-Contoured Honeycomb Assembly" width="100%" /></td>
    <td align="center" width="33%"><img src="docs/images/cad/galley_open_trolley.jpg" alt="Aircraft Galley CAD — Open Honeycomb Door &amp; Trolley Bay" width="100%" /></td>
    <td align="center" width="33%"><img src="docs/images/cad/galley_nomex_render.jpg" alt="Aircraft Galley CAD — Nomex Honeycomb Render &amp; Latches" width="100%" /></td>
  </tr>
</table>

---

## Download (Windows Installer)

Grab **`Setup_JarvisTacticalClean_v3.5.1.exe`** (~58.5 MB) from [GitHub Releases](https://github.com/max7fabio/jarvis-tactical-clean-hud/releases).

> **Note on Windows SmartScreen:** Because this is a free community MIT build without an annual code-signing certificate, Windows SmartScreen may show *"Windows protected your PC"* on first launch. Click **More info → Run anyway** only when downloading directly from the official GitHub Releases page and verify the SHA-256 checksum listed in the release notes.

> **Note on 3D CAD Automation (Antigravity / OpenCode):** Complex 3D CAD drawing and modeling workflows (such as the SolidCraft dining table and aircraft galley models shown above) require **Antigravity** or **OpenCode** connected to **JARVIS** alongside your installed CAD software (SolidCraft, CATIA V5, AutoCAD, CADCraft, or Blender). All 3D CAD showcase drawings — including the aircraft galley assemblies — are **strictly illustrative / conceptual demonstrations** and not certified manufacturing blueprints.
>
> **Nota sobre Automação 3D CAD (Antigravity / OpenCode):** Os fluxos de desenho e modelagem 3D CAD complexos (como a mesa no SolidCraft e os *galleys* aeronáuticos exibidos acima) precisam do **Antigravity** ou **OpenCode** conectado ao **JARVIS**, além do software CAD instalado. Os desenhos exibidos — incluindo o *galley* aeronáutico — são **meramente ilustrativos**, feitos para demonstrar o fluxo de automação assistida por IA.

---

## Key Features (v3.5.1)

| Module | Description |
|---|---|
| **100% Bilingual (EN / PT-BR)** | Full localization across UI, all 9 drawers, modals, AI system prompts, Gemini Live WS, TTS, all 23 built-in plugins + narrated help, CAD catalog, Remote Access HTML, and Morning Brief — with a restart prompt on language switch. |
| **Obsidian Vaults & 3D Memory Graph** | Native multi-vault **Obsidian** integration (`.md` notes, `[[wikilinks]]`, `#tags`), deep **Gemini / ChatGPT** export import (Google Takeout, `conversations-*.json`, `.md`/`.txt`/`.html`), and a real Three.js WebGL **Orbital / Neural** 3D knowledge graph with camera fly-to, one-click vault folder picker, and live auto-hint banner. |
| **10 Holographic Visuals · 9 Meshes · 5 Skins** | Voice-reactive procedural visuals (including Holographic Sphere and Neural Face), 9 warp-grid backgrounds, and 5 HUD color themes. |
| **12 Built-In Voices + Optional Cloning** | 8 ultra-fluid Gemini Live online voices, 3 Edge Neural fallbacks (`en-US` / `pt-BR`), and offline Windows SAPI — plus an optional custom voice panel (local GPU or cloud API key). |
| **Hardware Autonomy (Free Cloud or Local)** | Automatically detects GPU/VRAM/RAM; starts in free Gemini Cloud mode and keeps local Ollama AI locked until explicitly installed. |
| **Hands-Free Voice & Hard Mute** | Continuous microphone ON by default, strict `🔊 / 🔇` text-only mute toggle, optional `"Jarvis"` Wake-Word, pause buffer, and `isOwnVoice()` anti-echo. |
| **3 Density Modes & 5-Step Wizard** | Switch instantly between `Simple · Minimal · Full` and configure language, key, audio, visual, and permissions on first run (auto-skips saved Gemini key). |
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
**JARVIS // Tactical Clean HUD v3.5.1** é um assistente pessoal desktop em licença **MIT (Open-Core)**, 100% bilíngue (**Português do Brasil e Inglês**), com integração nativa a múltiplos vaults do **Obsidian** (`.md`, `[[wikilinks]]`, `#tags`), importação de históricos **Gemini / ChatGPT** e **Grafo 3D Orbital / Neural** em WebGL. Baixe o instalador `Setup_JarvisTacticalClean_v3.5.1.exe` na aba *Releases*, informe sua chave gratuita do Google Gemini (0 MB de VRAM) ou instale IA local via Ollama conforme seu hardware. Todas as chaves ficam salvas somente localmente em `config/local_secrets.json`. Os fluxos de desenho e automação 3D CAD exigem **Antigravity** ou **OpenCode** conectado ao **JARVIS** (além do software CAD instalado), e os desenhos exibidos na vitrine — incluindo o *galley* aeronáutico — são meramente ilustrativos.
