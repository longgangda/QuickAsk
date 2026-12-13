"""Offline WebEngine regression tests for LeiBox UI updates:
- English dark theme at minimum 340x210 viewport
- ASCII sharks default (classic ocean removed) & fish +/- stepper
- Glass tools menu open/rotate/selection/horizontal bounds
- Reduced-motion (prefers-reduced-motion: reduce) end-to-end check
"""
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import app
from ui_popup import QuickAskPopup


def _run_js(popup: QuickAskPopup, script: str, timeout_ms: int = 1500):
    loop = QEventLoop()
    result = []
    popup.web.page().runJavaScript(script, lambda v: (result.append(v), loop.quit()))
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    return result[0] if result else None


def _make_offline_en_dark_popup() -> QuickAskPopup:
    cfg = app.build_default_config("en")
    cfg["ui"]["theme"] = "dark"
    cfg["providers"] = {"google": dict(type="gemini", api_key="fake")}
    cfg["models"] = [dict(id="g", provider="google", label="Gemini 3.5 Flash Lite")]
    cfg["default_model"] = "g"
    popup = QuickAskPopup(cfg)
    counts = dict(requests=0, reported=0, tokens=0)
    popup.usage_summary = lambda _: dict(today=counts, all=counts)
    return popup


def _wait_ready(popup: QuickAskPopup, width: int, height: int) -> None:
    popup.resize(width, height)
    for _ in range(60):
        QTest.qWait(100)
        ready = _run_js(
            popup,
            f"""
            (() => {{
              return typeof btnComposerTools !== 'undefined'
                && typeof btnUsage !== 'undefined'
                && document.documentElement.dataset.theme === 'dark'
                && innerWidth === {popup.web.width()}
                && innerHeight === {popup.web.height()}
                && modelLabel.textContent === 'Gemini 3.5 Flash Lite';
            }})()
            """,
        )
        if ready is True:
            return
    raise AssertionError(f"Popup did not become ready at {width}x{height}")


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Requires offscreen Qt")
class TestLeiboxUI(unittest.TestCase):
    @patch.object(QuickAskPopup, "check_network_async")
    def test_dot_grid_draws_before_next_frame(self, _check_network):
        type(self).application = QApplication.instance() or QApplication(["test"])
        popup = _make_offline_en_dark_popup()
        try:
            popup.show()
            _wait_ready(popup, 340, 210)
            for width, height in ((340, 210), (640, 430)):
                _wait_ready(popup, width, height)
                result = _run_js(popup, """
                    (() => {
                      QuickAskUI.setBackgroundScenePreview('ascii');
                      QuickAskUI.setBackgroundScenePreview('matrix');
                      const canvas = document.getElementById('sharkCanvas');
                      const pixels = canvas.getContext('2d').getImageData(
                        0, 0, canvas.width, canvas.height).data;
                      return [QuickAskUI.getOceanMetrics().scene,
                        pixels.some((v, i) => i % 4 === 3 && v > 0),
                        document.querySelector('#bgSceneDockTabs .active').textContent];
                    })()
                """)
                self.assertEqual(result, ["matrix", True, "Breathing dots"])
        finally:
            popup.close()
            self.application.processEvents()

    @patch("providers._build_url_opener", side_effect=AssertionError("Unexpected network request"))
    @patch.object(QuickAskPopup, "check_network_async")
    def test_en_dark_340x210_ascii_fish_stepper_and_glass_tools(self, _check_network, opener):
        type(self).application = QApplication.instance() or QApplication(["test"])
        popup = _make_offline_en_dark_popup()
        try:
            popup.show()
            _wait_ready(popup, 340, 210)

            # 1. Default scene is ASCII sharks; classic 'ocean' is removed.
            scene_info = _run_js(
                popup,
                """
                (() => {
                  const catalog = (window.QuickAskBackgrounds?.SCENE_CATALOG || []).map(s => s.id);
                  const activeTab = document.querySelector('#bgSceneDockTabs .bg-scene-tab.active')?.dataset?.bgScene || '';
                  const hints = composerHints.getBoundingClientRect();
                  const usage = btnUsage.getBoundingClientRect();
                  const agent = btnAgentMode.getBoundingClientRect();
                  return {
                    theme: document.documentElement.dataset.theme,
                    catalog,
                    activeTab,
                    hasFishRange: !!document.getElementById('inpFishCount'),
                    hintsWidth: hints.width,
                    usageW: usage.width,
                    usageH: usage.height,
                    agentRight: agent.right,
                    innerWidth,
                    innerHeight,
                  };
                })()
                """,
            )
            self.assertIsInstance(scene_info, dict, scene_info)
            self.assertEqual(scene_info["theme"], "dark")
            self.assertIn("ascii", scene_info["catalog"])
            self.assertNotIn("ocean", scene_info["catalog"])
            self.assertEqual(scene_info["activeTab"], "ascii")
            self.assertFalse(scene_info["hasFishRange"])
            self.assertEqual(scene_info["hintsWidth"], 0)
            self.assertGreaterEqual(scene_info["usageW"], 24)
            self.assertGreaterEqual(scene_info["usageH"], 24)
            self.assertLessEqual(scene_info["agentRight"], scene_info["innerWidth"] + 1)

            # 2. Fish stepper +/- works and ocean popover stays inside 340x210 viewport.
            fish_info = _run_js(
                popup,
                """
                (() => {
                  btnOceanDock.click();
                  const pop = oceanPopover.getBoundingClientRect();
                  const before = Number(valFishCount.textContent);
                  btnFishPlus.click();
                  const afterPlus = Number(valFishCount.textContent);
                  btnFishMinus.click();
                  const afterMinus = Number(valFishCount.textContent);
                  const overflowX = oceanPopover.scrollWidth - oceanPopover.clientWidth;
                  btnOceanDock.click();
                  return {
                    before,
                    afterPlus,
                    afterMinus,
                    popLeft: pop.left,
                    popRight: pop.right,
                    popTop: pop.top,
                    popBottom: pop.bottom,
                    overflowX,
                    innerWidth,
                    innerHeight,
                  };
                })()
                """,
            )
            self.assertIsInstance(fish_info, dict, fish_info)
            self.assertEqual(fish_info["afterPlus"], fish_info["before"] + 1)
            self.assertEqual(fish_info["afterMinus"], fish_info["before"])
            self.assertGreaterEqual(fish_info["popLeft"], 0)
            self.assertLessEqual(fish_info["popRight"], fish_info["innerWidth"] + 1)
            self.assertLessEqual(fish_info["overflowX"], 1)

            # 3. Glass tools menu: open, plus rotates 45deg, no horizontal overflow, light selection.
            _run_js(popup, "btnComposerTools.click();")
            QTest.qWait(260)
            tools_info = _run_js(
                popup,
                """
                (() => {
                  const panel = composerToolsPanel;
                  const pr = panel.getBoundingClientRect();
                  const svgTransform = getComputedStyle(btnComposerTools.querySelector('svg')).transform;
                  const items = [...panel.querySelectorAll('.composer-tool-item')].map(el => {
                    const r = el.getBoundingClientRect();
                    return { id: el.id, w: r.width, h: r.height, left: r.left, right: r.right };
                  });
                  btnScreenShare.click();
                  const closedAfterToggle = panel.hidden;
                  btnComposerTools.click();
                  const activeBg = getComputedStyle(btnScreenShare).backgroundImage;
                  const pressed = btnScreenShare.getAttribute('aria-pressed');
                  btnScreenShare.click();
                  return {
                    closedAfterToggle,
                    hiddenAfterClose: panel.hidden,
                    svgTransform,
                    panelLeft: pr.left,
                    panelRight: pr.right,
                    panelTop: pr.top,
                    panelBottom: pr.bottom,
                    scrollW: panel.scrollWidth,
                    clientW: panel.clientWidth,
                    overflowX: panel.scrollWidth - panel.clientWidth,
                    items,
                    pressed,
                    activeBg,
                    innerWidth,
                    innerHeight,
                  };
                })()
                """,
            )
            self.assertIsInstance(tools_info, dict, tools_info)
            self.assertTrue(tools_info["closedAfterToggle"])
            self.assertTrue(tools_info["hiddenAfterClose"])
            self.assertNotEqual(tools_info["svgTransform"], "none")
            self.assertGreaterEqual(tools_info["panelLeft"], 0)
            self.assertLessEqual(tools_info["panelRight"], tools_info["innerWidth"] + 1)
            self.assertGreaterEqual(tools_info["panelTop"], 0)
            self.assertLessEqual(tools_info["panelBottom"], tools_info["innerHeight"] + 1)
            self.assertLessEqual(tools_info["overflowX"], 1)
            self.assertEqual(len(tools_info["items"]), 3)
            self.assertEqual(tools_info["pressed"], "true")
            self.assertIn("gradient", tools_info["activeBg"])

            opener.assert_not_called()
        finally:
            popup.close()
            self.application.processEvents()

    def test_prefers_reduced_motion_end_to_end(self):
        """Spawn an isolated offscreen process with Chromium's --force-prefers-reduced-motion."""
        probe = r"""
import json, sys
from unittest.mock import patch
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
import app
from ui_popup import QuickAskPopup

def run_js(popup, script):
    loop = QEventLoop()
    out = []
    popup.web.page().runJavaScript(script, lambda v: (out.append(v), loop.quit()))
    QTimer.singleShot(1500, loop.quit)
    loop.exec()
    return out[0] if out else None

with patch("providers._build_url_opener", side_effect=AssertionError("Unexpected network request")), \
     patch.object(QuickAskPopup, "check_network_async"):
    qt_app = QApplication.instance() or QApplication(["test"])
    cfg = app.build_default_config("en")
    cfg["ui"]["theme"] = "dark"
    cfg["providers"] = {"google": dict(type="gemini", api_key="fake")}
    cfg["models"] = [dict(id="g", provider="google", label="Gemini 3.5 Flash Lite")]
    cfg["default_model"] = "g"
    popup = QuickAskPopup(cfg)
    counts = dict(requests=0, reported=0, tokens=0)
    popup.usage_summary = lambda _: dict(today=counts, all=counts)
    try:
        popup.show()
        popup.resize(340, 210)
        for _ in range(60):
            QTest.qWait(100)
            if run_js(popup, "typeof btnComposerTools !== 'undefined' && modelLabel.textContent === 'Gemini 3.5 Flash Lite'") is True:
                break
        run_js(popup, "btnComposerTools.click();")
        QTest.qWait(60)
        probe_data = run_js(popup, '''
            (() => {
              const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
              const panelStyle = getComputedStyle(composerToolsPanel);
              const svgStyle = getComputedStyle(btnComposerTools.querySelector('svg'));
              const grid = document.createElement('span');
              grid.className = 'think-grid';
              document.body.appendChild(grid);
              const beforeAnim = getComputedStyle(grid, '::before').animationName;
              const afterAnim = getComputedStyle(grid, '::after').animationName;
              grid.remove();
              const bg1 = window.QuickAskUI?.getOceanMetrics?.() || null;
              return {
                reduced,
                panelAnim: panelStyle.animationName,
                svgTrans: svgStyle.transitionDuration,
                beforeAnim,
                afterAnim,
                bg1,
              };
            })()
        ''')
        QTest.qWait(350)
        bg2 = run_js(popup, "window.QuickAskUI?.getOceanMetrics?.() || null")
        probe_data["bg2"] = bg2
        print("REDUCED_MOTION_RESULT:" + json.dumps(probe_data))
    finally:
        popup.close()
        qt_app.processEvents()
"""
        env = os.environ.copy()
        env["QT_QPA_PLATFORM"] = "offscreen"
        existing_flags = env.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
        flag = "--force-prefers-reduced-motion"
        env["QTWEBENGINE_CHROMIUM_FLAGS"] = f"{existing_flags} {flag}".strip() if flag not in existing_flags else existing_flags

        proc = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=env,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}")
        marker = "REDUCED_MOTION_RESULT:"
        payload_line = next((line for line in proc.stdout.splitlines() if line.startswith(marker)), "")
        self.assertTrue(payload_line, f"Missing probe output:\n{proc.stdout}\n{proc.stderr}")
        data = json.loads(payload_line[len(marker):])

        self.assertTrue(data["reduced"], data)
        self.assertEqual(data["panelAnim"], "none", data)
        self.assertEqual(data["beforeAnim"], "none", data)
        self.assertEqual(data["afterAnim"], "none", data)
        self.assertIn(data["svgTrans"], ("0s", "0.001s"), data)
        self.assertIsInstance(data.get("bg1"), dict, data)
        self.assertIsInstance(data.get("bg2"), dict, data)
        self.assertEqual(data["bg1"]["scene"], "ascii", data)
        self.assertEqual(data["bg1"]["frames"], data["bg2"]["frames"], data)


if __name__ == "__main__":
    unittest.main()
