"""Exercise the actual WebEngine layout with a local, offline Gemini configuration."""
import os
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import app
from ui_popup import QuickAskPopup


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Requires offscreen Qt")
class TestUsageLayout(unittest.TestCase):
    @patch("providers._build_url_opener", side_effect=AssertionError("Unexpected network request"))
    @patch.object(QuickAskPopup, "check_network_async")
    def test_shortcuts_fit_with_usage(self, check_network, opener):
        application = QApplication.instance() or QApplication(["test"])
        cfg = app.build_default_config("zh")
        cfg["ui"]["theme"] = "light"
        cfg["providers"] = {"google": dict(type="gemini", api_key="fake")}
        cfg["models"] = [dict(id="g", provider="google", label="Gemini 3.5 Flash Lite")]
        cfg["default_model"] = "g"
        popup = QuickAskPopup(cfg)
        counts = dict(requests=0, reported=0, tokens=0)
        popup.usage_summary = lambda _: dict(today=counts, all=counts)
        try:
            popup.show()
            for width, height in [(640, 440), (340, 210)]:
                popup.resize(width, height)
                # Wait for both asynchronous WebChannel data and the new viewport.
                for _ in range(60):
                    QTest.qWait(100)
                    loop = QEventLoop()
                    result = []
                    popup.web.page().runJavaScript("""
                        (() => {
                          if (typeof composerHints === 'undefined' ||
                              !btnUsage.querySelector('svg') || btnUsage.innerText.trim() ||
                              !btnUsage.getAttribute('aria-label')?.includes('查看本机用量') ||
                              !usageDetails.textContent.includes('今天还没有请求') ||
                              modelLabel.textContent !== 'Gemini 3.5 Flash Lite') return false;
                          const hints = composerHints.getBoundingClientRect();
                          const agent = btnAgentMode.getBoundingClientRect();
                          const hero = document.querySelector('.hero-greeting').getBoundingClientRect();
                          const usage = btnUsage.getBoundingClientRect();
                          if (innerWidth !== WIDTH || usage.width < 24 || usage.height < 24 ||
                              agent.right > innerWidth || usage.right > agent.left) return false;
                          if (innerWidth <= 610) return hints.width === 0 && agent.width > 0;
                          return hints.width > 0 &&
                            composerHints.children.length === 3 &&
                            (agent.right <= hints.left + 1 || agent.bottom <= hints.top + 1) &&
                            hero.bottom <= document.querySelector('.composer-wrap').getBoundingClientRect().top + 1 &&
                            [...composerHints.children].every(el => {
                              const r = el.getBoundingClientRect();
                              return r.width > 0 && r.left >= hints.left - 1 &&
                                r.right <= hints.right + 1 && r.right <= innerWidth && r.bottom <= innerHeight;
                            });
                        })()
                    """.replace("WIDTH", str(popup.web.width())), lambda v: (result.append(v), loop.quit()))
                    QTimer.singleShot(1000, loop.quit)
                    loop.exec()
                    if result == [True]:
                        break
                self.assertEqual(result, [True], (width, height))
            opener.assert_not_called()
        finally:
            popup.close()
            application.processEvents()

    @patch.object(QuickAskPopup, "check_network_async")
    def test_plan_dialog_centered_and_dismissible(self, check_network):
        application = QApplication.instance() or QApplication(["test"])
        popup = QuickAskPopup(app.build_default_config("zh"))
        actions = []
        popup.chatgpt_plan_requested.connect(actions.append)

        def evaluate(script):
            result = []
            loop = QEventLoop()
            popup.web.page().runJavaScript(script, lambda v: (result.append(v), loop.quit()))
            QTimer.singleShot(1500, loop.quit)
            loop.exec()
            return result[0]

        try:
            popup.show()
            for _ in range(60):
                QTest.qWait(100)
                if popup._web_ready:
                    break
            self.assertTrue(popup._web_ready)
            evaluate("QuickAskUI.onChatGPTPlan({connected:true, first:true})")
            for width, height in [(720, 460), (340, 210)]:
                popup.resize(width, height)
                QTest.qWait(200)
                self.assertTrue(evaluate("""
                    (() => {
                        const el = document.getElementById('planWelcome');
                        const r = el.getBoundingClientRect();
                        const b = document.getElementById('planGotIt').getBoundingClientRect();
                        return el.open && r.left > 0 && r.top > 0 &&
                            Math.abs(r.left + r.right - innerWidth) < 2 &&
                            Math.abs(r.top + r.bottom - innerHeight) < 2 &&
                            el.scrollWidth <= el.clientWidth && b.bottom < r.bottom;
                    })()
                """), (width, height))
            evaluate("document.getElementById('planGotIt').click()")
            for _ in range(40):
                QTest.qWait(50)
                if "welcome" in actions:
                    break
            self.assertFalse(evaluate("document.getElementById('planWelcome').open"))
            self.assertEqual(actions.count("welcome"), 1)
        finally:
            popup.close()
            application.processEvents()
