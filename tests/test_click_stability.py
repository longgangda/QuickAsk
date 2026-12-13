"""Regression tests for shared click-rendering stability in transparent QWebEngineView."""
import os
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import app
import platform_utils
from ui_popup import QuickAskPopup


def _run_js(popup: QuickAskPopup, script: str, timeout_ms: int = 1500):
    loop = QEventLoop()
    out = []
    popup.web.page().runJavaScript(script, lambda v: (out.append(v), loop.quit()))
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    return out[0] if out else None


class TestPopupRendering(unittest.TestCase):
    def test_chromium_flags_preserved(self):
        with patch.dict(os.environ, {}, clear=True):
            app._configure_webengine_chromium_flags()
            self.assertNotIn("QTWEBENGINE_CHROMIUM_FLAGS", os.environ)
            flags = "--force-prefers-reduced-motion --enable-gpu-rasterization"
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = flags
            app._configure_webengine_chromium_flags()
            self.assertEqual(os.environ["QTWEBENGINE_CHROMIUM_FLAGS"], flags)

    def test_native_frame_selection(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(
            platform_utils, "is_windows11_native", return_value=True
        ) as win11, patch("ui_popup.QGuiApplication.platformName", return_value="windows") as platform:
            self.assertTrue(QuickAskPopup._use_native_opaque_frame())
            with patch.dict(os.environ, {"QUICKASK_TRANSLUCENT_POPUP": "1"}):
                self.assertFalse(QuickAskPopup._use_native_opaque_frame())
            platform.return_value = "offscreen"
            self.assertFalse(QuickAskPopup._use_native_opaque_frame())
            platform.return_value = "windows"
            win11.return_value = False
            self.assertFalse(QuickAskPopup._use_native_opaque_frame())

    def test_native_opacity_clamped(self):
        from unittest.mock import Mock

        popup = Mock(_native_frame=True)
        for value, expected in ((0, 0.55), (92, 0.92), (100, 0.98)):
            QuickAskPopup._sync_native_window_opacity(popup, value)
            popup.setWindowOpacity.assert_called_with(expected)
        popup.setWindowOpacity.reset_mock()
        popup._native_frame = False
        QuickAskPopup._sync_native_window_opacity(popup, 80)
        popup.setWindowOpacity.assert_not_called()


class TestClickStabilityWebEngine(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Requires offscreen Qt")
    @patch("providers._build_url_opener", side_effect=AssertionError("Unexpected network request"))
    @patch.object(QuickAskPopup, "check_network_async")
    def test_shared_layers_and_active_click_no_compositor_thrash(self, _check_network, _opener):
        type(self).application = QApplication.instance() or QApplication(["test"])
        cfg = app.build_default_config("zh")
        cfg["providers"] = {"google": dict(type="gemini", api_key="fake")}
        cfg["models"] = [
            dict(id="g1", provider="google", label="Mock A"),
            dict(id="g2", provider="google", label="Mock B"),
        ]
        cfg["default_model"] = "g1"
        popup = QuickAskPopup(cfg)
        counts = dict(requests=0, reported=0, tokens=0)
        popup.usage_summary = lambda _: dict(today=counts, all=counts)
        try:
            popup.resize(680, 460)
            popup.show()
            for _ in range(100):
                if popup._web_ready:
                    break
                QTest.qWait(50)
            self.assertTrue(popup._web_ready)

            # 1. 顶栏、输入区与模型菜单不再强制 translateZ(0)，工具钮与弹层不再触发 backdrop-filter RenderPass
            info = _run_js(
                popup,
                """
                (() => {
                  const topbar = getComputedStyle(document.getElementById('topbar'));
                  const composerWrap = getComputedStyle(document.querySelector('.composer-wrap'));
                  const modelMenu = getComputedStyle(document.getElementById('modelMenu'));
                  const toolsBtn = getComputedStyle(document.getElementById('btnComposerTools'));
                  const toolsPanel = getComputedStyle(document.getElementById('composerToolsPanel'));
                  return {
                    shellShape: getComputedStyle(document.getElementById('shell')).cornerShape || 'round',
                    nativeFrame: document.documentElement.classList.contains('native-frame'),
                    topbarTransform: topbar.transform,
                    composerWrapTransform: composerWrap.transform,
                    modelMenuTransform: modelMenu.transform,
                    toolsBtnBackdrop: toolsBtn.backdropFilter,
                    toolsPanelBackdrop: toolsPanel.backdropFilter,
                  };
                })()
                """,
            )
            self.assertIsInstance(info, dict, info)
            self.assertIn(info["shellShape"], ("round", "superellipse(1)"), info)
            self.assertFalse(info["nativeFrame"])
            self.assertTrue(popup.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
            self.assertEqual(info["topbarTransform"], "none", info)
            self.assertEqual(info["composerWrapTransform"], "none", info)
            self.assertEqual(info["modelMenuTransform"], "none", info)
            self.assertEqual(info["toolsBtnBackdrop"], "none", info)
            self.assertEqual(info["toolsPanelBackdrop"], "none", info)

            # 2. 按压按钮时不触发 :active transform 合成层提升
            pin_rect = _run_js(
                popup,
                "(() => { const b = btnPin.getBoundingClientRect(); return {x: Math.round((b.left+b.right)/2), y: Math.round((b.top+b.bottom)/2)}; })()",
            )
            target = popup.web.focusProxy() or popup.web
            pt = QPoint(pin_rect["x"], pin_rect["y"])
            QTest.mousePress(target, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
            QTest.qWait(40)
            active_transform = _run_js(popup, "getComputedStyle(document.getElementById('btnPin')).transform")
            QTest.mouseRelease(target, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
            self.assertEqual(active_transform, "none")

            # 3. 模型菜单关闭状态下，点击无关按钮不再无条件改写 btnModel 的 data-open 属性
            mutations = _run_js(
                popup,
                """
                (() => {
                  let count = 0;
                  const obs = new MutationObserver(() => { count++; });
                  obs.observe(document.getElementById('btnModel'), { attributes: true, attributeFilter: ['data-open'] });
                  document.getElementById('btnPin').click();
                  document.getElementById('btnPin').click();
                  count += obs.takeRecords().length;
                  obs.disconnect();
                  return count;
                })()
                """,
            )
            self.assertEqual(mutations, 0)
        finally:
            popup.close()
            self.application.processEvents()


if __name__ == "__main__":
    unittest.main()
