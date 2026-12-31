# Contributing to JARVIS // Tactical Clean HUD

Thank you for contributing to this **MIT Open-Core** desktop assistant!

## Quick Workflow
1. Fork the repository and create a feature branch from `main`.
2. Keep changes focused, original, and **MIT-compatible** (never copy code from non-commercial or proprietary repositories).
3. Never commit API keys, personal contacts, logs, local notes, custom voice recordings, or non-redistributable 3D avatars.

## Local Verification (required before opening a PR)

```powershell
# 1. Open-source & secret leak audit
python scripts/audit_oss_clean.py

# 2. JS syntax check (core modules)
node --check web/assets/i18n.js
node --check web/assets/warp_meshes.js
node --check web/assets/voice_live_engine.js
node --check web/assets/obsidian_graph3d.js
node --check web/assets/music_score_player.js
node --check web/assets/hud_sfx.js

# 3. Smoke & intent tests
python -m unittest tests.test_hud_smoke tests.test_intent_and_echo -v
```

## Localization Rule
All user-facing strings, prompts, plugin help texts, and drawer labels must work cleanly in **both Brazilian Portuguese (`pt-BR`) and English (`en`)**. Add static keys to `web/assets/i18n.js` and use `tr(pt, en)` in dynamic JavaScript templates.

## Security Reports
Please review [SECURITY.md](SECURITY.md) before reporting vulnerabilities. Never post real credentials in issues or PRs.
