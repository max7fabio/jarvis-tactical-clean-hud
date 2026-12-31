# Changelog

All notable changes to **JARVIS // Tactical Clean HUD** are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [3.5.1] - 2026-12-31

### Added
- **100% Bilingual Support (English & Brazilian Portuguese):** Full localization across the UI, all 9 collapsible drawers, right sidebar, topbar, chat bar, 3D Orbital/Neural graph overlay, Modern Center (4 tabs), Senses & Safe Lessons (3 tabs), 5-step Onboarding Wizard, Remote Access modal + login HTML, About modal, AI system prompts, Gemini Live WebSocket bridge, TTS cleanup/cache, all 23 built-in plugins + narrated help, voice catalog, Edge Neural fallbacks (`en-US-AndrewNeural` / `en-US-EmmaNeural` / `en-US-JennyNeural`), Windows SAPI culture matching, hardware recommendations, local model catalog, CAD software/workbench catalog, and Morning Brief.
- **Language Switch Restart Prompt:** Switching language from the top bar or Setup drawer opens a clean restart confirmation modal (`Restart Now / Later`) so all menus, plugin help texts, voices, and the AI brain reload cleanly.
- **About Modal (`© 2026–2027 MaxFabio Baére`):** Version, author, MIT Open-Core license viewer, active model chip, and one-click GitHub update check.
- **Crisp Remote Access QR Code & 1-Line PIN:** Bundled `qrcode` support plus a dependency-free SVG matrix fallback and single-line `XXXX · XXXX` PIN display.
- **Office Automation Dependencies:** Bundled `python-docx`, `openpyxl`, and `python-pptx` in the standalone installer build.
- **3D Graph Auto-Hint Banner:** Displays a dismissible bilingual hint with a one-click folder picker when viewing default `data/notes` in Orbital/Neural 3D mode.
- **Public Clean-Checkout CI & Audits:** Extended GitHub Actions CI workflow with private-asset tracking verification, full JS/inline-script syntax checks, `tests.test_hud_smoke`, and `tests.test_intent_and_echo`.

### Changed
- **Continuous Mic ON Default & Hard Voice Reply Mute:** Continuous hands-free microphone starts active on launch; the `🔊 / 🔇` toggle now strictly disables all spoken audio output and switches cleanly to text-only replies.
- **Streamlined Onboarding Wizard:** Automatically skips the Gemini API key input when a valid key is already saved (with masked key confirmation and a Change Key button), clarifies optional `"Jarvis"` Wake-Word, and highlights active avatar/layout choices.
- **Language Bootstrap Priority:** Resolves startup language in order `?lang=` query parameter → backend `config/config.json` → `localStorage` → `pt-BR`.
- **Morning Brief Visibility:** Clear emerald ON / muted OFF state on the Setup drawer toggle with inline generation status feedback.

### Fixed
- Order-independent synchronization between Obsidian Vault selection and the Three.js Orbital/Neural 3D graph renderer.
- Missing `/api/setup/gemini_key` alias returning 404 during wizard key validation.
- Duplicate lines in `jarvis_core/hardware_autonomy.py` (`get_selectable_local_models`).
- Complete English mapping for all 7 CAD software entries and 30 workbenches in `jarvis_core/cad_context.py`.
- Public distribution cleanly excludes all non-redistributable custom avatar/voice assets and local secrets.

## [3.5.0] - 2026-12-30

### Added
- Standalone Windows desktop packaging via PyInstaller and bilingual Inno Setup installer (`Setup_JarvisTacticalClean_v3.5.0.exe`).
- 5-step guided Onboarding Wizard, 3 HUD density modes (`Simple`, `Minimal`, `Full`), and Modern Center (Permissions, Voices, Notes & Reminders, Memory & Obsidian).
- Senses & Safe Lessons (Video timeline with audio, Raw Audio capture, Learn-by-Watching with 5 mandatory Safe Hands safety brakes).
- 12 built-in voices (8 Gemini Live online neural + 3 Edge Neural fallbacks + Windows SAPI offline) with optional local GPU or cloud custom voice cloning panel.
- Built-in MIT/public-domain interactive music score pack (`GP3/4/5` + local audio library streaming).
- 4-layer YouTube video click automation and real WASAPI system vs. browser volume separation.
- LAN Remote Access pairing server with expiring PIN and QR Code.
