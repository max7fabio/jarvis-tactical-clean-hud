# Security Policy — JARVIS Tactical Clean HUD

## Local-First Credentials
- API keys (Gemini, optional cloud voice cloning) live **strictly** in `config/local_secrets.json` (excluded via `.gitignore` and never served over HTTP).
- Never paste real API keys into chat windows, screenshots, or Git commits.

## Automation Safety Brakes
- **Explicit Permissions:** System actions (apps, internet, files, screen, email, WhatsApp) are gated by `config/permissions.json`.
- **Safe Hands ("Mãos Seguras"):** Replay lessons stop immediately on:
  1. Voice/UI stop signal;
  2. Unexpected human mouse movement (`> 90 px`);
  3. Turn cap (`60`) and time cap (`480 s`);
  4. **Never-Click Guard** (`Send`, `Enviar`, `Pay`, `Pagar`, `Buy`, `Comprar`, `Delete`, `Apagar`, `Confirm`, `Confirmar`, `Approve`, `Transfer`, `Sign`).
- **Anti-SSRF:** Web reading blocks private/loopback/metadata IP ranges.
- **Personal Media & Local State Excluded:** `avatar/`, `web/assets/avatars/dani_*`, `data/voice_clone/`, `data/media/`, `data/lessons/`, `data/voice_samples/`, `config/local_secrets.json`, `config/contacts.json`, `config/clipboard_history.json`, `config/notes_reminders.json`, and `config/mcp_servers.json` are ignored by `.gitignore`.

## Pre-Release Verification
Before publishing any release, run:
```powershell
python scripts/audit_oss_clean.py
python -m unittest tests.test_hud_smoke -v
python scripts/preflight.py
```
