"""Windows Bilibili pin. Only the dedicated Edge page receives playback commands."""
import ctypes
from ctypes import wintypes
import queue
import re
import uuid
import time

from PyQt6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QInputDialog, QMessageBox, QPushButton, QToolTip, QWidget

DEFAULTS = {"video_toggle": "F8", "video_back": "F7", "video_forward": "F9", "video_next": "F10", "video_pass": "Alt+X",
            "video_seconds": 5, "video_opacity": 100}
KEYS = {1101: "toggle", 1102: "back", 1103: "pass", 1104: "forward", 1105: "next"}


def video_url(text):
    match = re.search(r'https?://(?:(?:www\.|m\.)?bilibili\.com/video/(BV[\da-zA-Z]+|av\d+)|b23\.tv/([\da-zA-Z]+))(?=[/?#\s]|$)', text)
    if not match:
        return None
    if match[2]:
        return "https://b23.tv/" + match[2]
    part = re.match(r'/?\?(?:[^#\s]*&)?p=(\d+)\b', text[match.end():])
    return "https://www.bilibili.com/video/" + match[1] + ("?p=" + part[1] if part else "")


EPISODES = """() => {
    const state = window.__INITIAL_STATE__;
    const data = state?.videoData;
    if (!data) return null;
    const part = Number(new URL(location.href).searchParams.get('p') || state.p || 1);
    const pages = (data.pages || []).map(p => p.page);
    const episodes = (data.ugc_season?.sections || []).flatMap(
        section => (section.episodes || []).map(e => e.bvid || e.arc?.bvid));
    return [data.bvid, part, pages, episodes];
}"""


def next_episode(info):
    """Stay within the current multipart video or its explicit collection."""
    if not info:
        return None
    bvid, part, pages, episodes = info
    if not re.fullmatch(r"BV[0-9A-Za-z]+", bvid or ""):
        return None
    if len(pages) > 1:
        if part not in pages:
            return None
        index = pages.index(part) + 1
        if index < len(pages) and type(pages[index]) is int:
            return f"https://www.bilibili.com/video/{bvid}/?p={pages[index]}"
        return None
    if bvid in episodes:
        index = episodes.index(bvid) + 1
        if index < len(episodes) and re.fullmatch(r"BV[0-9A-Za-z]+", episodes[index] or ""):
            return f"https://www.bilibili.com/video/{episodes[index]}/"
    return None


CONTROL = """([action, seconds]) => {
    const v = document.querySelector('video:popover-open');
    if (!v || v.readyState < 1) return false;
    if (action === 'back') v.currentTime = Math.max(0, v.currentTime - seconds);
    else if (action === 'forward') {
        const target = v.currentTime + seconds;
        v.currentTime = Number.isFinite(v.duration) ? Math.min(target, v.duration) : target;
    }
    else if (v.paused) return Promise.race([v.play().then(() => true, () => false), new Promise(r => setTimeout(() => r(false), 3000))]);
    else v.pause();
    return true;
}"""


def find_window(marker):
    user = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        title = ctypes.create_unicode_buffer(512)
        user.GetWindowTextW(wintypes.HWND(hwnd), title, len(title))
        if marker in title.value and user.IsWindowVisible(wintypes.HWND(hwnd)):
            found.append(wintypes.HWND(hwnd))
        return True

    user.EnumWindows(visit, 0)
    return found[0] if found else None


class VideoButton(QPushButton):
    """Compact icon with a delayed label, including the active binding."""

    def __init__(self, action):
        super().__init__()
        self.action = action
        self.paused = True
        self.setFixedSize(32, 32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delay = QTimer(self, interval=850, singleShot=True)
        self.delay.timeout.connect(self.show_hint)

    def show_hint(self):
        if self.isVisible() and self.underMouse():
            QToolTip.showText(self.mapToGlobal(self.rect().bottomLeft()), self.accessibleName(), self)

    def enterEvent(self, event):
        self.delay.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.delay.stop()
        QToolTip.hideText()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(4, 4)
        ink = QColor("#f6f8fc")
        p.setPen(QPen(ink, 1.75, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if self.action == "toggle":
            p.setBrush(ink)
            p.setPen(Qt.PenStyle.NoPen)
            if self.paused:
                path = QPainterPath(QPointF(6.5, 4))
                path.lineTo(19.5, 12)
                path.lineTo(6.5, 20)
                path.closeSubpath()
                p.drawPath(path)
            else:
                for x in (6, 14):
                    p.drawRoundedRect(QRectF(x, 4.5, 4, 15), 1, 1)
        elif self.action in ("back", "forward"):
            if self.action == "forward":
                p.translate(24, 0)
                p.scale(-1, 1)
            for x in (3, 12):
                path = QPainterPath(QPointF(x, 12))
                path.lineTo(x + 9, 5.5)
                path.lineTo(x + 9, 18.5)
                path.closeSubpath()
                p.drawPath(path)
        elif self.action == "next":
            path = QPainterPath(QPointF(5, 5))
            path.lineTo(16, 12)
            path.lineTo(5, 19)
            path.closeSubpath()
            p.drawPath(path)
            p.drawLine(19, 5, 19, 19)
        elif self.action == "pass":
            path = QPainterPath(QPointF(4, 3))
            for x, y in ((19, 10), (12, 12), (10, 19)):
                path.lineTo(x, y)
            path.closeSubpath()
            p.drawPath(path)
            p.drawLine(13, 13, 20, 20)
            p.drawLine(15, 20, 20, 20)
            p.drawLine(20, 15, 20, 20)
        else:
            p.drawLine(6, 6, 18, 18)
            p.drawLine(6, 18, 18, 6)


class Controls(QWidget):
    """A transparent input surface above the cropped, click-through Edge window."""

    def __init__(self, pin, hwnd, margins):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.pin = pin
        self.hwnd = wintypes.HWND(hwnd)
        self.margins = margins
        self.drag = None
        self.locked = False
        self.bar = QWidget(self)
        self.bar.setObjectName("bar")
        self.bar.setStyleSheet("""
            #bar { background: rgba(19,22,29,216); border-radius: 18px; border: 1px solid rgba(255,255,255,35); }
            QPushButton { background: transparent; border: none; padding: 0; border-radius: 16px; }
            QPushButton:hover { background: rgba(255,255,255,38); }
            QPushButton#close:hover { background: #c83b45; }
            QPushButton:pressed { background: rgba(255,255,255,65); }
        """)
        layout = QHBoxLayout(self.bar)
        layout.setContentsMargins(4, 3, 4, 3)
        layout.setSpacing(1)
        self.buttons = {}
        for action in ("toggle", "back", "forward", "next", "pass", "close"):
            button = VideoButton(action)
            button.setObjectName(action)
            button.clicked.connect(lambda _, name=action: self.pin.command(name))
            layout.addWidget(button)
            self.buttons[action] = button
        self.bar.hide()
        self.timeout = QTimer(self, interval=1800, singleShot=True)
        self.timeout.timeout.connect(self.hide_idle)
        rect = pin.options.get("geometry")
        geo = QRect(*rect) if isinstance(rect, list) and len(rect) == 4 and all(type(n) is int for n in rect) else QRect()
        screen = QApplication.screenAt(geo.center()) if geo.isValid() else None
        area = (screen or QApplication.primaryScreen()).availableGeometry()
        width = min(area.width(), max(340, geo.width() if geo.isValid() else 512))
        self.setGeometry(geo.x() if screen else area.right() - width - 24,
                         geo.y() if screen else area.top() + 24, width, round(width * 9 / 16))
        self.fit()
        self.configure()

    def fit(self):
        area = (QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()).availableGeometry()
        self.move(max(area.x(), min(self.x(), area.right() - self.width() + 1)),
                  max(area.y(), min(self.y(), area.bottom() - self.height() + 1)))

    def configure(self):
        opt = self.pin.options
        labels = ("Play / pause", "Rewind", "Fast forward", "Next episode", "Click-through", "Close") if self.pin.en else ("播放 / 暂停", "快退", "快进", "下一集", "鼠标穿透", "关闭")
        for (name, btn), label in zip(self.buttons.items(), labels):
            if name in ("back", "forward"):
                label += f" {opt['video_seconds']}s"
            key = opt.get("video_" + name)
            btn.setAccessibleName(f"{label}  ·  {key}" if key else label)
        self.bar.adjustSize()
        self.place_bar()
        u = ctypes.windll.user32
        # The Edge system backdrop and frame extend beyond SetWindowRgn on Windows 11.
        style = u.GetWindowLongW(self.hwnd, -16)
        if style & 0x00CF0000:
            u.SetWindowLongW(self.hwnd, -16, style & ~0x00CF0000)
            u.SetWindowPos(self.hwnd, 0, 0, 0, 0, 0, 0x37)
        dwm = ctypes.windll.dwmapi
        for attr, value in ((38, 1), (17, 0), (33, 1), (34, -2)):
            dwm.DwmSetWindowAttribute(self.hwnd, attr, ctypes.byref(ctypes.c_int(value)), 4)
        style = u.GetWindowLongW(self.hwnd, -20)
        u.SetWindowLongW(self.hwnd, -20, style | 0x80020)
        if not u.SetLayeredWindowAttributes(self.hwnd, 0, round(2.55 * opt["video_opacity"]), 2):
            raise OSError("Edge opacity unavailable")

    def place_bar(self):
        self.bar.move(self.width() - self.bar.width() - 9, 9)

    def sync_window(self, resize=True):
        u = ctypes.windll.user32
        if not u.IsWindow(self.hwnd):
            return
        rect = wintypes.RECT()
        overlay = wintypes.HWND(int(self.winId()))
        u.GetWindowRect(overlay, ctypes.byref(rect))
        left, top, bottom = self.margins
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if resize:
            gdi = ctypes.windll.gdi32
            gdi.CreateRoundRectRgn.restype = wintypes.HANDLE
            region = wintypes.HANDLE(gdi.CreateRoundRectRgn(left, top, left+w+1, top+h+1, 18, 18))
            if not u.SetWindowRgn(self.hwnd, region, True):
                gdi.DeleteObject(region)
        u.SetWindowPos(self.hwnd, overlay, rect.left-left, rect.top-top, w+2*left, h+top+bottom, 0x10)

    def resizeEvent(self, event):
        self.place_bar()
        self.sync_window()

    def moveEvent(self, event):
        self.sync_window(False)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
        if self.bar.isVisible():
            painter.setPen(QColor(255, 255, 255, 200))
            for n in (8, 13):
                painter.drawLine(self.width()-n, self.height()-5, self.width()-5, self.height()-n)

    def hide_idle(self):
        if not self.bar.underMouse():
            self.bar.hide()
            self.update()

    def enterEvent(self, event):
        if not self.locked:
            self.bar.show()
            self.timeout.start()
            self.update()

    def leaveEvent(self, event):
        self.hide_idle()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag = (event.globalPosition().toPoint(), self.geometry(), self.corner(event))

    def corner(self, event):
        return event.position().x() >= self.width()-22 and event.position().y() >= self.height()-22

    def mouseMoveEvent(self, event):
        if self.locked:
            return
        self.bar.show()
        self.update()
        self.timeout.start()
        self.setCursor(Qt.CursorShape.SizeFDiagCursor if self.corner(event) else Qt.CursorShape.SizeAllCursor)
        if self.drag:
            origin, geo, scale = self.drag
            delta = event.globalPosition().toPoint() - origin
            if scale:
                area = self.screen().availableGeometry()
                width = max(340, min(area.width(), int(area.height()*16/9), geo.width()+delta.x()))
                self.resize(width, round(width*9/16))
            else:
                self.move(geo.topLeft()+delta)

    def mouseReleaseEvent(self, event):
        if self.drag:
            origin, _, scale = self.drag
            self.drag = None
            self.fit()
            if not scale and (event.globalPosition().toPoint()-origin).manhattanLength() < 4:
                self.pin.command("toggle")

    def set_locked(self, value):
        self.bar.hide()
        self.drag = None
        QToolTip.hideText()
        self.locked = value
        self.unsetCursor()
        u = ctypes.windll.user32
        h = wintypes.HWND(int(self.winId()))
        style = u.GetWindowLongW(h, -20)
        u.SetWindowLongW(h, -20, style | 0x20 if value else style & ~0x20)
        self.update()

    def closeEvent(self, event):
        self.pin.command("close")


class _EpisodePlayback:
    """Check actual progress while the new episode settles."""

    def __init__(self, paused):
        self.paused = paused
        self.started = None
        self.last_position = None
        self.last_progress = None
        self.retry_at = 0.0
        self.attempts = 0

    def check(self, page, paused, position, now):
        if self.started is None:
            self.started = now
        if self.paused:
            if not paused:
                page.evaluate("document.querySelector('video:popover-open')?.pause()")
            return "done" if now - self.started >= 12 else "watch"
        if not paused and self.last_position is not None and position > self.last_position:
            self.last_progress = now
        self.last_position = position
        # Allow a delayed first poll to recover instead of spending all retries during buffering.
        elapsed = now - self.started
        if elapsed >= 15 and not paused and self.last_progress is not None and now - self.last_progress < 3:
            return "done"
        if elapsed >= 30 or (elapsed >= 15 and self.attempts >= 3 and now >= self.retry_at):
            return "failed"
        if paused and self.attempts < 3 and now >= self.retry_at:
            self.attempts += 1
            self.retry_at = now + (2, 5, 3)[self.attempts - 1]
            page.evaluate("""() => {
                const video = document.querySelector('video:popover-open');
                if (video?.paused) video.play().catch(() => {});
            }""")
        return "watch"


class Player(QThread):
    notice = pyqtSignal(str, str)
    ready = pyqtSignal(object, object)
    paused = pyqtSignal(bool)

    def __init__(self, url):
        super().__init__()
        self.url = url
        self.commands = queue.Queue()

    def run(self):
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as engine:
                marker = "QuickAsk-" + uuid.uuid4().hex
                context = engine.chromium.launch_persistent_context(
                    "", channel="msedge", chromium_sandbox=True, headless=False, no_viewport=True, timeout=12000,
                    args=[f"--app=data:text/html,<title>{marker}</title>", "--window-size=560,360",
                          "--autoplay-policy=no-user-gesture-required"])
                try:
                    page = context.pages[0]
                    try:
                        self.control(page, marker)
                    except Exception:
                        if not page.is_closed():
                            raise
                finally:
                    context.close()
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.notice.emit(f"无法播放，请检查 Edge、Playwright 和网络。{type(exc).__name__}",
                                 f"Check Edge, Playwright and network. {type(exc).__name__}")

    def control(self, page, marker):
        user = ctypes.windll.user32
        for _ in range(60):
            if self.isInterruptionRequested():
                return
            hwnd = find_window(marker)
            if hwnd:
                break
            page.wait_for_timeout(50)
        if not hwnd or not user.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x13):
            raise RuntimeError("Edge window unavailable")
        rect = wintypes.RECT()
        user.GetWindowRect(hwnd, ctypes.byref(rect))
        width, height, ratio = page.evaluate("[innerWidth, innerHeight, devicePixelRatio]")
        edge = max(0, round((rect.right - rect.left - width * ratio) / 2))
        top = rect.bottom - rect.top - round(height * ratio) - edge
        page.goto(self.url, wait_until="commit", timeout=15000)
        edge += 2
        top += 2
        deadline = time.monotonic() + 45
        last_state = None
        next_check = 0.0
        transition = None
        attached = False
        ready = False
        while not self.isInterruptionRequested() and not page.is_closed() and user.IsWindow(hwnd):
            page.wait_for_timeout(100)
            if not ready:
                if time.monotonic() > deadline:
                    self.notice.emit("未找到可播放的 B 站视频，请检查链接或登录状态。", "Video unavailable. Check the link or sign-in status.")
                    return
                if not re.match(r'https://www\.bilibili\.com/video/', page.url):
                    continue
                ready = page.evaluate("""() => {
                    const video = document.querySelector('.bpx-player-video-wrap video') || document.querySelector('video');
                    if (!video || !video.videoWidth || !video.videoHeight) return false;
                    video.popover = 'manual';
                    video.showPopover();
                    const css = document.createElement('style');
                    css.textContent = `
                        html, body { overflow: hidden !important; background: black !important; }
                        body * { visibility: hidden !important; }
                        video:popover-open {
                            position: fixed !important; inset: 0 !important;
                            margin: 0 !important; padding: 4px 2px 2px !important;
                            border: 0 !important; box-sizing: border-box !important;
                            width: 100vw !important; height: 100vh !important;
                            max-width: none !important; max-height: none !important;
                            transform: none !important; visibility: visible !important;
                            object-fit: contain !important; background: black !important;
                        }`;
                    document.head.appendChild(css);
                    return true;
                }""")
                if ready:
                    if not attached:
                        self.ready.emit(hwnd.value, (edge, top, edge))
                        attached = True
                    next_check = 0.0
                continue
            if time.monotonic() >= next_check:
                paused, position = page.evaluate("""() => {
                    const v = document.querySelector('video:popover-open');
                    return [v?.paused ?? true, v?.currentTime ?? 0];
                }""")
                if transition:
                    status = transition.check(page, paused, position, time.monotonic())
                    if status == "failed":
                        self.notice.emit("下一集未能持续播放，请检查网络或点击播放。",
                                         "Playback stalled. Check the connection or press play.")
                    if status != "watch":
                        transition = None
                if paused != last_state:
                    self.paused.emit(paused)
                    last_state = paused
                next_check = time.monotonic() + 0.4
            try:
                command = self.commands.get_nowait()
            except queue.Empty:
                continue
            next_check = 0.0
            if command[0] == "next":
                target = next_episode(page.evaluate(EPISODES))
                if not target:
                    self.notice.emit("已经是最后一集，或没有找到下一集。", "No next episode available.")
                    continue
                paused = page.evaluate("document.querySelector('video:popover-open')?.paused ?? true")
                transition = _EpisodePlayback(paused)
                page.goto(target, wait_until="commit", timeout=15000)
                ready = False
                deadline = time.monotonic() + 45
                last_state = None
                continue
            if command[0] == "toggle":
                transition = None  # Never override an explicit user pause or resume.
            if not page.evaluate(CONTROL, command):
                self.notice.emit("视频暂时无法播放", "Playback unavailable")


class VideoPin(QObject):
    def __init__(self, tray, parse_key, options, save_geometry):
        super().__init__()
        self.en = False
        self.tray = tray
        self.parse_key = parse_key
        self.save_geometry = save_geometry
        self.player = self.controls = None
        self.bound = []
        self._opening = False
        self.configure(options)

    def configure(self, options):
        self.options = {**DEFAULTS, **options}
        if self.controls:
            try:
                self.controls.configure()
            except OSError:
                self.command("close")

    def combos(self):
        return {self.parse_key(self.options["video_" + KEYS[key]]) for key in self.bound}

    def bind(self, options):
        for key, name in KEYS.items():
            field = "video_" + name
            try:
                mods, vk = self.parse_key(options[field])
            except ValueError:
                self.unbind()
                return field
            if not ctypes.windll.user32.RegisterHotKey(None, key, mods, vk):
                self.unbind()
                return field
            self.bound.append(key)
        return None

    def unbind(self):
        for key in self.bound:
            ctypes.windll.user32.UnregisterHotKey(None, key)
        self.bound.clear()

    def restore(self):
        failed = self.bind(self.options)
        if failed:
            self.command("unlock")
            self.tray.showMessage("QuickAsk", self.options[failed] + (" unavailable" if self.en else " 已被占用"))

    def open(self, lang):
        if self._opening:
            return
        self._opening = True
        try:
            en = lang == "en"
            title = "Pin Bilibili video" if en else "B 站视频贴屏"
            if self.player:
                choice = QMessageBox.question(None, title,
                    "Close video? Choose No to disable click-through." if en else "关闭贴屏？选“否”可保留视频并解除鼠标穿透。",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if self.player:
                    if choice == QMessageBox.StandardButton.Yes:
                        self.player.requestInterruption()
                    else:
                        self.command("unlock")
                return
            self.en = en
            o = self.options
            prompt = "Paste a Bilibili link" if en else "粘贴 B 站视频链接或分享文字"
            hints = ("Play/pause", "Back", "Forward", "Click-through", "Next episode") if en else ("播放/暂停", "快退", "快进", "鼠标穿透", "下一集")
            text, ok = QInputDialog.getText(None, title, prompt + "\n" +
                f"{o['video_toggle']} {hints[0]}    {o['video_next']} {hints[4]}    {o['video_pass']} {hints[3]}\n"
                f"{o['video_back']} {hints[1]} {o['video_seconds']}s    {o['video_forward']} {hints[2]} {o['video_seconds']}s")
            if not ok:
                return
            url = video_url(text)
            if not url:
                QMessageBox.warning(None, title, "Use a Bilibili video or b23.tv link." if en else "请使用 B 站视频链接或 b23.tv 短链接。")
                return
            failed = self.bind(o)
            if failed:
                QMessageBox.warning(None, title, o[failed] + (" unavailable" if en else " 被占用，请在设置中修改。"))
                return
            self.player = Player(url)
            self.player.notice.connect(lambda zh, english: self.tray.showMessage(title, english if en else zh))
            self.player.ready.connect(self.show_controls)
            self.player.paused.connect(self.update_icon)
            self.player.finished.connect(self.release)
            self.player.start()
        finally:
            self._opening = False

    def update_icon(self, paused):
        if self.controls:
            button = self.controls.buttons["toggle"]
            button.paused = paused
            button.update()

    def show_controls(self, hwnd, margins):
        if not self.player or not self.player.isRunning():
            return
        try:
            self.controls = Controls(self, hwnd, margins)
            self.controls.show()
            self.controls.raise_()
            self.controls.sync_window()
        except OSError as exc:
            self.tray.showMessage("QuickAsk", str(exc))
            self.command("close")

    def handle(self, key):
        if key in self.bound and self.player:
            self.command(KEYS[key])
            return True
        return False

    def command(self, name):
        if not self.player:
            return
        if name == "close":
            if self.controls:
                self.controls.hide()
                ctypes.windll.user32.ShowWindowAsync(self.controls.hwnd, 0)
            self.player.requestInterruption()
        elif name in ("pass", "unlock"):
            if self.controls:
                self.controls.set_locked(name == "pass" and not self.controls.locked)
                if self.controls.locked:
                    key = self.options["video_pass"]
                    self.tray.showMessage("QuickAsk", f"{key} to unlock" if self.en else f"已穿透，按 {key} 恢复")
        else:
            self.player.commands.put([name, self.options["video_seconds"]])

    def release(self):
        self.unbind()
        if self.controls:
            rect = list(self.controls.geometry().getRect())
            self.controls.hide()
            self.controls.deleteLater()
            self.controls = None
            self.options["geometry"] = rect
            self.save_geometry(rect)
        self.player = None

    def stop(self):
        if self.player:
            self.player.requestInterruption()
            if self.player.isRunning():
                self.unbind()
                if self.controls:
                    self.controls.hide()
                return  # finished -> release owns final cleanup
        self.release()
