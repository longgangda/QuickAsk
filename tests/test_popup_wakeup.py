"""Verify the real WebEngine shell when a hidden popup is restored."""
import os
import unittest
from unittest.mock import patch

from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import app
from ui_popup import QuickAskPopup


class TestPopupWakeup(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Requires offscreen Qt")
    @patch.object(QuickAskPopup, "check_network_async")
    def test_restore_keeps_shell_visible(self, _network):
        # Keep WebEngine on the same QApplication across test modules.
        type(self).application = QApplication.instance() or QApplication(["test"])
        popup = QuickAskPopup(app.build_default_config("zh"))
        try:
            popup.open_with_context(reset_chat=False)
            for _ in range(100):
                if popup._web_ready:
                    break
                QTest.qWait(50)
            self.assertTrue(popup._web_ready)
            popup.hide_popup()
            popup.open_with_context(reset_chat=False, center_screen=True)
            # Queue directly after openContext, before a short animation could finish.
            result = []
            popup.web.page().runJavaScript("""
                (() => {
                  const shell = document.getElementById('shell');
                  return getComputedStyle(shell).opacity === '1' &&
                    !shell.getAnimations().some(animation =>
                      animation.effect.getKeyframes().some(frame => Number(frame.opacity) < 1));
                })()
            """, result.append)
            for _ in range(100):
                if result:
                    break
                QTest.qWait(25)
            self.assertEqual(result, [True])
        finally:
            popup.close()
            popup.deleteLater()
            self.application.processEvents()
