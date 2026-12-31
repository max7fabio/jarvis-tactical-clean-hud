# Third-Party Notices

This project (`JARVIS // Tactical Clean HUD v3.5.1`) is original software licensed under the **MIT License**.
It contains **no** code from non-commercial (`CC BY-NC`) assistant repositories.

## Bundled Open-Source Assets
- **Three.js** (`web/assets/vendor/three/`) — **MIT License**, Copyright (c) 2010–2026 Three.js authors (https://threejs.org).

## Optional Runtime Dependencies (installed separately by the user)
- **Ollama** (https://ollama.com) — MIT License — optional local LLM runtime for machines with capable GPU/RAM.
- **Google Gemini API** — optional cloud LLM (supports free-tier API key from Google AI Studio).
- **edge-tts** — LGPL-3.0 (external pip package, NOT statically bundled in repo) — optional neural TTS voices. Offline fallback uses Windows built-in SAPI (`System.Speech`).
- **psutil** — BSD-3-Clause (optional) — enhanced CPU/RAM metrics.
- **qrcode** — BSD-3-Clause (optional) — crisp SVG QR code rendering for LAN Remote Access (with built-in dependency-free SVG fallback).
- **python-docx**, **openpyxl**, **python-pptx** — MIT License (optional) — Word, Excel, and PowerPoint document automation.
- **PyInstaller** — GPL-2.0-with-bootloader-exception (build-time tool only) — packages standalone Windows executable.
- **Inno Setup** — Inno Setup License (build-time tool only) — optional branded Windows installer.
- **CursorTouch/windows-mcp** (https://github.com/CursorTouch/windows-mcp) — **MIT License** — optional external MCP server (invoked via `uvx windows-mcp serve`, NOT bundled in repository) for native Windows UIA automation.
- **microsoft/playwright-mcp** (https://github.com/microsoft/playwright-mcp) — **Apache-2.0 License** — optional external MCP server (invoked via `npx -y @playwright/mcp@latest`, NOT bundled in repository) for deterministic browser automation via Accessibility Tree.
