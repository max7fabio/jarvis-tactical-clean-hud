"""
Open-Source Cleanliness & Anti-Leak Audit Script
Verifies zero restricted upstream references, zero trademark leaks, and zero API key leaks
before pushing JARVIS Tactical Clean HUD to GitHub or packaging installers.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS = {"__pycache__", ".git", ".build_venv", "build", "dist", "vendor", "data", "logs", "browser_profile", ".playwright-mcp", "Memoria Gemini", "avatar", "projects"}
SKIP_FILES = {"audit_oss_clean.py", "THIRD_PARTY_NOTICES.md", "local_secrets.json", "config.json", "clipboard_history.json", "notes_reminders.json", "contacts.json", "bookmarks.json"}
TEXT_EXTS = {".py", ".js", ".css", ".html", ".json", ".md", ".txt", ".ps1", ".bat", ".iss", ".spec", ".yaml", ".yml"}

RULES: list[tuple[str, re.Pattern[str]]] = [
    ("Restricted author name", re.compile(r"\bFatihMakes\b", re.I)),
    ("Non-commercial license tag", re.compile(r"CC[\s\-]BY[\s\-]NC", re.I)),
    ("Legacy Mark-LVI path/name", re.compile(r"Mark[\-\s]?LVI", re.I)),
    ("Legacy trademark DOOM AI", re.compile(r"MAXFABIO\s+DOOM\s+AI|DOOM\s+HUD", re.I)),
    ("Possible Gemini API key leak", re.compile(r"AIzaSy[0-9A-Za-z_\-]{25,}")),
    ("Possible OpenAI/Bearer key leak", re.compile(r"\bsk\-[0-9A-Za-z]{24,}")),
]


def main() -> int:
    issues: list[str] = []
    scanned = 0
    for fp in sorted(ROOT.rglob("*")):
        if not fp.is_file():
            continue
        if any(part in SKIP_DIRS for part in fp.parts):
            continue
        if fp.name in SKIP_FILES:
            continue
        if fp.suffix.lower() not in TEXT_EXTS:
            continue
        scanned += 1
        try:
            txt = fp.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        rel = fp.relative_to(ROOT)
        for label, rx in RULES:
            m = rx.search(txt)
            if m:
                line_no = txt.count("\n", 0, m.start()) + 1
                issues.append(f"[{label}] {rel}:{line_no} -> {m.group(0)[:60]}")

    print(f"Scanned {scanned} source/asset files in {ROOT.name}")
    if issues:
        print(f"AUDIT FAILED ({len(issues)} issue(s)):")
        for it in issues[:40]:
            print("  -", it)
        return 1
    print("AUDIT PASSED: 0 license, trademark, or secret leaks found!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
