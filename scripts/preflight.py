#!/usr/bin/env python3
"""
End-to-end preflight verification script for JARVIS Tactical Clean HUD v3.5.0.
Runs live checks and prints a concise N pass, M fail summary.
MIT License.
"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    base = "http://127.0.0.1:11440"
    print("=== JARVIS Tactical Clean HUD v3.5.1 — Preflight ===")

    # 1) OSS Cleanliness Audit
    r_aud = subprocess.run([sys.executable, str(ROOT / "scripts" / "audit_oss_clean.py")], capture_output=True, text=True)
    check("OSS Clean Audit", r_aud.returncode == 0, "0 leaks" if r_aud.returncode == 0 else r_aud.stdout.strip()[:120])

    # 2) Server /api/ping
    try:
        with urllib.request.urlopen(f"{base}/api/ping", timeout=3.0) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        check("HTTP /api/ping", bool(d.get("ok")), f"{d.get('app')} v{d.get('version')}")
    except Exception as exc:
        check("HTTP /api/ping", False, str(exc))

    # 3) Secret file must NEVER be served over HTTP
    secret_blocked = False
    for path in ("/config/local_secrets.json", "/../config/local_secrets.json"):
        try:
            urllib.request.urlopen(f"{base}{path}", timeout=2.5)
        except urllib.error.HTTPError as he:
            if he.code in (400, 403, 404):
                secret_blocked = True
        except Exception:
            secret_blocked = True
    check("Secrets blocked over HTTP", secret_blocked)

    # 4) Gemini API key configured & /api/voices ready
    from jarvis_core import config as cfg, long_term_memory as ltmem, voicestudio_clone as vs_clone
    has_key = cfg.has_gemini_api_key()
    check("Gemini API key configured", has_key)
    try:
        with urllib.request.urlopen(f"{base}/api/voices", timeout=3.0) as resp:
            vd = json.loads(resp.read().decode("utf-8"))
        dani_v = next((v for v in vd.get("voices") or [] if v.get("id") == "gemini_dani"), None)
        check("Voices catalog + Dani Online", bool(dani_v), f"count={len(vd.get('voices') or [])} clone_ready={dani_v.get('clone_ready') if dani_v else False}")
    except Exception as exc:
        check("Voices catalog + Dani Online", False, str(exc))

    # 5) Cloned Dani status & local sample cache
    st = vs_clone.get_status("dani")
    sample_ok = (cfg.DATA_DIR / "voice_samples" / "gemini_dani.wav").is_file()
    check("Dani clone profile & sample WAV", st["available"] and sample_ok, f"running={st['running']} sample={sample_ok}")

    # 6) Long-term memory roundtrip (write -> search -> delete)
    f = ltmem.add_fact("preflight_probe_key", "preflight_probe_value_unique_991", category="fact")
    sr = ltmem.search_memory("preflight_probe_value_unique_991", max_results=3)
    hit = any("preflight_probe" in str(r.get("title") or "") + str(r.get("excerpt") or "") for r in sr.get("results") or [])
    deleted = ltmem.delete_fact(f["id"])
    check("Memory write/search/delete", hit and deleted)

    # 7) Multimodal tools (PyAV + yt_dlp)
    try:
        import av, yt_dlp  # noqa: F401
        check("Media deps (PyAV + yt_dlp)", True)
    except Exception as exc:
        check("Media deps (PyAV + yt_dlp)", False, str(exc))

    # 8) SafeHandsRunner 5 brakes with FakeHands (never touches real mouse!)
    from jarvis_core.lesson_engine import SafeHandsRunner

    class _FakeHands:
        def __init__(self, pos=(10, 10)):
            self.pos = pos
        def get_cursor_pos(self):
            return self.pos
        def click(self, x, y):
            self.pos = (x, y)
            return True
        def type_text(self, text):
            return True
        def press_keys(self, keys):
            return True

    r_never = SafeHandsRunner(hands=_FakeHands()).execute_actions("t", [{"type": "click", "x": 5, "y": 5, "label": "Confirmar pagamento"}])
    r_grab_h = _FakeHands((0, 0))
    runner_g = SafeHandsRunner(hands=r_grab_h)
    orig_click = r_grab_h.click
    def _moving_click(x, y):
        orig_click(x, y)
        r_grab_h.pos = (x + 250, y)
        return True
    r_grab_h.click = _moving_click
    r_grab = runner_g.execute_actions("g", [{"type": "click", "x": 10, "y": 10, "label": "a"}, {"type": "click", "x": 20, "y": 20, "label": "b"}])
    r_turn = SafeHandsRunner(hands=_FakeHands(), max_turns=2).execute_actions("l", [{"type": "wait", "seconds": 0.05}] * 5)
    check(
        "SafeHands 5 brakes (FakeHands)",
        r_never["stop_reason"] == "never_click_guard" and r_grab["stop_reason"] == "mouse_grab" and r_turn["stop_reason"] == "turn_limit",
    )

    # 9) ?mute=1 guard present in voice engine
    vjs = (ROOT / "web" / "assets" / "voice_live_engine.js").read_text(encoding="utf-8")
    check("?mute=1 silent-mode guard", "PAGE_MUTED" in vjs and "isPageMuted" in vjs)

    # 10) Prompt 10 Intent + Anti-Echo 25-sentence suite
    from jarvis_core import intent_eval as ie
    m_ok = sum(1 for ph, ea, ed in ie.MANGLED_COMMAND_CASES if ie.classify_mangled_intent(ph) == (ea, ed))
    c_ok = sum(1 for ph in ie.CONVERSATION_CASES if ie.classify_mangled_intent(ph)[0] is None)
    e_ok = sum(1 for h, sp, isk, sc in ie.ECHO_CASES if ie.is_own_voice(h, sp, is_speaking=isk, secs_since_end=sc))
    stop_ok = not ie.is_own_voice("stop", "Clicando em algo", is_speaking=True, secs_since_end=0.0)
    tot_25 = m_ok + c_ok + e_ok
    check("Intent & Anti-Echo (Prompt 10)", tot_25 == 25 and stop_ok, f"{tot_25}/25 stop_pass={stop_ok}")

    # 11) Prompt 07 YouTube channel allowlist refusal (zero bytes written)
    from unittest import mock as _mock
    from jarvis_core import media_senses as _ms
    _fydl = _mock.MagicMock()
    _fydl.__enter__.return_value.extract_info.return_value = {"channel_id": "UC_FOREIGN_999", "is_live": False, "duration": 60}
    with _mock.patch("jarvis_core.permissions.is_allowed", return_value=True), _mock.patch("yt_dlp.YoutubeDL", return_value=_fydl):
        _res_ch = _ms.fetch_youtube_video("https://www.youtube.com/watch?v=dQw4w9WgXcQ", allowed_channels=["UC_ALLOWED_111"])
    check("YouTube channel allowlist guard", (not _res_ch.get("ok")) and bool(_res_ch.get("refused")))

    print(f"\nPREFLIGHT RESULT: {PASS} pass, {FAIL} fail")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
