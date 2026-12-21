# -*- coding: utf-8 -*-
"""
QuickAsk 零第三方依赖应用内自动更新引擎：
- 依托 GitHub Releases 检查版本（支持 6 小时启动静默冷却）；
- 严格校验证书与 GitHub 官方下载域名白名单（含重定向每一跳）与防 Zip Slip 路径穿越；
- Windows 打包版支持后台流式下载、解压校验、无黑框静默覆盖程序目录（保留用户配置）并自动重启。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

APP_VERSION = "1.3.0"
GITHUB_REPO = "longgangda/QuickAsk"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
UPDATE_CHECK_COOLDOWN_SEC = 6 * 3600

_ALLOWED_DOWNLOAD_HOSTS = frozenset({
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "codeload.github.com",
})

_SEMVER_RE = re.compile(r"^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.\-]+))?\s*$")


def parse_version(raw: str) -> Optional[Tuple[int, int, int, int, Tuple[Tuple[int, Any], ...]]]:
    """解析语义化版本号，正式版排序高于同号预发布版，预发布数字段按数值比较。"""
    m = _SEMVER_RE.match(str(raw or ""))
    if not m:
        return None
    major = int(m.group(1) or 0)
    minor = int(m.group(2) or 0)
    patch = int(m.group(3) or 0)
    prerelease = (m.group(4) or "").strip().lower()
    is_release = 0 if prerelease else 1
    pre_parts: Tuple[Tuple[int, Any], ...] = tuple(
        (0, int(p)) if p.isdigit() else (1, p)
        for p in prerelease.split(".")
        if p
    )
    return (major, minor, patch, is_release, pre_parts)


def normalize_version_tag(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    return s[1:] if s.lower().startswith("v") else s


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    p_latest = parse_version(latest)
    p_cur = parse_version(current)
    if p_latest is None or p_cur is None:
        return False
    return p_latest > p_cur


def is_trusted_download_url(url: str) -> bool:
    """校验下载链接是否严格属于 HTTPS GitHub 官方发布域名，防止劫持与任意网址下载。"""
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False
    if host in _ALLOWED_DOWNLOAD_HOSTS:
        return True
    return host.endswith(".githubusercontent.com")


def is_frozen_app() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_install_dir() -> Path:
    if is_frozen_app():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_update_state_path(config_dir: Path) -> Path:
    return Path(config_dir) / "update_state.json"


def read_update_state(config_dir: Path) -> Dict[str, Any]:
    path = get_update_state_path(config_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def should_auto_check_update(config_dir: Path, *, now: Optional[float] = None) -> bool:
    st = read_update_state(config_dir)
    try:
        last_ts = float(st.get("last_checked_at", 0.0) or 0.0)
    except (TypeError, ValueError):
        last_ts = 0.0
    cur_ts = time.time() if now is None else float(now)
    return (cur_ts - last_ts) >= UPDATE_CHECK_COOLDOWN_SEC


def record_update_check(
    config_dir: Path,
    *,
    now: Optional[float] = None,
    latest_version: str = "",
) -> None:
    path = get_update_state_path(config_dir)
    cur_ts = time.time() if now is None else float(now)
    payload = read_update_state(config_dir)
    payload["last_checked_at"] = cur_ts
    if latest_version:
        payload["last_seen_version"] = normalize_version_tag(latest_version)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".update_state_", suffix=".tmp", dir=str(path.parent))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    except Exception:
        pass


def select_release_asset(
    assets: Any,
    *,
    platform_name: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """按当前操作系统挑选匹配的 GitHub Release 压缩包资产。"""
    if not isinstance(assets, list):
        return None
    plat = (platform_name or sys.platform).lower()
    valid_assets = [a for a in assets if isinstance(a, dict) and a.get("browser_download_url")]

    if plat.startswith("win"):
        for a in valid_assets:
            name = str(a.get("name") or "").lower()
            if "windows" in name and name.endswith(".zip"):
                return a
        for a in valid_assets:
            name = str(a.get("name") or "").lower()
            if name.endswith(".zip") and "macos" not in name and "linux" not in name:
                return a
        return None

    if plat == "darwin":
        for a in valid_assets:
            name = str(a.get("name") or "").lower()
            if ("macos" in name or "darwin" in name) and name.endswith((".zip", ".dmg")):
                return a
        return None

    for a in valid_assets:
        name = str(a.get("name") or "").lower()
        if "linux" in name and name.endswith((".tar.gz", ".zip", ".appimage")):
            return a
    return None


def _build_update_opener(proxy_url: str = "") -> urllib.request.OpenerDirector:
    from providers import _build_url_opener

    base = _build_url_opener(proxy_url, target_url=GITHUB_RELEASES_API)

    class _SafeGitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not is_trusted_download_url(newurl):
                raise urllib.error.URLError(f"Blocked untrusted update redirect: {newurl}")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    handlers = [h for h in base.handlers if not isinstance(h, urllib.request.HTTPRedirectHandler)]
    handlers.append(_SafeGitHubRedirectHandler())
    return urllib.request.build_opener(*handlers)


def _format_release_notes(raw_body: str, max_chars: int = 800) -> str:
    lines = [line.rstrip() for line in str(raw_body or "").splitlines()]
    cleaned = "\n".join(lines).strip()
    if len(cleaned) > max_chars:
        return cleaned[: max_chars - 1].rstrip() + "…"
    return cleaned


def check_for_updates(
    cfg: Dict[str, Any],
    config_dir: Path,
    *,
    lang: str = "zh",
    force: bool = False,
    current_version: str = APP_VERSION,
) -> Dict[str, Any]:
    """查询 GitHub Releases 最新版本并返回结构化更新状态。"""
    en = lang == "en"
    frozen = is_frozen_app()
    base_res: Dict[str, Any] = {
        "ok": True,
        "skipped": False,
        "has_update": False,
        "current_version": normalize_version_tag(current_version) or APP_VERSION,
        "latest_version": normalize_version_tag(current_version) or APP_VERSION,
        "release_name": "",
        "release_notes": "",
        "release_url": GITHUB_RELEASES_PAGE,
        "download_url": "",
        "asset_name": "",
        "asset_size": 0,
        "is_frozen": frozen,
        "can_auto_install": False,
        "error": "",
    }

    if (not force) and (not should_auto_check_update(config_dir)):
        base_res["skipped"] = True
        return base_res

    proxy_url = str(((cfg.get("agy") or {}).get("proxy") or "")).strip()
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"QuickAsk/{base_res['current_version']}",
    }
    req = urllib.request.Request(GITHUB_RELEASES_API, headers=headers, method="GET")
    opener = _build_update_opener(proxy_url)

    try:
        with opener.open(req, timeout=12) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
        data = json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            record_update_check(config_dir, latest_version=base_res["current_version"])
            return base_res
        from providers import format_request_error
        detail_msg, short_st = format_request_error(exc, lang=lang)
        base_res["ok"] = False
        base_res["error"] = f"[{short_st}] {detail_msg}"
        return base_res
    except Exception as exc:
        from providers import format_request_error
        detail_msg, short_st = format_request_error(exc, lang=lang)
        base_res["ok"] = False
        base_res["error"] = f"[{short_st}] {detail_msg}"
        return base_res

    if not isinstance(data, dict):
        base_res["ok"] = False
        base_res["error"] = "Invalid release response." if en else "版本检查返回格式异常。"
        return base_res

    tag = str(data.get("tag_name") or "").strip()
    latest_ver = normalize_version_tag(tag) or base_res["current_version"]
    record_update_check(config_dir, latest_version=latest_ver)

    has_update = is_newer_version(latest_ver, base_res["current_version"])
    asset = select_release_asset(data.get("assets") or [])
    dl_url = str((asset or {}).get("browser_download_url") or "").strip()
    if dl_url and not is_trusted_download_url(dl_url):
        dl_url = ""
    asset_name = str((asset or {}).get("name") or "").strip()
    try:
        asset_size = int((asset or {}).get("size") or 0)
    except (TypeError, ValueError):
        asset_size = 0

    release_url = str(data.get("html_url") or GITHUB_RELEASES_PAGE).strip()
    if not is_trusted_download_url(release_url):
        release_url = GITHUB_RELEASES_PAGE

    can_auto_install = bool(has_update and sys.platform == "win32" and frozen and dl_url and asset_name.lower().endswith(".zip"))

    base_res.update({
        "has_update": has_update,
        "latest_version": latest_ver,
        "release_name": str(data.get("name") or tag or f"v{latest_ver}").strip(),
        "release_notes": _format_release_notes(str(data.get("body") or "")),
        "release_url": release_url,
        "download_url": dl_url,
        "asset_name": asset_name,
        "asset_size": asset_size,
        "can_auto_install": can_auto_install,
    })
    return base_res


def _safe_extract_zip(zip_path: Path, target_dir: Path) -> None:
    """安全解压 ZIP，严格阻止 Zip Slip 路径穿越攻击。"""
    root = target_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_path = (root / info.filename).resolve()
            if member_path != root and root not in member_path.parents:
                raise ValueError(f"Unsafe zip entry path: {info.filename}")
        zf.extractall(root)


def resolve_staged_app_dir(extract_dir: Path, exe_name: str = "QuickAsk.exe") -> Path:
    """兼容压缩包顶层带统一 QuickAsk/ 文件夹或直接平铺两种布局，并校验核心可执行文件存在。"""
    root = Path(extract_dir).resolve()
    if (root / exe_name).is_file():
        return root
    children = [p for p in root.iterdir() if p.is_dir()]
    if len(children) == 1 and (children[0] / exe_name).is_file():
        return children[0]
    for child in children:
        if (child / exe_name).is_file():
            return child
    raise FileNotFoundError(f"Extracted update package does not contain {exe_name}")


def download_and_stage_update(
    download_url: str,
    asset_name: str = "QuickAsk-Windows-x64.zip",
    *,
    proxy_url: str = "",
    progress_cb: Optional[Callable[[int, int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    exe_name: str = "QuickAsk.exe",
) -> Tuple[Path, Path]:
    """流式下载并安全解压更新包，返回 (staging_dir, work_root)。"""
    if not is_trusted_download_url(download_url):
        raise ValueError("Untrusted download URL blocked.")

    work_root = Path(tempfile.mkdtemp(prefix="quickask_update_"))
    safe_name = re.sub(r"[^A-Za-z0-9._\-]", "_", asset_name or "QuickAsk-Update.zip")
    zip_path = work_root / safe_name
    extract_dir = work_root / "extracted"

    headers = {"User-Agent": f"QuickAsk/{APP_VERSION}"}
    req = urllib.request.Request(download_url, headers=headers, method="GET")
    opener = _build_update_opener(proxy_url)

    try:
        with opener.open(req, timeout=30) as resp:
            raw_len = resp.headers.get("Content-Length") if hasattr(resp, "headers") and resp.headers else None
            try:
                total_bytes = int(raw_len) if raw_len else 0
            except (TypeError, ValueError):
                total_bytes = 0

            downloaded = 0
            last_pct = -1
            if progress_cb:
                progress_cb(0, 0, total_bytes)

            with zip_path.open("wb") as fh:
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise RuntimeError("Update download cancelled.")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        pct = min(95, int(downloaded * 95 / total_bytes)) if total_bytes > 0 else 50
                        if pct != last_pct:
                            last_pct = pct
                            progress_cb(pct, downloaded, total_bytes)

        if progress_cb:
            progress_cb(96, downloaded, total_bytes or downloaded)

        _safe_extract_zip(zip_path, extract_dir)
        staging_dir = resolve_staged_app_dir(extract_dir, exe_name=exe_name)

        if progress_cb:
            progress_cb(100, downloaded, total_bytes or downloaded)
        return staging_dir, work_root
    except Exception:
        shutil.rmtree(work_root, ignore_errors=True)
        raise


def _ps_single_quote(val: str) -> str:
    return "'" + str(val).replace("'", "''") + "'"


def build_windows_updater_script(
    staging_dir: Path,
    install_dir: Path,
    exe_name: str,
    current_pid: int,
    cleanup_dir: Path,
) -> str:
    """生成无黑框 Windows 自替换 PowerShell 脚本，严格保留用户配置与备份目录。"""
    q_stage = _ps_single_quote(str(Path(staging_dir).resolve()))
    q_dest = _ps_single_quote(str(Path(install_dir).resolve()))
    q_exe = _ps_single_quote(str((Path(install_dir).resolve() / exe_name)))
    q_clean = _ps_single_quote(str(Path(cleanup_dir).resolve()))
    pid = max(0, int(current_pid))

    return "\r\n".join([
        "$ErrorActionPreference = 'Stop'",
        f"$TargetPid = {pid}",
        f"$StagingDir = {q_stage}",
        f"$InstallDir = {q_dest}",
        f"$ExePath = {q_exe}",
        f"$CleanupDir = {q_clean}",
        "$ScriptPath = $MyInvocation.MyCommand.Path",
        "",
        "try {",
        "for ($i = 0; $i -lt 120; $i++) {",
        "  if ($TargetPid -le 0) { break }",
        "  $proc = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue",
        "  if (-not $proc) { break }",
        "  Start-Sleep -Milliseconds 300",
        "}",
        "if ($TargetPid -gt 0 -and (Get-Process -Id $TargetPid -ErrorAction SilentlyContinue)) { throw 'QuickAsk is still running' }",
        "Start-Sleep -Milliseconds 350",
        "",
        "& robocopy $StagingDir $InstallDir /E /R:6 /W:1 /NFL /NDL /NJH /NJS /NP /XF config.json memory.md update_state.json history.db history.db-wal history.db-shm /XD backups | Out-Null",
        "$rc = $LASTEXITCODE",
        "if ($null -eq $rc -or $rc -lt 0 -or $rc -ge 8) { throw ('Robocopy failed: ' + $rc) }",
        "if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) { throw 'QuickAsk executable missing' }",
        "Start-Process -FilePath $ExePath -WorkingDirectory $InstallDir",
        "} catch {",
        "  $log = Join-Path $CleanupDir 'update-error.log'",
        "  $_ | Out-File -LiteralPath $log -Encoding utf8 -ErrorAction SilentlyContinue",
        "  Add-Type -AssemblyName System.Windows.Forms",
        "  [System.Windows.Forms.MessageBox]::Show(('QuickAsk update failed. See ' + $log), 'QuickAsk') | Out-Null",
        "  exit 1",
        "}",
        "Start-Sleep -Milliseconds 500",
        "if (Test-Path $CleanupDir) { Remove-Item -LiteralPath $CleanupDir -Recurse -Force -ErrorAction SilentlyContinue }",
        "if ($ScriptPath -and (Test-Path $ScriptPath)) { Remove-Item -LiteralPath $ScriptPath -Force -ErrorAction SilentlyContinue }",
        "",
    ])


def launch_windows_self_update(
    staging_dir: Path,
    install_dir: Path,
    cleanup_dir: Path,
    *,
    exe_name: str = "QuickAsk.exe",
    current_pid: Optional[int] = None,
) -> Path:
    """写出并分离启动 Windows 静默更新脚本（主进程随后应立即优雅退出）。"""
    if sys.platform != "win32":
        raise RuntimeError("Self-update script is only supported on Windows.")
    pid = os.getpid() if current_pid is None else int(current_pid)
    script_text = build_windows_updater_script(
        staging_dir=staging_dir,
        install_dir=install_dir,
        exe_name=exe_name,
        current_pid=pid,
        cleanup_dir=cleanup_dir,
    )
    fd, raw_path = tempfile.mkstemp(prefix="quickask_apply_update_", suffix=".ps1")
    os.close(fd)
    script_path = Path(raw_path)
    script_path.write_text(script_text, encoding="utf-8-sig")

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(script_path),
        ],
        creationflags=flags,
        close_fds=True,
    )
    return script_path
