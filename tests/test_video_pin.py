import unittest
from unittest.mock import Mock, patch

from app import parse_hotkey, normalize_hotkey_spec
from video_pin import VideoPin, video_url, next_episode


class VideoPinTests(unittest.TestCase):
    def test_next_episode(self):
        pages = list(range(1, 39))
        self.assertEqual(next_episode(["BV123", 11, pages, []]), "https://www.bilibili.com/video/BV123/?p=12")
        self.assertIsNone(next_episode(["BV123", 38, pages, []]))
        self.assertIsNone(next_episode(["BV123", 1, [1], []]))
        self.assertIsNone(next_episode(None))
        self.assertEqual(next_episode(["BV123", 1, [1], ["BV123", "BV456"]]), "https://www.bilibili.com/video/BV456/")

    def test_share_and_part(self):
        self.assertEqual(video_url("【教程】 https://b23.tv/abc123?share=1"), "https://b23.tv/abc123")
        self.assertEqual(video_url("https://m.bilibili.com/video/BV123/?x=1&p=3&t=123"),
                         "https://www.bilibili.com/video/BV123?p=3")
        for invalid in ("", "https://b23.tv.example.org/a", "https://www.bilibili.com/account"):
            self.assertIsNone(video_url(invalid))

    def test_control_scope(self):
        pin = VideoPin(Mock(), parse_hotkey, {}, Mock())
        pin.player = Mock()
        pin.controls = Mock()
        pin.bound = [1101, 1102, 1103, 1104, 1105]
        self.assertFalse(pin.handle(1001))
        for key, action in zip(pin.bound, ("toggle", "back", "pass", "forward", "next")):
            self.assertTrue(pin.handle(key))
            if action == "pass":
                pin.controls.set_locked.assert_called_once()
            else:
                pin.player.commands.put.assert_called_with([action, 5])

    def test_custom_keys_and_step(self):
        self.assertEqual(normalize_hotkey_spec("F9", video=True), "F9")
        for spec in ("A", "F13"):
            with self.assertRaises(ValueError):
                normalize_hotkey_spec(spec, video=True)
        for i in range(1, 13):
            self.assertEqual(normalize_hotkey_spec(f"f{i}"), f"F{i}")
        pin = VideoPin(Mock(), parse_hotkey, {"video_seconds": 13, "video_back": "Ctrl+F9"}, Mock())
        pin.player = Mock()
        with patch("video_pin.ctypes.windll", create=True):
            self.assertIsNone(pin.bind(pin.options))
            self.assertIn(parse_hotkey("Ctrl+F9"), pin.combos())
            pin.handle(1102)
            pin.player.commands.put.assert_called_once_with(["back", 13])
            self.assertIn(parse_hotkey("F9"), pin.combos())
            self.assertTrue(pin.handle(1104))
            pin.player.commands.put.assert_called_with(["forward", 13])
            pin.unbind()
            self.assertFalse(pin.bound)

    def test_conflict_releases_partial_registration(self):
        pin = VideoPin(Mock(), parse_hotkey, {}, Mock())
        with patch("video_pin.ctypes.windll", create=True) as dll, \
                patch("video_pin.QInputDialog.getText", return_value=("https://b23.tv/abc", True)), \
                patch("video_pin.QMessageBox.warning") as warning:
            dll.user32.RegisterHotKey.side_effect = [True, False]
            pin.open("zh")
            dll.user32.UnregisterHotKey.assert_called_once_with(None, 1101)
            warning.assert_called_once()
            self.assertFalse(pin.bound)
            self.assertIsNone(pin.player)

    def test_episode_survives_share_parameters(self):
        self.assertEqual(video_url("https://www.bilibili.com/video/BV123/?spm_id_from=test&vd_source=test&p=11"),
                         "https://www.bilibili.com/video/BV123?p=11")

    def test_overlay_buttons_are_icon_only_and_keep_configured_hint(self):
        from PyQt6.QtWidgets import QApplication
        from video_pin import Controls
        app = QApplication.instance() or QApplication(["QuickAsk"])
        pin = VideoPin(Mock(), parse_hotkey, {"video_back": "Ctrl+F6", "video_seconds": 9}, Mock())
        with patch("video_pin.ctypes.windll", create=True):
            bar = Controls(pin, 1, (12, 48, 12))
            pin.controls = bar
            self.assertEqual(list(bar.buttons), ["toggle", "back", "forward", "next", "pass", "close"])
            self.assertTrue(all(not button.text() for button in bar.buttons.values()))
            self.assertLessEqual(bar.bar.geometry().right(), bar.width() - 1)
            self.assertLess(bar.bar.y(), 15)
            back = bar.buttons["back"]
            self.assertIn("Ctrl+F6", back.accessibleName())
            self.assertIn("9s", back.accessibleName())
            self.assertGreaterEqual(back.delay.interval(), 700)
            pin.update_icon(False)
            self.assertFalse(bar.buttons["toggle"].paused)
            pin.update_icon(True)
            self.assertTrue(bar.buttons["toggle"].paused)
            bar.deleteLater()
            app.processEvents()
