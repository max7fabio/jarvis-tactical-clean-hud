# JARVIS // Tactical Clean HUD v3.5.1

**License:** MIT (Open-Core) · **Copyright:** © 2026–2027 MaxFabio Baére · **Languages:** English & Português (BR)

---

## Download / Download do Instalador

- **File:** `Setup_JarvisTacticalClean_v3.5.1.exe`
- **Size:** `61,288,211 bytes` (`58.45 MB`)
- **SHA-256:** `42FD143ABAC5BA4DC3C343ECECA60214B1E995926314237E42911E254004F27A`

Verify checksum in PowerShell:
```powershell
Get-FileHash .\Setup_JarvisTacticalClean_v3.5.1.exe -Algorithm SHA256
```

> **Windows SmartScreen:** Because this community MIT build is unsigned, SmartScreen may display *"Windows protected your PC"*. Click **More info → Run anyway** after verifying the SHA-256 hash above.

---

## Highlights (English)

- **100% Bilingual (English & PT-BR):** Complete localization of UI, all 9 drawers, right sidebar, topbar, chat bar, 3D Orbital/Neural graph overlay, Modern Center (4 tabs), Senses & Safe Lessons (3 tabs), 5-step Onboarding Wizard, About modal, Remote Access modal + login HTML, AI brain system prompts, Gemini Live WebSocket, TTS cleanup/cache, all 23 built-in plugins + narrated help, voice catalog, Edge Neural fallbacks (`en-US-AndrewNeural` / `en-US-EmmaNeural` / `en-US-JennyNeural`), Windows SAPI culture selection, hardware recommendations, local model catalog, CAD catalog (7 apps / 30 workbenches), and Morning Brief.
- **Language Switch Restart Prompt:** Changing language from the top bar or Setup drawer shows a clean **Restart Now / Later** modal so menus, plugin help, voices, and the AI brain reload cleanly.
- **Continuous Mic ON & Hard Voice Mute:** Continuous hands-free microphone starts active on launch; the `🔊 / 🔇` toggle completely silences spoken audio and switches cleanly to text-only mode.
- **Smarter Onboarding Wizard:** Auto-skips the Gemini API key step when a key is already configured (with masked indicator and Change Key button), clarifies optional `"Jarvis"` Wake-Word, and highlights active avatar/layout choices.
- **Crisp Remote Access QR Code & 1-Line PIN:** Bundled `qrcode` plus dependency-free SVG matrix fallback and single-line `XXXX · XXXX` PIN display.
- **Bundled Office Automation Deps:** Includes `python-docx`, `openpyxl`, and `python-pptx` in the standalone Windows installer.
- **Obsidian ↔ 3D Graph Sync & Auto-Hint:** Order-independent vault synchronization with a dismissible bilingual folder-picker hint on default `data/notes`.
- **Clean Public Package:** Zero non-redistributable custom avatar/voice files and zero bundled API keys or personal data.

---

## Destaques (Português BR)

- **100% Bilíngue (Português BR e Inglês):** Interface completa, 9 painéis laterais, modais, cérebro da IA, Gemini Live WS, TTS, 23 plugins + ajuda narrada, catálogo de vozes, catálogo CAD (7 softwares / 30 workbenches), Acesso Remoto e Resumo Matinal totalmente traduzidos.
- **Modal de Reinício ao Trocar Idioma:** Ao alternar entre PT-BR e EN na barra superior ou em Setup, o app oferece reiniciar a interface (**Reiniciar Agora / Depois**) para recarregar tudo no novo idioma.
- **Microfone Contínuo ON & Silenciador Real:** Microfone contínuo já inicia ligado por padrão; o botão `🔊 / 🔇` silencia completamente a saída de voz e alterna para respostas somente em texto.
- **Wizard Inteligente:** Pula automaticamente a etapa da chave Gemini quando já está salva (mostrando chave mascarada e botão Trocar Chave), destaca escolhas visuais e esclarece a Wake-Word opcional `"Jarvis"`.
- **QR Code SVG Nítido & PIN em 1 Linha:** Fallback SVG embutido + biblioteca `qrcode` e PIN `XXXX · XXXX` sem quebra de linha.
- **Office Completo & Grafo 3D Sincronizado:** `python-docx`, `openpyxl` e `python-pptx` empacotados no instalador, mais sincronização independente de ordem entre vaults Obsidian e o Grafo Orbital/Neural 3D com aviso automático.
- **Pacote Público Limpo:** Zero arquivos pessoais/customizados de avatar ou voz, zero chaves embutidas e `0` vazamentos na auditoria OSS.
