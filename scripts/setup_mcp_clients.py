"""
One-command portable MCP setup helper for JARVIS Tactical Clean HUD (MIT License).
Registers windows-mcp (CursorTouch, MIT) and @playwright/mcp (Microsoft, Apache-2.0)
non-destructively in JARVIS, Goose, and OpenCode without overwriting existing CAD MCPs.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jarvis_core import mcp_client  # noqa: E402


def main() -> int:
    res = mcp_client.register_external_mcp_clients(
        include_goose=True,
        include_opencode=True,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
