# -*- coding: utf-8 -*-
"""QuickAsk 轻量级后端国际化（i18n）模块：支持系统 Locale 自动识别与中英双语即时切换。"""

from __future__ import annotations

import ctypes
import locale
import os
from typing import Any, Dict

SUPPORTED_LANGS = ("zh", "en")

_STRINGS: Dict[str, Dict[str, str]] = {
    "zh": {
        "tray_settings": "设置",
        "tray_open_popup": "打开悬浮提问窗",
        "tray_region_capture": "框选截屏",
        "tray_open_refboard": "参考图画板",
        "tray_open_dir": "打开截图目录",
        "tray_quit": "退出 QuickAsk",
        "tray_tooltip": "QuickAsk\n{smart} 智能划词/框选\n{region} 强制框选截屏",
        "tray_ready_title": "QuickAsk 已就绪",
        "tray_ready_body": "按 {smart} 智能划词/框选，按 {region} 强制框选截屏。",
        "tray_hk_conflict_title": "QuickAsk 热键冲突",
        "tray_hk_conflict_body": "全局热键 {spec} 已被其他软件占用，请在设置中修改。",
        "source_desktop": "桌面",
        "source_manual": "手动打开",
        "source_tray": "托盘呼出",
        "capture_hint": "按住左键拖拽框选区域  |  松手选择问 AI / 贴屏 / 画板  |  右键或 Esc 取消",
        "capture_locked_hint": "Enter / 双击问 AI  ·  T 贴屏  ·  B 加入画板  ·  C 复制  ·  Esc 取消",
        "capture_action_ask": "问 AI",
        "capture_action_pin": "贴屏",
        "capture_action_board": "画板",
        "capture_action_copy": "复制",
        "capture_action_cancel": "取消",
        "pin_ask_ai": "发给 QuickAsk 提问",
        "pin_send_board": "收入参考图画板",
        "pin_copy": "复制图片",
        "pin_save_as": "另存为 PNG…",
        "pin_always_on_top": "置顶显示",
        "pin_reset_size": "恢复 100% 尺寸",
        "pin_opacity": "透明度",
        "pin_close": "关闭贴屏",
        "pin_copied": "已复制图片",
        "pin_on_hud": "已置顶",
        "pin_off_hud": "取消置顶",
        "pin_saved": "已保存到 {name}",
        "pin_save_title": "保存贴屏图片",
        "board_title": "参考图画板",
        "board_empty_hint": "拖入图片、Ctrl+V 粘贴，或截屏加入画板",
        "board_empty_sub": "滚轮缩放  ·  中键或空格拖动画布  ·  G 自动整理  ·  F 适应窗口",
        "board_add_images": "导入图片",
        "board_capture_to_board": "截屏加入",
        "board_pack_grid": "自动网格排版",
        "board_fit_view": "适应窗口",
        "board_open_file": "打开画板 (.qref)…",
        "board_save_file": "保存画板 (.qref)…",
        "board_new_board": "新建空白画板",
        "board_always_on_top": "置顶画板",
        "board_opacity": "窗口透明度",
        "board_close": "隐藏画板",
        "board_ask_ai": "发给 QuickAsk 提问",
        "board_pop_pin": "弹出为独立贴屏",
        "board_bring_front": "置于顶层",
        "board_send_back": "置于底层",
        "board_rotate_cw": "顺时针旋转 90°",
        "board_flip_h": "水平镜像",
        "board_flip_v": "垂直镜像",
        "board_reset_transform": "重置缩放与旋转",
        "board_delete_selected": "删除选中",
        "board_paste": "粘贴图片",
        "board_count_badge": "{count} 张",
        "board_saved_toast": "已保存画板：{name}",
        "board_opened_toast": "已打开画板：{name}",
        "board_packed_toast": "已完成自动网格排版",
        "board_added_toast": "已添加 {count} 张图片",
        "board_open_dialog_title": "打开参考图画板",
        "board_save_dialog_title": "保存参考图画板",
        "board_pick_images_title": "导入参考图",
        "board_qref_filter": "QuickAsk 参考图画板 (*.qref)",
        "board_images_filter": "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;所有文件 (*.*)",
        "capture_fallback_warn": "截图目录不可写，已自动暂存至系统临时目录，建议在设置中更换目录。",
        "capture_fail_warn": "截图保存失败：目标目录与系统临时目录均不可写，请检查磁盘空间与权限。",
        "pick_dir_title": "选择截图保存目录",
        "pick_files_title": "选择要附加的本地文件",
        "pick_files_filter": "支持的文件 (*.txt *.md *.py *.js *.ts *.tsx *.jsx *.json *.yaml *.yml *.toml *.ini *.csv *.log *.html *.css *.sql *.xml *.sh *.ps1 *.c *.cpp *.h *.java *.go *.rs *.png *.jpg *.jpeg *.webp);;所有文件 (*.*)",
        "cfg_created_notice": "首次启动已自动创建默认配置文件，可在设置中扫描或配置模型。",
        "cfg_migrated_notice": "已将旧版配置自动迁移至统一配置目录，原有模型与 API Key 已保留。",
        "cfg_readonly_notice": "配置目录不可写（{err}），已以临时默认配置运行。",
        "ipc_config_mismatch": "QuickAsk 已在后台运行（使用配置：{current}），如需切换配置请先从托盘退出。",
        "keyring_missing_warn": "部分通道密钥保存在系统钥匙串中，但当前环境未安装 keyring 组件（{providers}），请重新填入 API Key。",
        "cfg_broken_title": "QuickAsk 配置加载异常",
        "cfg_broken_text": "读取配置文件失败：\n{path}\n\n错误详情：{err}",
        "cfg_broken_btn_reset": "备份并重置为默认配置",
        "cfg_broken_btn_open": "打开文件手动修复并退出",
        "cfg_broken_btn_exit": "退出",
        "cfg_broken_recovered": "原配置文件已损坏并备份为 {backup}，已使用默认配置启动。",
        "hk_same_error": "智能划词快捷键与截图快捷键不能相同",
        "hk_occupied_error": "全局快捷键 {spec} 已被其他软件占用，请换一个组合",
        "settings_saved": "设置已保存并生效",
        "open_dir_failed": "无法打开截图目录：{err}",
        "provider_added": "已添加并切换到 {label}",
        "models_adapted_batch": "已一键适配 {count} 个模型并立即生效",
        "models_adapted_single": "已一键适配并切换到 {label}",
        "models_switched": "已切换当前模型为 {label}",
        "models_adapt_none": "所有可直连模型均已适配就绪",
        "autostart_on": "已开启开机自动启动",
        "autostart_off": "已关闭开机自动启动",
        "autostart_failed": "设置开机自启失败：{err}",
        "model_removed": "已移除模型 {label}",
        "model_remove_not_found": "未找到要移除的模型配置",
        "screen_share_captured": "已捕获当前屏幕画面",
        "screen_share_failed": "共享屏幕抓屏失败，已按纯文本提问",
        "workspace_recent": "最近的工作区",
        "workspace_browse": "选择其他文件夹…",
        "workspace_pick_title": "选择 Agent 授权工作区目录",
        "workspace_switch_busy": "请先结束当前 Agent 请求，再切换工作区。",
        "workspace_root_blocked": "不能将磁盘根目录或系统目录设为工作区，请选择项目文件夹。",
        "workspace_unavailable": "无法打开工作区：{path}",
        "workspace_save_failed": "无法保存工作区设置：{err}",
        "workspace_approval_expired": "该工具审批已结束。",
    },
    "en": {
        "tray_settings": "Settings",
        "tray_open_popup": "Open QuickAsk",
        "tray_region_capture": "Region Screenshot",
        "tray_open_refboard": "Reference Board",
        "tray_open_dir": "Open Screenshots",
        "tray_quit": "Quit QuickAsk",
        "tray_tooltip": "QuickAsk\n{smart} Smart Ask / Capture\n{region} Region Screenshot",
        "tray_ready_title": "QuickAsk is ready",
        "tray_ready_body": "Press {smart} for Smart Ask, or {region} for Region Screenshot.",
        "tray_hk_conflict_title": "QuickAsk Hotkey Conflict",
        "tray_hk_conflict_body": "Global hotkey {spec} is already in use. Change it in Settings.",
        "source_desktop": "Desktop",
        "source_manual": "Manual",
        "source_tray": "Tray",
        "capture_hint": "Drag to select region  |  Release to Ask AI / Pin / Board  |  Right-click or Esc to cancel",
        "capture_locked_hint": "Enter / Double-click Ask AI  ·  T Pin  ·  B Board  ·  C Copy  ·  Esc Cancel",
        "capture_action_ask": "Ask AI",
        "capture_action_pin": "Pin",
        "capture_action_board": "Board",
        "capture_action_copy": "Copy",
        "capture_action_cancel": "Cancel",
        "pin_ask_ai": "Ask QuickAsk AI",
        "pin_send_board": "Move to Reference Board",
        "pin_copy": "Copy Image",
        "pin_save_as": "Save as PNG…",
        "pin_always_on_top": "Always on Top",
        "pin_reset_size": "Reset to 100%",
        "pin_opacity": "Opacity",
        "pin_close": "Close Pin",
        "pin_copied": "Image copied",
        "pin_on_hud": "Pinned",
        "pin_off_hud": "Unpinned",
        "pin_saved": "Saved to {name}",
        "pin_save_title": "Save Pinned Image",
        "board_title": "Reference Board",
        "board_empty_hint": "Drop images, press Ctrl+V, or capture a screenshot",
        "board_empty_sub": "Scroll to zoom  ·  Middle/Space drag to pan  ·  G auto pack  ·  F fit view",
        "board_add_images": "Import Images",
        "board_capture_to_board": "Capture to Board",
        "board_pack_grid": "Auto Grid Pack",
        "board_fit_view": "Fit View",
        "board_open_file": "Open Board (.qref)…",
        "board_save_file": "Save Board (.qref)…",
        "board_new_board": "New Blank Board",
        "board_always_on_top": "Always on Top",
        "board_opacity": "Window Opacity",
        "board_close": "Hide Board",
        "board_ask_ai": "Ask QuickAsk AI",
        "board_pop_pin": "Pop Out as Pin",
        "board_bring_front": "Bring to Front",
        "board_send_back": "Send to Back",
        "board_rotate_cw": "Rotate 90° CW",
        "board_flip_h": "Flip Horizontal",
        "board_flip_v": "Flip Vertical",
        "board_reset_transform": "Reset Transform",
        "board_delete_selected": "Delete Selected",
        "board_paste": "Paste Image",
        "board_count_badge": "{count} img",
        "board_saved_toast": "Board saved: {name}",
        "board_opened_toast": "Board opened: {name}",
        "board_packed_toast": "Auto grid layout applied",
        "board_added_toast": "Added {count} image(s)",
        "board_open_dialog_title": "Open Reference Board",
        "board_save_dialog_title": "Save Reference Board",
        "board_pick_images_title": "Import Reference Images",
        "board_qref_filter": "QuickAsk Reference Board (*.qref)",
        "board_images_filter": "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;All Files (*.*)",
        "capture_fallback_warn": "Screenshot folder is not writable. Saved to temp directory instead; update folder in Settings.",
        "capture_fail_warn": "Failed to save screenshot: both target and temp directories are unwritable.",
        "pick_dir_title": "Select Screenshot Directory",
        "pick_files_title": "Attach Local Files",
        "pick_files_filter": "Supported Files (*.txt *.md *.py *.js *.ts *.tsx *.jsx *.json *.yaml *.yml *.toml *.ini *.csv *.log *.html *.css *.sql *.xml *.sh *.ps1 *.c *.cpp *.h *.java *.go *.rs *.png *.jpg *.jpeg *.webp);;All Files (*.*)",
        "cfg_created_notice": "Default config created. Open Settings -> Models to add an API key or scan local models.",
        "cfg_migrated_notice": "Migrated existing configuration to the standard user folder. All models and API keys were preserved.",
        "cfg_readonly_notice": "Config folder is read-only ({err}). Running with temporary defaults.",
        "ipc_config_mismatch": "QuickAsk is already running with config: {current}. Quit from tray first to switch configs.",
        "keyring_missing_warn": "Some providers use keyring secrets ({providers}) but keyring is unavailable here. Re-enter API keys in Settings.",
        "cfg_broken_title": "QuickAsk Config Error",
        "cfg_broken_text": "Failed to load configuration file:\n{path}\n\nDetails: {err}",
        "cfg_broken_btn_reset": "Backup & Reset to Defaults",
        "cfg_broken_btn_open": "Open File & Exit",
        "cfg_broken_btn_exit": "Exit",
        "cfg_broken_recovered": "Corrupted config was backed up to {backup}; started with defaults.",
        "hk_same_error": "Smart Ask and Region Screenshot hotkeys cannot be the same.",
        "hk_occupied_error": "Global hotkey {spec} is already occupied by another app.",
        "settings_saved": "Settings saved",
        "open_dir_failed": "Failed to open screenshots folder: {err}",
        "provider_added": "Added and switched to {label}",
        "models_adapted_batch": "Auto-adapted {count} model(s) and ready to use",
        "models_adapted_single": "Auto-adapted and switched to {label}",
        "models_switched": "Switched active model to {label}",
        "models_adapt_none": "All auto-connectable models are already ready",
        "autostart_on": "Launch at startup enabled",
        "autostart_off": "Launch at startup disabled",
        "autostart_failed": "Failed to update startup setting: {err}",
        "model_removed": "Removed model {label}",
        "model_remove_not_found": "Model not found in config",
        "screen_share_captured": "Captured live screen frame",
        "screen_share_failed": "Live screen capture failed; sending text only",
        "workspace_recent": "Recent Workspaces",
        "workspace_browse": "Choose Another Folder…",
        "workspace_pick_title": "Select Agent Workspace Folder",
        "workspace_switch_busy": "Finish or stop the current Agent request before switching workspaces.",
        "workspace_root_blocked": "Choose a project folder. System folders and drive roots are blocked.",
        "workspace_unavailable": "Workspace is unavailable: {path}",
        "workspace_save_failed": "Could not save workspace settings: {err}",
        "workspace_approval_expired": "This tool approval has expired.",
    },
}


def detect_system_lang() -> str:
    """根据操作系统界面语言自动决定默认语言：中文系返回 'zh'，其余全球地区返回 'en'。"""
    if os.name == "nt":
        try:
            lcid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            primary_lang_id = lcid & 0x03FF
            # 0x04 = LANG_CHINESE
            return "zh" if primary_lang_id == 0x04 else "en"
        except Exception:
            pass
    try:
        loc = (locale.getlocale()[0] or os.environ.get("LANG") or "").lower()
        if loc.startswith("zh") or "chinese" in loc:
            return "zh"
    except Exception:
        pass
    return "en"


def resolve_lang(cfg: Dict[str, Any] | None = None) -> str:
    """读取配置语言；未显式配置时自动跟随系统语言。"""
    if isinstance(cfg, dict):
        ui = cfg.get("ui")
        if isinstance(ui, dict):
            raw = str(ui.get("lang") or "").strip().lower()
            if raw in SUPPORTED_LANGS:
                return raw
    return detect_system_lang()


def t(key: str, lang: str = "zh", **kwargs: Any) -> str:
    code = "en" if lang == "en" else "zh"
    template = _STRINGS.get(code, _STRINGS["en"]).get(key) or _STRINGS["en"].get(key, key)
    if kwargs:
        try:
            return template.format(**kwargs)
        except Exception:
            return template
    return template
