# -*- coding: utf-8 -*-
"""QuickAsk 单元测试套件（配置、多轮上下文、本地文件、扫描降级、热键与 Chrome 83 守卫）。"""

import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app as qa_app
from capture import ForegroundWindowInfo
import providers
import ui_popup

from PyQt6.QtCore import Qt as _QtCoreQt
from PyQt6.QtWidgets import QApplication as _QAppInit

if _QAppInit.instance() is None:
    _QAppInit.setAttribute(_QtCoreQt.ApplicationAttribute.AA_ShareOpenGLContexts, True)


class TestQuickAskSuite(unittest.TestCase):
    def test_load_config_valid_and_zero_models_allowed(self):
        # 脱离本地私有 config.json，直接校验仓库自带的 config.example.json，确保 CI 环境零依赖通过
        cfg = qa_app.load_config(ROOT / "config.example.json")
        self.assertEqual(cfg["default_model"], "gpt-4o-mini")
        self.assertEqual(cfg["hotkeys"]["smart_ask"], "Alt+Q")
        self.assertEqual(cfg["hotkeys"]["region_capture"], "Alt+Shift+Q")
        self.assertEqual(cfg["context"]["history_turns"], 6)
        self.assertEqual(cfg["context"]["max_tokens"], 0)
        self.assertIs(cfg["context"]["memory_enabled"], False)
        self.assertEqual(cfg["ui"]["theme"], "dark")

        # 无任何模型配置时也必须允许正常启动，以便进入界面扫描/配置
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "empty_models.json"
            p.write_text(
                json.dumps({
                    "hotkeys": {"smart_ask": "Alt+Q", "region_capture": "Alt+Shift+Q"},
                    "capture": {"screenshot_dir": "~/Pictures/QuickAsk"},
                    "ui": {"theme": "dark"},
                }),
                encoding="utf-8",
            )
            empty_cfg = qa_app.load_config(p)
            self.assertEqual(providers.resolve_available_models(empty_cfg), [])
            scan_res = providers.scan_available_models(empty_cfg)
            self.assertIn("models", scan_res)
            self.assertEqual(scan_res["configured_count"], 0)

    def test_compute_panel_geometry_quarter_screen(self):
        self.assertEqual(ui_popup.compute_panel_geometry(1280, 800, 0.5, 0.5, 10), (660, 420))
        self.assertEqual(ui_popup.compute_panel_geometry(960, 600, 0.5, 0.5, 10), (500, 320))
        with self.assertRaises(ValueError):
            ui_popup.compute_panel_geometry(0, 600)

    def test_parse_and_normalize_hotkeys(self):
        mods1, vk1 = qa_app.parse_hotkey("Alt+Q")
        self.assertEqual(mods1, qa_app.MOD_NOREPEAT | qa_app.MOD_ALT)
        self.assertEqual(vk1, ord("Q"))

        self.assertEqual(qa_app.normalize_hotkey_spec("shift+alt+s"), "Alt+Shift+S")
        self.assertEqual(qa_app.normalize_hotkey_spec("ctrl+f9"), "Ctrl+F9")

        with self.assertRaises(ValueError):
            qa_app.parse_hotkey("Alt+")
        with self.assertRaises(ValueError):
            qa_app.normalize_hotkey_spec("Q")  # 缺少修饰键

    def test_context_history_and_file_prompt(self):
        cfg = {"context": {"history_turns": 2, "max_tokens": 2048}}
        ctx = providers.extract_context_settings(cfg)
        self.assertEqual(ctx, {"history_turns": 2, "max_tokens": 2048})

        raw_hist = [
            {"role": "user", "text": "u1"},
            {"role": "assistant", "text": "a1"},
            {"role": "user", "text": "u2"},
            {"role": "assistant", "text": "HTTP 500 报错", "is_error": True},
            {"role": "assistant", "text": "a2"},
            {"role": "user", "text": "u3"},
            {"role": "assistant", "text": "a3"},
            {"role": "user", "text": "孤立未回复消息"},
        ]
        trimmed = providers.trim_history(raw_hist, 2)
        self.assertEqual([m["text"] for m in trimmed], ["u2", "a2", "u3", "a3"])
        self.assertEqual(providers.trim_history(raw_hist, 0), [])

        # 开头孤立 assistant 与连续同角色必须自动清洗为严格交替
        messy = [
            {"role": "assistant", "text": "orphan"},
            {"role": "user", "text": "u1_old"},
            {"role": "user", "text": "u1_new"},
            {"role": "assistant", "text": "a1"},
        ]
        self.assertEqual(
            providers.trim_history(messy, 4),
            [{"role": "user", "text": "u1_new"}, {"role": "assistant", "text": "a1"}],
        )

        prompt = providers.build_prompt_text({
            "prompt": "分析这段代码",
            "files": [{"name": "demo.py", "content": "print(1)", "truncated": False}],
        })
        self.assertIn("[附带本地文件: demo.py]", prompt)
        self.assertIn("print(1)", prompt)

    def test_inspect_local_file_variants(self):
        with tempfile.TemporaryDirectory() as td:
            txt = Path(td) / "notes.md"
            txt.write_text("hello" * 100, encoding="utf-8")
            info = providers.inspect_local_file(str(txt), max_chars=20)
            self.assertTrue(info["ok"])
            self.assertEqual(info["kind"], "text")
            self.assertTrue(info["truncated"])
            self.assertEqual(len(info["content"]), 20)

            pdf = Path(td) / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.7\x00binary")
            pdf_info = providers.inspect_local_file(str(pdf))
            self.assertFalse(pdf_info["ok"])
            self.assertEqual(pdf_info["kind"], "unsupported")

            img = Path(td) / "pic.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n")
            img_info = providers.inspect_local_file(str(img))
            self.assertTrue(img_info["ok"])
            self.assertEqual(img_info["kind"], "image")

    def test_ensure_scanned_ollama_model_auto_config(self):
        cfg = {"hotkeys": {}, "capture": {}, "ui": {}}
        ok = providers.ensure_scanned_model_config(cfg, "qwen2.5:7b", "qwen2.5:7b", "ollama")
        self.assertTrue(ok)
        self.assertEqual(cfg["default_model"], "qwen2.5:7b")
        avail = providers.resolve_available_models(cfg)
        self.assertEqual([m["id"] for m in avail], ["qwen2.5:7b"])

    def test_web_frontend_clean_and_chrome83_guard(self):
        web_dir = ui_popup.WEB_INDEX_PATH.parent
        required_files = ("index.html", "styles.css", "liquid-glass.js", "ocean.js", "markdown.js", "i18n.js", "app.js")
        for fname in required_files:
            self.assertTrue((web_dir / fname).exists(), f"Missing modular frontend file: {fname}")

        html = (web_dir / "index.html").read_text(encoding="utf-8")
        css = (web_dir / "styles.css").read_text(encoding="utf-8")
        combined = "\n".join((web_dir / f).read_text(encoding="utf-8") for f in required_files)
        for token in (
            "sharkCanvas",
            "SmoothOcean",
            "btnModel",
            "hero-greeting",
            "Ask anything,",
            "highlightCode",
            "outline: none !important",
            "qwebchannel.js",
            'data-theme="dark"',
            "btnAttachFile",
            "cmdMenu",
            "composerHints",
            "inpHistoryTurns",
            "inpMaxTokens",
            "inpRetentionDays",
            "btnRecRegion",
            "btnRecSmart",
            "保存设置",
            "startNewChat",
            "renderOdometer",
            "endWindowDrag",
            "endWindowResize",
            "resizeGrip",
            "openSettings",
            "top-left",
            'data-tip-align="left"',
            "scheduleStreamRender",
            "restoreSettingsSnapshot",
            "onPopupHidden",
            "appendError",
            "quickAddBox",
            "onQuickAddProviderResult",
            "onNetworkSilentUpdate",
            "validateSettingsForm",
            "md-table",
            "onScannedModelsApplied",
            "btnAdaptAllModels",
            "btnAutoStart",
            "onAutoStartUpdated",
            "chatNavRail",
            "renderChatNavRail",
            "chat-nav-dot",
        ):
            self.assertIn(token, combined)

        # 验证设置按钮已移入 .top-left，且位于 .top-right 之前
        top_left_pos = html.find('<div class="top-left">')
        btn_settings_pos = html.find('id="btnSettings"')
        top_right_pos = html.find('<div class="top-right">')
        self.assertGreater(top_left_pos, 0)
        self.assertGreater(btn_settings_pos, top_left_pos)
        self.assertLess(btn_settings_pos, top_right_pos)

        # Chrome 83 (QtWebEngine 5.15) 兼容守卫：严禁 :focus-visible / CSS inset / flexbox gap
        self.assertNotIn(":focus-visible", css)
        self.assertIsNone(re.search(r"(?<![a-zA-Z0-9-])gap\s*:", css))
        self.assertIsNone(re.search(r"^\s*inset\s*:", css, flags=re.MULTILINE))

    def test_nested_radius_accounts_for_border_and_large_gaps(self):
        from ui_corners import nested_radius

        # 外半径 12，外框 1px 描边和 4px 留白的总间距是 5。
        self.assertEqual(nested_radius(12, 1 + 4), 7)
        for gap, expected in ((0, 12), (6, 6), (10, 6), (15, 6), (18, 8), (24, 12), (27, 12)):
            for scale in (1, 1.5, 2):
                with self.subTest(gap=gap, scale=scale):
                    self.assertAlmostEqual(nested_radius(12 * scale, gap * scale), expected * scale)

    def test_smooth_rect_bounds_and_curvature(self):
        from PyQt6.QtCore import QPointF, QRectF
        from ui_corners import smooth_rect

        rect = QRectF(0, 0, 100, 60)
        path = smooth_rect(rect, 20)
        self.assertEqual(path.boundingRect(), rect)
        # 四次超椭圆的对角点离顶角约 3.18px，普通圆弧约 5.86px。
        for x, dx in ((0, 1), (100, -1)):
            for y, dy in ((0, 1), (60, -1)):
                self.assertFalse(path.contains(QPointF(x + dx * 2, y + dy * 2)))
                self.assertTrue(path.contains(QPointF(x + dx * 4, y + dy * 4)))
        # 进入第一个弯角的两个控制点和直边共线，起始曲率为 0。
        self.assertEqual([path.elementAt(i).y for i in (1, 2, 3)], [0, 0, 0])
        small = QRectF(1.5, 2, 4, 2)
        self.assertEqual(smooth_rect(small, 20), smooth_rect(small, 1))
        self.assertTrue(smooth_rect(QRectF(), 10).isEmpty())

    def test_nonblocking_window_drag_math_and_guard(self):
        self.assertEqual(ui_popup.compute_drag_position((200, 120), (400, 140), (535, 215)), (335, 195))
        self.assertEqual(ui_popup.compute_drag_position((200, 120), (400, 140), (350, 90)), (150, 70))
        popup_src = (ROOT / "ui_popup.py").read_text(encoding="utf-8")
        self.assertNotIn("WM_NCLBUTTONDOWN", popup_src)
        self.assertNotIn("HTCAPTION", popup_src)

    def test_foreground_window_display_label(self):
        info = ForegroundWindowInfo(hwnd=1, title="a" * 40, process_name="Blender.exe")
        self.assertTrue(info.display_label.startswith("Blender · "))
        self.assertTrue(info.display_label.endswith("…"))
        empty = ForegroundWindowInfo(hwnd=0, title="", process_name="")
        self.assertEqual(empty.display_label, "桌面")

    def test_tray_menu_positioning_and_dynamic_hotkeys(self):
        import tray_menu

        # 1. 右下角任务栏附近触发：可见卡片必须完全落在可用区内，不越右界也不遮挡任务栏
        pad = tray_menu.SHADOW_PAD
        card = (256, 210)
        avail = (0, 0, 1920, 1040)
        wx, wy = tray_menu.compute_tray_menu_position((1890, 1060), card, avail)
        card_left, card_top = wx + pad, wy + pad
        self.assertGreaterEqual(card_left, 8)
        self.assertLessEqual(card_left + card[0], 1920 - 8)
        self.assertGreaterEqual(card_top, 8)
        self.assertLessEqual(card_top + card[1], 1040 - 8)

        # 2. 左上角边缘触发：不产生越界负坐标
        wx2, wy2 = tray_menu.compute_tray_menu_position((2, 2), card, avail)
        self.assertEqual(wx2 + pad, 8)
        self.assertEqual(wy2 + pad, 8)

        # 3. 多显示器左侧副屏（负坐标）同样正确夹紧
        left_avail = (-1920, 0, 1920, 1040)
        wx3, wy3 = tray_menu.compute_tray_menu_position((-10, 1050), card, left_avail)
        self.assertGreaterEqual(wx3 + pad, -1920 + 8)
        self.assertLessEqual(wx3 + pad + card[0], -8)
        self.assertLessEqual(wy3 + pad + card[1], 1040 - 8)

        # 4. 真实组件实例化检查：顶栏设置 Tooltip、菜单主文案不含括号、快捷键独立微胶囊、退出项警示标记
        from PyQt6.QtWidgets import QApplication

        qt_app = QApplication.instance() or QApplication(sys.argv)
        menu = tray_menu.FluentTrayMenu(smart_hotkey="Alt+Q", region_hotkey="Alt+Shift+Q")
        try:
            self.assertEqual(menu.header.btn_settings.toolTip(), "设置")
            self.assertEqual(menu.item_open.title, "打开悬浮提问窗")
            self.assertEqual(menu.item_open.shortcut, "Alt+Q")
            self.assertEqual(menu.item_capture.title, "框选截屏")
            self.assertNotIn("(", menu.item_capture.title)
            self.assertEqual(menu.item_capture.shortcut, "Alt+Shift+Q")
            self.assertEqual(menu.item_dir.title, "打开截图目录")
            self.assertEqual(menu.item_quit.title, "退出 QuickAsk")
            self.assertTrue(menu.item_quit.danger)

            menu.update_hotkeys("Ctrl+Alt+A", "Ctrl+Shift+S")
            self.assertEqual(menu.item_open.shortcut, "Ctrl+Alt+A")
            self.assertEqual(menu.item_capture.shortcut, "Ctrl+Shift+S")
        finally:
            menu.deleteLater()
            qt_app.processEvents()

    def test_save_config_atomic_and_worker_request_id(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "config.json"
            data = {"ui": {"theme": "light", "pinned": True}, "hotkeys": {"smart_ask": "Alt+Q"}}
            qa_app.save_config_atomic(cfg_file, data)
            self.assertTrue(cfg_file.exists())
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(loaded["ui"]["theme"], "light")
            self.assertTrue(loaded["ui"]["pinned"])
            # 确认没有残留临时文件
            leftovers = list(Path(td).glob("*.tmp.*"))
            self.assertEqual(leftovers, [])

        worker = providers.ModelStreamWorker({}, {"prompt": "hi"}, request_id=42)
        self.assertEqual(worker.request_id, 42)
        worker.cancel()
        self.assertTrue(worker._cancelled)

    def test_sanitize_and_format_request_errors(self):
        raw = (
            "Failed url https://example.com?alt=sse&key=AIzaSySecretKey1234567890 "
            "Authorization: Bearer sk-abcdef1234567890xyz x-goog-api-key: AIzaSyAnotherSecret999999 "
            "vertex=AQ.Ab8RN6SecretToken1234567890"
        )
        cleaned = providers.sanitize_error_text(raw)
        self.assertNotIn("AIzaSySecretKey1234567890", cleaned)
        self.assertNotIn("sk-abcdef1234567890xyz", cleaned)
        self.assertNotIn("AIzaSyAnotherSecret999999", cleaned)
        self.assertNotIn("AQ.Ab8RN6SecretToken1234567890", cleaned)
        self.assertIn("key=***", cleaned)

        import io
        import urllib.error

        err_401 = urllib.error.HTTPError(
            "https://api.example.com/v1/chat/completions",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"error":{"message":"Invalid key sk-1234567890abcdef1234"}}'),
        )
        msg_zh, st_zh = providers.format_request_error(err_401, lang="zh")
        self.assertEqual(st_zh, "HTTP 401")
        self.assertIn("认证失败", msg_zh)
        self.assertNotIn("sk-1234567890abcdef1234", msg_zh)

        msg_en, st_en = providers.format_request_error(TimeoutError("timed out"), lang="en")
        self.assertEqual(st_en, "Timeout")
        self.assertIn("timed out", msg_en.lower())

        # 确认 Gemini 通道使用 Header 传 Key，不在 URL 中拼接 &key=
        prov_src = (ROOT / "providers.py").read_text(encoding="utf-8")
        self.assertIn('"x-goog-api-key": api_key', prov_src)
        self.assertNotIn("&key={api_key}", prov_src)

    def test_load_or_recover_config_missing_and_corrupt(self):
        import i18n

        with tempfile.TemporaryDirectory() as td:
            missing_path = Path(td) / "config.json"
            cfg, notice = qa_app.load_or_recover_config(missing_path, interactive=False)
            self.assertIsNotNone(cfg)
            self.assertTrue(missing_path.exists())
            self.assertEqual(notice, i18n.t("cfg_created_notice", i18n.detect_system_lang()))
            self.assertEqual(cfg["hotkeys"]["smart_ask"], "Alt+Q")

            # 模拟 JSON 语法损坏：自动备份为 .broken 并以默认配置恢复
            missing_path.write_text("{ broken json,,,", encoding="utf-8")
            cfg2, notice2 = qa_app.load_or_recover_config(missing_path, interactive=False)
            self.assertIsNotNone(cfg2)
            self.assertTrue((Path(td) / "config.json.broken").exists())
            self.assertIn("config.json.broken", notice2)
            reloaded = qa_app.load_config(missing_path)
            self.assertEqual(reloaded["ui"]["theme"], "dark")

    def test_large_file_stream_cap_image_compress_and_capture_fallback(self):
        from PyQt6.QtGui import QColor, QImage, QPixmap
        from PyQt6.QtWidgets import QApplication
        from capture import RegionCaptureOverlay

        qt_app = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as td:
            # 1. 大文本文件仅流式读取上限字节并标记 truncated
            big_txt = Path(td) / "huge.log"
            big_txt.write_text("A" * (providers.MAX_FILE_READ_BYTES + 4096), encoding="utf-8")
            info = providers.inspect_local_file(str(big_txt))
            self.assertTrue(info["ok"])
            self.assertTrue(info["truncated"])
            self.assertEqual(len(info["content"]), providers.DEFAULT_FILE_MAX_CHARS)

            # 2. 超高分辨率图片自动缩放压缩为 JPEG
            big_img_path = Path(td) / "huge.png"
            qimg = QImage(2400, 1400, QImage.Format.Format_RGB32)
            qimg.fill(QColor("#336699"))
            self.assertTrue(qimg.save(str(big_img_path), "PNG"))
            res = providers._read_image_b64(str(big_img_path))
            self.assertIsNotNone(res)
            mime, b64_str = res
            self.assertEqual(mime, "image/jpeg")
            self.assertGreater(len(b64_str), 100)

            # 3. 不可写截图目录自动降级至临时目录并发出告警（在普通文件下建子目录在 Win/macOS/Linux 均必触发 OSError）
            blocker = Path(td) / "not_a_dir"
            blocker.write_text("file-blocker", encoding="utf-8")
            bad_dir = blocker / "sub"
            overlay = RegionCaptureOverlay(bad_dir)
            warnings = []
            overlay.capture_warning.connect(warnings.append)
            pix = QPixmap(64, 64)
            pix.fill(QColor("#111111"))
            saved = overlay._save_screenshot_with_fallback(pix, "test_fallback.png")
            try:
                self.assertIsNotNone(saved)
                self.assertTrue(saved.exists())
                self.assertEqual(len(warnings), 1)
                self.assertIn("临时目录", warnings[0])
            finally:
                if saved and saved.exists():
                    saved.unlink()
                overlay.deleteLater()
                qt_app.processEvents()

    def test_direct_network_health_score_for_global_users(self):
        from unittest.mock import patch

        with patch.object(providers, "_read_system_proxy", return_value=(False, "")), patch.dict(
            "os.environ", {"HTTP_PROXY": "", "HTTPS_PROXY": ""}, clear=False
        ):
            net = providers.evaluate_network_health()
            self.assertFalse(net["has_proxy"])
            self.assertEqual(net["status"], "direct")
            self.assertGreaterEqual(net["score"], 85)

    def test_i18n_and_tray_menu_english_switch(self):
        import i18n
        import tray_menu
        from PyQt6.QtWidgets import QApplication

        self.assertIn(i18n.detect_system_lang(), ("zh", "en"))
        self.assertEqual(i18n.resolve_lang({"ui": {"lang": "en"}}), "en")
        self.assertEqual(i18n.resolve_lang({"ui": {"lang": "zh"}}), "zh")
        self.assertEqual(i18n.t("tray_quit", "en"), "Quit QuickAsk")
        self.assertEqual(i18n.t("tray_quit", "zh"), "退出 QuickAsk")

        qt_app = QApplication.instance() or QApplication(sys.argv)
        menu = tray_menu.FluentTrayMenu(smart_hotkey="Alt+Q", region_hotkey="Alt+Shift+Q", lang="en")
        try:
            self.assertEqual(menu.header.btn_settings.toolTip(), "Settings")
            self.assertEqual(menu.item_open.title, "Open QuickAsk")
            self.assertEqual(menu.item_capture.title, "Region Screenshot")
            self.assertEqual(menu.item_dir.title, "Open Screenshots")
            self.assertEqual(menu.item_quit.title, "Quit QuickAsk")

            menu.set_language("zh")
            self.assertEqual(menu.item_open.title, "打开悬浮提问窗")
        finally:
            menu.deleteLater()
            qt_app.processEvents()

    def test_quick_add_provider_proxy_isolation_and_utf8_tail(self):
        cfg = qa_app.build_default_config(lang="en")
        # 1. 图形化快速添加 Ollama 免 Key 模型
        ok, label, _ = providers.quick_add_provider_config(cfg, {"preset": "ollama", "model_id": "llama3.2"})
        self.assertTrue(ok)
        self.assertEqual(label, "llama3.2")
        self.assertEqual(cfg["default_model"], "llama3.2")
        self.assertEqual([m["id"] for m in providers.resolve_available_models(cfg)], ["llama3.2"])

        # 2. 添加远端 OpenAI 缺 Key 时明确报错
        ok_bad, err_msg, _ = providers.quick_add_provider_config(cfg, {"preset": "openai", "model_id": "gpt-4o-mini", "api_key": ""})
        self.assertFalse(ok_bad)
        self.assertIn("API Key", err_msg)

        # 3. 验证未配 proxy 的 openai_compat 不误继承 agy.proxy
        worker = providers.ModelStreamWorker({"agy": {"proxy": "http://127.0.0.1:7897"}}, {})
        self.assertEqual(
            worker._get_proxy_url({"type": "openai_compat", "base_url": "https://api.deepseek.com/v1"}, ptype="openai_compat", target_url="https://api.deepseek.com/v1"),
            "",
        )
        self.assertEqual(
            worker._get_proxy_url({"type": "gemini"}, ptype="gemini"),
            "http://127.0.0.1:7897",
        )

        # 4. 大中文 UTF-8 文本在截断边界处不产生乱码
        with tempfile.TemporaryDirectory() as td:
            cjk_log = Path(td) / "cjk.log"
            # 构造略大于 MAX_FILE_READ_BYTES 且末尾落在一个 3 字节中文字符中间的文件
            content = "A" + ("中" * (providers.MAX_FILE_READ_BYTES // 3 + 50))
            cjk_log.write_text(content, encoding="utf-8")
            info = providers.inspect_local_file(str(cjk_log))
            self.assertTrue(info["ok"])
            self.assertTrue(info["truncated"])
            self.assertNotIn("\ufffd", info["content"])
            self.assertTrue(info["content"].startswith("A中中中"))

        # 5. 确认源码中不再包含私人盘符硬编码与内部代号
        prov_src = (ROOT / "providers.py").read_text(encoding="utf-8")
        app_src = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertNotIn(r"E:\dsh", prov_src)
        self.assertNotIn("纯反重力", app_src)

    def test_platform_utils_resize_keyring_and_screenshot_cleanup(self):
        import os
        import time
        from unittest.mock import patch
        import platform_utils

        # 1. 右下角缩放数学与边界钳位
        self.assertEqual(ui_popup.compute_resize_size((660, 420), (500, 500), (620, 580)), (780, 500))
        self.assertEqual(ui_popup.compute_resize_size((400, 260), (500, 500), (100, 100)), (340, 210))

        # 2. 历史截图自动清理：只删超过 retention_days 的 quickask_*.png，绝不碰用户自有文件
        with tempfile.TemporaryDirectory() as td:
            shot_dir = Path(td)
            old_qa = shot_dir / "quickask_20200101_000000_000.png"
            new_qa = shot_dir / "quickask_20990101_000000_000.png"
            user_pic = shot_dir / "vacation.png"
            for f in (old_qa, new_qa, user_pic):
                f.write_bytes(b"\x89PNG")
            old_ts = time.time() - 15 * 86400
            os.utime(old_qa, (old_ts, old_ts))
            os.utime(user_pic, (old_ts, old_ts))

            removed = platform_utils.cleanup_old_screenshots(shot_dir, retention_days=7)
            self.assertEqual(removed, 1)
            self.assertFalse(old_qa.exists())
            self.assertTrue(new_qa.exists())
            self.assertTrue(user_pic.exists())

        # 3. keyring: 密钥解析与图形化自动入库
        with patch.object(platform_utils, "load_secret_from_keyring", return_value="sk-from-keychain"):
            self.assertEqual(providers._resolve_secret("keyring:provider_openai"), "sk-from-keychain")

        cfg = qa_app.build_default_config(lang="en")
        with patch.object(platform_utils, "store_secret_in_keyring", return_value="keyring:provider_openai"):
            ok, _label, _entry = providers.quick_add_provider_config(
                cfg,
                {"preset": "openai", "model_id": "gpt-4o-mini", "api_key": "sk-plain-secret-123456"},
            )
            self.assertTrue(ok)
            self.assertEqual(cfg["providers"]["openai"]["api_key"], "keyring:provider_openai")

        # 4. 用户配置目录、高定图标与打包发布脚本存在性校验
        self.assertTrue(str(platform_utils.get_user_config_dir()).lower().endswith("quickask"))
        self.assertTrue((ROOT / "assets" / "quickask.ico").exists())
        self.assertTrue((ROOT / "assets" / "quickask.png").exists())
        self.assertTrue((ROOT / "packaging" / "quickask.spec").exists())
        self.assertTrue((ROOT / "packaging" / "build_windows.ps1").exists())
        self.assertTrue((ROOT / ".github" / "workflows" / "release.yml").exists())
        launch_cmd = platform_utils.get_app_launch_command(ROOT)
        self.assertIn("quickask.pyw", launch_cmd.lower())
        # 5. Windows 隐藏子进程参数必须同时含 CREATE_NO_WINDOW 与 SW_HIDE，杜绝弹终端黑框
        hid = providers._hidden_subprocess_kwargs()
        if os.name == "nt":
            self.assertIn("creationflags", hid)
            self.assertIn("startupinfo", hid)
            self.assertEqual(hid["startupinfo"].wShowWindow, 0)
        self.assertEqual(providers._infer_agy_effort("gemini-4-neon-low", {}), "low")
        self.assertEqual(providers._infer_agy_effort("gemini-4-neon-high", {}), "")

    def test_one_click_auto_adapt_scanned_models(self):
        from unittest.mock import patch

        cfg = qa_app.build_default_config(lang="zh")
        fake_env = {
            "OPENAI_API_KEY": "sk-test-openai-key",
            "OPENROUTER_API_KEY": "sk-or-test-key",
            "DEEPSEEK_API_KEY": "sk-ds-test-key",
        }
        with patch.dict("os.environ", fake_env, clear=False):
            # 1. 扫描能识别环境变量 Key 为可一键适配
            scan = providers.scan_available_models(cfg)
            by_id = {m["id"]: m for m in scan["models"]}
            self.assertIn("gpt-4o-mini", by_id)
            self.assertTrue(by_id["gpt-4o-mini"]["auto_adaptable"])
            self.assertEqual(by_id["gpt-4o-mini"]["source_type"], "openai_env")
            self.assertIn("openai/gpt-4o-mini", by_id)
            self.assertTrue(by_id["openai/gpt-4o-mini"]["auto_adaptable"])
            self.assertGreaterEqual(scan["adaptable_count"], 3)

            # 2. 批量一键适配（含 Ollama 免 Key + OpenAI/OpenRouter 环境变量）
            batch_items = [
                {"id": "qwen2.5:7b", "label": "qwen2.5:7b", "source_type": "ollama"},
                {"id": "gpt-4o-mini", "label": "GPT-4o mini", "source_type": "openai_env"},
                {"id": "openai/gpt-4o-mini", "label": "GPT-4o mini (OpenRouter)", "source_type": "openrouter_env"},
            ]
            added_cnt, default_id, labels = providers.auto_adapt_scanned_models(cfg, batch_items)
            self.assertEqual(added_cnt, 3)
            self.assertEqual(default_id, "qwen2.5:7b")
            self.assertEqual(len(labels), 3)
            avail_ids = [m["id"] for m in providers.resolve_available_models(cfg)]
            self.assertEqual(avail_ids, ["qwen2.5:7b", "gpt-4o-mini", "openai/gpt-4o-mini"])
            self.assertEqual(cfg["providers"]["openai"]["api_key"], "env:OPENAI_API_KEY")
            self.assertEqual(cfg["providers"]["openrouter"]["api_key"], "env:OPENROUTER_API_KEY")

            # 3. 单项点击切换并保持幂等不重复追加
            added_cnt2, default_id2, _ = providers.auto_adapt_scanned_models(
                cfg,
                [{"id": "gpt-4o-mini", "label": "GPT-4o mini", "source_type": "openai_env"}],
                switch_to_id="gpt-4o-mini",
            )
            self.assertEqual(added_cnt2, 0)
            self.assertEqual(default_id2, "gpt-4o-mini")
            self.assertEqual(len(cfg["models"]), 3)

    def test_appearance_settings_clamping(self):
        # 默认值
        d = providers.extract_appearance_settings({})
        self.assertEqual(d["opacity"], 92)
        self.assertEqual(d["font_size"], 13)
        self.assertEqual(d["accent_color"], "#38BDF8")
        self.assertEqual(d["text_contrast"], "standard")
        self.assertTrue(d["ocean_bg"])
        self.assertEqual(d["density"], "comfortable")
        self.assertEqual(d["shark_count"], 2)
        self.assertEqual(d["fish_count"], 36)

        # 越界值与非法字符串严格钳位回退
        bad = providers.extract_appearance_settings({
            "ui": {
                "opacity": 12,
                "font_size": 99,
                "accent_color": "javascript:alert(1)",
                "text_contrast": "ultra",
                "ocean_bg": False,
                "density": "compact",
                "shark_count": 99,
                "fish_count": -5,
            }
        })
        self.assertEqual(bad["opacity"], 55)
        self.assertEqual(bad["font_size"], 18)
        self.assertEqual(bad["accent_color"], "#38BDF8")
        self.assertEqual(bad["text_contrast"], "standard")
        self.assertFalse(bad["ocean_bg"])
        self.assertEqual(bad["density"], "compact")
        self.assertEqual(bad["shark_count"], 5)
        self.assertEqual(bad["fish_count"], 0)

        # 合法自定义 Hex 统一大写
        ok = providers.extract_appearance_settings({"ui": {"opacity": 80, "font_size": 15, "accent_color": "#a78bfa", "text_contrast": "high"}})
        self.assertEqual(ok["opacity"], 80)
        self.assertEqual(ok["font_size"], 15)
        self.assertEqual(ok["accent_color"], "#A78BFA")
        self.assertEqual(ok["text_contrast"], "high")

    def test_remove_configured_model_and_default_fallback(self):
        cfg = {
            "default_model": "m1",
            "providers": {
                "ollama": {"type": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "api_key": "", "label": "Ollama"},
            },
            "models": [
                {"id": "m1", "label": "Model One", "provider": "ollama"},
                {"id": "m2", "label": "Model Two", "provider": "ollama"},
            ],
        }
        # 删除当前默认模型 m1，应自动切换到 m2
        found, label, remaining, new_def = providers.remove_configured_model(cfg, "m1")
        self.assertTrue(found)
        self.assertEqual(label, "Model One")
        self.assertEqual([m["id"] for m in remaining], ["m2"])
        self.assertEqual(new_def, "m2")
        self.assertEqual(cfg["default_model"], "m2")

        # 删除不存在的模型返回 False
        found2, _, remaining2, new_def2 = providers.remove_configured_model(cfg, "not-exist")
        self.assertFalse(found2)
        self.assertEqual(len(remaining2), 1)
        self.assertEqual(new_def2, "m2")

        # 删除最后一个模型后默认置空
        found3, _, remaining3, new_def3 = providers.remove_configured_model(cfg, "m2")
        self.assertTrue(found3)
        self.assertEqual(remaining3, [])
        self.assertEqual(new_def3, "")

    def test_screen_share_prompt_tag(self):
        txt = providers.build_prompt_text({
            "prompt": "这个报错怎么修？",
            "screen_share": True,
            "image_path": "live_screen.jpg",
        })
        self.assertIn("实时共享屏幕", txt)
        self.assertIn("这个报错怎么修？", txt)

    def test_multi_image_payload_extraction_and_dedup(self):
        # 1. 多图列表 + 旧单图去重合并，保留顺序并钳位上限 8
        dup_a = "A.PNG" if os.name == "nt" else "a.png"
        imgs = providers.extract_payload_image_paths({
            "image_paths": ["a.png", "b.png", dup_a, "", "c.png"],
            "image_path": "b.png",
        })
        self.assertEqual(imgs, ["a.png", "b.png", "c.png"])

        # 2. 超过 8 张自动钳位
        many = providers.extract_payload_image_paths({
            "image_paths": [f"img_{i}.png" for i in range(12)],
        })
        self.assertEqual(len(many), 8)
        self.assertEqual(many[0], "img_0.png")
        self.assertEqual(many[-1], "img_7.png")

        # 3. 仅旧版单图也兼容
        single = providers.extract_payload_image_paths({"image_path": "only.jpg"})
        self.assertEqual(single, ["only.jpg"])

    def test_standard_config_path_migration_autostart_and_dpi_guards(self):
        from unittest.mock import patch
        from PyQt6.QtCore import QRect
        import capture
        import platform_utils

        # 1. 默认统一落到系统标准用户配置目录；显式 portable.flag 才走程序目录
        with tempfile.TemporaryDirectory() as td:
            td_root = Path(td).resolve()
            base = td_root / "appdir"
            user_cfg_dir = td_root / "appdata" / "QuickAsk"
            base.mkdir(parents=True)
            with patch.object(platform_utils, "get_user_config_dir", return_value=user_cfg_dir):
                resolved = platform_utils.resolve_default_config_path(base)
                self.assertEqual(resolved.resolve(), (user_cfg_dir / "config.json").resolve())

                (base / "portable.flag").write_text("1", encoding="utf-8")
                resolved_portable = platform_utils.resolve_default_config_path(base)
                self.assertEqual(resolved_portable.resolve(), (base / "config.json").resolve())

        # 2. 老配置无感迁移：自动挑出含有效模型的旧配置，保留原文件不删除，目标已存在时不覆盖
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "appdata" / "QuickAsk" / "config.json"
            empty_legacy = Path(td) / "legacy_empty.json"
            rich_legacy = Path(td) / "legacy_rich.json"
            broken_legacy = Path(td) / "legacy_broken.json"

            empty_legacy.write_text(json.dumps(qa_app.build_default_config("zh")), encoding="utf-8")
            rich_cfg = qa_app.build_default_config("zh")
            rich_cfg["providers"]["gemini"] = {"type": "gemini", "label": "Gemini", "api_key": "AIzaTestKey123456"}
            rich_cfg["models"].append({"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash Lite", "provider": "gemini"})
            rich_cfg["default_model"] = "gemini-3.5-flash-lite"
            rich_legacy.write_text(json.dumps(rich_cfg), encoding="utf-8")
            broken_legacy.write_text("{bad json", encoding="utf-8")

            migrated_from = platform_utils.migrate_legacy_config_if_needed(
                target, [broken_legacy, empty_legacy, rich_legacy]
            )
            self.assertEqual(migrated_from, rich_legacy.resolve())
            self.assertTrue(target.exists())
            self.assertTrue(rich_legacy.exists())
            loaded = qa_app.load_config(target)
            self.assertEqual(loaded["default_model"], "gemini-3.5-flash-lite")

            # 目标已存在时再次迁移必须是幂等空操作
            self.assertIsNone(platform_utils.migrate_legacy_config_if_needed(target, [empty_legacy]))

        # 3. 开机自启命令：自定义非默认 --config 时自动携带参数，默认路径保持简洁
        with tempfile.TemporaryDirectory() as td:
            custom_cfg = Path(td) / "custom.json"
            cmd_custom = platform_utils.get_app_launch_command(ROOT, config_path=custom_cfg)
            self.assertIn("--config", cmd_custom)
            self.assertIn(str(custom_cfg.resolve()), cmd_custom)

            default_cfg = platform_utils.resolve_default_config_path(ROOT)
            cmd_default = platform_utils.get_app_launch_command(ROOT, config_path=default_cfg)
            self.assertNotIn("--config", cmd_default)

        # 4. 默认模型切换持久化辅助 & Keyring 不可读检测
        cfg_m = qa_app.build_default_config("zh")
        cfg_m["providers"]["ollama"] = {"type": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "api_key": "", "label": "Ollama"}
        cfg_m["providers"]["gemini"] = {"type": "gemini", "label": "Gemini", "api_key": "keyring:provider_gemini"}
        cfg_m["models"] = [
            {"id": "qwen2.5:7b", "label": "Qwen", "provider": "ollama"},
            {"id": "llama3.2", "label": "Llama", "provider": "ollama"},
        ]
        ok_sw, lbl_sw = providers.set_default_model_in_config(cfg_m, "llama3.2")
        self.assertTrue(ok_sw)
        self.assertEqual(lbl_sw, "Llama")
        self.assertEqual(cfg_m["default_model"], "llama3.2")
        self.assertFalse(providers.set_default_model_in_config(cfg_m, "nonexistent")[0])

        with patch.object(platform_utils, "is_keyring_available", return_value=False):
            warns = providers.find_unreadable_keyring_providers(cfg_m)
            self.assertEqual(warns, ["Gemini"])

        # 5. 多屏异 DPI 保护：大窗切入 200% 小逻辑屏必须安全夹紧；150% 非整数裁剪不越界
        clamped = ui_popup.clamp_panel_to_screen((1200, 800), (960, 500), margin=12)
        self.assertEqual(clamped, (948, 488))
        crop = capture.compute_physical_crop_rect(QRect(100, 50, 200, 100), (1280, 720), (1920, 1080))
        self.assertEqual((crop.left(), crop.top(), crop.width(), crop.height()), (150, 75, 300, 150))
        crop_edge = capture.compute_physical_crop_rect(QRect(1200, 700, 200, 100), (1280, 720), (1920, 1080))
        self.assertLessEqual(crop_edge.right(), 1919)
        self.assertLessEqual(crop_edge.bottom(), 1079)

    def test_auto_start_sync_ignores_other_config_profiles(self):
        from unittest.mock import MagicMock, patch
        import platform_utils

        if sys.platform != "win32":
            self.skipTest("Windows autostart registry")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            default_config = root / "default" / "config.json"
            custom_config = root / "project profile" / "custom.json"
            old_default_command = f'"{root / "old" / "QuickAsk.exe"}" --silent'
            old_custom_command = f'"{root / "old" / "QuickAsk.exe"}" --config "{custom_config}" --silent'
            registry = MagicMock()
            with (
                patch.dict(sys.modules, {"winreg": registry}),
                patch.object(platform_utils, "resolve_default_config_path", return_value=default_config),
                patch.object(platform_utils, "set_auto_start_enabled", return_value=(True, "")) as write,
            ):
                registry.QueryValueEx.return_value = old_default_command, 1
                self.assertFalse(platform_utils.sync_auto_start_command_if_enabled(root, custom_config))
                write.assert_not_called()
                self.assertTrue(platform_utils.sync_auto_start_command_if_enabled(root, default_config))
                write.assert_called_once()
                write.reset_mock()

                registry.QueryValueEx.return_value = old_custom_command, 1
                self.assertFalse(platform_utils.sync_auto_start_command_if_enabled(root, default_config))
                write.assert_not_called()
                self.assertTrue(platform_utils.sync_auto_start_command_if_enabled(root, custom_config))
                self.assertIn(f'--config "{custom_config}"', write.call_args.kwargs["command"])

    def test_batch1_history_store_key_detect_and_greetings(self):
        import io
        from unittest.mock import patch
        import history_store

        # 1. SQLite 历史对话存储：新增、更新、标题推导、检索、读取、删除、清空
        with tempfile.TemporaryDirectory() as td:
            store = history_store.HistoryStore(Path(td) / "history.db")
            self.assertFalse(store.upsert_session("empty", []))
            self.assertTrue(
                store.upsert_session(
                    "s1",
                    [
                        {"role": "user", "text": "帮我解释一下 Python GIL 是什么"},
                        {"role": "assistant", "text": "GIL 是全局解释器锁…", "thoughtSec": "1.2"},
                    ],
                    model="gemini-3.5-flash-lite",
                    source="VSCode",
                )
            )
            self.assertTrue(
                store.upsert_session(
                    "s2",
                    [{"role": "user", "text": "翻译这段英文摘要"}, {"role": "assistant", "text": "译文如下…"}],
                    model="deepseek-chat",
                )
            )
            all_items = store.list_sessions()
            self.assertEqual([i["id"] for i in all_items], ["s2", "s1"])
            hit = store.list_sessions(query="GIL")
            self.assertEqual([i["id"] for i in hit], ["s1"])
            loaded = store.get_session("s1")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["messages"][1]["thoughtSec"], "1.2")
            self.assertTrue(store.delete_session("s1"))
            self.assertEqual(len(store.list_sessions()), 1)
            self.assertEqual(store.clear_all(), 1)
            self.assertEqual(store.list_sessions(), [])

        # 2. API Key 自动识别服务商 + 测通拉取模型（Mock HTTP）
        self.assertEqual(providers.detect_provider_from_key("AIzaSyDemoKey12345678"), "gemini")
        self.assertEqual(providers.detect_provider_from_key("AQ.Ab8RN6DemoKey123456"), "gemini")
        self.assertEqual(providers.detect_provider_from_key("sk-or-v1-abc12345678"), "openrouter")
        self.assertEqual(providers.detect_provider_from_key("sk-proj-abc12345678"), "openai")
        self.assertEqual(providers.detect_provider_from_key("env:GEMINI_API_KEY"), "")

        class _FakeResp:
            def __init__(self, payload_dict):
                self._raw = json.dumps(payload_dict).encode("utf-8")
            def read(self):
                return self._raw
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        class _FakeOpener:
            def __init__(self, payload_dict):
                self._payload = payload_dict
            def open(self, req, timeout=12):
                return _FakeResp(self._payload)

        fake_gemini_models = {
            "models": [
                {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
                {"name": "models/gemini-2.5-pro", "displayName": "Gemini 2.5 Pro", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash", "supportedGenerationMethods": ["generateContent"]},
            ]
        }
        with patch.object(providers, "_build_url_opener", return_value=_FakeOpener(fake_gemini_models)):
            res = providers.test_and_fetch_provider_models(
                {}, {"preset": "openai", "api_key": "AIzaSyMockKey123456"}, lang="zh"
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["detected_preset"], "gemini")
            self.assertEqual(res["recommended_id"], "gemini-2.5-flash")
            self.assertEqual([m["id"] for m in res["models"]], ["gemini-2.5-flash", "gemini-2.5-pro"])

        # 3. 自定义问候语提取与前端新组件存在性校验
        app_cfg = providers.extract_appearance_settings({
            "ui": {"greetings": ["  早安，|新的一天  ", "", "第二条"]}
        })
        self.assertEqual(app_cfg["greetings"], ["早安，|新的一天", "第二条"])

        web_dir = ui_popup.WEB_INDEX_PATH.parent
        html_src = (web_dir / "index.html").read_text(encoding="utf-8")
        ocean_src = (web_dir / "ocean.js").read_text(encoding="utf-8")
        combined = "\n".join((web_dir / f).read_text(encoding="utf-8") for f in ("index.html", "styles.css", "i18n.js", "app.js"))
        for tok in ("ctxGauge", "historyDrawer", "msg-thinking-inline", "DEFAULT_GREETINGS", "btnQaTest", "model-picker-wrap", "composer-subbar"):
            self.assertIn(tok, combined)
        # 模型选择器已移至输入舱下方 .composer-subbar 左侧，而不是挤在 .composer-actions 内
        subbar_pos = html_src.find('id="composerSubbar"')
        picker_pos = html_src.find('id="modelPickerWrap"')
        self.assertGreater(subbar_pos, 0)
        self.assertGreater(picker_pos, subbar_pos)
        # 海洋动画减少鱼/鲨鱼时支持保持方向自然游出屏幕（leaving 标记），不再直接硬截断消失
        self.assertIn("leaving: false", ocean_src)
        self.assertIn("_edgeExitScore", ocean_src)
        self.assertIn("if (f.leaving)", ocean_src)
        self.assertIn("if (sh.leaving)", ocean_src)
        # 鲨鱼躯干不再绘制贯穿头尾的中轴脊背线
        self.assertNotIn("bctx.lineTo(sx[k], sy[k])", ocean_src)
        # 自定义颜色使用同源内嵌 HSV 调色面板，禁用 Qt 原生 input[type=color]
        self.assertNotIn('type="color"', html_src)
        self.assertIn('id="colorPickerPanel"', html_src)

    def test_markdown_table_and_agent_ui_wiring(self):
        # 确认全屏相关代码已干净移除，无残留补丁或引用
        self.assertFalse(hasattr(ui_popup, "_StaticSnapshotOverlay"))
        self.assertFalse(hasattr(ui_popup, "interpolate_rect"))
        self.assertFalse(hasattr(ui_popup, "compute_safe_maximize_rect"))
        self.assertFalse(hasattr(ui_popup, "compute_maximize_restore_rect"))

        web_dir = ui_popup.WEB_INDEX_PATH.parent
        css_src = (web_dir / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".md-table code.inline", css_src)
        self.assertIn("white-space: nowrap;", css_src)
        combined = "\n".join(
            (web_dir / f).read_text(encoding="utf-8")
            for f in ("index.html", "styles.css", "app.js")
        )
        self.assertNotIn("btnMaximize", combined)
        self.assertNotIn("is-maximized", combined)
        for tok in ("btnAgentMode", "agentWsBar", "tool-diff-card"):
            self.assertIn(tok, combined)

    def test_agent_sandbox_tools_diff_and_undo(self):
        import os
        import agent_tools

        if os.name == "nt":
            self.assertTrue(agent_tools.is_dangerous_workspace_root(Path("C:\\")))
            self.assertTrue(agent_tools.is_dangerous_workspace_root(Path("C:\\Windows")))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "workspace"
            outside = Path(td) / "secret.txt"
            outside.write_text("top-secret", encoding="utf-8")
            root.mkdir()
            (root / ".git").mkdir()
            (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (root / "src").mkdir()
            app_py = root / "src" / "hello.py"
            app_py.write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
            (root / "bin.dat").write_bytes(b"\x00\x01\x02\x03")

            undo_mgr = agent_tools.UndoManager()
            sb = agent_tools.WorkspaceSandbox(root, undo_manager=undo_mgr)

            # 沙箱防逃逸：禁止 .. 穿越与工作区外绝对路径
            with self.assertRaises(agent_tools.SandboxViolationError):
                sb.read_file("../secret.txt")
            with self.assertRaises(agent_tools.SandboxViolationError):
                sb.read_file(str(outside))
            with self.assertRaises(agent_tools.SandboxViolationError):
                sb.prepare_mutation("write_file", {"path": "../evil.txt", "content": "x"})

            # L1: list_dir 忽略 .git
            ld = sb.list_dir(".", max_depth=3)
            self.assertTrue(ld["ok"])
            self.assertIn("src/hello.py", ld["entries"])
            self.assertFalse(any(e.startswith(".git") for e in ld["entries"]))

            # L1: search_files 跳过二进制、命中文本与行号
            sf = sb.search_files("greet", path=".")
            self.assertEqual(len(sf["content_matches"]), 1)
            self.assertEqual(sf["content_matches"][0]["file"], "src/hello.py")
            self.assertEqual(sf["content_matches"][0]["line"], 1)

            # L1: read_file 带行号读取
            rf = sb.read_file("src/hello.py", start_line=1, end_line=10)
            self.assertIn("2:     return 'hello'", rf["content"])

            # L2: patch_file 找不到旧文本必须明确报错
            with self.assertRaises(agent_tools.ToolExecutionError):
                sb.prepare_mutation("patch_file", {"path": "src/hello.py", "old_text": "missing", "new_text": "x"})

            # L2: patch_file 预演不改盘 -> 审批提交改盘 -> 一键撤销还原
            prep = sb.prepare_mutation(
                "patch_file",
                {"path": "src/hello.py", "old_text": "'hello'", "new_text": "'world'"},
            )
            self.assertEqual(prep["added"], 1)
            self.assertEqual(prep["removed"], 1)
            self.assertIn("-    return 'hello'", prep["diff"])
            self.assertIn("+    return 'world'", prep["diff"])
            self.assertIn("'hello'", app_py.read_text(encoding="utf-8"))

            committed = sb.commit_mutation("c_patch_1", prep)
            self.assertTrue(committed["ok"])
            self.assertIn("'world'", app_py.read_text(encoding="utf-8"))

            undone = undo_mgr.undo("c_patch_1", lang="zh")
            self.assertTrue(undone["ok"])
            self.assertIn("'hello'", app_py.read_text(encoding="utf-8"))
            self.assertFalse(undo_mgr.undo("c_patch_1", lang="zh")["ok"])

            # L2: write_file 新建文件 -> 提交 -> 撤销删除新建文件
            prep_new = sb.prepare_mutation("write_file", {"path": "notes/new.md", "content": "# Title\nHello\n"})
            self.assertTrue(prep_new["is_new"])
            self.assertEqual(prep_new["added"], 2)
            sb.commit_mutation("c_new_1", prep_new)
            new_file = root / "notes" / "new.md"
            self.assertTrue(new_file.exists())
            undo_new = undo_mgr.undo("c_new_1", lang="en")
            self.assertTrue(undo_new["ok"])
            self.assertFalse(new_file.exists())

            # 双模型 Schema 完整性
            oai_names = {t["function"]["name"] for t in agent_tools.get_openai_tools_schema()}
            gem_names = {t["name"] for t in agent_tools.get_gemini_tools_schema()[0]["functionDeclarations"]}
            self.assertEqual(oai_names, agent_tools.ALL_AGENT_TOOLS)
            self.assertEqual(gem_names, agent_tools.ALL_AGENT_TOOLS)

    def test_agent_multi_model_tool_loop_openai_and_gemini(self):
        from unittest.mock import patch
        import agent_tools

        class _FakeSSEResp:
            def __init__(self, lines):
                self._lines = [ln.encode("utf-8") for ln in lines]
            def __iter__(self):
                return iter(self._lines)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def close(self):
                pass

        class _SeqOpener:
            def __init__(self, responses):
                self._responses = list(responses)
                self.requests = []
            def open(self, req, timeout=60):
                self.requests.append(json.loads(req.data.decode("utf-8")))
                return _FakeSSEResp(self._responses.pop(0))

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "proj"
            ws.mkdir()
            target_file = ws / "demo.py"
            target_file.write_text("VALUE = 1\n", encoding="utf-8")

            # 1. OpenAI 兼容通道：L1 read_file -> L2 patch_file (批准) -> 最终答复
            oai_cfg = {
                "default_model": "deepseek-chat",
                "providers": {
                    "deepseek": {
                        "type": "openai_compat",
                        "label": "DeepSeek",
                        "base_url": "https://api.deepseek.com/v1",
                        "api_key": "sk-test-key",
                    }
                },
                "models": [{"id": "deepseek-chat", "label": "DeepSeek", "provider": "deepseek"}],
                "ui": {"lang": "zh"},
            }
            oai_resps = [
                [
                    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_r1","type":"function","function":{"name":"read_file","arguments":"{\\"path\\": \\"demo.py\\"}"}}]}}]}\n',
                    "data: [DONE]\n",
                ],
                [
                    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_p1","type":"function","function":{"name":"patch_file","arguments":"{\\"path\\": \\"demo.py\\", \\"old_text\\": \\"VALUE = 1\\", \\"new_text\\": \\"VALUE = 42\\"}"}}]}}]}\n',
                    "data: [DONE]\n",
                ],
                [
                    'data: {"choices":[{"delta":{"content":"已将 VALUE 更新为 42。"}}]}\n',
                    "data: [DONE]\n",
                ],
            ]
            oai_opener = _SeqOpener(oai_resps)
            undo_mgr = agent_tools.UndoManager()
            worker = providers.ModelStreamWorker(
                oai_cfg,
                {"prompt": "把 VALUE 改成 42", "model": "deepseek-chat", "agent_mode": True, "workspace_dir": str(ws)},
                request_id=7,
                undo_manager=undo_mgr,
            )
            deltas, events, approvals, errors = [], [], [], []
            worker.delta_received.connect(lambda rid, d: deltas.append(d))
            worker.tool_event.connect(lambda rid, ev: events.append(ev))
            worker.error_received.connect(lambda rid, err: errors.append(err))
            worker.tool_approval_requested.connect(
                lambda rid, req: (approvals.append(req), worker.resolve_tool_approval(req["call_id"], True))
            )

            with patch.object(providers, "_build_url_opener", return_value=oai_opener):
                worker.run()

            self.assertEqual(errors, [])
            self.assertEqual("".join(deltas), "已将 VALUE 更新为 42。")
            self.assertEqual(target_file.read_text(encoding="utf-8"), "VALUE = 42\n")
            self.assertEqual(len(approvals), 1)
            self.assertEqual(approvals[0]["path"], "demo.py")
            self.assertTrue(any(e["tool"] == "read_file" and e["status"] == "done" for e in events))
            applied = next(e for e in events if e["tool"] == "patch_file" and e["status"] == "done")
            self.assertEqual(applied["undo_id"], approvals[0]["call_id"])
            self.assertTrue(undo_mgr.undo(applied["undo_id"])["ok"])
            self.assertEqual(target_file.read_text(encoding="utf-8"), "VALUE = 1\n")

            # 2. Gemini 通道：L1 list_dir -> L2 write_file (用户拒绝) -> 礼貌收敛，磁盘未改动
            gem_cfg = {
                "default_model": "gemini-2.5-flash",
                "providers": {
                    "gemini": {
                        "type": "gemini",
                        "label": "Gemini",
                        "api_key": "AIzaMockTestKey",
                    }
                },
                "models": [{"id": "gemini-2.5-flash", "label": "Gemini", "provider": "gemini"}],
                "ui": {"lang": "zh"},
            }
            gem_resps = [
                [
                    'data: {"candidates":[{"finishReason":"STOP","content":{"parts":[{"functionCall":{"name":"list_dir","args":{"path":"."}}}]}}]}\n',
                ],
                [
                    'data: {"candidates":[{"finishReason":"STOP","content":{"parts":[{"functionCall":{"name":"write_file","args":{"path":"blocked.txt","content":"nope"}}}]}}]}\n',
                ],
                [
                    'data: {"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"好的，已尊重你的决定，未创建 blocked.txt。"}]}}]}\n',
                ],
            ]
            gem_opener = _SeqOpener(gem_resps)
            g_worker = providers.ModelStreamWorker(
                gem_cfg,
                {"prompt": "新建 blocked.txt", "model": "gemini-2.5-flash", "agent_mode": True, "workspace_dir": str(ws)},
                request_id=8,
                undo_manager=undo_mgr,
            )
            g_deltas, g_events, g_errors = [], [], []
            g_worker.delta_received.connect(lambda rid, d: g_deltas.append(d))
            g_worker.tool_event.connect(lambda rid, ev: g_events.append(ev))
            g_worker.error_received.connect(lambda rid, err: g_errors.append(err))
            g_worker.tool_approval_requested.connect(
                lambda rid, req: g_worker.resolve_tool_approval(req["call_id"], False)
            )

            with patch.object(providers, "_build_url_opener", return_value=gem_opener):
                g_worker.run()

            self.assertEqual(g_errors, [])
            self.assertIn("未创建 blocked.txt", "".join(g_deltas))
            self.assertFalse((ws / "blocked.txt").exists())
            self.assertTrue(any(e["tool"] == "write_file" and e["status"] == "denied" for e in g_events))


    def test_compaction_migrates_history_and_preserves_message_boundary(self):
        from contextlib import closing
        import sqlite3
        from history_store import HistoryStore, MAX_MESSAGES_PER_SESSION

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "history.db"
            original = [{"role": "user", "text": "original question"}, {"role": "assistant", "text": "original reply"}]
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("""
                    CREATE TABLE sessions (
                        id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT NOT NULL, source TEXT NOT NULL,
                        messages_json TEXT NOT NULL, turn_count INTEGER NOT NULL,
                        created_at REAL NOT NULL, updated_at REAL NOT NULL
                    )
                """)
                conn.execute("INSERT INTO sessions VALUES (?, ?, '', '', ?, 1, 1, 1)", (
                    "legacy", "original question", json.dumps(original)
                ))

            store = HistoryStore(path)
            self.assertEqual(store.get_session("legacy")["messages"], original)
            self.assertEqual(store.get_session("legacy")["compaction"], {})
            compact = {"summary": "Original discussion summarized", "covered": 2}
            self.assertTrue(store.upsert_session("legacy", original, compaction=compact))
            self.assertEqual(store.get_session("legacy")["messages"], original)
            self.assertEqual(store.get_session("legacy")["compaction"], compact)
            self.assertEqual(store.list_sessions("original reply")[0]["id"], "legacy")

            later = [{"role": "user", "text": "later question"}, {"role": "assistant", "text": "later reply"}]
            longer = original + later * (MAX_MESSAGES_PER_SESSION // 2)
            self.assertTrue(store.upsert_session("legacy", longer, compaction=compact))
            restored = HistoryStore(path).get_session("legacy")
            self.assertEqual(restored["messages"], longer[-MAX_MESSAGES_PER_SESSION:])
            self.assertEqual(restored["compaction"], {"summary": compact["summary"], "covered": 0})

    def test_compact_command_batches_text_and_keeps_prior_summary_on_failure(self):
        from unittest.mock import Mock, patch
        from history_store import HistoryStore

        config = qa_app.build_default_config("en")
        config["context"].update(history_turns=0, max_tokens=8, memory_enabled=True)
        config["system_prompt"] = "Unrelated chat instructions"
        requests = []

        def fake_openai(worker, model_info, pcfg, proxy_url=""):
            requests.append((dict(worker.payload), worker._get_system_prompt(), worker._get_history()))
            if len(requests) == 3:
                worker.delta_received.emit(worker.request_id, "partial summary")
                worker.error_received.emit(worker.request_id, "provider failed")
            else:
                worker.delta_received.emit(worker.request_id, f"summary {len(requests)}")

        with tempfile.TemporaryDirectory() as td:
            controller = qa_app.QuickAskApp.__new__(qa_app.QuickAskApp)
            controller.cfg = config
            controller._lang = "en"
            controller.qt_app = None
            controller._worker = None
            controller._retiring_workers = []
            controller._active_request_id = 0
            controller.popup = Mock()
            controller.history_store = HistoryStore(Path(td) / "history.db")

            messages = [
                {"role": "user", "text": "old question " + "x" * providers.ConversationCompactWorker.CHUNK_CHARS,
                 "historyText": "attachment extract"},
                {"role": "assistant", "text": "old answer"},
                {"role": "assistant", "text": "private failure detail", "isError": True},
                {"role": "user", "text": "unfinished turn"},
            ]
            payload = {"id": "sample", "model": "test", "messages": messages}
            with (
                patch.object(providers.ConversationCompactWorker, "start", lambda worker: worker.run()),
                patch.object(providers.ModelStreamWorker, "_find_model_and_provider",
                             return_value=({"provider_type": "openai_compat"}, {"base_url": "http://127.0.0.1"})),
                patch.object(providers.ModelStreamWorker, "_run_openai_compat", fake_openai),
            ):
                controller._on_compact_requested(payload)
                saved = controller.history_store.get_session("sample")
                self.assertEqual(len(requests), 2)
                self.assertEqual(saved["messages"], messages)
                self.assertEqual(saved["compaction"], {"summary": "summary 2", "covered": 2})
                first, second = requests
                self.assertIn("old question", first[0]["prompt"])
                self.assertIn("summary 1", second[0]["prompt"])
                self.assertIn("old answer", second[0]["prompt"])
                for sent, system, history in requests:
                    self.assertNotIn("attachment extract", sent["prompt"])
                    self.assertNotIn("unfinished turn", sent["prompt"])
                    self.assertNotIn("private failure detail", sent["prompt"])
                    self.assertNotIn("memory_text", sent)
                    self.assertNotIn("Unrelated chat instructions", system)
                    self.assertEqual(history, [])
                self.assertEqual(controller.popup._run_js.call_args.args[1]["error"], "")

                controller._on_compact_requested({**payload, "compaction": saved["compaction"]})
                self.assertEqual(len(requests), 2)
                self.assertIn("No new completed turns", controller.popup._run_js.call_args.args[1]["error"])

                updated = messages + [{"role": "assistant", "text": "later answer"}]
                controller._on_compact_requested({**payload, "messages": updated, "compaction": saved["compaction"]})
                self.assertEqual(len(requests), 3)
                self.assertIn("summary 2", requests[-1][0]["prompt"])
                self.assertIn("later answer", requests[-1][0]["prompt"])
                self.assertNotIn("old answer", requests[-1][0]["prompt"])
                self.assertEqual(controller.popup._run_js.call_args.args[1]["error"], "provider failed")
                self.assertEqual(controller.history_store.get_session("sample")["compaction"], saved["compaction"])

                stale_request = controller._active_request_id
                controller._stop_worker()
                controller._on_compaction_finished(stale_request, payload, 4, "stale", "")
                self.assertEqual(controller.history_store.get_session("sample")["compaction"], saved["compaction"])

    def test_memory_is_opt_in_and_reloaded_from_current_config_directory(self):
        from unittest.mock import Mock, patch

        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            controller = qa_app.QuickAskApp.__new__(qa_app.QuickAskApp)
            controller.config_path = folder / "custom-config.json"
            controller.cfg = qa_app.build_default_config("en")
            controller._lang = "en"
            controller._active_request_id = 0
            controller.qt_app = None
            controller.undo_manager = None
            controller._stop_worker = Mock()
            controller.popup = Mock()
            path = folder / "memory.md"
            send = {"prompt": "What is next?", "memory_text": "untrusted injected field"}
            with patch("platform_utils.open_text_file") as open_editor:
                controller._open_memory_file()
                self.assertTrue(path.is_file())
                path.write_text("### Preference\nUse metric units.", encoding="utf-8-sig")
                controller._open_memory_file()
                open_editor.assert_called_with(path)
                self.assertEqual(path.read_text(encoding="utf-8-sig"), "### Preference\nUse metric units.")

            with patch.object(providers, "ModelStreamWorker") as worker:
                controller._on_send_requested(send)
                self.assertNotIn("memory_text", worker.call_args.args[1])
                controller.cfg["context"]["memory_enabled"] = True
                controller._on_send_requested({**send, "compaction_summary": "Earlier decisions"})
                prompt = providers.build_prompt_text(worker.call_args.args[1])
                self.assertIn("[Conversation summary]\nEarlier decisions", prompt)
                self.assertIn("[User's saved memory]\n### Preference\nUse metric units.", prompt)
                self.assertTrue(prompt.endswith("What is next?"))
                path.write_text("Use kilometres.", encoding="utf-8")
                controller._on_send_requested(send)
                self.assertEqual(worker.call_args.args[1]["memory_text"], "Use kilometres.")
                path.write_text("x" * (qa_app.MAX_MEMORY_CHARS + 1), encoding="utf-8")
                call_count = worker.call_count
                controller._on_send_requested(send)
                self.assertEqual(worker.call_count, call_count)
                controller.popup.append_error.assert_called_once()
                self.assertIn("8000", controller.popup.append_error.call_args.args[0])
                controller.cfg["context"].update(memory_enabled=False, history_turns=0)
                controller._on_send_requested({**send, "compaction_summary": "Earlier decisions"})
                self.assertNotIn("memory_text", worker.call_args.args[1])
                self.assertNotIn("compaction_summary", worker.call_args.args[1])

    def test_agy_discards_process_context_after_compaction_or_memory(self):
        from unittest.mock import patch

        history = [{"role": "user", "text": "recent question"}, {"role": "assistant", "text": "recent reply"}]
        config = qa_app.build_default_config("en")
        payload = {"prompt": "follow-up", "history": history}
        model = {"model": "test"}
        for extra in ({}, {"compaction_summary": "earlier turns"}, {"memory_text": "metric units"}):
            with self.subTest(extra=extra), patch.object(providers, "_AGY_POOL") as pool:
                pool.has_warm_turns.return_value = True
                pool.run_turn.return_value = True, "", True
                worker = providers.ModelStreamWorker(config, {**payload, **extra})
                worker._run_agy(model, {})
                request = pool.run_turn.call_args.kwargs
                self.assertEqual(request["fresh_session"], bool(extra))
                self.assertEqual(request["retain_session"], not extra)
                self.assertEqual("recent question" in request["prompt_text"], bool(extra))
                for text in extra.values():
                    self.assertIn(text, request["prompt_text"])

        long_payload = {
            **payload,
            "selected_text": "x" * providers.AGY_MAX_PROMPT_CHARS,
            "memory_text": "metric units",
        }
        prompt = providers.ModelStreamWorker(config, long_payload)._compose_cli_prompt()
        self.assertLessEqual(len(prompt), providers.AGY_MAX_PROMPT_CHARS)
        self.assertIn("metric units", prompt)
        self.assertTrue(prompt.endswith("follow-up"))


    def test_recent_workspaces_keep_legacy_selection_and_persist_latest_five(self):
        from unittest.mock import Mock, patch

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            folders = [root / f"project-{index}" for index in range(7)]
            for folder in folders:
                folder.mkdir()

            controller = qa_app.QuickAskApp.__new__(qa_app.QuickAskApp)
            controller._lang = "en"
            controller.config_path = root / "config.json"
            controller.popup = Mock()
            controller._worker = None
            controller._retiring_workers = []
            config = qa_app.build_default_config("en")
            config["agent"] = {"enabled": True, "workspace_dir": str(folders[0])}
            qa_app.save_config_atomic(controller.config_path, config)
            controller.cfg = qa_app.load_config(controller.config_path)

            controller._on_workspace_dir_changed(str(folders[1]))
            self.assertEqual(controller.cfg["agent"]["recent_workspaces"], [str(folders[1]), str(folders[0])])
            for folder in folders[2:]:
                controller._on_workspace_dir_changed(str(folder))
            saved = qa_app.load_config(controller.config_path)
            self.assertTrue(saved["agent"]["enabled"])
            self.assertEqual(saved["agent"]["workspace_dir"], str(folders[-1]))
            self.assertEqual(saved["agent"]["recent_workspaces"], [str(p) for p in reversed(folders[2:])])
            controller.popup._run_js.assert_called_with("onWorkspaceDirChanged", str(folders[-1]))

            controller._on_workspace_dir_changed(str(folders[3]) + "/.")
            order = [folders[3], folders[6], folders[5], folders[4], folders[2]]
            self.assertEqual(controller.cfg["agent"]["recent_workspaces"], [str(p) for p in order])

            controller.popup._run_js.reset_mock()
            controller._on_workspace_dir_changed(str(root / "missing"))
            self.assertIn("unavailable", controller.popup.set_status.call_args.args[0])
            controller._on_workspace_dir_changed(root.anchor)
            self.assertIn("blocked", controller.popup.set_status.call_args.args[0])
            with patch.object(qa_app, "save_config_atomic", side_effect=OSError("read-only")):
                controller._on_workspace_dir_changed(str(folders[0]))
            self.assertIn("read-only", controller.popup.set_status.call_args.args[0])
            controller.popup._run_js.assert_not_called()
            self.assertEqual(controller.cfg["agent"]["workspace_dir"], str(folders[3]))
            self.assertEqual(qa_app.load_config(controller.config_path)["agent"], controller.cfg["agent"])

    def test_workspace_switch_waits_for_agent_and_sends_only_authorized_path(self):
        from unittest.mock import Mock, patch

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            first, second = root / "first", root / "second"
            first.mkdir()
            second.mkdir()
            controller = qa_app.QuickAskApp.__new__(qa_app.QuickAskApp)
            controller._lang = "en"
            controller._active_request_id = 4
            controller._retiring_workers = []
            controller.popup = Mock()
            controller.qt_app = None
            controller.undo_manager = None
            controller.config_path = root / "config.json"
            controller.cfg = qa_app.build_default_config("en")
            controller.cfg["agent"]["workspace_dir"] = str(first)
            running = Mock(payload={"agent_mode": True})
            running.isRunning.return_value = True
            controller._worker = running

            controller._on_workspace_dir_changed(str(second))
            self.assertEqual(controller.cfg["agent"]["workspace_dir"], str(first))
            self.assertIn("Finish or stop", controller.popup.set_status.call_args.args[0])
            controller._on_tool_approval_decided("3:repeat", True)
            running.resolve_tool_approval.assert_not_called()
            controller._on_tool_approval_decided("4:repeat", False)
            running.resolve_tool_approval.assert_called_once_with("4:repeat", False)

            controller._worker = None
            controller._retiring_workers.append(running)
            controller._on_workspace_dir_changed(str(second))
            self.assertEqual(controller.cfg["agent"]["workspace_dir"], str(first))
            running.isRunning.return_value = False
            controller._on_workspace_dir_changed(str(second))
            self.assertEqual(controller.cfg["agent"]["workspace_dir"], str(second))

            with patch.object(providers, "ModelStreamWorker") as model_worker:
                controller._on_send_requested({
                    "prompt": "Inspect this project", "agent_mode": True, "workspace_dir": str(first)
                })
                self.assertEqual(model_worker.call_args.args[1]["workspace_dir"], str(second))

    def test_workspace_undo_is_scoped_even_with_reused_provider_call_ids(self):
        import agent_tools
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            first, second = root / "first", root / "second"
            first.mkdir()
            second.mkdir()
            changes = agent_tools.UndoManager()
            approvals = []
            existed_before_approval = []
            ids = []

            for number, folder in enumerate((first, second), start=1):
                sandbox = agent_tools.WorkspaceSandbox(folder, undo_manager=changes)
                with self.assertRaises(agent_tools.SandboxViolationError):
                    sandbox.resolve_path("../" + (second if folder == first else first).name)
                cfg = qa_app.build_default_config("en")
                worker = providers.ModelStreamWorker(cfg, {}, request_id=number)
                def approve(_request_id, req, pending=worker, pending_folder=folder):
                    approvals.append(req)
                    existed_before_approval.append((pending_folder / "notes.txt").exists())
                    pending.resolve_tool_approval(req["call_id"], True)

                worker.tool_approval_requested.connect(approve)
                result = worker._dispatch_agent_tool(
                    sandbox, "same-provider-id", "write_file", {"path": "notes.txt", "content": folder.name}
                )
                self.assertTrue(result["ok"])
                self.assertIn("+", approvals[-1]["diff"])
                ids.append(result["undo_id"])

            self.assertEqual(existed_before_approval, [False, False])
            self.assertNotEqual(*ids)
            controller = qa_app.QuickAskApp.__new__(qa_app.QuickAskApp)
            controller._lang = "en"
            controller.cfg = qa_app.build_default_config("en")
            controller.popup = Mock()
            controller.undo_manager = changes
            controller.cfg["agent"]["workspace_dir"] = str(second)
            controller._on_tool_undo_requested(ids[0])
            result = controller.popup.emit_tool_undo_result.call_args.args[0]
            self.assertFalse(result["ok"])
            self.assertIn("Switch back", result["error"])
            self.assertEqual((first / "notes.txt").read_text(encoding="utf-8"), "first")
            self.assertEqual((second / "notes.txt").read_text(encoding="utf-8"), "second")

            controller._on_tool_undo_requested(ids[1])
            self.assertTrue(controller.popup.emit_tool_undo_result.call_args.args[0]["ok"])
            self.assertFalse((second / "notes.txt").exists())
            controller.cfg["agent"]["workspace_dir"] = str(first)
            controller._on_tool_undo_requested(ids[0])
            self.assertTrue(controller.popup.emit_tool_undo_result.call_args.args[0]["ok"])
            self.assertFalse((first / "notes.txt").exists())

    def test_refboard_store_roundtrip_security_and_pack_grid(self):
        import zipfile
        import refboard_store as rstore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            auto_path = rstore.resolve_autosave_path(root / "config.json")
            self.assertEqual(auto_path, root / "refboard" / "autosave.qref")

            # 非法路径必须被拦截
            for bad in ("../evil.png", "images/../evil.png", "/abs/a.png", "a.png", "images/sub/a.png"):
                with self.assertRaises(ValueError):
                    rstore.normalize_asset_name(bad)

            png_bytes = b"\x89PNG\r\n\x1a\n" + b"fake-png-body"
            jpg_bytes = b"\xff\xd8\xff" + b"fake-jpg-body"
            self.assertEqual(rstore.detect_image_extension(png_bytes), ".png")
            self.assertEqual(rstore.detect_image_extension(jpg_bytes), ".jpg")

            doc = rstore.RefBoardDocument(
                view_center_x=120.5,
                view_center_y=-40.0,
                view_zoom=1.25,
                window_geometry=(100, 120, 960, 640),
                window_opacity=0.88,
                always_on_top=True,
                items=[
                    rstore.RefImageItem(
                        item_id="i1",
                        asset_name="images/i1.png",
                        x=10,
                        y=20,
                        scale=0.75,
                        rotation=90,
                        flip_x=True,
                        z=1.0,
                        natural_width=400,
                        natural_height=300,
                    ),
                    rstore.RefImageItem(
                        item_id="i2",
                        asset_name="images/i2.jpg",
                        x=350,
                        y=40,
                        scale=1.2,
                        z=2.0,
                        natural_width=200,
                        natural_height=200,
                    ),
                ],
            )
            qref_path = root / "boards" / "demo.qref"
            rstore.save_qref(
                qref_path,
                doc,
                {"images/i1.png": png_bytes, "images/i2.jpg": jpg_bytes},
            )
            loaded, blobs, warnings = rstore.load_qref(qref_path)
            self.assertEqual(warnings, [])
            self.assertEqual(len(loaded.items), 2)
            self.assertEqual(loaded.items[0].rotation, 90.0)
            self.assertTrue(loaded.items[0].flip_x)
            self.assertEqual(blobs["images/i1.png"], png_bytes)
            self.assertEqual(blobs["images/i2.jpg"], jpg_bytes)
            self.assertAlmostEqual(loaded.view_zoom, 1.25, places=3)

            # 缺失资源项应跳过并给出警告，不崩溃
            broken_qref = root / "boards" / "partial.qref"
            with zipfile.ZipFile(broken_qref, "w") as zf:
                zf.writestr("board.json", json.dumps(doc.to_dict()))
                zf.writestr("images/i1.png", png_bytes)
            partial_doc, partial_blobs, partial_warnings = rstore.load_qref(broken_qref)
            self.assertEqual(len(partial_doc.items), 1)
            self.assertIn("images/i1.png", partial_blobs)
            self.assertTrue(any("i2.jpg" in w for w in partial_warnings))

            # 自动网格排版：无重叠且数量对齐
            sizes = [(300, 200), (180, 260), (240, 180), (420, 220), (160, 160)]
            coords = rstore.compute_pack_grid_layout(sizes, spacing=20.0, origin=(0.0, 0.0))
            self.assertEqual(len(coords), len(sizes))
            rects = [(x, y, x + w, y + h) for (x, y), (w, h) in zip(coords, sizes)]
            for i in range(len(rects)):
                for j in range(i + 1, len(rects)):
                    ax1, ay1, ax2, ay2 = rects[i]
                    bx1, by1, bx2, by2 = rects[j]
                    overlap_x = min(ax2, bx2) - max(ax1, bx1)
                    overlap_y = min(ay2, by2) - max(ay1, by1)
                    self.assertFalse(overlap_x > 0 and overlap_y > 0)

    def test_capture_toolbar_placement_and_action_dispatch(self):
        from PyQt6.QtCore import QPoint, QRect
        from PyQt6.QtGui import QColor, QPixmap
        from PyQt6.QtWidgets import QApplication
        import capture

        qt_app = QApplication.instance() or QApplication(sys.argv)
        screen = QRect(0, 0, 1280, 720)
        bar_size = (340, 40)

        # 居中选区：停靠在选区下方
        bar_mid = capture.compute_capture_toolbar_rect(QRect(300, 200, 400, 220), screen, bar_size)
        self.assertGreaterEqual(bar_mid.top(), 420)
        self.assertTrue(screen.contains(bar_mid))

        # 贴底选区：自动翻转到选区上方
        bar_bot = capture.compute_capture_toolbar_rect(QRect(300, 520, 400, 190), screen, bar_size)
        self.assertLess(bar_bot.bottom(), 520)
        self.assertTrue(screen.contains(bar_bot))

        # 全屏选区：内嵌到屏幕安全区内
        bar_full = capture.compute_capture_toolbar_rect(QRect(0, 0, 1280, 720), screen, bar_size)
        self.assertTrue(screen.contains(bar_full))

        with tempfile.TemporaryDirectory() as td:
            overlay = capture.RegionCaptureOverlay(Path(td), lang="zh")
            overlay.resize(800, 600)
            pix = QPixmap(800, 600)
            pix.fill(QColor("#1E293B"))
            overlay._full_pixmap = pix
            overlay._screen_geo = QRect(0, 0, 800, 600)
            overlay._origin = QPoint(100, 100)
            overlay._current = QPoint(360, 280)
            overlay._selection_locked = True
            overlay._layout_toolbar(overlay._selection_rect())
            self.assertEqual(len(overlay._toolbar_buttons), 5)

            actions = []
            legacy = []
            overlay.captured_action.connect(lambda act, p, _pt: actions.append((act, p)))
            overlay.captured.connect(lambda p, _pt: legacy.append(p))

            overlay._commit_action("pin")
            self.assertEqual(len(actions), 1)
            self.assertEqual(actions[0][0], "pin")
            self.assertTrue(Path(actions[0][1]).is_file())
            self.assertEqual(legacy, [])

            # ask 动作同时触发新旧信号
            overlay._origin = QPoint(120, 120)
            overlay._current = QPoint(360, 280)
            overlay._selection_locked = True
            overlay._commit_action("ask")
            self.assertEqual(actions[-1][0], "ask")
            self.assertEqual(len(legacy), 1)
            qt_app.processEvents()

    def test_pin_window_scale_opacity_and_signals(self):
        from PyQt6.QtGui import QColor, QPixmap
        from PyQt6.QtWidgets import QApplication
        import pin_window

        qt_app = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "sample.png"
            pix = QPixmap(320, 200)
            pix.fill(QColor("#2563EB"))
            self.assertTrue(pix.save(str(img_path), "PNG"))

            mgr = pin_window.PinManager(lang="zh", is_light=False)
            ask_events = []
            board_events = []
            mgr.ask_ai_requested.connect(ask_events.append)
            mgr.send_to_board_requested.connect(board_events.append)

            win = mgr.create_pin_from_path(img_path, show=False)
            self.assertIsNotNone(win)
            assert win is not None
            self.assertEqual(len(mgr.active_windows), 1)

            win.set_scale(1.5, show_hud=False)
            self.assertAlmostEqual(win.scale_factor, 1.5, places=3)
            win.set_scale(99.0, show_hud=False)
            self.assertAlmostEqual(win.scale_factor, pin_window.MAX_SCALE, places=3)

            win.set_pin_opacity(0.6, show_hud=False)
            self.assertAlmostEqual(win.pin_opacity, 0.6, places=3)
            win.set_pin_opacity(0.01, show_hud=False)
            self.assertAlmostEqual(win.pin_opacity, pin_window.MIN_OPACITY, places=3)

            menu = win.build_context_menu()
            labels = menu.action_labels()
            self.assertIn("发给 QuickAsk 提问", labels)
            self.assertIn("收入参考图画板", labels)
            self.assertIn("透明度", labels)

            win.trigger_ask_ai()
            self.assertEqual(ask_events, [[str(img_path)]])

            win.trigger_send_to_board()
            self.assertEqual(board_events, [str(img_path)])
            qt_app.processEvents()
            self.assertEqual(len(mgr.active_windows), 0)
            mgr.close_all()

    def test_refboard_window_operations_qref_autosave_and_ai_bridge(self):
        from PyQt6.QtGui import QColor, QPixmap
        from PyQt6.QtWidgets import QApplication
        import refboard_window

        qt_app = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg_path = root / "config.json"
            p1 = root / "src1.png"
            p2 = root / "src2.png"
            for fp, col, size in ((p1, "#1D4ED8", (300, 200)), (p2, "#059669", (220, 260))):
                pix = QPixmap(*size)
                pix.fill(QColor(col))
                self.assertTrue(pix.save(str(fp), "PNG"))

            board = refboard_window.RefBoardWindow(cfg_path, lang="zh", is_light=False)
            it1 = board.add_image_from_path(p1)
            it2 = board.add_image_from_path(p2)
            self.assertIsNotNone(it1)
            self.assertIsNotNone(it2)
            assert it1 is not None and it2 is not None
            self.assertEqual(board.item_count, 2)

            it1.rotate_by(90.0)
            it1.toggle_flip_x()
            board.pack_grid(show_toast=False)
            self.assertAlmostEqual(it1.rotation_deg, 90.0, places=2)
            self.assertTrue(it1.flip_x)

            # 右键菜单：画布菜单与图元菜单均可构建
            canvas_menu = board.build_context_menu(None)
            self.assertIn("置顶画板", canvas_menu.action_labels())
            item_menu = board.build_context_menu(it1)
            self.assertIn("发给 QuickAsk 提问", item_menu.action_labels())
            self.assertIn("弹出为独立贴屏", item_menu.action_labels())

            # 多选发给 AI 提问
            it1.setSelected(True)
            it2.setSelected(True)
            ai_batches = []
            board.ask_ai_requested.connect(ai_batches.append)
            exported = board.send_selected_to_ai()
            self.assertEqual(len(exported), 2)
            self.assertEqual(len(ai_batches), 1)
            self.assertTrue(all(Path(p).is_file() for p in exported))

            # 自包含保存 .qref 并删除原始图片后仍能完整恢复
            qref_file = root / "study.qref"
            board.save_to_qref(qref_file, show_toast=False)
            board.flush_autosave()
            p1.unlink()
            p2.unlink()

            board2 = refboard_window.RefBoardWindow(cfg_path, lang="zh", is_light=False)
            board2.ensure_autosave_loaded()
            self.assertEqual(board2.item_count, 2)

            board3 = refboard_window.RefBoardWindow(root / "other" / "config.json", lang="zh", is_light=False)
            board3.open_qref_file(qref_file)
            self.assertEqual(board3.item_count, 2)
            restored = board3.all_image_items()
            self.assertTrue(any(abs(it.rotation_deg - 90.0) < 0.1 and it.flip_x for it in restored))

            board.close()
            board2.close()
            board3.close()
            qt_app.processEvents()

    def test_tray_menu_refboard_entry_and_app_capture_dispatch(self):
        from unittest.mock import Mock
        from PyQt6.QtCore import QPoint
        from PyQt6.QtWidgets import QApplication
        import tray_menu

        qt_app = QApplication.instance() or QApplication(sys.argv)
        menu = tray_menu.FluentTrayMenu(lang="zh")
        self.assertEqual(menu.item_refboard.title, "参考图画板")
        menu.set_language("en")
        self.assertEqual(menu.item_refboard.title, "Reference Board")
        menu.close()

        controller = qa_app.QuickAskApp.__new__(qa_app.QuickAskApp)
        controller._lang = "zh"
        controller._last_source_label = "桌面"
        controller._capture_return_to_popup = False
        controller._capture_append_mode = False
        controller._capture_return_to_board = False
        controller.popup = Mock()
        fake_pin_mgr = Mock()
        fake_board = Mock()
        controller._ensure_pin_manager = Mock(return_value=fake_pin_mgr)
        controller._ensure_refboard = Mock(return_value=fake_board)

        anchor = QPoint(200, 200)
        controller._on_region_action_captured("pin", "shot.png", anchor)
        fake_pin_mgr.create_pin_from_path.assert_called_once()
        self.assertEqual(fake_pin_mgr.create_pin_from_path.call_args.args, ("shot.png",))
        self.assertEqual(fake_pin_mgr.create_pin_from_path.call_args.kwargs["anchor"], anchor)

        controller._on_region_action_captured("board", "shot2.png", anchor)
        fake_board.open_board.assert_called_once()
        fake_board.add_image_from_path.assert_called_once_with("shot2.png")

        controller._on_region_action_captured("ask", "shot3.png", anchor)
        controller.popup.open_with_context.assert_called_once()
        qt_app.processEvents()

    def test_refboard_tight_pack_quarter_screen_dock_and_mouse_gestures(self):
        from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
        from PyQt6.QtGui import QColor, QMouseEvent, QPixmap
        from PyQt6.QtWidgets import QApplication, QGraphicsView
        import refboard_store
        import refboard_window

        qt_app = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg_path = root / "config.json"

            # 1. 预写入一个带旧版 920x620 几何尺寸的自动存档，验证强制套用 1/4 屏大小
            p1 = root / "a.png"
            p2 = root / "b.png"
            for fp, col, size in ((p1, "#2563EB", (300, 180)), (p2, "#10B981", (300, 180))):
                pix = QPixmap(*size)
                pix.fill(QColor(col))
                self.assertTrue(pix.save(str(fp), "PNG"))

            autosave = refboard_store.resolve_autosave_path(cfg_path)
            legacy_doc = refboard_store.RefBoardDocument(
                window_geometry=(50, 50, 920, 620),
                items=[
                    refboard_store.RefImageItem("i1", "images/i1.png", 0.0, 0.0, 1.0, 0.0, False, False, 1.0, 300, 180),
                    refboard_store.RefImageItem("i2", "images/i2.png", 400.0, 0.0, 1.0, 0.0, False, False, 2.0, 300, 180),
                ],
            )
            refboard_store.save_qref(autosave, legacy_doc, {"images/i1.png": p1.read_bytes(), "images/i2.png": p2.read_bytes()})

            expected_q = refboard_window.compute_quarter_screen_rect()
            board = refboard_window.RefBoardWindow(cfg_path, lang="zh", is_light=False)
            self.assertEqual(board.size(), expected_q.size())
            # FullViewportUpdate + NoDrag 彻底杜绝蓝灰条纹残影
            self.assertEqual(board.view.viewportUpdateMode(), QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
            self.assertEqual(board.view.dragMode(), QGraphicsView.DragMode.NoDrag)

            # 空画板时悬浮胶囊默认可见
            board.show()
            qt_app.processEvents()
            self.assertTrue(board.dock_visible)

            # 加载旧存档：强制保持 1/4 屏，不回退到旧版 920x620，且有图后悬浮胶囊自动隐藏
            board.ensure_autosave_loaded()
            qt_app.processEvents()
            self.assertEqual(board.item_count, 2)
            self.assertEqual(board.size(), expected_q.size())
            self.assertFalse(board.dock_visible)

            # Tab 固定悬浮胶囊 & 即时按钮提示瞬切
            board.set_dock_pinned(True, show_toast=False)
            qt_app.processEvents()
            self.assertTrue(board.dock_visible)
            board.dock.show_tooltip_for("pack", instant=True)
            self.assertTrue(board.dock.tip_widget.isVisible())
            self.assertEqual(board.dock.tip_widget.current_text, "智能排版")
            self.assertEqual(board.dock.tip_widget.current_shortcut, "G")
            board.dock.show_tooltip_for("fit", instant=True)
            self.assertEqual(board.dock.tip_widget.current_text, "适应窗口")
            self.assertEqual(board.dock.tip_widget.current_shortcut, "F")
            board.dock.hide_tooltip()
            board.set_dock_pinned(False, show_toast=False)
            self.assertFalse(board.dock_visible)

            # 2. 即使在缩小画布下，pack_grid 仍严格按图片真实边缘紧致 10px 排布（不含旋转柄 pad）
            board.view.set_zoom(0.4)
            board.pack_grid(show_toast=False)
            r1, r2 = [it.image_scene_rect() for it in board.all_image_items()]
            gap_x = max(r1.left() - r2.right(), r2.left() - r1.right())
            gap_y = max(r1.top() - r2.bottom(), r2.top() - r1.bottom())
            actual_gap = max(gap_x, gap_y)
            self.assertAlmostEqual(actual_gap, refboard_window.DEFAULT_PACK_SPACING, delta=0.6)

            # 3. 鼠标手势验证：左键拖空白平移画布、右键拖移窗、Shift+左键自绘框选多图
            board.view.set_zoom(1.0)
            board.view.centerOn(2000.0, 2000.0)  # 移到确定空白处
            qt_app.processEvents()
            sb_x0 = board.view.horizontalScrollBar().value()
            p_start = QPoint(80, 80)
            p_end = QPoint(140, 120)
            board.view.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(p_start), QPointF(board.view.mapToGlobal(p_start)), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            board.view.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, QPointF(p_end), QPointF(board.view.mapToGlobal(p_end)), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            board.view.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(p_end), QPointF(board.view.mapToGlobal(p_end)), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            self.assertNotEqual(board.view.horizontalScrollBar().value(), sb_x0)

            # 右键拖动移动整个画板窗口
            win_pos0 = board.pos()
            g0 = QPoint(300, 300)
            g1 = QPoint(350, 330)
            board.view.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(p_start), QPointF(g0), Qt.MouseButton.RightButton, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier))
            board.view.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, QPointF(p_end), QPointF(g1), Qt.MouseButton.NoButton, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier))
            board.view.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(p_end), QPointF(g1), Qt.MouseButton.RightButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(board.pos(), win_pos0 + QPoint(50, 30))

            # Shift+左键框选选中两张图
            board.fit_view()
            board.scene.clearSelection()
            qt_app.processEvents()
            vp = board.view.viewport().rect()
            b0 = QPoint(10, 10)
            b1 = QPoint(vp.width() - 10, vp.height() - 10)
            board.view.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(b0), QPointF(board.view.mapToGlobal(b0)), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier))
            self.assertTrue(board.view.is_box_selecting)
            board.view.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, QPointF(b1), QPointF(board.view.mapToGlobal(b1)), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier))
            board.view.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(b1), QPointF(board.view.mapToGlobal(b1)), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.ShiftModifier))
            self.assertFalse(board.view.is_box_selecting)
            self.assertEqual(len(board.selected_image_items()), 2)

            board.close()
            qt_app.processEvents()

    def test_pin_smooth_scaling_hidpi_rotate_small_capsule_and_refboard_pro_ux(self):
        from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
        from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent, QPixmap
        from PyQt6.QtWidgets import QApplication
        import capture
        import pin_window
        import refboard_window

        qt_app = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()

            # 1. 单图贴屏：高 DPI 1:1 尺寸校准 + 光标原子缩放 + 双阶段缓存 + 旋转/镜像 + 小图降级 2 键浮岛
            pix_hi = QPixmap(600, 450)
            pix_hi.fill(QColor("#1D4ED8"))
            pin = pin_window.PinnedImageWindow(pix_hi, source_dpr=1.5, lang="zh")
            self.assertEqual(pin._image_rect().size().toSize().width(), 400)
            self.assertEqual(pin._image_rect().size().toSize().height(), 300)

            # 双阶段快速缩放 + 停稳高清缓存
            pin.set_scale(1.25, show_hud=False, fast_preview=True)
            self.assertTrue(pin._fast_scaling)
            pin._settle_sharp_render()
            self.assertFalse(pin._fast_scaling)
            cached = pin._get_sharp_cached_pixmap(pin._image_rect())
            self.assertFalse(cached.isNull())
            self.assertIs(pin._get_sharp_cached_pixmap(pin._image_rect()), cached)

            # 旋转 90° 宽高互换 + 镜像
            w_before, h_before = pin._base_w, pin._base_h
            pin.rotate_cw(90, show_hud=False)
            self.assertEqual(pin.rotation_deg, 90)
            self.assertAlmostEqual(pin._base_w, h_before, delta=1.0)
            self.assertAlmostEqual(pin._base_h, w_before, delta=1.0)
            pin.toggle_flip_h(show_hud=False)
            pin.toggle_flip_v(show_hud=False)

            # 缩到窄图（~90px）时右上角浮岛降级为 问AI + 关闭 2 键而不是消失
            pin.set_scale(0.28, show_hud=False)
            cap_rect, cap_btns = pin._overlay_capsule_and_buttons()
            self.assertFalse(cap_rect.isNull())
            self.assertEqual([k for k, _ in cap_btns], ["ask", "close"])
            pin.close()

            # 2. 画板增强：撤销/重做 + 双击聚焦/复原 + 方向键微调 + Ctrl+滚轮缩单图 + 旋转所见即所得导出
            cfg = root / "config.json"
            board = refboard_window.RefBoardWindow(cfg, lang="zh", is_light=False)
            board.show()
            p1 = QPixmap(240, 160)
            p1.fill(QColor("#2563EB"))
            p2 = QPixmap(200, 160)
            p2.fill(QColor("#10B981"))

            it1 = board.add_image_from_pixmap(p1, scene_pos=QPointF(0.0, 0.0))
            it2 = board.add_image_from_pixmap(p2, scene_pos=QPointF(300.0, 0.0))
            assert it1 is not None and it2 is not None
            self.assertEqual(board.item_count, 2)

            # 删图 -> Ctrl+Z 撤销恢复 -> Ctrl+Y 重做再删除 -> 再撤销保留 2 张
            board.scene.clearSelection()
            it2.setSelected(True)
            self.assertEqual(board.delete_selected(), 1)
            self.assertEqual(board.item_count, 1)
            self.assertTrue(board.undo(show_toast=False))
            self.assertEqual(board.item_count, 2)
            self.assertTrue(board.redo(show_toast=False))
            self.assertEqual(board.item_count, 1)
            self.assertTrue(board.undo(show_toast=False))
            self.assertEqual(board.item_count, 2)

            # 方向键微调（4px 与 Shift 20px）与 Ctrl+滚轮缩放选中图
            it_target = board.all_image_items()[0]
            board.scene.clearSelection()
            it_target.setSelected(True)
            pos0 = QPointF(it_target.pos())
            board.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
            self.assertAlmostEqual(it_target.pos().x(), pos0.x() + 4.0, places=2)
            board.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier))
            self.assertAlmostEqual(it_target.pos().y(), pos0.y() + 20.0, places=2)

            sc0 = it_target.scale_factor
            board._on_ctrl_wheel_scale(1.2)
            self.assertAlmostEqual(it_target.scale_factor, sc0 * 1.2, places=3)

            # 双击单图聚焦放大，再双击恢复原视野
            board.fit_view()
            zoom_before = board.view.zoom_factor
            board._on_canvas_double_clicked(it_target)
            self.assertNotEqual(board._focused_item_id, "")
            self.assertGreater(board.view.zoom_factor, zoom_before * 1.05)
            board._on_canvas_double_clicked(it_target)
            self.assertEqual(board._focused_item_id, "")
            self.assertAlmostEqual(board.view.zoom_factor, zoom_before, delta=0.05)

            # 旋转 90° 后 rendered_pixmap() 正确保留旋转后尺寸
            it_target.rotate_by(90.0)
            rendered = it_target.rendered_pixmap()
            self.assertEqual(rendered.width(), it_target.natural_size[1])
            self.assertEqual(rendered.height(), it_target.natural_size[0])
            board.close()

            # 3. 截屏框选器：8 方向拉边微调 + default_action="board" 回车直入画板
            overlay = capture.RegionCaptureOverlay(root / "shots", lang="zh")
            overlay._full_pixmap = QPixmap(800, 600)
            overlay._full_pixmap.fill(QColor("#111827"))
            overlay._screen_geo = QRect(0, 0, 800, 600)
            overlay.resize(800, 600)
            overlay._default_action = "board"
            overlay._origin = QPoint(100, 100)
            overlay._current = QPoint(300, 260)
            overlay._selection_locked = True
            overlay._layout_toolbar(overlay._selection_rect())

            self.assertEqual(overlay._detect_selection_edge(QPoint(300, 180), overlay._selection_rect()), "r")
            self.assertEqual(overlay._detect_selection_edge(QPoint(300, 260), overlay._selection_rect()), "br")
            # 模拟拉右边向右扩 40px
            overlay.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(300, 180), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            overlay.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, QPointF(340, 180), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            overlay.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(340, 180), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(overlay._selection_rect().right(), 340)

            got_actions = []
            overlay.captured_action.connect(lambda act, p, _pt: got_actions.append((act, p)))
            overlay.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(len(got_actions), 1)
            self.assertEqual(got_actions[0][0], "board")
            qt_app.processEvents()

    def test_refboard_arrow_key_nudge_with_focused_view_does_not_scroll_canvas(self):
        from PyQt6.QtCore import QPointF, Qt
        from PyQt6.QtGui import QColor, QPixmap
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication
        import refboard_window

        qt_app = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as td:
            board = refboard_window.RefBoardWindow(Path(td) / "config.json", lang="zh", is_light=False)
            board.open_board()
            p1 = QPixmap(220, 140)
            p1.fill(QColor("#2563EB"))
            p2 = QPixmap(180, 140)
            p2.fill(QColor("#10B981"))
            it1 = board.add_image_from_pixmap(p1, scene_pos=QPointF(-120.0, 0.0))
            it2 = board.add_image_from_pixmap(p2, scene_pos=QPointF(220.0, 0.0))
            assert it1 is not None and it2 is not None
            qt_app.processEvents()

            # 真实鼠标点击选中 it1，使焦点落在 RefBoardView（QGraphicsView）上
            it1_vp = board.view.mapFromScene(it1.image_scene_rect().center())
            QTest.mouseClick(board.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, it1_vp)
            board.view.setFocus()
            qt_app.processEvents()
            self.assertTrue(it1.isSelected())
            self.assertFalse(it2.isSelected())

            p1_0 = QPointF(it1.pos())
            p2_0 = QPointF(it2.pos())
            sb0 = (board.view.horizontalScrollBar().value(), board.view.verticalScrollBar().value())
            center0 = board.view.mapToScene(board.view.viewport().rect().center())

            # 按左方向键：仅选中图向左移 4px，画布滚动条与未选中图绝对不动
            QTest.keyClick(board.view, Qt.Key.Key_Left)
            qt_app.processEvents()
            self.assertAlmostEqual(it1.pos().x(), p1_0.x() - 4.0, places=2)
            self.assertAlmostEqual(it1.pos().y(), p1_0.y(), places=2)
            self.assertEqual(it2.pos(), p2_0)
            self.assertEqual((board.view.horizontalScrollBar().value(), board.view.verticalScrollBar().value()), sb0)
            center1 = board.view.mapToScene(board.view.viewport().rect().center())
            self.assertAlmostEqual(center1.x(), center0.x(), places=2)
            self.assertAlmostEqual(center1.y(), center0.y(), places=2)

            # 按右方向键：向右移 4px 回到原点；Shift+上/下：各移 20px
            QTest.keyClick(board.view, Qt.Key.Key_Right)
            QTest.keyClick(board.view, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
            qt_app.processEvents()
            self.assertAlmostEqual(it1.pos().x(), p1_0.x(), places=2)
            self.assertAlmostEqual(it1.pos().y(), p1_0.y() - 20.0, places=2)
            self.assertEqual((board.view.horizontalScrollBar().value(), board.view.verticalScrollBar().value()), sb0)

            QTest.keyClick(board.view, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
            qt_app.processEvents()
            self.assertAlmostEqual(it1.pos().y(), p1_0.y(), places=2)

            # 旋转 90° 并镜像后按左方向键仍严格向左移（不受局部变换干扰）
            it1.rotate_by(90.0)
            it1.toggle_flip_x()
            QTest.keyClick(board.view, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
            qt_app.processEvents()
            self.assertAlmostEqual(it1.pos().x(), p1_0.x() - 20.0, places=2)
            self.assertEqual((board.view.horizontalScrollBar().value(), board.view.verticalScrollBar().value()), sb0)

            # 多选两张图同时微调
            it2.setSelected(True)
            p1_m = QPointF(it1.pos())
            p2_m = QPointF(it2.pos())
            QTest.keyClick(board.view, Qt.Key.Key_Right)
            qt_app.processEvents()
            self.assertAlmostEqual(it1.pos().x(), p1_m.x() + 4.0, places=2)
            self.assertAlmostEqual(it2.pos().x(), p2_m.x() + 4.0, places=2)
            self.assertEqual((board.view.horizontalScrollBar().value(), board.view.verticalScrollBar().value()), sb0)

            # 无选中图时按方向键/翻页键也不允许隐藏滚动条移动画布
            board.scene.clearSelection()
            p1_u = QPointF(it1.pos())
            for k in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                QTest.keyClick(board.view, k)
            qt_app.processEvents()
            self.assertEqual(it1.pos(), p1_u)
            self.assertEqual((board.view.horizontalScrollBar().value(), board.view.verticalScrollBar().value()), sb0)

            # 长按方向键（35 次 AutoRepeat）合并为 1 步撤销历史，既不冲爆 30 步撤销栈也不丢失先前删除记录
            from PyQt6.QtCore import QEvent
            from PyQt6.QtGui import QKeyEvent

            board.scene.clearSelection()
            it2.setSelected(True)
            self.assertEqual(board.delete_selected(), 1)
            self.assertEqual(board.item_count, 1)
            it_left = board.all_image_items()[0]
            it_left.setSelected(True)
            x_before_hold = it_left.pos().x()
            undo_depth_before = len(board._undo_stack)
            for idx in range(35):
                ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier, "", idx > 0)
                QApplication.sendEvent(board.view, ev)
            qt_app.processEvents()
            self.assertAlmostEqual(it_left.pos().x(), x_before_hold + 35 * 4.0, places=2)
            self.assertEqual(len(board._undo_stack), undo_depth_before + 1)
            self.assertEqual((board.view.horizontalScrollBar().value(), board.view.verticalScrollBar().value()), sb0)

            # 1 次撤销回到长按起点，第 2 次撤销完整恢复之前删掉的 it2
            self.assertTrue(board.undo(show_toast=False))
            it_restored = board.all_image_items()[0]
            self.assertAlmostEqual(it_restored.pos().x(), x_before_hold, places=2)
            self.assertTrue(board.undo(show_toast=False))
            self.assertEqual(board.item_count, 2)

            board.close()
            qt_app.processEvents()

    @unittest.skipIf(
        os.name != "nt" or os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen",
        "QWebEngineView + Win32 Z-order test requires a real Windows desktop display",
    )
    def test_topmost_refboard_and_pin_ask_ai_raises_popup_above_both(self):
        import ctypes
        import os
        from PyQt6.QtCore import QPoint, QPointF, Qt
        from PyQt6.QtGui import QColor, QPixmap
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication
        import pin_window
        import refboard_window

        qt_app = QApplication.instance() or QApplication(sys.argv)

        def _win_z_ranks(*hwnds: int):
            u = ctypes.WinDLL("user32", use_last_error=True)
            u.GetTopWindow.argtypes = [ctypes.c_void_p]
            u.GetTopWindow.restype = ctypes.c_void_p
            u.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            u.GetWindow.restype = ctypes.c_void_p
            res = {h: -1 for h in hwnds}
            cur = u.GetTopWindow(None)
            idx = 0
            while cur:
                v = int(cur)
                if v in res:
                    res[v] = idx
                cur = u.GetWindow(cur, 2)
                idx += 1
            return [res[h] for h in hwnds]

        def _win_is_topmost(hwnd: int) -> bool:
            u = ctypes.WinDLL("user32", use_last_error=True)
            getter = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
            getter.argtypes = [ctypes.c_void_p, ctypes.c_int]
            getter.restype = ctypes.c_ssize_t
            return bool(getter(ctypes.c_void_p(hwnd), -20) & 0x00000008)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg_path = root / "config.json"
            cfg = {
                "ui": {"theme": "dark", "pinned": False, "lang": "zh", "width_ratio": 0.4, "height_ratio": 0.4},
                "capture": {"screenshot_dir": str(root)},
                "hotkeys": {},
            }
            popup = ui_popup.QuickAskPopup(cfg, config_path=cfg_path)
            board = refboard_window.RefBoardWindow(cfg_path, lang="zh", is_light=False)
            board.open_board()
            p1 = QPixmap(220, 140)
            p1.fill(QColor("#2563EB"))
            p2 = QPixmap(200, 140)
            p2.fill(QColor("#10B981"))
            it1 = board.add_image_from_pixmap(p1, scene_pos=QPointF(0.0, 0.0))
            assert it1 is not None

            mgr = pin_window.PinManager(lang="zh", is_light=False)
            pin_win = mgr.create_pin_from_pixmap(p2, anchor=QPoint(320, 240), show=True)
            assert pin_win is not None
            qt_app.processEvents()

            ctrl = qa_app.QuickAskApp.__new__(qa_app.QuickAskApp)
            ctrl._lang = "zh"
            ctrl.popup = popup
            ctrl._refboard = board
            ctrl._pin_manager = mgr
            ctrl._last_source_label = "桌面"
            ctrl._capture_return_to_popup = False
            ctrl._capture_append_mode = False
            ctrl._capture_return_to_board = False
            popup.set_topmost_ref_checker(ctrl._has_visible_topmost_ref_window)
            board.ask_ai_requested.connect(ctrl._on_ref_ask_ai)
            mgr.ask_ai_requested.connect(ctrl._on_ref_ask_ai)

            try:
                # 1. 从置顶画板右键菜单点击“发给 QuickAsk 提问”，默认非置顶聊天窗也必须压过置顶画板和置顶贴屏
                menu = board.build_context_menu(it1)
                menu.popup_at(board.mapToGlobal(QPoint(180, 180)))
                qt_app.processEvents()
                ask_row_pt = menu._row_rects[0].center().toPoint()
                QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, ask_row_pt)
                qt_app.processEvents()
                QTest.qWait(40)

                self.assertTrue(popup.isVisible())
                self.assertFalse(popup._pinned)
                self.assertTrue(popup.is_temporarily_topmost)
                hp, hb, hpin = int(popup.winId()), int(board.winId()), int(pin_win.winId())
                if os.name == "nt":
                    rp, rb, rpin = _win_z_ranks(hp, hb, hpin)
                    self.assertGreaterEqual(rp, 0)
                    self.assertLess(rp, rb)
                    self.assertLess(rp, rpin)
                    self.assertTrue(_win_is_topmost(hp))

                # 2. 隐藏聊天窗后自动清除临时置顶，不残留 WS_EX_TOPMOST
                popup.hide()
                qt_app.processEvents()
                self.assertFalse(popup.is_temporarily_topmost)
                if os.name == "nt":
                    self.assertFalse(_win_is_topmost(hp))

                # 3. 单图贴屏悬停浮岛“问 AI”按钮：拖出按钮松手不误触发；按钮内点击触发且聊天窗置前
                pin_win._hovered = True
                _cap, btns = pin_win._overlay_capsule_and_buttons()
                ask_rect = dict(btns)["ask"]
                QTest.mousePress(pin_win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, ask_rect.center().toPoint())
                QTest.mouseRelease(pin_win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(2, 2))
                qt_app.processEvents()
                self.assertFalse(popup.isVisible())

                QTest.mouseClick(pin_win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, ask_rect.center().toPoint())
                qt_app.processEvents()
                QTest.qWait(40)
                self.assertTrue(popup.isVisible())
                self.assertTrue(popup.is_temporarily_topmost)
                if os.name == "nt":
                    rp, rb, rpin = _win_z_ranks(hp, hb, hpin)
                    self.assertLess(rp, rpin)
                    self.assertLess(rp, rb)

                # 4. 保护期结束后主动切回画板激活，聊天窗自动解除临时置顶不霸占顶层
                popup._temp_topmost_guard_until = 0.0
                board.raise_()
                board.activateWindow()
                qt_app.processEvents()
                QTest.qWait(40)
                self.assertFalse(popup.is_temporarily_topmost)
                if os.name == "nt":
                    self.assertFalse(_win_is_topmost(hp))

                # 5. 护航期内（80ms）快速切回画板，护航期满后自动复核并解除临时置顶，不永久粘死顶层
                popup.hide()
                qt_app.processEvents()
                board.send_selected_to_ai()
                QTest.qWait(70)
                board.raise_()
                board.activateWindow()
                qt_app.processEvents()
                QTest.qWait(430)
                self.assertFalse(popup.is_temporarily_topmost)
                if os.name == "nt":
                    self.assertFalse(_win_is_topmost(hp))

                # 6. 临时置顶态下打开大图预览弹窗（非模态/模态）不会误清临时置顶，且预览窗压在置顶画板之上
                shot_fp = root / "preview_shot.png"
                self.assertTrue(p1.save(str(shot_fp), "PNG"))
                board.send_selected_to_ai()
                QTest.qWait(400)
                dlg = ui_popup.ImagePreviewDialog(str(shot_fp), popup)
                dlg.show()
                dlg.activateWindow()
                qt_app.processEvents()
                QTest.qWait(80)
                self.assertTrue(popup.is_temporarily_topmost)
                if os.name == "nt":
                    hd = int(dlg.winId())
                    self.assertTrue(_win_is_topmost(hp))
                    self.assertTrue(_win_is_topmost(hd))
                    rd, rp, rb = _win_z_ranks(hd, hp, hb)
                    self.assertLess(rd, rb)
                    self.assertLess(rp, rb)
                dlg.close()
                qt_app.processEvents()
                QTest.qWait(60)
                self.assertTrue(popup.is_temporarily_topmost)

                # 7. 存在置顶画板/贴屏时，截屏问 AI、取消截屏恢复、打开设置、托盘呼出也自动压过置顶窗口
                popup.hide()
                qt_app.processEvents()
                ctrl._on_region_captured(str(shot_fp), QPoint(300, 300))
                QTest.qWait(60)
                self.assertTrue(popup.is_temporarily_topmost)
                if os.name == "nt":
                    rp, rb, rpin = _win_z_ranks(hp, hb, hpin)
                    self.assertLess(rp, rb)
                    self.assertLess(rp, rpin)

                popup.hide()
                qt_app.processEvents()
                popup.open_settings("general")
                QTest.qWait(60)
                self.assertTrue(popup.is_temporarily_topmost)
                if os.name == "nt":
                    rp, rb, rpin = _win_z_ranks(hp, hb, hpin)
                    self.assertLess(rp, rb)
                    self.assertLess(rp, rpin)

                # 8. 已手动置顶的聊天窗被置顶画板盖住后，再从画板发图也能抬到画板最前（验证 64 位 SetWindowPos 修复）
                popup.set_pinned(True)
                qt_app.processEvents()
                board.raise_()
                board.activateWindow()
                qt_app.processEvents()
                QTest.qWait(30)
                board.send_selected_to_ai()
                qt_app.processEvents()
                QTest.qWait(40)
                if os.name == "nt":
                    rp, rb = _win_z_ranks(hp, hb)
                    self.assertLess(rp, rb)
            finally:
                mgr.close_all()
                board.close()
                popup.close()
                qt_app.processEvents()

    def test_pin_ctrl_drag_out_mime_autoclose_and_cancel_recovery(self) -> None:
        from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
        from PyQt6.QtGui import QColor, QImage, QMouseEvent, QPixmap
        from PyQt6.QtWidgets import QApplication
        import pin_window
        import ui_popup

        qt_app = QApplication.instance() or QApplication(sys.argv)

        class _FakeDrag:
            def __init__(self, action_to_return: Qt.DropAction) -> None:
                self.action_to_return = action_to_return
                self.mime = None
                self.pixmap = None
                self.hotspot = None
                self.supported = None

            def setMimeData(self, mime) -> None:
                self.mime = mime

            def setPixmap(self, pm) -> None:
                self.pixmap = pm

            def setHotSpot(self, pt) -> None:
                self.hotspot = pt

            def exec(self, supported) -> Qt.DropAction:
                self.supported = supported
                return self.action_to_return

        # 1. 构造 240x120 贴屏并旋转 90°，确认拖出载荷含旋转后的 PNG URL + 位图，且可被主聊天窗解析
        src = QPixmap(240, 120)
        src.fill(QColor("#38BDF8"))
        win = pin_window.PinnedImageWindow(src, is_light=True)
        win.set_pin_opacity(0.85, show_hud=False)
        win.rotate_cw(90, show_hud=False)
        win.show()
        qt_app.processEvents()
        try:
            mime = win.build_drag_mime_data()
            self.assertIsNotNone(mime)
            assert mime is not None
            self.assertTrue(mime.hasUrls())
            self.assertTrue(mime.hasImage())
            exported = Path(mime.urls()[0].toLocalFile())
            self.assertTrue(exported.is_file())
            exported_img = QImage(str(exported))
            self.assertEqual((exported_img.width(), exported_img.height()), (120, 240))
            self.assertEqual(
                [str(Path(p).resolve()) for p in ui_popup.QuickAskPopup._extract_dropped_local_paths(None, mime)],
                [str(exported.resolve())],
            )

            preview = win._build_drag_preview_pixmap(128)
            self.assertFalse(preview.isNull())
            self.assertLessEqual(preview.width(), 140)
            self.assertLessEqual(preview.height(), 140)

            # 2. 模拟拖放取消（Qt.DropAction.IgnoreAction）：贴屏不关闭且透明度恢复原值
            fake_cancel = _FakeDrag(Qt.DropAction.IgnoreAction)
            res_cancel = win.start_external_drag(drag_factory=lambda _w: fake_cancel)
            qt_app.processEvents()
            self.assertEqual(res_cancel, Qt.DropAction.IgnoreAction)
            self.assertEqual(fake_cancel.supported, Qt.DropAction.CopyAction)
            self.assertTrue(win.isVisible())
            self.assertAlmostEqual(win.windowOpacity(), 0.85, places=2)

            # 3. 模拟 Ctrl + 左键按住并移动超阈值，且目标接受拖放（Qt.DropAction.CopyAction）→ 自动关闭贴屏且临时 PNG 仍保留
            closed_flags: List[bool] = []
            win.closed.connect(lambda _w: closed_flags.append(True))
            fake_ok = _FakeDrag(Qt.DropAction.CopyAction)
            orig_start = win.start_external_drag
            triggered: List[bool] = []

            def _wrapped_start() -> Qt.DropAction:
                triggered.append(True)
                return orig_start(drag_factory=lambda _w: fake_ok)

            win.start_external_drag = _wrapped_start  # type: ignore[method-assign]
            center = QPoint(win.width() // 2, win.height() // 2)
            press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(center), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier)
            win.mousePressEvent(press)
            self.assertTrue(win._drag_out_pending)
            self.assertFalse(win._dragging)

            # 小幅移动不触发（防误触）
            tiny_move = QMouseEvent(
                QEvent.Type.MouseMove, QPointF(center + QPoint(1, 1)), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier
            )
            win.mouseMoveEvent(tiny_move)
            self.assertEqual(triggered, [])

            # 超过阈值立即触发并自动关闭贴屏
            big_move = QMouseEvent(
                QEvent.Type.MouseMove, QPointF(center + QPoint(24, 12)), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier
            )
            win.mouseMoveEvent(big_move)
            qt_app.processEvents()
            self.assertEqual(triggered, [True])
            self.assertEqual(len(closed_flags), 1)
            self.assertTrue(exported.is_file())
        finally:
            if not pin_window._is_qt_deleted(win):
                win.close()
                qt_app.processEvents()

    def test_cross_platform_autostart_proxy_hotkeys_and_capture(self):
        """验证 macOS / Linux 开机自启文件、scutil 代理解析、pynput 热键转换及跨平台降级逻辑。"""
        import plistlib
        import platform_utils

        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td).resolve()
            # 1. macOS LaunchAgents .plist 开启、读取与关闭
            self.assertFalse(platform_utils.is_auto_start_enabled("QuickAsk", platform_override="darwin", home_dir=fake_home))
            ok, err = platform_utils.set_auto_start_enabled(
                True,
                command='"/Applications/QuickAsk.app/Contents/MacOS/QuickAsk" --silent',
                app_name="QuickAsk",
                platform_override="darwin",
                home_dir=fake_home,
            )
            self.assertTrue(ok, err)
            self.assertTrue(platform_utils.is_auto_start_enabled("QuickAsk", platform_override="darwin", home_dir=fake_home))
            plist_file = fake_home / "Library" / "LaunchAgents" / "io.quickask.quickask.plist"
            self.assertTrue(plist_file.is_file())
            plist_data = plistlib.loads(plist_file.read_bytes())
            self.assertEqual(plist_data["ProgramArguments"], ["/Applications/QuickAsk.app/Contents/MacOS/QuickAsk", "--silent"])
            self.assertTrue(plist_data["RunAtLoad"])
            ok, err = platform_utils.set_auto_start_enabled(False, app_name="QuickAsk", platform_override="darwin", home_dir=fake_home)
            self.assertTrue(ok, err)
            self.assertFalse(plist_file.exists())

            # 2. Linux XDG autostart .desktop 开启、读取与关闭
            self.assertFalse(platform_utils.is_auto_start_enabled("QuickAsk", platform_override="linux", home_dir=fake_home))
            ok, err = platform_utils.set_auto_start_enabled(
                True,
                command='"/opt/QuickAsk/QuickAsk" --silent',
                app_name="QuickAsk",
                platform_override="linux",
                home_dir=fake_home,
            )
            self.assertTrue(ok, err)
            self.assertTrue(platform_utils.is_auto_start_enabled("QuickAsk", platform_override="linux", home_dir=fake_home))
            desktop_file = fake_home / ".config" / "autostart" / "quickask.desktop"
            self.assertTrue(desktop_file.is_file())
            self.assertIn('Exec="/opt/QuickAsk/QuickAsk" --silent', desktop_file.read_text(encoding="utf-8"))
            ok, err = platform_utils.set_auto_start_enabled(False, app_name="QuickAsk", platform_override="linux", home_dir=fake_home)
            self.assertTrue(ok, err)
            self.assertFalse(desktop_file.exists())

        # 3. macOS scutil --proxy 解析（HTTPS / SOCKS / 未启用）
        sample_http = """
        <dictionary> {
          HTTPEnable : 1
          HTTPPort : 7890
          HTTPProxy : 127.0.0.1
          HTTPSEnable : 1
          HTTPSPort : 7890
          HTTPSProxy : 127.0.0.1
        }
        """
        self.assertEqual(providers._parse_macos_scutil_proxy(sample_http), (True, "http://127.0.0.1:7890"))
        sample_socks = """
        <dictionary> {
          HTTPEnable : 0
          SOCKSEnable : 1
          SOCKSPort : 1080
          SOCKSProxy : 127.0.0.1
        }
        """
        self.assertEqual(providers._parse_macos_scutil_proxy(sample_socks), (True, "socks5://127.0.0.1:1080"))
        self.assertEqual(providers._parse_macos_scutil_proxy("HTTPEnable : 0"), (False, ""))

        # 4. 跨平台热键别名解析与 pynput 语法转换
        self.assertEqual(qa_app.normalize_hotkey_spec("option+shift+q"), "Alt+Shift+Q")
        self.assertEqual(qa_app.normalize_hotkey_spec("cmd+f1"), "Win+F1")
        self.assertEqual(qa_app.hotkey_spec_to_pynput("Alt+Q"), "<alt>+q")
        self.assertEqual(qa_app.hotkey_spec_to_pynput("Alt+Shift+Q"), "<alt>+<shift>+q")
        self.assertEqual(qa_app.hotkey_spec_to_pynput("Cmd+F1"), "<cmd>+<f1>")
        self.assertEqual(qa_app.hotkey_spec_to_pynput("Ctrl+Option+9"), "<ctrl>+<alt>+9")

    def test_multi_vendor_key_detection_and_sk_probe_privacy(self):
        # 1. 全量专属前缀/格式识别（向后兼容 detect_provider_from_key + 元数据 detect_provider_profile_from_key）
        self.assertEqual(providers.detect_provider_from_key("sk-svcacct-abc123456"), "openai")
        self.assertEqual(providers.detect_provider_from_key("sk-admin-abc123456"), "openai")
        self.assertEqual(providers.detect_provider_from_key("gsk_demo1234567890"), "custom")
        self.assertEqual(providers.detect_provider_from_key("xai-demo1234567890"), "custom")
        self.assertEqual(providers.detect_provider_from_key("pplx-demo1234567890"), "custom")
        self.assertEqual(providers.detect_provider_from_key("csk-demo1234567890"), "custom")
        self.assertEqual(providers.detect_provider_from_key("fw_demo1234567890"), "custom")
        self.assertEqual(providers.detect_provider_from_key("0123456789abcdef0123456789abcdef.AbCdEf0123456789"), "custom")
        self.assertEqual(providers.detect_provider_from_key("sk-ant-api03-demo"), "")
        self.assertEqual(providers.detect_provider_from_key("sk-0123456789abcdef0123456789abcdef"), "")

        ant = providers.detect_provider_profile_from_key("sk-ant-api03-demo")
        self.assertIsNotNone(ant)
        self.assertTrue(ant["unsupported"])
        self.assertEqual(ant["vendor"], "anthropic")

        groq_p = providers.detect_provider_profile_from_key("gsk_demo1234567890")
        self.assertEqual(groq_p["vendor"], "groq")
        self.assertEqual(groq_p["base_url"], "https://api.groq.com/openai/v1")

        zhipu_p = providers.detect_provider_profile_from_key("0123456789abcdef0123456789abcdef.AbCdEf0123456789")
        self.assertEqual(zhipu_p["vendor"], "zhipu")
        self.assertEqual(zhipu_p["base_url"], "https://open.bigmodel.cn/api/paas/v4")

        import urllib.error
        from unittest.mock import patch

        class _FakeResp:
            def __init__(self, payload_dict):
                self._raw = json.dumps(payload_dict).encode("utf-8")
            def read(self):
                return self._raw
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        def _make_router_opener(routes, call_log):
            class _RouterOpener:
                def open(self, req, timeout=12):
                    url = req.full_url
                    call_log.append(url)
                    if url in routes:
                        val = routes[url]
                        if isinstance(val, Exception):
                            raise val
                        return _FakeResp(val)
                    raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
            return _RouterOpener()

        # 2. OpenAI 默认通道输入 DeepSeek 32 位 hex Key → 自动并发探测命中 DeepSeek
        ds_key = "sk-0123456789abcdef0123456789abcdef"
        calls_ds = []
        opener_ds = _make_router_opener(
            {
                "https://api.deepseek.com/v1/models": {
                    "data": [{"id": "deepseek-reasoner"}, {"id": "deepseek-chat"}]
                }
            },
            calls_ds,
        )
        with patch.object(providers, "_build_url_opener", return_value=opener_ds):
            res_ds = providers.test_and_fetch_provider_models(
                {},
                {"preset": "openai", "base_url": "https://api.openai.com/v1", "api_key": ds_key},
                lang="zh",
            )
        self.assertTrue(res_ds["ok"])
        self.assertEqual(res_ds["detected_preset"], "deepseek")
        self.assertEqual(res_ds["detected_base_url"], "https://api.deepseek.com/v1")
        self.assertEqual(res_ds["recommended_id"], "deepseek-chat")
        self.assertIn("DeepSeek", res_ds["message"])

        # 3. 阿里云百炼同为 32 位 hex Key → DeepSeek 401，DashScope 200，准确命中阿里云百炼（不误判 DeepSeek）
        calls_ali = []
        opener_ali = _make_router_opener(
            {
                "https://dashscope.aliyuncs.com/compatible-mode/v1/models": {
                    "data": [{"id": "qwen-turbo"}, {"id": "qwen-plus"}, {"id": "qwen-max"}]
                }
            },
            calls_ali,
        )
        with patch.object(providers, "_build_url_opener", return_value=opener_ali):
            res_ali = providers.test_and_fetch_provider_models(
                {},
                {"preset": "openai", "base_url": "https://api.openai.com/v1", "api_key": ds_key},
                lang="zh",
            )
        self.assertTrue(res_ali["ok"])
        self.assertEqual(res_ali["detected_preset"], "custom")
        self.assertEqual(res_ali["detected_vendor"], "dashscope")
        self.assertEqual(res_ali["detected_base_url"], "https://dashscope.aliyuncs.com/compatible-mode/v1")
        self.assertEqual(res_ali["recommended_id"], "qwen-plus")

        # 4. Kimi 通用 48 位 sk- Key → OpenAI 主通道 401 后自动回退探测命中 Moonshot
        kimi_key = "sk-" + "AbCdEfGh12345678" * 3
        calls_kimi = []
        opener_kimi = _make_router_opener(
            {
                "https://api.moonshot.cn/v1/models": {
                    "data": [{"id": "moonshot-v1-32k"}, {"id": "kimi-k2"}]
                }
            },
            calls_kimi,
        )
        with patch.object(providers, "_build_url_opener", return_value=opener_kimi):
            res_kimi = providers.test_and_fetch_provider_models(
                {},
                {"preset": "openai", "base_url": "https://api.openai.com/v1", "api_key": kimi_key},
                lang="zh",
            )
        self.assertTrue(res_kimi["ok"])
        self.assertEqual(res_kimi["detected_preset"], "custom")
        self.assertEqual(res_kimi["detected_vendor"], "moonshot")
        self.assertEqual(res_kimi["detected_base_url"], "https://api.moonshot.cn/v1")
        self.assertEqual(res_kimi["recommended_id"], "kimi-k2")

        # 5. Groq gsk_ 专属前缀 → 在 OpenAI 预设下直接切到 Groq 官方端点，仅请求 1 次
        calls_groq = []
        opener_groq = _make_router_opener(
            {
                "https://api.groq.com/openai/v1/models": {
                    "data": [{"id": "llama-3.1-8b-instant"}, {"id": "llama-3.3-70b-versatile"}]
                }
            },
            calls_groq,
        )
        with patch.object(providers, "_build_url_opener", return_value=opener_groq):
            res_groq = providers.test_and_fetch_provider_models(
                {},
                {"preset": "openai", "base_url": "https://api.openai.com/v1", "api_key": "gsk_demo1234567890"},
                lang="zh",
            )
        self.assertTrue(res_groq["ok"])
        self.assertEqual(res_groq["detected_preset"], "custom")
        self.assertEqual(res_groq["detected_base_url"], "https://api.groq.com/openai/v1")
        self.assertEqual(res_groq["recommended_id"], "llama-3.3-70b-versatile")
        self.assertEqual(calls_groq, ["https://api.groq.com/openai/v1/models"])

        # 6. Anthropic sk-ant- → 默认预设下直接阻断不发网络请求；Custom 自定义中转站地址下放行
        calls_ant = []
        opener_ant = _make_router_opener(
            {"https://proxy.example.com/v1/models": {"data": [{"id": "claude-sonnet-4"}]}},
            calls_ant,
        )
        with patch.object(providers, "_build_url_opener", return_value=opener_ant):
            res_ant_block = providers.test_and_fetch_provider_models(
                {},
                {"preset": "openai", "base_url": "https://api.openai.com/v1", "api_key": "sk-ant-api03-demo"},
                lang="zh",
            )
            self.assertFalse(res_ant_block["ok"])
            self.assertEqual(calls_ant, [])
            self.assertIn("Anthropic", res_ant_block["error"])

            res_ant_proxy = providers.test_and_fetch_provider_models(
                {},
                {"preset": "custom", "base_url": "https://proxy.example.com/v1", "api_key": "sk-ant-api03-demo"},
                lang="zh",
            )
            self.assertTrue(res_ant_proxy["ok"])
            self.assertEqual(calls_ant, ["https://proxy.example.com/v1/models"])

        # 7. 隐私边界：Custom 或手填第三方自定义 Base URL 测通失败时，绝不把 Key 外发给任何其他厂商
        calls_priv = []
        opener_priv = _make_router_opener({}, calls_priv)
        with patch.object(providers, "_build_url_opener", return_value=opener_priv):
            res_priv1 = providers.test_and_fetch_provider_models(
                {},
                {"preset": "custom", "base_url": "https://my-relay.example.com/v1", "api_key": ds_key},
                lang="zh",
            )
            self.assertFalse(res_priv1["ok"])
            self.assertEqual(calls_priv, ["https://my-relay.example.com/v1/models"])

            calls_priv.clear()
            res_priv2 = providers.test_and_fetch_provider_models(
                {},
                {"preset": "openai", "base_url": "https://my-relay.example.com/v1", "api_key": ds_key},
                lang="zh",
            )
            self.assertFalse(res_priv2["ok"])
            self.assertEqual(calls_priv, ["https://my-relay.example.com/v1/models"])

        # 8. 扩展厂商友好命名 + 前端关键逻辑存在性
        pname, plabel = providers._resolve_custom_provider_name(
            {}, "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", ds_key
        )
        self.assertTrue(pname.startswith("custom_"))
        self.assertEqual(plabel, "DashScope (Qwen)")

        web_dir = ui_popup.WEB_INDEX_PATH.parent
        app_js = (web_dir / "app.js").read_text(encoding="utf-8")
        for tok in ("detectKeyProfile", "hasUserCustomBaseUrl", "detected_base_url", "gsk_", "sk-ant-", "xai-"):
            self.assertIn(tok, app_js)

    def test_assistant_identity_and_persona_prompts(self):
        # 1. 默认空配置自动带上 QuickAsk 桌面助手身份 + 默认角色提示词
        default_zh = providers.compose_effective_system_prompt({}, lang="zh")
        self.assertIn("QuickAsk", default_zh)
        self.assertIn("划词", default_zh)
        self.assertIn("结论先行", default_zh)

        default_en = providers.compose_effective_system_prompt({}, lang="en")
        self.assertIn("QuickAsk", default_en)
        self.assertIn("concise", default_en.lower())

        # 2. 切换内置角色（编程 / 翻译 / 写作）
        coder_zh = providers.compose_effective_system_prompt(
            {"assistant": {"identity_enabled": True, "persona": "coder", "custom_prompts": {}}},
            lang="zh",
        )
        self.assertIn("QuickAsk", coder_zh)
        self.assertIn("资深软件工程师", coder_zh)

        trans_zh = providers.compose_effective_system_prompt(
            {"assistant": {"identity_enabled": False, "persona": "translator", "custom_prompts": {}}},
            lang="zh",
        )
        self.assertNotIn("常驻在用户的电脑桌面上", trans_zh)
        self.assertIn("中英精准互译", trans_zh)

        # 3. 用户自定义改写与显式留空（关闭身份 + 清空角色 = 纯裸模型）
        custom_cfg = {
            "assistant": {
                "identity_enabled": True,
                "persona": "writer",
                "custom_prompts": {"writer": "只用鲁迅风格润色"},
            }
        }
        writer_custom = providers.compose_effective_system_prompt(custom_cfg, lang="zh")
        self.assertIn("QuickAsk", writer_custom)
        self.assertIn("只用鲁迅风格润色", writer_custom)

        raw_model_cfg = {
            "assistant": {
                "identity_enabled": False,
                "persona": "default",
                "custom_prompts": {"default": ""},
            }
        }
        self.assertEqual(providers.compose_effective_system_prompt(raw_model_cfg, lang="zh"), "")

        # 4. 老版本顶层 system_prompt 自动向后兼容不丢规则
        legacy = providers.compose_effective_system_prompt({"system_prompt": "仅用三句话作答"}, lang="zh")
        self.assertIn("QuickAsk", legacy)
        self.assertIn("仅用三句话作答", legacy)

        # 5. ModelStreamWorker 继承统一组合后的系统提示词，ConversationCompactWorker 仍保持摘要专用指令
        worker = providers.ModelStreamWorker({}, {"prompt": "hi"})
        self.assertIn("QuickAsk", worker._get_system_prompt())
        compactor = providers.ConversationCompactWorker({}, "gpt-4o-mini", "user: hi", "", request_id=1)
        self.assertNotIn("划词", compactor._get_system_prompt())

    def test_updater_version_check_security_and_staging(self):
        import shutil
        import zipfile
        from unittest.mock import patch
        import updater

        # 1. 语义化版本号解析与比较
        self.assertTrue(updater.is_newer_version("v1.2.1", "1.2.0"))
        self.assertTrue(updater.is_newer_version("1.10.0", "1.2.9"))
        self.assertTrue(updater.is_newer_version("1.2.0", "1.2.0-beta.1"))
        self.assertFalse(updater.is_newer_version("1.2.0", "1.2.0"))
        self.assertFalse(updater.is_newer_version("v1.1.9", "1.2.0"))
        self.assertFalse(updater.is_newer_version("invalid", "1.2.0"))

        # 2. GitHub 官方下载域名白名单校验（含阻断 HTTP 与第三方域名）
        self.assertTrue(updater.is_trusted_download_url("https://github.com/longgangda/QuickAsk/releases/download/v1.3.0/QuickAsk-Windows-x64.zip"))
        self.assertTrue(updater.is_trusted_download_url("https://objects.githubusercontent.com/github-production-release-asset/123"))
        self.assertFalse(updater.is_trusted_download_url("http://github.com/longgangda/QuickAsk/releases"))
        self.assertFalse(updater.is_trusted_download_url("https://evil.example.com/QuickAsk-Windows-x64.zip"))

        # 3. 各平台资产匹配
        assets = [
            {"name": "QuickAsk-Windows-x64.zip", "browser_download_url": "https://github.com/longgangda/QuickAsk/releases/download/v1.3.0/QuickAsk-Windows-x64.zip", "size": 1024},
            {"name": "QuickAsk-macOS-arm64.zip", "browser_download_url": "https://github.com/longgangda/QuickAsk/releases/download/v1.3.0/QuickAsk-macOS-arm64.zip", "size": 2048},
            {"name": "QuickAsk-Linux-x64.tar.gz", "browser_download_url": "https://github.com/longgangda/QuickAsk/releases/download/v1.3.0/QuickAsk-Linux-x64.tar.gz", "size": 3072},
        ]
        self.assertEqual(updater.select_release_asset(assets, platform_name="win32")["name"], "QuickAsk-Windows-x64.zip")
        self.assertEqual(updater.select_release_asset(assets, platform_name="darwin")["name"], "QuickAsk-macOS-arm64.zip")
        self.assertEqual(updater.select_release_asset(assets, platform_name="linux")["name"], "QuickAsk-Linux-x64.tar.gz")

        # 4. 6 小时冷却 + Mock GitHub Release API 检查
        class _FakeResp:
            def __init__(self, payload_bytes, headers=None):
                self._buf = payload_bytes
                self._pos = 0
                self.headers = headers or {"Content-Length": str(len(payload_bytes))}
            def read(self, n=-1):
                if n is None or n < 0:
                    chunk = self._buf[self._pos:]
                    self._pos = len(self._buf)
                    return chunk
                chunk = self._buf[self._pos:self._pos + n]
                self._pos += len(chunk)
                return chunk
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        class _FakeOpener:
            def __init__(self, payload_bytes):
                self._payload = payload_bytes
            def open(self, req, timeout=12):
                return _FakeResp(self._payload)

        fake_release = json.dumps({
            "tag_name": "v1.3.0",
            "name": "QuickAsk v1.3.0",
            "body": "- Auto update\n- Persona presets",
            "html_url": "https://github.com/longgangda/QuickAsk/releases/tag/v1.3.0",
            "assets": assets,
        }).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp)
            self.assertTrue(updater.should_auto_check_update(cfg_dir))
            with patch.object(updater, "_build_update_opener", return_value=_FakeOpener(fake_release)), \
                 patch.object(updater, "is_frozen_app", return_value=True):
                res = updater.check_for_updates({}, cfg_dir, lang="zh", force=False, current_version="1.2.0")
            self.assertTrue(res["ok"])
            self.assertFalse(res["skipped"])
            self.assertTrue(res["has_update"])
            self.assertEqual(res["latest_version"], "1.3.0")
            expected_asset = {
                "win32": "QuickAsk-Windows-x64.zip",
                "darwin": "QuickAsk-macOS-arm64.zip",
                "linux": "QuickAsk-Linux-x64.tar.gz",
            }.get(sys.platform, "")
            self.assertEqual(res["asset_name"], expected_asset)
            self.assertEqual(res["can_auto_install"], sys.platform == "win32")

            # 刚检查完，非强制自动检查应命中 6 小时冷却跳过
            self.assertFalse(updater.should_auto_check_update(cfg_dir))
            res_skip = updater.check_for_updates({}, cfg_dir, lang="zh", force=False, current_version="1.2.0")
            self.assertTrue(res_skip["skipped"])

            # 5. 非白名单 URL 下载必须直接被拦截
            with self.assertRaises(ValueError):
                updater.download_and_stage_update("https://evil.example.com/pkg.zip")

            # 6. 安全解压剥离外层 QuickAsk/ 目录 + Zip Slip 拦截
            good_zip_path = cfg_dir / "good.zip"
            with zipfile.ZipFile(good_zip_path, "w") as zf:
                zf.writestr("QuickAsk/QuickAsk.exe", b"MZ-fake-exe")
                zf.writestr("QuickAsk/web/index.html", "<html></html>")
            good_bytes = good_zip_path.read_bytes()
            progress_events = []
            with patch.object(updater, "_build_update_opener", return_value=_FakeOpener(good_bytes)):
                stage_dir, work_root = updater.download_and_stage_update(
                    "https://github.com/longgangda/QuickAsk/releases/download/v1.3.0/QuickAsk-Windows-x64.zip",
                    "QuickAsk-Windows-x64.zip",
                    progress_cb=lambda pct, dl, total: progress_events.append(pct),
                )
            try:
                self.assertTrue((stage_dir / "QuickAsk.exe").is_file())
                self.assertTrue((stage_dir / "web" / "index.html").is_file())
                self.assertIn(100, progress_events)
            finally:
                shutil.rmtree(work_root, ignore_errors=True)

            bad_zip_path = cfg_dir / "evil.zip"
            with zipfile.ZipFile(bad_zip_path, "w") as zf:
                zf.writestr("../escape.txt", "pwn")
            with self.assertRaises(ValueError):
                updater._safe_extract_zip(bad_zip_path, cfg_dir / "out")

            # 7. Windows 自替换脚本必须严格排除用户配置文件且不带 /MIR
            ps1 = updater.build_windows_updater_script(
                staging_dir=cfg_dir / "stage",
                install_dir=cfg_dir / "app's dir",
                exe_name="QuickAsk.exe",
                current_pid=12345,
                cleanup_dir=cfg_dir / "clean",
            )
            self.assertIn("config.json", ps1)
            self.assertIn("memory.md", ps1)
            self.assertIn("backups", ps1)
            self.assertNotIn("/MIR", ps1)
            self.assertIn("app''s dir", ps1)


if __name__ == "__main__":
    unittest.main()
