"""Smoke tests for JARVIS Tactical Clean HUD v3.4.0."""
from __future__ import annotations

import base64
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server as hud_server  # noqa: E402
from jarvis_core import browser_control as bctrl  # noqa: E402
from jarvis_core import builtin_music_pack as bpack  # noqa: E402
from jarvis_core import central_executor as cexec  # noqa: E402
from jarvis_core import config as cfg  # noqa: E402
from jarvis_core import gemini_live_bridge as glive  # noqa: E402
from jarvis_core import gp_music_engine as gmusic  # noqa: E402
from jarvis_core import hardware_autonomy as hw_auto  # noqa: E402
from jarvis_core import permissions as perms_mod  # noqa: E402
from jarvis_core import plugin_runtime as prun  # noqa: E402
from jarvis_core import runtime_log as rlog  # noqa: E402
from jarvis_core import voice_engine as v_eng  # noqa: E402
from jarvis_plugins import browser_bookmarks as bm_mod  # noqa: E402
from jarvis_plugins import clipboard_tools as clip_mod  # noqa: E402
from jarvis_plugins import contacts_book as cbook_mod  # noqa: E402
from jarvis_plugins import desktop_automation as dauto_mod  # noqa: E402
from jarvis_plugins import document_search as doc_mod  # noqa: E402
from jarvis_plugins import file_organizer as forg_mod  # noqa: E402
from jarvis_plugins import music_control as music_mod  # noqa: E402
from jarvis_plugins import network_tools as net_mod  # noqa: E402
from jarvis_plugins import office_automation as office_mod  # noqa: E402
from jarvis_plugins import pomodoro_focus as pom_mod  # noqa: E402
from jarvis_plugins import reminders_notes as rn_mod  # noqa: E402
from jarvis_plugins import whatsapp_assistant as wa_mod  # noqa: E402
from jarvis_plugins import youtube_controller as yt_mod  # noqa: E402


class HudSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), hud_server.TacticalHandler)
        cls.port = cls.httpd.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get(self, path: str, timeout: float = 15.0) -> tuple[int, dict, bytes]:
        with urllib.request.urlopen(f"{self.base}{path}", timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def _post_json(self, path: str, payload: dict, timeout: float = 35.0) -> tuple[int, dict, bytes]:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as he:
            return he.code, dict(he.headers), he.read()

    def test_index_html_and_no_tdz_order_bug(self) -> None:
        status, _hdrs, raw = self._get("/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        for dom_id in (
            "warp-grid-canvas",
            "avatar-canvas",
            "avatar-quick-select",
            "mesh-quick-select",
            "voice-quick-select",
            "btn-mode-cloud",
            "btn-mode-local",
            "left-drawer",
            "drawer-title",
            "drawer-body",
            "memory-graph-overlay",
            "graph-node-tip",
        ):
            self.assertIn(f'id="{dom_id}"', html)
        # Ensure warp mesh uses { getState: ... } signature
        self.assertIn("getState:", html)
        # Ensure top-level const declarations precede bootstrap() and no premature populateAvatars()
        scripts = re.findall(r"<script>([\s\S]*?)</script>", html)
        self.assertGreaterEqual(len(scripts), 2)
        main_js = scripts[1]
        self.assertNotIn("\n    populateAvatars();\n", main_js)
        self.assertLess(main_js.index("const mgOverlay ="), main_js.index("function populateAvatars()"))
        self.assertLess(main_js.index("const FALLBACK_VOICES ="), main_js.index("function buildVoiceOptionsHtml()"))
        self.assertIn("bootstrap();", main_js)

    def test_core_get_endpoints(self) -> None:
        s, _, raw = self._get("/api/ping")
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(raw)["ok"])

        s, _, raw = self._get("/api/status")
        self.assertEqual(s, 200)
        st = json.loads(raw)
        self.assertTrue(st["ok"])
        self.assertIn("local_ai_ready", st)
        self.assertIn("effective_ai_mode", st)
        self.assertIs(cfg.DEFAULT_CONFIG["mic_continuous"], True)

        s, _, raw = self._get("/api/voices")
        self.assertEqual(s, 200)
        vd = json.loads(raw)
        self.assertTrue(vd["ok"])
        self.assertIn("local_ai_ready", vd)
        self.assertIn("ai_mode", vd)
        self.assertEqual(len(vd["voices"]), 13)
        self.assertEqual(sum(1 for v in vd["voices"] if v["group"] == "online_gemini"), 9)
        self.assertEqual(sum(1 for v in vd["voices"] if v["group"] != "online_gemini"), 4)

        s, _, raw = self._get("/api/plugins")
        self.assertEqual(s, 200)
        pd = json.loads(raw)
        self.assertTrue(pd["ok"])
        self.assertEqual(len(pd["plugins"]), 23)
        pnames = {p["name"] for p in pd["plugins"]}
        for expected_p in (
            "contacts_book",
            "desktop_automation",
            "desktop_and_browser_control",
            "whatsapp_assistant",
            "youtube_controller",
            "music_control",
            "clipboard_tools",
            "pomodoro_focus",
            "browser_bookmarks",
            "file_organizer",
            "network_tools",
            "document_search",
            "office_automation",
        ):
            self.assertIn(expected_p, pnames)
        for p in pd["plugins"]:
            self.assertNotEqual(p.get("tier"), "error", msg=f"Plugin load error: {p}")
            self.assertTrue(str(p.get("help_speech") or "").strip(), msg=f"Missing help_speech: {p['name']}")

        s, _, raw = self._get("/api/software/catalog")
        self.assertEqual(s, 200)
        sc = json.loads(raw)
        self.assertTrue(sc.get("softwares"))

        s, _, raw = self._get("/api/memory/graph")
        self.assertEqual(s, 200)
        mg = json.loads(raw)
        self.assertTrue(mg["ok"])
        self.assertGreater(len(mg["nodes"]), 0)
        self.assertGreater(len(mg["links"]), 0)

    def test_local_mode_rejected_when_not_ready(self) -> None:
        with mock.patch.object(hud_server.hw_auto, "is_local_ai_ready", return_value=False):
            status, _hdrs, raw = self._post_json("/api/setup/prefs", {"ai_mode": "local"})
        self.assertEqual(status, 400)
        data = json.loads(raw)
        self.assertFalse(data["ok"])

    def test_clean_text_for_speech_strips_markdown(self) -> None:
        cleaned = v_eng.clean_text_for_speech("## **Título**\n- Item `code` com *ênfase*!")
        for forbidden in ("*", "#", "`"):
            self.assertNotIn(forbidden, cleaned)
        self.assertIn("Título", cleaned)

    def test_voice_mode_separation_guards(self) -> None:
        # Local mode forces Gemini voice to local Edge/SAPI
        with mock.patch.object(v_eng, "_edge_tts_synth", return_value=b"ID3LOCAL") as m_edge, \
             mock.patch.object(v_eng, "_gemini_tts_wav", return_value=(b"RIFFGEM", "ok:mock")) as m_gem:
            audio, _mime, used, fb, reason = v_eng.synthesize_with_info("Olá teste", "gemini_charon", ai_mode="local")
            self.assertEqual(audio, b"ID3LOCAL")
            self.assertTrue(fb)
            self.assertEqual(reason, "forced_local_mode")
            self.assertIn("Antonio", used)
            m_edge.assert_called_once()
            m_gem.assert_not_called()

        # Online mode forces local voice to Gemini when key is configured
        with mock.patch.object(v_eng.cfg, "has_gemini_api_key", return_value=True), \
             mock.patch.object(v_eng, "_edge_tts_synth", return_value=b"ID3LOCAL") as m_edge, \
             mock.patch.object(v_eng, "_gemini_tts_wav", return_value=(b"RIFFGEM", "ok:mock")) as m_gem:
            audio, mime, used, fb, reason = v_eng.synthesize_with_info("Olá teste", "edge_antonio", ai_mode="cloud_free")
            self.assertEqual(audio, b"RIFFGEM")
            self.assertEqual(mime, "audio/wav")
            self.assertEqual(used, "Gemini Charon")
            self.assertFalse(fb)
            self.assertEqual(reason, "ok:mock")
            m_gem.assert_called_once()
            m_edge.assert_not_called()

    @unittest.skipUnless(cfg.has_gemini_api_key(), "Gemini API key not configured")
    def test_live_gemini_chat_and_tts(self) -> None:
        s, _hdrs, raw = self._post_json(
            "/api/chat",
            {"mode": "tactical", "ai_mode": "cloud_free", "messages": [{"role": "user", "content": "Responda apenas: OK ONLINE"}]},
            timeout=45.0,
        )
        self.assertEqual(s, 200)
        lines = [json.loads(ln) for ln in raw.decode("utf-8").splitlines() if ln.strip()]
        routing = next((x["routing"] for x in lines if "routing" in x), {})
        reply = "".join((x.get("message") or {}).get("content", "") for x in lines)
        self.assertEqual(routing.get("tier"), "cloud", msg=f"Unexpected routing={routing} reply={reply}")
        self.assertTrue(reply.strip())

        s, hdrs, audio = self._post_json(
            "/api/tts",
            {"text": "Teste rápido de voz online.", "voice": "gemini_charon", "ai_mode": "cloud_free"},
            timeout=45.0,
        )
        self.assertEqual(s, 200)
        self.assertEqual(hdrs.get("Content-Type"), "audio/wav")
        self.assertEqual(hdrs.get("X-Voice-Used"), "Gemini Charon")
        self.assertEqual(hdrs.get("X-Voice-Fallback"), "0")
        self.assertGreater(len(audio), 1000)

    def test_gemini_live_ws_protocol_helpers(self) -> None:
        # RFC 6455 Section 1.3 canonical test vector
        self.assertEqual(
            glive.compute_ws_accept("dGhlIHNhbXBsZSBub25jZQ=="),
            "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=",
        )
        # Masking round-trip (including empty payload)
        self.assertEqual(glive.xor_mask(b"", b"1234"), b"")
        sample = b"hello jarvis live!"
        mask = b"\x37\xfa\x21\x3d"
        self.assertEqual(glive.xor_mask(glive.xor_mask(sample, mask), mask), sample)

        # Short, medium (>125), large (>65535), masked, and fragmented + inline Ping->Pong
        s_a, s_b = socket.socketpair()
        try:
            s_a.settimeout(3.0)
            s_b.settimeout(3.0)
            for payload in (b"short", b"m" * 400, b"L" * 70000):
                s_a.sendall(glive.encode_ws_frame(0x1, payload, masked=True))
                op, got = glive.recv_ws_message(s_b, pong_masked=False)
                self.assertEqual(op, 0x1)
                self.assertEqual(got, payload)

            # Fragmented text message with an interleaved Ping frame
            s_a.sendall(bytes([0x01, 0x03]) + b"ola")
            s_a.sendall(glive.encode_ws_frame(0x9, b"ping1", masked=False))
            s_a.sendall(bytes([0x80, 0x06]) + b" mundo")
            op, got = glive.recv_ws_message(s_b, pong_masked=False)
            self.assertEqual(op, 0x1)
            self.assertEqual(got, b"ola mundo")
            # Confirm Pong frame (0xA) was emitted automatically back to s_a
            # (read raw frame directly since recv_ws_message intentionally skips Pong)
            pong_hdr = s_a.recv(2)
            self.assertEqual(pong_hdr[0] & 0x0F, 0xA)
            pong_len = pong_hdr[1] & 0x7F
            pong_pl = s_a.recv(pong_len)
            self.assertEqual(pong_pl, b"ping1")
        finally:
            s_a.close()
            s_b.close()

    def test_voice_gender_preserving_guards_and_command(self) -> None:
        v_eng.clear_tts_cache()
        with mock.patch.object(v_eng, "_edge_tts_synth", return_value=b"ID3F") as m_edge, \
             mock.patch.object(v_eng, "_gemini_tts_wav", return_value=(b"RIFFF", "ok:mock")) as m_gem:
            audio, _mime, used, fb, reason = v_eng.synthesize_with_info("Teste feminino", "gemini_aoede", ai_mode="local")
            self.assertEqual(audio, b"ID3F")
            self.assertTrue(fb)
            self.assertEqual(reason, "forced_local_mode")
            self.assertIn("Thalita", used)
            m_edge.assert_called_once()
            m_gem.assert_not_called()

        with mock.patch.object(v_eng.cfg, "has_gemini_api_key", return_value=True), \
             mock.patch.object(v_eng, "_edge_tts_synth", return_value=b"ID3F") as m_edge, \
             mock.patch.object(v_eng, "_gemini_tts_wav", return_value=(b"RIFFF", "ok:mock")) as m_gem:
            audio, mime, used, fb, reason = v_eng.synthesize_with_info("Teste feminino online", "edge_thalita", ai_mode="cloud_free")
            self.assertEqual(audio, b"RIFFF")
            self.assertEqual(mime, "audio/wav")
            self.assertEqual(used, "Gemini Aoede")
            self.assertFalse(fb)
            self.assertEqual(reason, "ok:mock")
            m_gem.assert_called_once()
            m_edge.assert_not_called()

        # Direct voice-switch command through /api/chat without mutating real config.json
        with mock.patch.object(hud_server.cfg, "save_config", return_value={}) as m_save:
            s, _hdrs, raw = self._post_json(
                "/api/chat",
                {"mode": "tactical", "ai_mode": "cloud_free", "messages": [{"role": "user", "content": "voz aoede"}]},
            )
            self.assertEqual(s, 200)
            lines = [json.loads(ln) for ln in raw.decode("utf-8").splitlines() if ln.strip()]
            routing = next((x["routing"] for x in lines if "routing" in x), {})
            self.assertEqual(routing.get("set_voice"), "gemini_aoede")
            m_save.assert_called_once_with({"voice_engine": "gemini_aoede"})

    def test_ollama_status_fast_when_closed(self) -> None:
        t0 = time.monotonic()
        st = hw_auto._ollama_status("http://127.0.0.1:19999")
        elapsed = time.monotonic() - t0
        self.assertFalse(st["running"])
        self.assertLess(elapsed, 0.5)

    def test_voice_live_engine_js_and_index_wiring(self) -> None:
        s_js, _, raw_js = self._get("/assets/voice_live_engine.js")
        self.assertEqual(s_js, 200)
        js = raw_js.decode("utf-8")
        for token in ("AnalyserNode", "createAnalyser", "stopAllSpeech", "/api/live", "workletLoaded"):
            self.assertIn(token, js)

        s_html, _, raw_html = self._get("/")
        self.assertEqual(s_html, 200)
        html = raw_html.decode("utf-8")
        for token in (
            "/assets/voice_live_engine.js",
            "applyVoiceSelection",
            "onAvatarStageClick",
            "voice-vu-bars",
            "voice-stage-hint",
            "voice-state-pill",
            '"Escape"',
            "central-moderna-modal",
            "openCentralModal",
            "saveCentralPermissions",
            "cm-perm-arquivos",
            "cm-voices-grid",
            "cm-notes-list",
            "btn-voice-test-quick",
        ):
            self.assertIn(token, html)

    def test_central_permissions_api_and_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf):
                s, _, raw = self._get("/api/central/permissions")
                self.assertEqual(s, 200)
                data = json.loads(raw)
                self.assertTrue(data["ok"])
                self.assertTrue(data["immutable_protection"])
                for k in ("arquivos", "apps", "internet", "dia_a_dia", "tela", "outros_drives", "email"):
                    self.assertIn(k, data["permissions"])

                # Persist valid updates + reject invalid enum safely back to default
                s, _, raw = self._post_json(
                    "/api/central/permissions",
                    {"permissions": {"arquivos": "ler", "internet": False, "apps": False, "email": True}},
                )
                self.assertEqual(s, 200)
                saved = json.loads(raw)["permissions"]
                self.assertEqual(saved["arquivos"], "ler")
                self.assertFalse(saved["internet"])
                self.assertFalse(saved["apps"])
                self.assertTrue(saved["email"])

                self.assertEqual(perms_mod.sanitize_permissions({"arquivos": "invalid"})["arquivos"], "ler_gravar")

                # Verify runtime enforcement on web & apps shortcuts
                with mock.patch.object(hud_server.webbrowser, "open") as m_web:
                    s, _, raw = self._post_json(
                        "/api/chat",
                        {"mode": "tactical", "messages": [{"role": "user", "content": "abre o youtube"}]},
                    )
                    self.assertEqual(s, 200)
                    self.assertIn("PERMISSÃO BLOQUEADA", raw.decode("utf-8"))
                    m_web.assert_not_called()

                with mock.patch.object(hud_server.subprocess, "Popen") as m_pop:
                    s, _, raw = self._post_json(
                        "/api/chat",
                        {"mode": "tactical", "messages": [{"role": "user", "content": "abre a calculadora"}]},
                    )
                    self.assertEqual(s, 200)
                    self.assertIn("PERMISSÃO BLOQUEADA", raw.decode("utf-8"))
                    m_pop.assert_not_called()

                # Verify runtime enforcement on file write (/api/memory/note)
                s, _, raw = self._post_json("/api/memory/note", {"title": "Teste", "content": "Bloqueado"})
                self.assertEqual(s, 403)
                self.assertFalse(json.loads(raw)["ok"])

    def test_central_notes_and_reminders_api(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_store = Path(td) / "notes_reminders.json"
            fake_legacy = Path(td) / "legacy_notes_reminders.json"
            fake_pf = Path(td) / "permissions.json"
            with mock.patch.object(rn_mod, "STORE_PATH", fake_store), \
                 mock.patch.object(rn_mod, "LEGACY_STORE_PATH", fake_legacy), \
                 mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf):
                # Add note -> read -> delete
                s, _, raw = self._post_json("/api/central/notes", {"action": "add_note", "text": "Comprar sensor"})
                self.assertEqual(s, 200)
                notes = json.loads(raw)["notes"]
                self.assertEqual(len(notes), 1)
                nid = notes[0]["id"]

                s, _, raw = self._get("/api/central/notes")
                self.assertEqual(s, 200)
                self.assertEqual(json.loads(raw)["notes"][0]["text"], "Comprar sensor")

                s, _, raw = self._post_json("/api/central/notes", {"action": "delete_note", "item_id": nid})
                self.assertEqual(s, 200)
                self.assertEqual(len(json.loads(raw)["notes"]), 0)

                # Add reminder -> cancel
                s, _, raw = self._post_json("/api/central/notes", {"action": "add_reminder", "text": "Reunião", "minutes": 15})
                self.assertEqual(s, 200)
                rems = json.loads(raw)["reminders"]
                self.assertEqual(len(rems), 1)
                rid = rems[0]["id"]

                s, _, raw = self._post_json("/api/central/notes", {"action": "cancel_reminder", "item_id": rid})
                self.assertEqual(s, 200)
                self.assertEqual(len(json.loads(raw)["reminders"]), 0)

                # Block note creation when dia_a_dia permission is off
                perms_mod.save_permissions({"dia_a_dia": False})
                s, _, raw = self._post_json("/api/central/notes", {"action": "add_note", "text": "Negado"})
                self.assertEqual(s, 403)
                self.assertFalse(json.loads(raw)["ok"])

    def test_central_executor_all_categories_and_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            fake_data = Path(td) / "data"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                 mock.patch.object(cexec.cfg, "DATA_DIR", fake_data):
                # 1) YouTube natural PT-BR phrasing: plain search does NOT block on DDG; explicit analysis DOES
                perms_mod.save_permissions({"internet": True, "apps": True, "email": False, "tela": False, "outros_drives": True, "arquivos": "ler_gravar"})
                with mock.patch.object(cexec, "_open_url_foreground", return_value={"ok": True, "reused_tab": True}) as m_open, \
                     mock.patch.object(cexec, "_ddg_search", return_value=[{"title": "IA 2026", "url": "https://example.com", "body": "Resumo de IA"}]) as m_ddg:
                    r_yt = cexec.try_match_and_execute("abrir um o youtube e pesquisar uma IA")
                    self.assertIsNotNone(r_yt)
                    self.assertTrue(r_yt["ok"])
                    self.assertIn("YOUTUBE", r_yt["badge"])
                    self.assertIn("mesma aba", r_yt["reply"])
                    m_open.assert_called_once()
                    self.assertIn("search_query=uma+ia", m_open.call_args[0][0])
                    m_ddg.assert_not_called()

                    r_yt_an = cexec.try_match_and_execute("abre o youtube e analisa ia 2026")
                    self.assertTrue(r_yt_an["ok"])
                    m_ddg.assert_called_once()
                    self.assertIn("Resumo rápido", r_yt_an["reply"])

                # Blocked when internet=False
                perms_mod.save_permissions({"internet": False})
                with mock.patch.object(cexec, "_open_url_foreground") as m_open:
                    r_yt_blk = cexec.try_match_and_execute("abra o youtube")
                    self.assertTrue(r_yt_blk["blocked"])
                    m_open.assert_not_called()

                # 2) Apps open/simulate & close + protected process guard
                perms_mod.save_permissions({"apps": True})
                with mock.patch.object(cexec.os, "startfile", create=True) as m_sf:
                    r_app = cexec.try_match_and_execute("simula abrir o bloco de notas")
                    self.assertIsNotNone(r_app)
                    self.assertTrue(r_app["ok"])
                    m_sf.assert_called_once_with("notepad.exe")

                with mock.patch.object(cexec.subprocess, "run") as m_run:
                    m_run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
                    r_cl = cexec.try_match_and_execute("fecha o bloco de notas")
                    self.assertTrue(r_cl["ok"])
                    m_run.assert_called_once()

                # Protected OS process cannot be closed
                r_prot = cexec.execute_tool("manage_apps", {"action": "close", "app_name": "explorer"})
                self.assertTrue(r_prot["blocked"])
                self.assertIn("PROTEÇÃO IMUTÁVEL", r_prot["badge"])

                perms_mod.save_permissions({"apps": False})
                with mock.patch.object(cexec.os, "startfile", create=True) as m_sf:
                    r_app_blk = cexec.try_match_and_execute("abre a calculadora")
                    self.assertTrue(r_app_blk["blocked"])
                    m_sf.assert_not_called()

                # 3) Anti-SSRF guard
                self.assertFalse(cexec._is_safe_public_url("http://127.0.0.1:11440")[0])
                self.assertFalse(cexec._is_safe_public_url("http://169.254.169.254/latest")[0])
                self.assertFalse(cexec._is_safe_public_url("file:///etc/passwd")[0])

                # 4) Drives permission enforcement
                fake_drives = [
                    {"drive": "C:\\", "total_gb": 500.0, "free_gb": 200.0, "used_pct": 60.0},
                    {"drive": "G:\\", "total_gb": 1000.0, "free_gb": 600.0, "used_pct": 40.0},
                ]
                with mock.patch.object(cexec, "_enumerate_drives", return_value=fake_drives):
                    perms_mod.save_permissions({"outros_drives": True})
                    self.assertIn("G:\\", cexec.execute_tool("list_drives", {})["reply"])
                    perms_mod.save_permissions({"outros_drives": False})
                    drv_reply = cexec.execute_tool("list_drives", {})["reply"]
                    self.assertIn("C:\\", drv_reply)
                    self.assertNotIn("• G:\\", drv_reply)

                # 5) Immutable file guard + read/write levels
                perms_mod.save_permissions({"arquivos": "ler_gravar_excluir", "outros_drives": True})
                r_win = cexec.execute_tool("manage_files", {"action": "write_file", "path": r"C:\Windows\System32\nope.txt", "content": "x"})
                self.assertTrue(r_win["blocked"])
                r_sec = cexec.execute_tool("manage_files", {"action": "write_file", "path": str(Path(td) / "local_secrets.json"), "content": "{}"})
                self.assertTrue(r_sec["blocked"])
                # Safe write inside temp dir works when ler_gravar
                ok_file = Path(td) / "nota_teste.txt"
                r_ok = cexec.execute_tool("manage_files", {"action": "write_file", "path": str(ok_file), "content": "ok123"})
                self.assertTrue(r_ok["ok"])
                self.assertEqual(ok_file.read_text(encoding="utf-8"), "ok123")
                # Blocked when ler only
                perms_mod.save_permissions({"arquivos": "ler"})
                r_ro = cexec.execute_tool("manage_files", {"action": "write_file", "path": str(ok_file), "content": "nope"})
                self.assertTrue(r_ro["blocked"])

                # 6) Screen vision blocked when tela=False
                r_scr = cexec.execute_tool("inspect_screen", {"question": "o que tem aqui?"})
                self.assertTrue(r_scr["blocked"])

                # 7) Email draft blocked by default, creates draft when enabled
                r_em_blk = cexec.execute_tool("prepare_email", {"to": "a@b.com", "subject": "Oi", "body": "Teste"})
                self.assertTrue(r_em_blk["blocked"])
                perms_mod.save_permissions({"email": True})
                r_em_ok = cexec.execute_tool("prepare_email", {"to": "a@b.com", "subject": "Teste", "body": "Corpo"})
                self.assertTrue(r_em_ok["ok"])
                drafts = list((fake_data / "email_drafts").glob("*.txt"))
                self.assertEqual(len(drafts), 1)

    def test_gemini_live_tool_declarations_valid(self) -> None:
        names = {d["name"] for d in cexec.GEMINI_LIVE_TOOL_DECLARATIONS}
        for expected in (
            "manage_apps",
            "web_navigate_and_search",
            "youtube_control",
            "desktop_control",
            "office_suite",
            "whatsapp_control",
            "productivity_plugins",
            "notes_reminders_office_sound",
            "list_drives",
            "manage_files",
            "inspect_screen",
            "prepare_email",
            "switch_voice",
            "delegate_antigravity",
        ):
            self.assertIn(expected, names)
        for decl in cexec.GEMINI_LIVE_TOOL_DECLARATIONS:
            self.assertIn("description", decl)
            self.assertEqual(decl["parameters"]["type"], "OBJECT")

    def test_youtube_scroll_and_first_try_fullscreen(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                 mock.patch.object(yt_mod.bctrl, "find_browser_window", return_value=(42, "Demo - YouTube - Edge")), \
                 mock.patch.object(yt_mod.bctrl, "bring_window_to_foreground", return_value=True), \
                 mock.patch.object(yt_mod.dauto, "get_client_rect_screen", return_value=(0, 0, 1280, 720)), \
                 mock.patch.object(yt_mod.dauto, "wheel_screen", return_value=True) as m_wheel, \
                 mock.patch.object(yt_mod.dauto, "click_screen", return_value=True) as m_click, \
                 mock.patch.object(yt_mod, "_send_vk_combo") as m_vk, \
                 mock.patch.object(yt_mod.time, "sleep"):
                perms_mod.save_permissions({"internet": True, "apps": True})
                r_sc = cexec.try_match_and_execute("rola o youtube para baixo")
                self.assertIsNotNone(r_sc)
                self.assertTrue(r_sc["ok"])
                m_wheel.assert_called_once()
                self.assertLess(m_wheel.call_args[0][2], 0)

                r_fs = yt_mod.control("fullscreen")
                self.assertTrue(r_fs["ok"])
                # Must blur address bar via safe left-gutter click BEFORE sending 'f'
                m_click.assert_called_once()
                self.assertLess(m_click.call_args[0][0], 30)
                m_vk.assert_called_once_with(0, 0x46, 1)

    def test_notepad_direct_write_and_defect_log(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            fake_logs = Path(td) / "logs"
            try:
                with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                     mock.patch.object(dauto_mod.cfg, "LOGS_DIR", fake_logs):
                    perms_mod.save_permissions({"apps": True, "tela": True, "arquivos": "ler_gravar"})
                    with mock.patch.object(dauto_mod, "_launch_app_if_needed", return_value=(55, "Sem título - Bloco de Notas")), \
                         mock.patch.object(dauto_mod.bctrl, "bring_window_to_foreground", return_value=True), \
                         mock.patch.object(dauto_mod, "get_client_rect_screen", return_value=(100, 100, 600, 400)), \
                         mock.patch.object(dauto_mod, "click_screen", return_value=True), \
                         mock.patch.object(dauto_mod, "_get_non_hud_foreground", return_value=(55, "Bloco de Notas")), \
                         mock.patch.object(dauto_mod.bctrl, "_get_clipboard_text", return_value="orig"), \
                         mock.patch.object(dauto_mod.bctrl, "_set_clipboard_text", return_value=True) as m_setclip, \
                         mock.patch.object(dauto_mod, "_press_key_combo", return_value=True) as m_pk, \
                         mock.patch.object(dauto_mod.time, "sleep"):
                        r_np = cexec.try_match_and_execute("escreve no bloco de notas Relatório de teste com acentuação!")
                        self.assertIsNotNone(r_np)
                        self.assertTrue(r_np["ok"])
                        self.assertIn("bloco de notas", r_np["reply"].lower())
                        m_pk.assert_any_call("ctrl+v")
                        self.assertEqual(m_setclip.call_args_list[-1][0][0], "orig")

                    r_def = cexec.try_match_and_execute("gera um log de defeito")
                    self.assertIsNotNone(r_def)
                    self.assertTrue(r_def["ok"])
                    reports = list(fake_logs.glob("defect_report_*.md"))
                    self.assertEqual(len(reports), 1)
                    self.assertIn("Relatório de Defeitos", reports[0].read_text(encoding="utf-8"))
            finally:
                rlog.close_logger()

    def test_office_suite_word_excel_formulas_macros_pptx(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            fake_docs = Path(td) / "Office_Docs"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                 mock.patch.object(office_mod, "DOCS_DIR", fake_docs):
                perms_mod.save_permissions({"dia_a_dia": True, "arquivos": "ler_gravar"})

                # Word (.docx)
                w_out = office_mod.run({
                    "action": "create_docx",
                    "file_path": "teste.docx",
                    "title": "Relatório Técnico",
                    "content": "# Seção 1\n- Item A\nParágrafo normal",
                    "tables_json": json.dumps([["Peça", "Qtd"], ["Eixo", "4"]]),
                })
                self.assertIn("salvo", w_out.lower())
                self.assertIn("Item A", office_mod.run({"action": "read_docx", "file_path": "teste.docx"}))

                # Excel (.xlsx) with formulas + chart
                x_out = office_mod.run({
                    "action": "create_xlsx",
                    "file_path": "orcamento.xlsx",
                    "title": "Custos",
                    "content": "Item;Valor\nMotor;100\nSensor;50",
                    "formulas_json": json.dumps({"B4": "=SUM(B2:B3)"}),
                    "add_chart": True,
                })
                self.assertIn("criada", x_out.lower())
                self.assertIn("=SUM(B2:B3)", office_mod.run({"action": "read_xlsx", "file_path": "orcamento.xlsx"}))

                # Excel VBA macro (.bas)
                m_out = office_mod.run({
                    "action": "create_excel_macro",
                    "file_path": "auto_fmt.xlsx",
                    "macro_name": "AutoFormatar",
                    "vba_code": "auto_format",
                })
                self.assertIn("AutoFormatar", m_out)
                self.assertTrue((fake_docs / "auto_fmt.bas").is_file())

                # PowerPoint (.pptx) + embedded image
                p_out = office_mod.run({
                    "action": "create_pptx",
                    "file_path": "deck.pptx",
                    "title": "Apresentação JARVIS",
                    "slides_json": json.dumps([{"title": "Metas", "bullets": ["Qualidade", "Velocidade"]}]),
                })
                self.assertIn("criada", p_out.lower())
                self.assertIn("Qualidade", office_mod.run({"action": "read_pptx", "file_path": "deck.pptx"}))
                from PIL import Image  # type: ignore
                tiny_png = Path(td) / "demo.png"
                Image.new("RGB", (64, 48), (0, 229, 255)).save(tiny_png)
                img_out = office_mod.run({
                    "action": "add_pptx_image",
                    "file_path": "deck.pptx",
                    "title": "Gráfico Demo",
                    "image_path": str(tiny_png),
                })
                self.assertIn("inserida", img_out.lower())
                self.assertIn("3 slide", img_out.lower())

    def test_gp_music_parser_and_endpoints(self) -> None:
        # 1) Synthetic GP4 round-trip (works on every machine without external files)
        syn = gmusic.parse_gp_bytes(gmusic.build_synthetic_gp4_sample("HUD Theme", bpm=128))
        self.assertTrue(syn["ok"])
        self.assertEqual(syn["title"], "HUD Theme")
        self.assertEqual(syn["bpm"], 128)
        self.assertGreaterEqual(len(syn["notes"]), 4)

        # 2) Verify HTTP endpoints
        s, _, raw = self._get("/api/music/genres")
        self.assertEqual(s, 200)
        gd = json.loads(raw)
        self.assertTrue(gd["ok"])

        if gd.get("total_tracks", 0) > 0:
            s_t, _, raw_t = self._get("/api/music/tracks?limit=10")
            self.assertEqual(s_t, 200)
            td = json.loads(raw_t)
            self.assertTrue(td["ok"])
            self.assertGreater(len(td["tracks"]), 0)

        # 3) Real GP3 / GP4 / ZIP check when local library exists
        lib_dir = gmusic.get_library_dir()
        if lib_dir and lib_dir.is_dir():
            for ext in (".gp3", ".gp4"):
                sample = next(lib_dir.rglob(f"*{ext}"), None)
                if sample:
                    parsed = gmusic.parse_gp_bytes(sample.read_bytes(), fallback_title=sample.stem)
                    self.assertTrue(parsed["ok"])
                    self.assertGreater(len(parsed["notes"]), 50, msg=f"Too few notes in {sample.name}")

    def test_hud_skins_sfx_plugin_help_and_music_ui_wiring(self) -> None:
        s_sfx, _, raw_sfx = self._get("/assets/hud_sfx.js")
        self.assertEqual(s_sfx, 200)
        self.assertIn("JarvisSFX", raw_sfx.decode("utf-8"))

        s_mp, _, raw_mp = self._get("/assets/music_score_player.js")
        self.assertEqual(s_mp, 200)
        self.assertIn("JarvisMusicPlayer", raw_mp.decode("utf-8"))

        s_h, _, raw_h = self._get("/")
        self.assertEqual(s_h, 200)
        html = raw_h.decode("utf-8")
        for token in (
            "/assets/hud_sfx.js",
            "/assets/music_score_player.js",
            "tactical_emerald",
            "stark_gold",
            "crimson_ops",
            "arctic_cobalt",
            "violet_quantum",
            "plugin-help-btn",
            "plugin-help-close",
            "closePluginHelp",
            "narratePluginHelp",
            "music-score-canvas",
            "music-mini-bar",
            "skin-quick-select",
            "setUiSfx",
        ):
            self.assertIn(token, html)

    def test_builtin_music_pack_self_contained(self) -> None:
        self.assertTrue(bpack.PACK_PATH.is_file())
        self.assertLess(bpack.PACK_PATH.stat().st_size, 250 * 1024)

        s, _, raw = self._get("/api/music/genres?source=builtin")
        self.assertEqual(s, 200)
        gd = json.loads(raw)
        self.assertTrue(gd["ok"])
        self.assertEqual(gd["source"], "builtin")
        self.assertGreaterEqual(gd["total_tracks"], 30)
        self.assertGreaterEqual(len(gd["genres"]), 8)

        s_t, _, raw_t = self._get("/api/music/tracks?source=builtin&limit=50")
        self.assertEqual(s_t, 200)
        td = json.loads(raw_t)
        self.assertTrue(td["ok"])
        titles = [t["title"].lower() for t in td["tracks"]]
        self.assertEqual(titles, sorted(titles))

        first_id = td["tracks"][0]["id"]
        self.assertTrue(first_id.startswith("bi_"))
        s_sc, _, raw_sc = self._get(f"/api/music/score?id={first_id}")
        self.assertEqual(s_sc, 200)
        sc = json.loads(raw_sc)
        self.assertTrue(sc["ok"])
        self.assertGreater(len(sc["notes"]), 20)

    def test_local_music_multiformat_audio_streaming(self) -> None:
        import wave
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "lib"
            rock = lib / "Rock"
            tabs = lib / "Classico"
            rock.mkdir(parents=True)
            tabs.mkdir(parents=True)

            wav_fp = rock / "Alpha_Beat.wav"
            with wave.open(str(wav_fp), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(8000)
                wf.writeframes(b"\x00\x00" * 400)
            mp3_fp = rock / "Bravo_Track.mp3"
            mp3_fp.write_bytes(b"ID3" + b"\x00" * 64)
            gp4_fp = tabs / "Charlie_Score.gp4"
            gp4_fp.write_bytes(gmusic.build_synthetic_gp4_sample("Charlie Score", bpm=120))

            fake_cache = Path(td) / "music_cache.json"
            prev_idx, prev_by_id = gmusic._INDEX, dict(gmusic._BY_ID)
            try:
                with mock.patch.object(gmusic, "get_library_dir", return_value=lib), \
                     mock.patch.object(gmusic, "_CACHE_FILE", fake_cache):
                    gmusic._INDEX = None
                    gmusic._BY_ID = {}

                    s_g, _, raw_g = self._get("/api/music/genres?source=local")
                    self.assertEqual(s_g, 200)
                    gd = json.loads(raw_g)
                    self.assertTrue(gd["ok"])
                    self.assertEqual(gd["total_tracks"], 3)

                    s_t, _, raw_t = self._get("/api/music/tracks?source=local&limit=20")
                    self.assertEqual(s_t, 200)
                    tracks = json.loads(raw_t)["tracks"]
                    self.assertEqual([t["title"] for t in tracks], ["Alpha Beat", "Bravo Track", "Charlie Score"])
                    by_title = {t["title"]: t for t in tracks}
                    self.assertEqual(by_title["Alpha Beat"]["kind"], "audio")
                    self.assertEqual(by_title["Bravo Track"]["kind"], "audio")
                    self.assertEqual(by_title["Charlie Score"]["kind"], "score")

                    wav_id = by_title["Alpha Beat"]["id"]
                    s_m, _, raw_m = self._get(f"/api/music/score?id={wav_id}")
                    self.assertEqual(s_m, 200)
                    meta = json.loads(raw_m)
                    self.assertEqual(meta["kind"], "audio")
                    self.assertEqual(meta["format"], "WAV")
                    self.assertEqual(meta["audio_url"], f"/api/music/audio?id={wav_id}")

                    # Full 200 stream
                    s_a, hdrs_a, raw_a = self._get(f"/api/music/audio?id={wav_id}")
                    self.assertEqual(s_a, 200)
                    self.assertEqual(hdrs_a.get("Content-Type"), "audio/wav")
                    self.assertEqual(hdrs_a.get("Accept-Ranges"), "bytes")
                    self.assertEqual(raw_a, wav_fp.read_bytes())

                    # Byte Range 206 partial content
                    req_r = urllib.request.Request(
                        f"{self.base}/api/music/audio?id={wav_id}",
                        headers={"Range": "bytes=0-15"},
                    )
                    with urllib.request.urlopen(req_r, timeout=10.0) as resp_r:
                        self.assertEqual(resp_r.status, 206)
                        part = resp_r.read()
                        self.assertEqual(len(part), 16)
                        self.assertEqual(part, wav_fp.read_bytes()[:16])
                        self.assertTrue(str(resp_r.headers.get("Content-Range")).startswith("bytes 0-15/"))
            finally:
                gmusic._INDEX = prev_idx
                gmusic._BY_ID = prev_by_id

    def test_cad_left_drawer_toggle_and_clean_right_sidebar(self) -> None:
        self.assertIn("cad_module_enabled", cfg.DEFAULT_CONFIG)
        self.assertFalse(cfg.DEFAULT_CONFIG["cad_module_enabled"])

        s_c, _, raw_c = self._get("/api/software/catalog")
        self.assertEqual(s_c, 200)
        cat = json.loads(raw_c)
        self.assertTrue(all("installed" in sw for sw in cat.get("softwares") or []))

        s_h, _, raw_h = self._get("/")
        self.assertEqual(s_h, 200)
        html = raw_h.decode("utf-8")
        aside_start = html.index('<aside class="right-sidebar">')
        aside_end = html.index("</aside>", aside_start)
        right_sidebar_html = html[aside_start:aside_end]
        self.assertNotIn("SOFTWARE CAD / VÍDEO", right_sidebar_html)
        self.assertIn("cad-module-switch", html)
        self.assertIn("toggleCadModule", html)
        self.assertIn("syncRightSidebarForCadMode", html)
        self.assertIn("cad-mode-lock-hint", html)
        self.assertIn("BRAIN_OPTIONS_CAD", html)
        self.assertIn("STYLE_OPTIONS_CAD", html)
        self.assertIn("music-source-select", html)

    def test_clipboard_aliases_and_whatsapp_browser_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            fake_clip = Path(td) / "clipboard_history.json"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                 mock.patch.object(clip_mod, "HISTORY_PATH", fake_clip), \
                 mock.patch.object(clip_mod.bctrl, "_set_clipboard_text", return_value=True):
                perms_mod.save_permissions({"dia_a_dia": True})
                out = clip_mod.run({"action": "write_text", "text": "alias ok"})
                self.assertIn("copiado", out.lower())
                self.assertIn("alias ok", clip_mod.run({"action": "list_notes"}))

    def test_runtime_log_and_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_logs = Path(td) / "logs"
            try:
                with mock.patch.object(rlog.cfg, "LOGS_DIR", fake_logs):
                    rlog.log_event("smoke", "runtime log check ok")
                    s, _, raw = self._get("/api/logs/runtime")
                    self.assertEqual(s, 200)
                    data = json.loads(raw)
                    self.assertTrue(data["ok"])
                    self.assertTrue(any("runtime log check ok" in e["message"] for e in data["entries"]))
                    self.assertTrue((fake_logs / "hud_runtime.log").is_file())
            finally:
                rlog.close_logger()

    def test_live_tool_runner_exception_and_timeout_safety(self) -> None:
        s_cli, s_cli_peer = socket.socketpair()
        s_up, s_up_peer = socket.socketpair()
        try:
            s_cli_peer.settimeout(3.0)
            s_up_peer.settimeout(3.0)
            calls = [{"id": "call-err-1", "name": "boom_tool", "args": {"x": 1}}]
            with mock.patch.object(glive.cexec, "execute_tool", side_effect=RuntimeError("boom simulated")):
                glive._execute_live_tool_calls(
                    calls,
                    s_cli,
                    threading.Lock(),
                    s_up,
                    threading.Lock(),
                    cwd="",
                    ai_mode="cloud_free",
                )
            # UI event received
            op_ui, pl_ui = glive.recv_ws_message(s_cli_peer, pong_masked=False)
            self.assertEqual(op_ui, 0x1)
            ui_obj = json.loads(pl_ui.decode("utf-8"))
            self.assertIn("jarvis_tool_event", ui_obj)
            self.assertIn("boom simulated", ui_obj["jarvis_tool_event"]["summary"])
            # Upstream Google ALWAYS receives toolResponse even on crash
            op_up, pl_up = glive.recv_ws_message(s_up_peer, pong_masked=True)
            self.assertEqual(op_up, 0x1)
            up_obj = json.loads(pl_up.decode("utf-8"))
            fresps = up_obj["toolResponse"]["functionResponses"]
            self.assertEqual(fresps[0]["id"], "call-err-1")
            self.assertIn("boom simulated", fresps[0]["response"]["result"])
        finally:
            for sk in (s_cli, s_cli_peer, s_up, s_up_peer):
                sk.close()

        # Timeout guard returns safely instead of hanging forever
        def _slow(*_a, **_kw):
            time.sleep(2.5)
            return {"ok": True, "reply": "late"}

        with mock.patch.object(glive.cexec, "execute_tool", side_effect=_slow):
            res_to = glive._run_tool_with_timeout("slow_tool", {}, cwd="", ai_mode="cloud_free", timeout_s=1.0)
        self.assertFalse(res_to["ok"])
        self.assertEqual(res_to["action_type"], "timeout")

    def test_browser_selection_and_same_tab_vs_new_tab(self) -> None:
        s, _, raw = self._get("/api/browsers")
        self.assertEqual(s, 200)
        bd = json.loads(raw)
        self.assertTrue(bd["ok"])
        self.assertTrue(any(b["id"] == "default" and b["installed"] for b in bd["browsers"]))

        # Reuse existing YouTube window when new_tab=False & browser_reuse_tab=True
        fake_cfg = {"preferred_browser": "chrome", "browser_reuse_tab": True}
        with mock.patch.object(bctrl.cfg, "load_config", return_value=fake_cfg), \
             mock.patch.object(bctrl, "find_browser_window", return_value=(1234, "Video - YouTube - Google Chrome")), \
             mock.patch.object(bctrl, "_navigate_window_same_tab", return_value=True) as m_nav, \
             mock.patch.object(bctrl.subprocess, "Popen") as m_pop:
            res = bctrl.open_url("https://www.youtube.com/results?search_query=ia", new_tab=False, prefer_site_hint="youtube")
            self.assertTrue(res["ok"])
            self.assertTrue(res["reused_tab"])
            m_nav.assert_called_once()
            m_pop.assert_not_called()

        # Explicit new_tab=True bypasses reuse and strips phrase from query
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                 mock.patch.object(cexec, "_open_url_foreground", return_value={"ok": True, "reused_tab": False}) as m_open, \
                 mock.patch.object(cexec, "_ddg_search") as m_ddg:
                perms_mod.save_permissions({"internet": True})
                r_nt = cexec.try_match_and_execute("abre o youtube em uma nova aba pesquisando python")
                self.assertTrue(r_nt["ok"])
                self.assertTrue(m_open.call_args.kwargs.get("new_tab"))
                self.assertIn("search_query=python", m_open.call_args[0][0])
                self.assertNotIn("nova", m_open.call_args[0][0].lower())
                self.assertIn("nova aba", r_nt["reply"])
                m_ddg.assert_not_called()

        # HUD window exclusion guard
        self.assertTrue(bctrl.is_hud_window_title("JARVIS Tactical Clean HUD - Google Chrome"))
        self.assertFalse(bctrl.is_hud_window_title("Python Tutorial - YouTube - Google Chrome"))

    def test_whatsapp_self_message_and_safety_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            fake_contacts = Path(td) / "contacts.json"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                 mock.patch.object(cbook_mod, "CONTACTS_PATH", fake_contacts):
                wa_mod._RECENT_SENDS.clear()
                perms_mod.save_permissions({"apps": True, "internet": True})
                cbook_mod.set_self_profile(name="MaxFabio", phone="11999998888")

                with mock.patch.object(wa_mod, "_launch_whatsapp_uri", return_value=True) as m_uri, \
                     mock.patch.object(wa_mod, "_wait_for_whatsapp_window", return_value=(777, "WhatsApp")), \
                     mock.patch.object(wa_mod.bctrl, "bring_window_to_foreground", return_value=True), \
                     mock.patch.object(wa_mod, "_is_whatsapp_foreground", return_value=True), \
                     mock.patch.object(wa_mod, "_send_keys_vk") as m_vk, \
                     mock.patch.object(wa_mod.time, "sleep"):
                    r1 = cexec.try_match_and_execute("abre o whatsapp e envia uma mensagem para mim mesmo dizendo teste ok")
                    self.assertIsNotNone(r1)
                    self.assertTrue(r1["ok"])
                    self.assertIn("WHATSAPP", r1["badge"])
                    self.assertIn("whatsapp://send?phone=5511999998888", m_uri.call_args[0][0])
                    m_vk.assert_called_once_with(0x0D)

                    # Duplicate send within 90s MUST be blocked
                    r_dup = wa_mod.send_text_message("eu mesmo", "teste ok", send=True)
                    self.assertFalse(r_dup["ok"])
                    self.assertTrue(r_dup["blocked"])
                    self.assertIn("duplicado", r_dup["reply"].lower())

                # Blocked when both apps and internet are disabled
                perms_mod.save_permissions({"apps": False, "internet": False})
                r_blk = wa_mod.send_text_message("eu mesmo", "outra msg", send=True)
                self.assertTrue(r_blk["blocked"])

    def test_new_clean_room_plugins_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            fake_contacts = Path(td) / "contacts.json"
            fake_clip = Path(td) / "clipboard_history.json"
            fake_bm = Path(td) / "bookmarks.json"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                 mock.patch.object(cbook_mod, "CONTACTS_PATH", fake_contacts), \
                 mock.patch.object(clip_mod, "HISTORY_PATH", fake_clip), \
                 mock.patch.object(bm_mod, "CUSTOM_BOOKMARKS_PATH", fake_bm):
                perms_mod.save_permissions({
                    "apps": True, "internet": True, "dia_a_dia": True,
                    "arquivos": "ler_gravar", "outros_drives": True,
                })

                # youtube_controller
                with mock.patch.object(yt_mod.bctrl, "find_browser_window", return_value=(42, "Demo - YouTube - Edge")), \
                     mock.patch.object(yt_mod.bctrl, "bring_window_to_foreground", return_value=True), \
                     mock.patch.object(yt_mod, "_send_vk_combo") as m_ytk, \
                     mock.patch.object(yt_mod.time, "sleep"):
                    res_yt = yt_mod.control("pause")
                    self.assertTrue(res_yt["ok"])
                    m_ytk.assert_called_once()

                # contacts_book
                self.assertIn("salvo", cbook_mod.run({"action": "add", "name": "Carlos", "phone": "11988887777", "aliases": "carlao"}))
                self.assertEqual(cbook_mod.resolve_contact("carlao")["phone"], "11988887777")

                # music_control
                with mock.patch.object(music_mod, "_tap_vk", return_value=True) as m_mk:
                    self.assertIn("próxima", music_mod.run({"action": "next"}).lower())
                    m_mk.assert_called_once()

                # clipboard_tools
                with mock.patch.object(clip_mod.bctrl, "_set_clipboard_text", return_value=True), \
                     mock.patch.object(clip_mod.bctrl, "_get_clipboard_text", return_value="hello clip"):
                    self.assertIn("copiado", clip_mod.run({"action": "set", "text": "hello clip"}))
                    self.assertIn("hello clip", clip_mod.run({"action": "history"}))

                # pomodoro_focus
                self.assertIn("iniciado", pom_mod.run({"action": "start", "minutes": 5}))
                self.assertIn("andamento", pom_mod.run({"action": "status"}))
                self.assertIn("encerrado", pom_mod.run({"action": "stop"}))

                # browser_bookmarks
                self.assertIn("salvo", bm_mod.run({"action": "add", "name": "Docs Python", "url": "https://docs.python.org"}))
                self.assertIn("Docs Python", bm_mod.run({"action": "search", "query": "python"}))

                # file_organizer (preview + protected path guard)
                org_dir = Path(td) / "dl"
                org_dir.mkdir()
                (org_dir / "peca.step").write_text("cad", encoding="utf-8")
                (org_dir / "foto.png").write_text("img", encoding="utf-8")
                self.assertIn("Arquivos_CAD: 1", forg_mod.run({"action": "preview", "path": str(org_dir)}))
                self.assertIn("bloqueada", forg_mod.run({"action": "organize", "path": r"C:\Windows\System32"}).lower())

                # network_tools
                self.assertIn("IP local", net_mod.run({"action": "local_ip"}))
                self.assertIn("inválido", net_mod.run({"action": "ping", "host": "bad host;whoami"}))

                # document_search
                docs_dir = Path(td) / "docs"
                docs_dir.mkdir()
                (docs_dir / "projeto.md").write_text("Engrenagem helicoidal modulo 3", encoding="utf-8")
                self.assertIn("helicoidal", doc_mod.run({"action": "search", "path": str(docs_dir), "query": "helicoidal"}))

    def test_long_term_memory_crud_import_and_prompt(self) -> None:
        from jarvis_core import long_term_memory as ltmem
        with tempfile.TemporaryDirectory() as td:
            fake_mem = Path(td) / "long_term_memory.json"
            fake_arch = Path(td) / "memory_archive_index.json"
            fake_cfg = Path(td) / "config.json"
            imp_dir = Path(td) / "gemini_export"
            imp_dir.mkdir()
            (imp_dir / "saved_info.json").write_text(
                json.dumps([{"key": "Projeto Ativo", "value": "HUD Tatico v3.4", "category": "proj"}]),
                encoding="utf-8",
            )
            (imp_dir / "preferencias.md").write_text(
                "# Preferencias\n- Idioma: Portugues do Brasil\n- Voz favorita: Charon\n",
                encoding="utf-8",
            )
            (imp_dir / "notas.txt").write_text(
                "Cidade natal: Curitiba\n",
                encoding="utf-8",
            )
            chatgpt_conv = [{
                "conversation_id": "conv-mg-1",
                "title": "Projeto motor anti-gravitacional",
                "create_time": 1767000000,
                "update_time": 1767000100,
                "mapping": {
                    "n1": {
                        "message": {
                            "author": {"role": "user"},
                            "create_time": 1767000010,
                            "content": {"parts": ["Vamos revisar o projeto do motor gravitacional com bobinas em anel."]},
                        }
                    },
                    "n2": {
                        "message": {
                            "author": {"role": "assistant"},
                            "create_time": 1767000020,
                            "content": {"parts": ["No projeto do motor gravitacional usamos malha espaço-tempo e controle por Arduino."]},
                        }
                    },
                },
            }]
            (imp_dir / "conversations-000.json").write_text(json.dumps(chatgpt_conv, ensure_ascii=False), encoding="utf-8")
            (imp_dir / "conversation_summaries.json").write_text(
                json.dumps([{"abc123": json.dumps({"memory": "O usuario pesquisa fisica e motor gravitacional.", "reason": "Prefere resumo pratico."})}]),
                encoding="utf-8",
            )
            (imp_dir / "img_sample.dat").write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01")
            with mock.patch.object(ltmem, "MEMORY_FILE", fake_mem), \
                 mock.patch.object(ltmem, "ARCHIVE_INDEX_FILE", fake_arch), \
                 mock.patch.object(cfg, "CONFIG_FILE", fake_cfg):
                s1, _, r1 = self._post_json("/api/memory/facts", {"key": "pai", "value": "Roberto", "category": "rela"})
                self.assertEqual(s1, 200)
                d1 = json.loads(r1)
                self.assertTrue(d1["ok"])
                fid = d1["fact"]["id"]

                s2, _, r2 = self._get("/api/memory/facts?q=Roberto")
                self.assertEqual(s2, 200)
                d2 = json.loads(r2)
                self.assertEqual(d2["count"], 1)
                blk = ltmem.build_memory_prompt_block(max_items=10)
                self.assertIn("Roberto", blk)

                s_imp, _, r_imp = self._post_json("/api/memory/import_folder", {"folder_path": str(imp_dir)})
                self.assertEqual(s_imp, 200)
                d_imp = json.loads(r_imp)
                self.assertTrue(d_imp["ok"])
                self.assertGreaterEqual(d_imp["imported"], 3)
                self.assertEqual(d_imp["conversations_indexed"], 1)
                self.assertEqual(d_imp["media_attachments"], 1)
                self.assertEqual(d_imp["gemini_memory_dir"], str(imp_dir.resolve()))
                s_chk, _, r_chk = self._get("/api/memory/facts")
                j_chk = json.loads(r_chk)
                self.assertEqual(j_chk["gemini_memory_dir"], str(imp_dir.resolve()))
                self.assertEqual(j_chk["archive_conversations_count"], 1)

                s_srch, _, r_srch = self._get("/api/memory/search?q=motor+gravitacional")
                self.assertEqual(s_srch, 200)
                d_srch = json.loads(r_srch)
                self.assertTrue(d_srch["ok"])
                self.assertTrue(any("motor" in h["title"].lower() for h in d_srch["results"]))

                res_sm = cexec.execute_tool("search_memory", {"query": "motor gravitacional"})
                self.assertTrue(res_sm["ok"])
                self.assertIn("Arduino", res_sm["reply"])
                res_sv = cexec.execute_tool("save_memory", {"key": "cor favorita", "value": "verde esmeralda", "category": "pref"})
                self.assertTrue(res_sv["ok"])

                rag_blk = ltmem.build_memory_prompt_block(max_items=10, query="motor gravitacional")
                self.assertIn("TRECHOS RECUPERADOS", rag_blk)
                self.assertIn("bobinas", rag_blk.lower())

                r_cmd = cexec.try_match_and_execute("lembre que eu prefiro café sem açúcar")
                self.assertIsNotNone(r_cmd)
                self.assertTrue(r_cmd["ok"])
                self.assertIsNone(cexec.try_match_and_execute("o que você lembra sobre o motor gravitacional"))

                s3, _, r3 = self._post_json("/api/memory/facts/delete", {"id": fid})
                self.assertEqual(s3, 200)
                self.assertTrue(json.loads(r3)["ok"])

    def test_remote_access_qr_and_pairing_auth(self) -> None:
        from jarvis_core import remote_access as ra
        try:
            s_en, _, r_en = self._post_json("/api/remote/enable", {})
            self.assertEqual(s_en, 200)
            de = json.loads(r_en)
            self.assertTrue(de["ok"])
            self.assertEqual(len(de["pair_key"]), 8)
            self.assertIn("<svg", de["qr_svg"])

            s_st, _, r_st = self._get("/api/remote/status")
            self.assertEqual(s_st, 200)
            ds = json.loads(r_st)
            self.assertTrue(ds["enabled"])
            self.assertIn("<svg", ds["qr_svg"])

            # Localhost always allowed
            self.assertTrue(ra.is_authorized("127.0.0.1")[0])
            # LAN blocked without key/cookie
            self.assertFalse(ra.is_authorized("192.168.1.50")[0])
            # LAN allowed with valid pair query key
            ok_k, tok = ra.is_authorized("192.168.1.50", query_pair=de["pair_key"])
            self.assertTrue(ok_k)
            self.assertTrue(bool(tok))
            # LAN allowed with session cookie
            self.assertTrue(ra.is_authorized("192.168.1.50", cookie_hdr=f"jarvis_pair={tok}")[0])
        finally:
            self._post_json("/api/remote/disable", {})

    def test_windows_integration_and_morning_brief(self) -> None:
        from jarvis_core import windows_integration as wi
        from jarvis_core import morning_brief as mb
        s_i, _, r_i = self._get("/api/system/integration")
        self.assertEqual(s_i, 200)
        di = json.loads(r_i)
        self.assertTrue(di["ok"])
        self.assertIn("autostart_enabled", di)

        with mock.patch.object(wi, "create_desktop_shortcut", return_value={"ok": True, "message": "ok mock"}), \
             mock.patch.object(wi, "set_autostart", return_value={"ok": True, "enabled": True, "message": "on mock"}):
            s_sc, _, r_sc = self._post_json("/api/system/shortcut", {})
            self.assertEqual(s_sc, 200)
            self.assertTrue(json.loads(r_sc)["ok"])
            s_as, _, r_as = self._post_json("/api/system/autostart", {"enabled": True})
            self.assertEqual(s_as, 200)
            self.assertTrue(json.loads(r_as)["enabled"])

        with mock.patch.object(mb.cfg, "save_config", return_value={}), \
             mock.patch.object(mb, "_fetch_top_news_ptbr", return_value=["Nova IA brasileira vence prêmio"]):
            s_mb, _, r_mb = self._post_json("/api/brief/morning", {"mark_shown": False})
            self.assertEqual(s_mb, 200)
            dmb = json.loads(r_mb)
            self.assertTrue(dmb["ok"])
            self.assertIn("Nova IA brasileira", dmb["text"])
            self.assertEqual(dmb["headlines"], ["Nova IA brasileira vence prêmio"])

    def test_chat_file_upload_document_and_image(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_data = Path(td)
            with mock.patch.object(cfg, "DATA_DIR", fake_data), \
                 mock.patch.object(cfg, "has_gemini_api_key", return_value=True), \
                 mock.patch.object(hud_server.gclient, "analyze_image", return_value=(True, "Um cubo azul.", "gemini-test")):
                # Text document upload
                b64_txt = base64.b64encode(b"Linha 1: teste upload HUD\nLinha 2: ok").decode("ascii")
                s_t, _, r_t = self._post_json("/api/chat/upload", {"filename": "nota.txt", "data_b64": b64_txt})
                self.assertEqual(s_t, 200)
                dt = json.loads(r_t)
                self.assertTrue(dt["ok"])
                self.assertEqual(dt["kind"], "document")
                self.assertIn("teste upload HUD", dt["extracted_text"])

                # PNG image upload (mocked vision)
                png_1x1 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
                b64_img = base64.b64encode(png_1x1).decode("ascii")
                s_i, _, r_i = self._post_json("/api/chat/upload", {"filename": "cubo.png", "data_b64": f"data:image/png;base64,{b64_img}"})
                self.assertEqual(s_i, 200)
                di = json.loads(r_i)
                self.assertTrue(di["ok"])
                self.assertEqual(di["kind"], "image")
                self.assertEqual(di["summary"], "Um cubo azul.")

    def test_rosto_avatar_and_new_ui_wiring(self) -> None:
        s_r, _, raw_r = self._get("/assets/visuais/rosto.js")
        self.assertEqual(s_r, 200)
        rosto_js = raw_r.decode("utf-8")
        self.assertIn('id: "rosto"', rosto_js)
        self.assertIn("JarvisVisuais.registrar", rosto_js)

        s_ve, _, raw_ve = self._get("/assets/voice_live_engine.js")
        self.assertEqual(s_ve, 200)
        ve_js = raw_ve.decode("utf-8")
        for fn in ("listAudioDevices", "setOutputVolume", "getOutputVolume", "setAudioDevices", "testSpeakerChime", "testMicLevel"):
            self.assertIn(fn, ve_js)

        s_h, _, raw_h = self._get("/")
        self.assertEqual(s_h, 200)
        html = raw_h.decode("utf-8")
        for dom_id in (
            "/assets/visuais/rosto.js",
            "audio-mic-select",
            "cm-pane-memory",
            "cm-mem-folder-input",
            "pickGeminiMemoryFolder",
            "importGeminiMemoryFolder",
            "remote-access-modal",
            "chat-drop-overlay",
            "chat-drop-zone",
            "clean-drop-zone",
            "clean-paste-input",
            "chat-paste-input",
            "sendFromPasteBox",
            "handlePasteBoxEvent",
            "clean-attachment-chip",
            "expires_in_s",
            "d.base_url",
            "cm-vaults-list",
            "pickObsidianVaultFolder",
            "viewport-fit=cover",
            "@media (max-width: 768px)",
            'autocomplete="off"',
            "btn-morning-brief",
        ):
            self.assertIn(dom_id, html)

    @unittest.skipUnless(cfg.has_gemini_api_key(), "Gemini API key not configured")
    def test_live_gemini_websocket_relay(self) -> None:
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=15.0)
        try:
            sock.settimeout(15.0)
            ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
            req = (
                f"GET /api/live?voice=gemini_aoede&style=tactical HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                "\r\n"
            ).encode("ascii")
            sock.sendall(req)
            hdr = bytearray()
            while b"\r\n\r\n" not in hdr:
                chunk = sock.recv(4096)
                self.assertTrue(chunk)
                hdr.extend(chunk)
            self.assertIn(b"101 Switching Protocols", bytes(hdr))

            op, ready_raw = glive.recv_ws_message(sock, pong_masked=True)
            self.assertEqual(op, 0x1)
            ready = json.loads(ready_raw.decode("utf-8"))
            self.assertTrue(ready.get("jarvis_ready"), msg=f"Unexpected Live msg: {ready}")
            self.assertEqual(ready.get("voice"), "Aoede")

            turn = {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": "Diga apenas: ok."}]}],
                    "turnComplete": True,
                }
            }
            sock.sendall(glive.encode_ws_frame(0x1, json.dumps(turn).encode("utf-8"), masked=True))

            got_audio = False
            got_done = False
            for _ in range(120):
                op, pl = glive.recv_ws_message(sock, pong_masked=True)
                if op == 0x8:
                    break
                obj = json.loads(pl.decode("utf-8", errors="replace"))
                sc = obj.get("serverContent") or {}
                parts = ((sc.get("modelTurn") or {}).get("parts")) or []
                for p in parts:
                    inl = p.get("inlineData") or p.get("inline_data") or {}
                    if inl.get("data"):
                        got_audio = True
                if sc.get("turnComplete"):
                    got_done = True
                    break
            self.assertTrue(got_audio, "Expected at least one live PCM audio chunk")
            self.assertTrue(got_done, "Expected turnComplete from Gemini Live relay")
            sock.sendall(glive.encode_ws_frame(0x8, b"", masked=True))
        finally:
            sock.close()

    def test_memory_graph_multivault_solar_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vroot = Path(tmp) / "ObsVault"
            sub_a = vroot / "Projetos" / "Motor"
            sub_b = vroot / "Referencias"
            sub_a.mkdir(parents=True)
            sub_b.mkdir(parents=True)
            (sub_a / "Rotor.md").write_text("# Rotor\n\ntags: [propulsao, cad]\n\nVeja [[Estator]] #fisica\n", encoding="utf-8")
            (sub_a / "Estator.md").write_text("# Estator\n\ntags: [propulsao]\n\nBase do [[Rotor]] #fisica\n", encoding="utf-8")
            (sub_b / "peca.step").write_text("ISO-10303-21;\n", encoding="utf-8")
            (sub_b / "tabela.xlsx").write_text("fake\n", encoding="utf-8")

            fake_cfg = dict(cfg.DEFAULT_CONFIG)
            fake_cfg["obsidian_vaults"] = [{"name": "ObsVault", "path": str(vroot)}]
            with mock.patch.object(hud_server.mstore.cfg, "load_config", return_value=fake_cfg):
                s, _, raw = self._get("/api/memory/graph?vault=vault_0&max_nodes=500")
            self.assertEqual(s, 200)
            mg = json.loads(raw)
            self.assertTrue(mg["ok"])
            self.assertEqual(mg["active_vault"]["id"], "vault_0")
            self.assertGreaterEqual(len(mg["vaults"]), 2)

            sn = mg["solar_nodes"]
            suns = [n for n in sn if n["kind"] == "sun"]
            planets_l1 = [n for n in sn if n["kind"] == "planet" and n["depth"] == 1]
            planets_l2 = [n for n in sn if n["kind"] == "planet" and n["depth"] == 2]
            moons = [n for n in sn if n["kind"] == "moon"]
            self.assertEqual(len(suns), 1)
            self.assertGreaterEqual(len(planets_l1), 2)
            self.assertGreaterEqual(len(planets_l2), 1)
            exts = {m.get("ext") for m in moons}
            self.assertTrue({".md", ".step", ".xlsx"}.issubset(exts), msg=f"Missing exts in {exts}")
            self.assertGreater(len(mg["solar_edges"]), 0)
            self.assertGreater(len(mg["edges"]), 0)
            self.assertGreater(len(mg["tag_edges"]), 0)
            # Backward-compatibility fields
            self.assertGreater(len(mg["nodes"]), 0)
            self.assertGreater(len(mg["links"]), 0)

    def test_threejs_graph_and_rosto_assets_wired(self) -> None:
        s, _, raw = self._get("/")
        self.assertEqual(s, 200)
        html = raw.decode("utf-8")
        self.assertIn('type="importmap"', html)
        self.assertIn("/assets/vendor/three/three.module.js", html)
        self.assertIn('<script type="module" src="/assets/obsidian_graph3d.js"></script>', html)
        for dom_id in (
            "obs-vault-select",
            "obs-graph3d-wrap",
            "obs-graph-canvas",
            "obs-label-canvas",
            "obs-btn-orbital",
            "obs-btn-neural",
            "obs-btn-expand",
            "obs-gfilter-inp",
            "obs-speed-slider",
            "obs-light-slider",
        ):
            self.assertIn(f'id="{dom_id}"', html)
        for asset in (
            "/assets/vendor/three/three.module.js",
            "/assets/vendor/three/three.core.js",
            "/assets/vendor/three/addons/controls/OrbitControls.js",
            "/assets/obsidian_graph3d.js",
            "/assets/visuais/rosto.js",
        ):
            astatus, hdrs, body = self._get(asset)
            self.assertEqual(astatus, 200, msg=f"Asset failed: {asset}")
            self.assertGreater(len(body), 500, msg=f"Asset unexpectedly small: {asset}")
            ct = str(hdrs.get("Content-Type") or "").lower()
            self.assertIn("javascript", ct, msg=f"Bad MIME for {asset}: {ct}")

    def test_live_bridge_compression_and_freeze_recovery_guards(self) -> None:
        bridge_src = (ROOT / "jarvis_core" / "gemini_live_bridge.py").read_text(encoding="utf-8")
        self.assertIn("contextWindowCompression", bridge_src)
        self.assertIn("up_tx_q", bridge_src)
        self.assertIn("_sanitize_tool_result_text", bridge_src)
        self.assertIn("allow_idle_timeout", bridge_src)

        clean = glive._sanitize_tool_result_text("ok\x00\x07\x0b   teste\n\n\n\nfim" + ("x" * 3000), max_chars=2400)
        self.assertNotIn("\x00", clean)
        self.assertNotIn("\x07", clean)
        self.assertLessEqual(len(clean), 2403)

        engine_src = (ROOT / "web" / "assets" / "voice_live_engine.js").read_text(encoding="utf-8")
        self.assertIn("startLiveWatchdog", engine_src)
        self.assertIn("clearLiveWatchdog", engine_src)
        self.assertIn("jarvis_go_away", engine_src)
        self.assertIn("onStall", engine_src)

        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("scheduleLiveReconnect", html)
        self.assertIn("onStall(", html)
        self.assertIn("onGoAway(", html)

    def test_mcp_hybrid_client_router_and_safety_guards(self) -> None:
        from jarvis_core import mcp_client
        from jarvis_plugins import desktop_and_browser_control as dbc

        # 1) /api/mcp/status exposes both configured MCP servers
        st_code, _, raw = self._get("/api/mcp/status")
        self.assertEqual(st_code, 200)
        st = json.loads(raw)
        self.assertTrue(st["ok"])
        names = {s["name"] for s in st["servers"]}
        self.assertTrue({"windows-mcp", "playwright"}.issubset(names))

        # 2) Destructive action guard blocks dangerous shell/registry/delete calls
        for tname, args in (
            ("PowerShell", {"command": "Remove-Item -Recurse C:\\temp\\foo"}),
            ("Shell-Tool", {"command": "reg delete HKCU\\Software\\Test /f"}),
            ("Shell-Tool", {"command": "shutdown /s /t 0"}),
            ("Registry", {"mode": "delete", "path": "HKCU\\Test"}),
            ("delete_file", {"path": "x.txt"}),
        ):
            blocked, reason = mcp_client.is_destructive_call(tname, args)
            self.assertTrue(blocked, msg=f"Should block {tname} {args}")
            self.assertTrue(reason)
        blocked_safe, _ = mcp_client.is_destructive_call("PowerShell", {"command": "Get-Date"})
        self.assertFalse(blocked_safe)

        # 3) WhatsApp send requires explicit human confirmation
        with mock.patch.object(perms_mod, "is_allowed", return_value=True):
            msg_block = dbc.run({"action": "whatsapp_send", "contact": "Teste", "text": "oi", "confirmed": False})
            self.assertIn("CONFIRMAÇÃO NECESSÁRIA", msg_block)

        # 4) Router falls back cleanly when MCP is unavailable (clean .exe PC)
        with (
            mock.patch.object(perms_mod, "is_allowed", return_value=True),
            mock.patch.object(mcp_client, "call_server_tool", return_value={"ok": False, "fallback_needed": True, "text": "uvx missing"}),
            mock.patch("jarvis_core.browser_control.open_url", return_value={"ok": True, "message": "ok native"}),
        ):
            out = dbc.run({"action": "browser_new_tab", "url": "https://example.com"})
            self.assertIn("Fallback Nativo", out)

        # 5) Non-destructive multi-client registration preserves existing CAD entries
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            jp = t / "mcp_servers.json"
            gp = t / "goose.yaml"
            op = t / "opencode.json"
            jp.write_text(json.dumps({"mcpServers": {"autocad-mcp": {"command": "node", "args": ["ac.js"]}}}), encoding="utf-8")
            gp.write_text("extensions:\n  solidworks-mcp:\n    enabled: true\n    type: stdio\n    cmd: node\n", encoding="utf-8")
            op.write_text(json.dumps({"mcp": {"cadcraft-mcp": {"type": "local", "command": ["cadcraft"]}}}), encoding="utf-8")
            mcp_client.register_external_mcp_clients(
                include_goose=True,
                include_opencode=True,
                jarvis_path=jp,
                goose_path=gp,
                opencode_path=op,
                user_data_dir=t / "data",
            )
            jd = json.loads(jp.read_text(encoding="utf-8"))
            self.assertIn("autocad-mcp", jd["mcpServers"])
            self.assertIn("windows-mcp", jd["mcpServers"])
            self.assertIn("playwright", jd["mcpServers"])
            gt = gp.read_text(encoding="utf-8")
            self.assertIn("solidworks-mcp:", gt)
            self.assertIn("windows-mcp:", gt)
            self.assertIn("playwright:", gt)
            od = json.loads(op.read_text(encoding="utf-8"))
            self.assertIn("cadcraft-mcp", od["mcp"])
            self.assertIn("windows-mcp", od["mcp"])
            self.assertIn("playwright", od["mcp"])

    def test_dani_3d_avatar_glb_and_component(self) -> None:
        import struct

        has_custom = (cfg.WEB_DIR / "assets" / "avatars" / "dani_avatar.glb").is_file()

        if has_custom:
            s_glb, h_glb, raw_glb = self._get("/assets/avatars/dani_avatar.glb")
            self.assertEqual(s_glb, 200)
            self.assertIn("model/gltf-binary", str(h_glb.get("Content-Type") or "").lower())
            self.assertTrue(raw_glb.startswith(b"glTF"))
            self.assertGreater(len(raw_glb), 1_500_000)
            json_len, _ = struct.unpack_from("<II", raw_glb, 12)
            gltf = json.loads(raw_glb[20 : 20 + json_len].decode("utf-8"))
            target_names = gltf["meshes"][0]["extras"]["targetNames"]
            for expected in (
                "mouthOpen",
                "jawOpen",
                "mouthSmile_L",
                "mouthSmile_R",
                "mouthWide",
                "eyeBlink_L",
                "eyeBlink_R",
                "browUp_L",
                "browUp_R",
            ):
                self.assertIn(expected, target_names)
            self.assertIn("daniLandmarks", gltf["asset"]["extras"])
            self.assertGreaterEqual(gltf["meshes"][0]["primitives"][0]["attributes"]["POSITION"], 0)
            self.assertEqual(len(gltf["meshes"][0]["primitives"][0]["targets"]), 9)

            s_comp, h_comp, raw_comp = self._get("/assets/avatars/dani_avatar.js")
            self.assertEqual(s_comp, 200)
            self.assertIn("javascript", str(h_comp.get("Content-Type") or "").lower())
            comp_js = raw_comp.decode("utf-8")
            for token in (
                "DaniAvatar",
                "AvatarViewport",
                "GLTFLoader",
                "mouthOpen",
                "jawOpen",
                "mouthSmile_L",
                "mouthSmile_R",
                "eyeBlink_L",
                "eyeBlink_R",
                "browUp_L",
                "browUp_R",
                "onBeforeCompile",
                "demoExpression",
            ):
                self.assertIn(token, comp_js)

        s_ldr, h_ldr, raw_ldr = self._get("/assets/vendor/three/addons/loaders/GLTFLoader.js")
        self.assertEqual(s_ldr, 200)
        self.assertIn("javascript", str(h_ldr.get("Content-Type") or "").lower())
        self.assertGreater(len(raw_ldr), 50_000)

        s_rosto, _, raw_rosto = self._get("/assets/visuais/rosto.js")
        self.assertEqual(s_rosto, 200)
        rosto_js = raw_rosto.decode("utf-8")
        self.assertIn('id: "rosto"', rosto_js)
        self.assertIn("JarvisVisuais.registrar", rosto_js)
        if has_custom:
            self.assertIn("Dani", rosto_js)
        else:
            self.assertIn("Rosto Neural", rosto_js)

        s_h, _, raw_h = self._get("/")
        self.assertEqual(s_h, 200)
        html = raw_h.decode("utf-8")
        if has_custom:
            self.assertIn('/assets/avatars/dani_avatar.js', html)
        else:
            self.assertNotIn('/assets/avatars/dani_avatar.js', html)
        for skin in ("tactical_emerald", "stark_gold", "crimson_ops", "arctic_cobalt", "violet_quantum"):
            self.assertIn(skin, html)

    def test_automation_guards_youtube_play_and_volume(self) -> None:
        from jarvis_core import mcp_client
        from jarvis_plugins import desktop_automation as dauto

        # 1) Playwright MCP uses isolated playwright_profile (never browser_profile locked by HUD Edge)
        mcp_cfg = mcp_client.load_mcp_config()
        pw_args = " ".join((mcp_cfg["mcpServers"]["playwright"]["args"]))
        self.assertIn("playwright_profile", pw_args)
        self.assertNotIn("browser_profile", pw_args)
        self.assertEqual(
            mcp_cfg["mcpServers"]["windows-mcp"].get("env", {}).get("WINDOWS_MCP_MAX_TREE_ELEMENTS"),
            "1200",
        )

        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            fake_logs = Path(td) / "logs"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                 mock.patch.object(dauto.cfg, "LOGS_DIR", fake_logs), \
                 mock.patch.object(dauto.rlog, "log_event"), \
                 mock.patch.object(dauto.rlog, "read_log_tail", return_value=[]):
                perms_mod.save_permissions({"apps": True, "internet": True, "dia_a_dia": True, "tela": True})

                # 2) generate_defect_log(open_in_notepad=True) invokes notepad.exe directly (never os.startfile -> VS Code)
                with mock.patch.object(dauto.subprocess, "Popen") as m_popen, \
                     mock.patch.object(dauto.os, "startfile", create=True) as m_start:
                    res_log = dauto.execute("generate_defect_log", summary="teste", open_in_notepad=True)
                    self.assertTrue(res_log["ok"])
                    m_popen.assert_called_once()
                    self.assertEqual(m_popen.call_args[0][0][0], "notepad.exe")
                    m_start.assert_not_called()

                # 3) desktop_automation blocks WhatsApp typing safely
                res_wa = dauto.execute("type_in_app", app_name="whatsapp", text="ola")
                self.assertFalse(res_wa["ok"])
                self.assertTrue(res_wa["blocked"])

                # 4) browser_control never overwrites unrelated active tab (e.g. Tripo) when opening YouTube
                fake_cfg = {"preferred_browser": "edge", "browser_reuse_tab": True}
                with mock.patch.object(bctrl.cfg, "load_config", return_value=fake_cfg), \
                     mock.patch.object(bctrl, "find_browser_window", return_value=(77, "Tripo Studio - Microsoft Edge")), \
                     mock.patch.object(bctrl, "_navigate_window_same_tab") as m_same, \
                     mock.patch.object(bctrl, "_open_url_in_new_tab_of_window", return_value=True) as m_new:
                    r_keep = bctrl.open_url("https://www.youtube.com", new_tab=False, prefer_site_hint="youtube")
                    self.assertTrue(r_keep["ok"])
                    self.assertFalse(r_keep["reused_tab"])
                    m_same.assert_not_called()
                    m_new.assert_called_once()

                # 5) youtube_controller separates system volume vs browser/YouTube volume
                with mock.patch.object(yt_mod.amix, "adjust_browser_volume", return_value={"ok": True, "reply": "br ok"}) as m_brv, \
                     mock.patch.object(yt_mod.amix, "adjust_system_volume", return_value={"ok": True, "reply": "sys ok"}) as m_sysv, \
                     mock.patch.object(yt_mod.bctrl, "find_browser_window", return_value=None):
                    self.assertTrue(yt_mod.control("youtube_volume_up")["ok"])
                    m_brv.assert_called_with("up", process_hint="", percent=None, step_pct=12)
                    self.assertTrue(yt_mod.control("system_volume_down")["ok"])
                    m_sysv.assert_called_with("down", percent=None, step_pct=10)

                # 6) youtube_controller DOM play_video matches visible title & play on home triggers play_video
                fake_snap = (
                    "12 | Hyperlink | Início | (60, 200)\n"
                    "34 | Hyperlink | Motor Gravitacional Explicado | (420, 380)\n"
                    "35 | Hyperlink | Outro Vídeo Legal | (840, 380)\n"
                )
                with mock.patch.object(yt_mod.bctrl, "find_browser_window", return_value=(99, "(12) YouTube - Microsoft Edge")), \
                     mock.patch.object(yt_mod.bctrl, "bring_window_to_foreground", return_value=True), \
                     mock.patch.object(yt_mod.dauto, "get_client_rect_screen", return_value=(0, 0, 1280, 720)), \
                     mock.patch.object(yt_mod.mcp_client, "call_server_tool") as m_mcp, \
                     mock.patch.object(yt_mod.time, "sleep"):
                    m_mcp.side_effect = [
                        {"ok": True, "text": fake_snap},
                        {"ok": True, "text": "clicked"},
                    ]
                    r_play = yt_mod.control("play", query="motor gravitacional")
                    self.assertTrue(r_play["ok"])
                    self.assertIn("Motor Gravitacional", r_play["reply"])
                    self.assertEqual(m_mcp.call_args_list[1][0][2], {"label": 34})

                # 7) youtube_controller next falls back to sidebar when tab title does not change
                with mock.patch.object(yt_mod.bctrl, "find_browser_window", return_value=(99, "Meu Video - YouTube - Edge")), \
                     mock.patch.object(yt_mod.bctrl, "bring_window_to_foreground", return_value=True), \
                     mock.patch.object(yt_mod.bctrl, "_get_window_title", return_value="Meu Video - YouTube - Edge"), \
                     mock.patch.object(yt_mod, "_focus_youtube_viewport", return_value=True), \
                     mock.patch.object(yt_mod, "_send_vk_combo"), \
                     mock.patch.object(yt_mod.dauto, "get_client_rect_screen", return_value=(0, 0, 1280, 720)), \
                     mock.patch.object(yt_mod.mcp_client, "call_server_tool", return_value={"ok": False}), \
                     mock.patch.object(yt_mod.dauto, "click_screen", return_value=True) as m_click, \
                     mock.patch.object(yt_mod.time, "sleep"):
                    r_nxt = yt_mod.control("next")
                    self.assertTrue(r_nxt["ok"])
                    m_click.assert_called_once()

                # 8) PT-BR matcher: separated system vs browser/YouTube volume + video selection
                with mock.patch.object(cexec, "execute_tool", return_value={"ok": True, "reply": "ok"}) as m_exec:
                    self.assertTrue(cexec.try_match_and_execute("aumenta o som")["ok"])
                    m_exec.assert_called_with("desktop_and_browser_control", {"action": "system_volume_up"})
                    self.assertTrue(cexec.try_match_and_execute("abaixa o som do navegador")["ok"])
                    m_exec.assert_called_with("desktop_and_browser_control", {"action": "browser_volume_down"})
                    self.assertTrue(cexec.try_match_and_execute("muta o youtube")["ok"])
                    m_exec.assert_called_with("desktop_and_browser_control", {"action": "youtube_mute"})
                    self.assertTrue(cexec.try_match_and_execute("coloca o volume do youtube em 40%")["ok"])
                    m_exec.assert_called_with("desktop_and_browser_control", {"action": "youtube_volume_set", "percent": 40})
                with mock.patch.object(cexec, "_youtube_control_action", return_value={"ok": True, "reply": "ok"}) as m_ytc:
                    self.assertTrue(cexec.try_match_and_execute("troca o vídeo")["ok"])
                    m_ytc.assert_called_with("next")
                    self.assertTrue(cexec.try_match_and_execute("dá play no segundo vídeo")["ok"])
                    m_ytc.assert_called_with("play_video", query="", index=2)
                    self.assertTrue(cexec.try_match_and_execute("abre o vídeo do motor gravitacional")["ok"])
                    m_ytc.assert_called_with("play_video", query="motor gravitacional", index=1)

    def test_dani_voice_vision_youtube_and_volume_separation(self) -> None:
        from jarvis_core import voice_engine as v_eng
        from jarvis_plugins import youtube_controller as yt_mod

        # 1) Dani Online voice registered & resolves cleanly in REST + Live
        self.assertIn("gemini_dani", v_eng.VOICE_CATALOG)
        spec_d = v_eng.VOICE_CATALOG["gemini_dani"]
        self.assertEqual(spec_d["group"], "online_gemini")
        self.assertEqual(spec_d["voice"], "Leda")
        self.assertEqual(v_eng.resolve_voice_command("trocar voz para dani"), "gemini_dani")
        self.assertEqual(v_eng.resolve_voice_command("trocar voz para dani", ai_mode="local"), "edge_thalita")
        self.assertEqual(glive._resolve_live_voice("gemini_dani"), ("Leda", "gemini_dani"))

        # 2) JSON-array Snapshot unwrapping + negative X monitor coordinate parsing
        escaped_snap = json.dumps([
            "Cursor Position: (-800, 300)\n"
            "41 | Hyperlink | Doom 3 BFG RTX 5090 4K | (-920, 410)\n"
            "42 | Hyperlink | Outro Vídeo Aleatório | (-500, 410)\n"
        ])
        cands = yt_mod._parse_dom_candidates(escaped_snap, rect=(-1366, 52, 1366, 768))
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0]["x"], -920)
        self.assertEqual(cands[0]["y"], 410)
        picked = yt_mod._pick_best_candidate(cands, query="Doom 3 RTX 5090")
        self.assertIsNotNone(picked)
        self.assertEqual(picked["label"], 41)

        # 3) Vision-grounded click on negative-X monitor when DOM misses
        with tempfile.TemporaryDirectory() as td:
            fake_pf = Path(td) / "permissions.json"
            with mock.patch.object(perms_mod, "PERMISSIONS_FILE", fake_pf), \
                 mock.patch.object(yt_mod.rlog, "log_event"), \
                 mock.patch.object(yt_mod.bctrl, "find_browser_window", return_value=(101, "(10) YouTube - Microsoft Edge")), \
                 mock.patch.object(yt_mod.bctrl, "bring_window_to_foreground", return_value=True), \
                 mock.patch.object(yt_mod.dauto, "get_client_rect_screen", return_value=(-1366, 52, 1366, 768)), \
                 mock.patch.object(yt_mod.mcp_client, "call_server_tool", return_value={"ok": False}), \
                 mock.patch.object(yt_mod, "_vision_find_video_click", return_value={"x": -683, "y": 436, "norm_x": 500, "norm_y": 500, "title": "Doom 3 BFG Edition RTX 5090 4K"}), \
                 mock.patch.object(yt_mod.dauto, "click_screen", return_value=True) as m_click, \
                 mock.patch.object(yt_mod.time, "sleep"):
                perms_mod.save_permissions({"internet": True, "tela": True})
                res_vis = yt_mod.play_video(query="Doom 3 RTX 5090")
                self.assertTrue(res_vis["ok"])
                self.assertIn("Doom 3 BFG", res_vis["reply"])
                m_click.assert_called_once_with(-683, 436)

                # 4) Never click a random grid video when query fails all 3 layers!
                m_click.reset_mock()
                with mock.patch.object(yt_mod, "_vision_find_video_click", return_value=None), \
                     mock.patch.object(yt_mod, "_resolve_youtube_watch_url", return_value=""):
                    res_miss = yt_mod.play_video(query="video_totalmente_inexistente_xyz")
                    self.assertFalse(res_miss["ok"])
                    m_click.assert_not_called()

    def test_voicestudio_clone_dani_routing_and_fallback(self) -> None:
        from jarvis_core import voice_engine as v_eng
        from jarvis_core import voicestudio_clone as vs_clone

        v_eng.clear_tts_cache()
        fake_wav = b"RIFF" + b"\x00" * 600

        # 1) When clone profile is available, gemini_dani uses VoiceStudio Vulkan directly
        with mock.patch.object(vs_clone, "is_available", return_value=True), \
             mock.patch.object(vs_clone, "synth_wav", return_value=fake_wav) as m_synth:
            voices = v_eng.list_voices()
            dani_v = next(v for v in voices if v["id"] == "gemini_dani")
            self.assertTrue(dani_v["clone_ready"])
            self.assertIn("Clonada", dani_v["label"])

            audio, mime, used, fb, reason = v_eng.synthesize_with_info("Olá teste de voz clonada", "gemini_dani", ai_mode="cloud_free")
            self.assertEqual(audio, fake_wav)
            self.assertEqual(mime, "audio/wav")
            self.assertEqual(used, "Dani Clonada (VoiceStudio Vulkan)")
            self.assertFalse(fb)
            self.assertEqual(reason, "ok:voicestudio_vulkan")
            m_synth.assert_called_once()

            # Second call hits in-memory TTS cache
            audio2, _m2, _u2, _fb2, reason2 = v_eng.synthesize_with_info("Olá teste de voz clonada", "gemini_dani", ai_mode="cloud_free")
            self.assertEqual(audio2, fake_wav)
            self.assertEqual(reason2, "cache:voicestudio_vulkan")
            self.assertEqual(m_synth.call_count, 1)

        # 2) When clone profile is NOT available, falls back cleanly to Gemini Leda online
        v_eng.clear_tts_cache()
        with mock.patch.object(vs_clone, "is_available", return_value=False), \
             mock.patch.object(v_eng, "_gemini_tts_wav", return_value=(fake_wav, "ok:gemini-test")) as m_gem:
            voices = v_eng.list_voices()
            dani_v = next(v for v in voices if v["id"] == "gemini_dani")
            self.assertFalse(dani_v["clone_ready"])
            audio3, _m3, used3, fb3, _r3 = v_eng.synthesize_with_info("Olá fallback", "gemini_dani", ai_mode="cloud_free")
            self.assertEqual(audio3, fake_wav)
            self.assertIn("Dani", used3)
            self.assertFalse(fb3)
            m_gem.assert_called_once_with("Olá fallback", "Leda")

    def test_v350_wsola_senses_safehands_cmd_and_ui(self) -> None:
        import numpy as np
        from jarvis_core import lesson_engine as leng, media_senses as msenses, voicestudio_clone as vs_clone

        # 1) WSOLA pitch-preserving speedup shortens duration
        sr = 24000
        t = np.linspace(0, 0.8, int(sr * 0.8), endpoint=False, dtype=np.float32)
        tone = 0.4 * np.sin(2 * np.pi * 225.0 * t)
        faster = vs_clone.wsola_time_scale(tone, sr, tempo=1.18)
        self.assertLess(faster.size, tone.size * 0.92)
        self.assertGreater(faster.size, tone.size * 0.72)

        # 2) media_senses helpers + /api/media/stream HTTP 206 byte range
        self.assertEqual(msenses.extract_youtube_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(msenses.extract_youtube_id("https://www.youtube.com/watch?v=MDsuxf-F-kQ&t=12"), "MDsuxf-F-kQ")
        txt, jt = msenses.extract_jump_tag("Ele mostra o custo aqui [t=42.5]")
        self.assertEqual(txt, "Ele mostra o custo aqui")
        self.assertEqual(jt, 42.5)
        with tempfile.TemporaryDirectory() as td:
            mdir = Path(td)
            sample_mp4 = mdir / "probe.mp4"
            sample_mp4.write_bytes(b"0123456789ABCDEF" * 8)
            with mock.patch.object(msenses, "MEDIA_DIR", mdir):
                req_r = urllib.request.Request(f"{self.base}/api/media/stream?name=probe.mp4", headers={"Range": "bytes=0-15"})
                with urllib.request.urlopen(req_r, timeout=5.0) as resp_r:
                    self.assertEqual(resp_r.status, 206)
                    self.assertEqual(resp_r.read(), b"0123456789ABCDEF")

        # 3) lesson_engine CRUD + ALL 5 SafeHandsRunner brakes (FakeHands — never moves real mouse!)
        class _FakeHands:
            def __init__(self, pos=(0, 0)):
                self.pos = pos
                self.clicks = []
            def get_cursor_pos(self):
                return self.pos
            def click(self, x, y):
                self.clicks.append((x, y))
                self.pos = (x, y)
                return True
            def type_text(self, text):
                return True
            def press_keys(self, keys):
                return True

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(leng, "LESSONS_DIR", Path(td)):
                saved = leng.save_lesson({"name": "Teste Fatura", "goal": "Abrir fatura", "app": "Edge", "steps": [{"t": 0, "action": "Clicar novo", "detail": "botão novo"}]})
                self.assertEqual(len(leng.list_lessons()), 1)
                self.assertTrue(leng.delete_lesson(saved["id"]))
                self.assertEqual(len(leng.list_lessons()), 0)

        # Brake: user_stop
        rs_stop = leng.SafeHandsRunner(hands=_FakeHands())
        rs_stop.stop_event.set()
        self.assertEqual(rs_stop.execute_actions("t", [{"type": "click", "x": 10, "y": 10, "label": "ok"}])["stop_reason"], "done")
        # Stop triggered mid-run via callback
        rs_stop2 = leng.SafeHandsRunner(hands=_FakeHands())
        orig_exec = rs_stop2.hands.click
        def _stop_after_first(x, y):
            orig_exec(x, y)
            rs_stop2.stop()
            return True
        rs_stop2.hands.click = _stop_after_first
        self.assertEqual(rs_stop2.execute_actions("t", [{"type": "click", "x": 10, "y": 10, "label": "a"}, {"type": "click", "x": 20, "y": 20, "label": "b"}])["stop_reason"], "user_stop")

        # Brake: mouse_grab (> 90 px)
        h_grab = _FakeHands((0, 0))
        orig_c2 = h_grab.click
        h_grab.click = lambda x, y: (orig_c2(x, y), setattr(h_grab, "pos", (x + 150, y)))[0] or True
        self.assertEqual(leng.SafeHandsRunner(hands=h_grab).execute_actions("g", [{"type": "click", "x": 10, "y": 10, "label": "a"}, {"type": "click", "x": 20, "y": 20, "label": "b"}])["stop_reason"], "mouse_grab")

        # Brake: turn_limit
        self.assertEqual(leng.SafeHandsRunner(hands=_FakeHands(), max_turns=2).execute_actions("l", [{"type": "wait", "seconds": 0.05}] * 4)["stop_reason"], "turn_limit")

        # Brake: time_limit
        clock = [0.0]
        def _fake_time():
            clock[0] += 10.0
            return clock[0]
        self.assertEqual(leng.SafeHandsRunner(hands=_FakeHands(), max_seconds=15.0, time_fn=_fake_time).execute_actions("tm", [{"type": "wait", "seconds": 0.05}] * 4)["stop_reason"], "time_limit")

        # Brake: never_click_guard
        r_nc = leng.SafeHandsRunner(hands=_FakeHands()).execute_actions("nc", [{"type": "click", "x": 10, "y": 10, "label": "Enviar pagamento"}])
        self.assertEqual(r_nc["state"], "awaiting_human_click")
        self.assertEqual(r_nc["stop_reason"], "never_click_guard")

        # 4) Semantic [CMD:...] tag handler
        with mock.patch.object(cexec, "_youtube_control_action", return_value={"ok": True, "reply": "yt ok"}) as m_yt:
            res_cmd = cexec.handle_semantic_cmd_tag("[CMD:youtube_play|RTX 5090]")
            self.assertIsNotNone(res_cmd)
            m_yt.assert_called_once_with("play_video", query="RTX 5090", index=1)
        self.assertIsNone(cexec.handle_semantic_cmd_tag("Resposta normal sem tag"))

        # 5) UI wiring assertions for v3.5.0
        s_h, _, raw_h = self._get("/")
        self.assertEqual(s_h, 200)
        html = raw_h.decode("utf-8")
        has_custom = (cfg.WEB_DIR / "assets" / "avatars" / "dani_avatar.glb").is_file()
        expected_voices_lbl = "CENTRAL DE VOZES (13)" if has_custom else "CENTRAL DE VOZES (12)"
        for needle in (
            "onboarding-wizard-modal", "senses-lessons-modal", "applyHudDensity",
            "isOwnVoice", "cv-tempo-slider", "playVoiceSample",
            "cv-folder-input", "pickCloneVoiceFolder", "pickMusicFolder",
            "checkGithubUpdate", "cm-update-btn", expected_voices_lbl,
        ):
            self.assertIn(needle, html)

    def test_voice_clone_folder_cloud_and_github_updater(self):
        from jarvis_core import voice_engine as ve
        # 1) Clone status exposes source_dir and source_audio_count
        s_c, _, raw_c = self._get("/api/voices/clone/status")
        self.assertEqual(s_c, 200)
        jc = json.loads(raw_c.decode("utf-8"))
        self.assertTrue(jc.get("ok"))
        self.assertIn("source_dir", jc)
        self.assertIn("source_audio_count", jc)

        # 2) GitHub updater rejects invalid repo format cleanly
        import urllib.error
        with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
            self._get("/api/system/check_update?repo=invalid-repo")
        self.assertEqual(ctx_bad.exception.code, 400)
        self.assertFalse(json.loads(ctx_bad.exception.read().decode("utf-8")).get("ok"))
        ctx_bad.exception.close()

        # 3) GitHub updater parses mocked release JSON and picks Setup_*.exe asset
        fake_rel = json.dumps({
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/org/repo/releases/tag/v9.9.9",
            "assets": [
                {"name": "portable.zip", "browser_download_url": "https://example.com/p.zip"},
                {"name": "Setup_JarvisTacticalClean_v9.9.9.exe", "browser_download_url": "https://example.com/setup.exe"},
            ],
        }).encode("utf-8")
        fake_resp = mock.MagicMock()
        fake_resp.read.return_value = fake_rel
        fake_resp.__enter__.return_value = fake_resp
        real_urlopen = urllib.request.urlopen
        def _route_urlopen(req, *a, **kw):
            u = req.full_url if hasattr(req, "full_url") else str(req)
            if "api.github.com" in u:
                return fake_resp
            return real_urlopen(req, *a, **kw)
        with mock.patch("urllib.request.urlopen", side_effect=_route_urlopen):
            s_u, _, raw_u = self._get("/api/system/check_update?repo=org/repo")
        self.assertEqual(s_u, 200)
        ju = json.loads(raw_u.decode("utf-8"))
        self.assertTrue(ju["ok"])
        self.assertTrue(ju["has_update"])
        self.assertEqual(ju["latest_version"], "9.9.9")
        self.assertEqual(ju["installer_url"], "https://example.com/setup.exe")

        # 4) Cloud clone TTS dispatches ElevenLabs / Cartesia cleanly when configured
        with mock.patch.object(ve, "_get_cloud_clone_cfg", return_value=("elevenlabs", "vid123", "k_test")):
            vlist = ve.list_voices()
            dani_v = next(v for v in vlist if v["id"] == "gemini_dani")
            self.assertTrue(dani_v["cloud_clone_active"])
            self.assertIn("ElevenLabs", dani_v["label"])
            fake_audio = b"\xff\xfb" + b"\x00" * 600
            mock_r = mock.MagicMock()
            mock_r.read.return_value = fake_audio
            mock_r.__enter__.return_value = mock_r
            with mock.patch("urllib.request.urlopen", return_value=mock_r):
                a_b, mime, lbl, rsn = ve._cloud_clone_tts("Ola Dani")
            self.assertEqual(a_b, fake_audio)
            self.assertEqual(mime, "audio/mpeg")
            self.assertIn("ElevenLabs", lbl)
            self.assertEqual(rsn, "ok:elevenlabs")

        with mock.patch.object(ve, "_get_cloud_clone_cfg", return_value=("cartesia", "cid123", "k_test")):
            fake_wav = b"RIFF" + b"\x00" * 600
            mock_r2 = mock.MagicMock()
            mock_r2.read.return_value = fake_wav
            mock_r2.__enter__.return_value = mock_r2
            with mock.patch("urllib.request.urlopen", return_value=mock_r2):
                a_b2, mime2, lbl2, rsn2 = ve._cloud_clone_tts("Ola Dani")
            self.assertEqual(a_b2, fake_wav)
            self.assertEqual(mime2, "audio/wav")
            self.assertIn("Cartesia", lbl2)
            self.assertEqual(rsn2, "ok:cartesia")

    def test_zero_state_local_ai_and_ping_isolation(self) -> None:
        # 1) /api/ping exposes data_dir and has_custom_avatar for instance isolation
        s_p, _, raw_p = self._get("/api/ping")
        self.assertEqual(s_p, 200)
        jp = json.loads(raw_p.decode("utf-8"))
        self.assertTrue(jp.get("data_dir"))
        self.assertIn("has_custom_avatar", jp)

        # 2) Fresh install stays locked to cloud_free even if Ollama already has models on the PC
        fake_ol = {"installed": True, "running": True, "models": ["qwen2.5:3b"], "disk_models": ["qwen2.5:3b"]}
        self.assertFalse(hud_server.hw_auto.is_local_ai_ready({"local_ai_installed": False}, fake_ol))
        self.assertTrue(hud_server.hw_auto.is_local_ai_ready({"local_ai_installed": True}, fake_ol))

        # 3) Frozen public build excludes gemini_dani when no clone is configured
        with mock.patch.object(v_eng.sys, "frozen", True, create=True), \
             mock.patch.object(v_eng, "_get_cloud_clone_cfg", return_value=("", "", "")), \
             mock.patch("jarvis_core.voicestudio_clone.is_available", return_value=False):
            pub_ids = [v["id"] for v in v_eng.list_voices()]
            self.assertNotIn("gemini_dani", pub_ids)
            self.assertEqual(len(pub_ids), 12)

    def test_bilingual_volume_and_voice_sample_en(self) -> None:
        # 1) Default config volume is 0.90 and language defaults to pt-BR
        self.assertAlmostEqual(float(cfg.DEFAULT_CONFIG["voice_output_volume"]), 0.90, places=2)
        self.assertEqual(cfg.DEFAULT_CONFIG["language"], "pt-BR")

        # 2) English system prompt selection
        p_en = hud_server._build_system_prompt("tactical", {"language": "en", "commander_name": "Alex"})
        self.assertIn("speaking English", p_en)
        self.assertIn("Alex", p_en)
        p_pt = hud_server._build_system_prompt("tactical", {"language": "pt-BR", "commander_name": "Alex"})
        self.assertIn("Português do Brasil", p_pt)

        # 3) English sample uses _en cache & English phrase
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(v_eng.cfg, "DATA_DIR", Path(td)), \
                 mock.patch.object(v_eng, "synthesize_with_info", return_value=(b"RIFF" + b"\x00" * 1500, "audio/wav", "Gemini Charon", False, "ok")) as m_syn:
                aud, mime, _k = v_eng.get_or_create_voice_sample("gemini_charon", lang="en")
                self.assertEqual(mime, "audio/wav")
                self.assertTrue(aud.startswith(b"RIFF"))
                self.assertIn("Hello! I am Charon", m_syn.call_args[0][0])
                self.assertTrue((Path(td) / "voice_samples" / "gemini_charon_en.wav").is_file())

    def test_setup_cloud_and_gemini_key_alias(self) -> None:
        mock_ok = {
            "ok": True,
            "message": "Mock OK",
            "model": "mock-model",
            "ai_mode": "cloud_free",
            "gemini_key_mask": "AIza••••••••1234",
        }
        with mock.patch.object(hud_server.hw_auto, "configure_free_cloud", return_value=mock_ok) as m_cfg:
            s1, _h1, raw1 = self._post_json("/api/setup/cloud", {"gemini_api_key": "AIzaFakeKey0001", "test_live": False})
            self.assertEqual(s1, 200)
            self.assertTrue(json.loads(raw1)["ok"])
            self.assertEqual(m_cfg.call_args_list[0].args[0], "AIzaFakeKey0001")

            s2, _h2, raw2 = self._post_json("/api/setup/gemini_key", {"key": "AIzaFakeKey0002", "test_live": True})
            self.assertEqual(s2, 200)
            self.assertTrue(json.loads(raw2)["ok"])
            self.assertEqual(m_cfg.call_args_list[1].args[0], "AIzaFakeKey0002")
            self.assertEqual(m_cfg.call_count, 2)

    def test_remote_qr_svg_and_morning_brief_bilingual(self) -> None:
        from jarvis_core import remote_access as r_acc
        from jarvis_core import morning_brief as m_br

        svg = r_acc._make_qr_svg("http://127.0.0.1:11441/?pair=ABCD1234")
        self.assertIn("<svg", svg)
        self.assertNotIn("QR indisponível", svg)
        self.assertTrue("<path" in svg or "<rect" in svg)

        with mock.patch.object(m_br.cfg, "load_config", return_value={"language": "pt-BR", "commander_name": "Alex"}):
            pt = m_br.build_morning_brief(mark_shown=False, include_news=False)
            self.assertTrue(pt["ok"])
            self.assertIn("Agora são", pt["text"])

        with mock.patch.object(m_br.cfg, "load_config", return_value={"language": "en", "commander_name": "Alex"}):
            en = m_br.build_morning_brief(mark_shown=False, include_news=False)
            self.assertTrue(en["ok"])
            self.assertIn("Systems are ready", en["text"])

    def test_full_english_localization_backend(self) -> None:
        from jarvis_core import cad_context as ccm
        from jarvis_core import hardware_autonomy as hw_a
        from jarvis_core import plugin_runtime as prun
        from jarvis_core import remote_access as r_acc
        from jarvis_core import voice_engine as v_eng

        # 1) System prompt has zero Portuguese headers when language=en
        p_en = hud_server._build_system_prompt("tactical", {"language": "en", "commander_name": "Alex"})
        for bad in ("[MODO DE CÉREBRO", "[PERMISSÕES GRANULARES", "[ROTEAMENTO DETERMINÍSTICO", "Português do Brasil"):
            self.assertNotIn(bad, p_en)
        self.assertIn("[LANGUAGE RULE", p_en)
        self.assertIn("English", p_en)

        # 2) All plugins return English help_speech & brief
        plugins_en = prun.list_plugins(lang="en")
        self.assertGreaterEqual(len(plugins_en), 20)
        for p in plugins_en:
            hs = str(p.get("help_speech") or "")
            br = str(p.get("brief") or "")
            for bad in ("Controla ", "Permite ", "Lê e grava", "Executa "):
                self.assertNotIn(bad, hs, msg=f"PT leak in plugin {p.get('name')} help_speech: {hs}")
                self.assertNotIn(bad, br, msg=f"PT leak in plugin {p.get('name')} brief: {br}")

        # 3) All voices return English label & desc
        voices_en = v_eng.list_voices(lang="en")
        self.assertGreaterEqual(len(voices_en), 12)
        for v in voices_en:
            lbl = str(v.get("label") or "")
            dsc = str(v.get("desc") or "")
            for bad in ("Grave", "Feminina", "Básica", "Voz online", "Alternativa"):
                self.assertNotIn(bad, lbl, msg=f"PT leak in voice {v.get('id')} label: {lbl}")
                self.assertNotIn(bad, dsc, msg=f"PT leak in voice {v.get('id')} desc: {dsc}")

        # 4) Hardware recommendation & local models catalog in English
        fake_hw = {"gpu_primary": {"name": "RTX 4070", "vram_gb": 12.0, "dedicated": True}, "ram_total_gb": 32.0}
        rec_en = hw_a.recommend_ai_profile(fake_hw, lang="en")
        for bad in ("Recomendado", "Nuvem", "Placa", "Memória"):
            self.assertNotIn(bad, str(rec_en.get("summary") or ""))
        models_en = hw_a.get_selectable_local_models(fake_hw, lang="en")
        self.assertGreater(len(models_en), 0)
        for m in models_en:
            for bad in ("Rápido", "Recomendado", "Pesado", "Equilibrado"):
                self.assertNotIn(bad, str(m.get("label") or ""))
                self.assertNotIn(bad, str(m.get("badge") or ""))

        # 5) CAD catalog names/taglines/workbenches translated cleanly
        cat_en = ccm.get_full_catalog(lang="en")
        for sw in cat_en.get("softwares") or []:
            for bad in ("Edição de Vídeo", "Orquestrador", "Chapa Metálica", "Soldagem & Perfis", "Desenho 2D", "Malha & Render", "Corte & Timeline"):
                self.assertNotIn(bad, str(sw.get("name") or ""))
                for wb in sw.get("workbenches") or []:
                    self.assertNotIn(bad, str(wb.get("name") or ""), msg=f"PT leak in WB of {sw.get('id')}: {wb.get('name')}")

        # 6) Remote login HTML in English
        with mock.patch("jarvis_core.config.load_config", return_value={"language": "en"}):
            html_en = r_acc.render_login_html().decode("utf-8", errors="replace")
        for bad in ("Acesso Remoto", "Digite a chave", "Conectar", "Chave inválida"):
            self.assertNotIn(bad, html_en)

        # 7) clean_text_for_speech replaces code blocks and URLs in English
        cleaned = v_eng.clean_text_for_speech("Check ```print(1)``` and https://example.com", lang="en")
        self.assertIn("code shown on screen", cleaned)
        self.assertIn("link on screen", cleaned)
        self.assertNotIn("código exibido", cleaned)
        self.assertNotIn("link na tela", cleaned)


if __name__ == "__main__":
    unittest.main()
