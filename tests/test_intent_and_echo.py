"""
Prompt 10 regression test: 25-sentence mangled-STT + conversation + anti-echo suite,
plus Prompt 07 YouTube channel allowlist check.
"""
from __future__ import annotations

import unittest
from unittest import mock

from jarvis_core import intent_eval as ie
from jarvis_core import media_senses as msenses


class IntentEchoAndChannelTests(unittest.TestCase):
    def test_12_mangled_stt_commands(self) -> None:
        self.assertEqual(len(ie.MANGLED_COMMAND_CASES), 12)
        for phrase, exp_act, exp_det in ie.MANGLED_COMMAND_CASES:
            act, det = ie.classify_mangled_intent(phrase)
            self.assertEqual((act, det), (exp_act, exp_det), f"Failed on: {phrase!r}")

    def test_8_normal_conversations_stay_untouched(self) -> None:
        self.assertEqual(len(ie.CONVERSATION_CASES), 8)
        for phrase in ie.CONVERSATION_CASES:
            act, _ = ie.classify_mangled_intent(phrase)
            self.assertIsNone(act, f"Should stay conversation: {phrase!r} -> {act}")

    def test_5_echo_lines_dropped_and_stop_always_passes(self) -> None:
        self.assertEqual(len(ie.ECHO_CASES), 5)
        for heard, spoken, is_spk, secs in ie.ECHO_CASES:
            self.assertTrue(
                ie.is_own_voice(heard, spoken, is_speaking=is_spk, secs_since_end=secs),
                f"Echo should be dropped: {heard!r}",
            )
        # Stop words ALWAYS pass, even while speaking!
        for stop_cmd in ("stop", "para", "pare", "wait", "espera"):
            self.assertFalse(ie.is_own_voice(stop_cmd, "Clicando em nova fatura", is_speaking=True, secs_since_end=0.0))
        # Short real reply outside 2s window passes
        self.assertFalse(ie.is_own_voice("ok done", "Clicando em nova fatura", is_speaking=False, secs_since_end=3.5))

    def test_youtube_channel_allowlist_refuses_foreign_channel(self) -> None:
        fake_ydl = mock.MagicMock()
        fake_ydl.__enter__.return_value.extract_info.return_value = {
            "channel_id": "UC_FOREIGN_CHANNEL_999999",
            "title": "Other Channel",
            "is_live": False,
            "duration": 120,
        }
        with mock.patch("jarvis_core.permissions.is_allowed", return_value=True), \
             mock.patch("yt_dlp.YoutubeDL", return_value=fake_ydl):
            res = msenses.fetch_youtube_video(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                allowed_channels=["UC_MY_OWN_CHANNEL_123456"],
            )
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("refused"))
        fake_ydl.__enter__.return_value.download.assert_not_called()


if __name__ == "__main__":
    unittest.main()
