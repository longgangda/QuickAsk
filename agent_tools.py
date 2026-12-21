# -*- coding: utf-8 -*-
"""
QuickAsk 轻量 Agent 本地文件工具集与工作区沙箱（零第三方依赖，纯 Python 标准库）：
- L1 只读工具（自动执行）：list_dir、search_files、read_file
- L2 变更工具（强制先生成 Diff 预览并等待用户确认）：write_file、patch_file
- 严格路径规范化与沙箱校验，阻断 `..` 路径穿越与符号链接逃逸；
- 内置 Undo 快照栈，支持在写入后一键撤销还原。
"""

from __future__ import annotations

import difflib
import hashlib
import fnmatch
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Dict, List, Optional, Tuple


IGNORED_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".next",
    ".nuxt",
    "target",
})

MAX_READ_BYTES = 256 * 1024
MAX_SEARCH_FILE_BYTES = 512 * 1024
MAX_LIST_ENTRIES = 120
MAX_READ_LINES = 260
MAX_DIFF_LINES = 160

L1_TOOLS = frozenset({"list_dir", "search_files", "read_file"})
L2_TOOLS = frozenset({"write_file", "patch_file"})
ASK_QUESTION_TOOL = "ask_question"
INTERACTIVE_TOOLS = frozenset({ASK_QUESTION_TOOL})
ALL_AGENT_TOOLS = L1_TOOLS | L2_TOOLS | INTERACTIVE_TOOLS
MAX_RECENT_WORKSPACES = 5


class SandboxViolationError(PermissionError):
    """尝试越界访问授权工作区之外路径时抛出。"""


class ToolExecutionError(ValueError):
    """工具参数不合法或执行前置条件不满足时抛出。"""


def is_dangerous_workspace_root(path: Path) -> bool:
    """拦截将磁盘根目录或操作系统核心目录选为 Agent 工作区，避免大范围误操作。"""
    try:
        resolved = Path(path).expanduser().resolve()
    except OSError:
        return True
    # 磁盘根目录（如 C:\ 或 /）
    if resolved == resolved.parent:
        return True
    norm = os.path.normcase(str(resolved))
    if os.name == "nt":
        sys_drive = os.path.normcase(os.environ.get("SystemDrive", "C:"))
        blocked = (
            os.path.normcase(os.path.join(sys_drive, os.sep, "Windows")),
            os.path.normcase(os.path.join(sys_drive, os.sep, "Program Files")),
            os.path.normcase(os.path.join(sys_drive, os.sep, "Program Files (x86)")),
            os.path.normcase(os.path.join(sys_drive, os.sep, "ProgramData")),
        )
        for b in blocked:
            if norm == b or norm.startswith(b + os.sep):
                return True
    else:
        for b in ("/etc", "/usr", "/bin", "/sbin", "/var", "/System", "/Library"):
            if norm == b or norm.startswith(b + "/"):
                return True
    return False


def resolve_workspace_root(root_dir: str | Path) -> Path:
    if isinstance(root_dir, str) and not root_dir.strip():
        raise ToolExecutionError("未选择工作区目录")
    raw = Path(root_dir).expanduser()
    if not raw.is_dir():
        raise ToolExecutionError(f"工作区目录不存在: {raw}")
    resolved = raw.resolve()
    if is_dangerous_workspace_root(resolved):
        raise SandboxViolationError(f"为确保系统安全，不允许将系统核心目录或磁盘根目录设为工作区: {resolved}")
    return resolved


def recent_workspace_dirs(agent_cfg: Dict[str, Any], *, selected: str = "") -> List[str]:
    """按最近使用顺序返回目录，兼容只有当前工作区的旧配置。"""
    entries = [selected, agent_cfg.get("workspace_dir")]
    stored = agent_cfg.get("recent_workspaces")
    if isinstance(stored, list):
        entries.extend(stored)

    paths: List[str] = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, str):
            continue
        entry = entry.strip()
        if not entry or "\x00" in entry:
            continue
        path = os.path.abspath(os.path.expanduser(entry))
        key = os.path.normcase(path)
        if key in seen:
            continue
        paths.append(path)
        seen.add(key)
        if len(paths) == MAX_RECENT_WORKSPACES:
            break
    return paths


def _looks_binary(sample: bytes) -> bool:
    if not sample:
        return False
    if b"\x00" in sample:
        return True
    return False


def _is_reparse_or_link(path: Path) -> bool:
    """判断路径是否为符号链接或 Windows NTFS 目录联接（Junction）。"""
    try:
        if path.is_symlink():
            return True
        is_junc = getattr(path, "is_junction", None)
        if callable(is_junc) and is_junc():
            return True
        if hasattr(os.path, "isjunction") and os.path.isjunction(str(path)):
            return True
    except OSError:
        return True
    return False


def _strip_incomplete_utf8_tail(raw: bytes) -> bytes:
    """当按字节上限截断大文本文件时，剥离末尾可能被腰斩的 UTF-8 多字节残片，防止误回退到 GB18030 乱码。"""
    if not raw:
        return raw
    n = len(raw)
    i = n - 1
    while i >= max(0, n - 4) and (raw[i] & 0xC0) == 0x80:
        i -= 1
    if i < 0:
        return raw
    lead = raw[i]
    if lead < 0x80:
        return raw
    if (lead & 0xE0) == 0xC0:
        expected = 2
    elif (lead & 0xF0) == 0xE0:
        expected = 3
    elif (lead & 0xF8) == 0xF0:
        expected = 4
    else:
        return raw
    if (n - i) < expected:
        return raw[:i]
    return raw


def _decode_text_bytes_with_encoding(raw: bytes) -> Tuple[str, str]:
    """解码文本字节并返回 (text, detected_encoding)，尽量保留原文件编码（含 BOM/GB18030）。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def _decode_text_bytes(raw: bytes) -> str:
    text, _enc = _decode_text_bytes_with_encoding(raw)
    return text


def _compute_unified_diff(
    rel_path: str,
    old_text: str,
    new_text: str,
    *,
    is_new: bool = False,
) -> Tuple[str, int, int, bool]:
    """生成紧凑 unified diff 并统计增删行数，返回 (diff_text, added, removed, truncated)。"""
    old_lines = old_text.splitlines(keepends=True) if old_text else []
    new_lines = new_text.splitlines(keepends=True) if new_text else []
    fromfile = "/dev/null" if is_new else f"a/{rel_path}"
    tofile = f"b/{rel_path}"
    diff_iter = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=fromfile,
            tofile=tofile,
            n=3,
        )
    )
    added = 0
    removed = 0
    for ln in diff_iter:
        if ln.startswith("+++") or ln.startswith("---") or ln.startswith("@@"):
            continue
        if ln.startswith("+"):
            added += 1
        elif ln.startswith("-"):
            removed += 1
    truncated = len(diff_iter) > MAX_DIFF_LINES
    shown = diff_iter[:MAX_DIFF_LINES]
    text = "".join(shown).rstrip("\n")
    if truncated:
        text += f"\n... ({len(diff_iter) - MAX_DIFF_LINES} more diff lines omitted)"
    return text, added, removed, truncated


class UndoManager:
    """线程安全的写前快照栈，允许用户对已审批写入执行一键撤销。"""

    def __init__(self, max_entries: int = 40) -> None:
        self._lock = threading.Lock()
        self._max_entries = max(1, int(max_entries))
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._order: List[str] = []

    def record(
        self,
        call_id: str,
        *,
        abs_path: Path,
        workspace_root: Path,
        rel_path: str,
        existed: bool,
        prev_bytes: Optional[bytes],
        written: bytes,
    ) -> None:
        with self._lock:
            self._entries[call_id] = {
                "abs_path": Path(abs_path),
                "workspace_root": workspace_root,
                "rel_path": rel_path,
                "existed": bool(existed),
                "prev_bytes": prev_bytes,
                "written_digest": hashlib.sha256(written).digest(),
                "undone": False,
            }
            if call_id in self._order:
                self._order.remove(call_id)
            self._order.append(call_id)
            while len(self._order) > self._max_entries:
                old_id = self._order.pop(0)
                self._entries.pop(old_id, None)

    def undo(
        self, call_id: str, lang: str = "zh", *, workspace_dir: Optional[str] = None
    ) -> Dict[str, Any]:
        en = lang == "en"
        with self._lock:
            item = self._entries.get(call_id)
            if not item:
                return {
                    "ok": False,
                    "call_id": call_id,
                    "error": "Undo record not found or expired." if en else "未找到对应的撤销快照或已过期。",
                }
            if workspace_dir is not None:
                try:
                    active_root = resolve_workspace_root(workspace_dir)
                except (OSError, ValueError, RuntimeError):
                    active_root = None
                if active_root != item["workspace_root"]:
                    return {
                        "ok": False,
                        "call_id": call_id,
                        "error": (
                            "Switch back to the workspace where the change was made before undoing it."
                            if en else "请切回执行该修改的工作区后再撤销。"
                        ),
                    }
            if item.get("undone"):
                return {
                    "ok": False,
                    "call_id": call_id,
                    "error": "This change was already undone." if en else "该次修改已经撤销过了。",
                }
            target: Path = item["abs_path"]
            rel_path: str = item["rel_path"]
            try:
                if _is_reparse_or_link(target) or target.resolve() != target:
                    return {
                        "ok": False,
                        "call_id": call_id,
                        "error": "The file path has changed." if en else "文件路径已变化，无法撤销。",
                    }
                if not target.is_file() or hashlib.sha256(target.read_bytes()).digest() != item["written_digest"]:
                    return {"ok": False, "call_id": call_id,
                            "error": "File changed since this edit. Undo cancelled." if en
                            else "文件已被修改或删除，为保护后续编辑已取消撤销。"}
                if item["existed"]:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    fd, tmp_name = tempfile.mkstemp(
                        prefix=".qa_undo_",
                        suffix=".tmp",
                        dir=str(target.parent),
                    )
                    tmp_path = Path(tmp_name)
                    try:
                        with os.fdopen(fd, "wb") as f:
                            f.write(item["prev_bytes"] or b"")
                            f.flush()
                            os.fsync(f.fileno())
                        os.replace(tmp_path, target)
                    except Exception:
                        try:
                            tmp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                else:
                    if target.exists() and target.is_file():
                        target.unlink()
            except (OSError, RuntimeError, ValueError) as exc:
                return {
                    "ok": False,
                    "call_id": call_id,
                    "error": f"Undo failed: {exc}" if en else f"撤销失败：{exc}",
                }
            item["undone"] = True
            return {
                "ok": True,
                "call_id": call_id,
                "path": rel_path,
                "message": (
                    f"Reverted {rel_path}" if item["existed"] else f"Removed newly created {rel_path}"
                ) if en else (
                    f"已恢复 {rel_path}" if item["existed"] else f"已删除新建文件 {rel_path}"
                ),
            }


class WorkspaceSandbox:
    """授权工作区文件沙箱：所有读写操作严格限制在 root 目录内部。"""

    def __init__(self, root_dir: str | Path, undo_manager: Optional[UndoManager] = None) -> None:
        self.root = resolve_workspace_root(root_dir)
        self.undo_manager = undo_manager or UndoManager()

    def _is_within_root(self, candidate: Path) -> bool:
        try:
            candidate.relative_to(self.root)
            return True
        except ValueError:
            return False

    def resolve_path(self, raw_path: str = ".", *, must_exist: bool = False) -> Tuple[Path, str]:
        """解析并校验路径，返回 (resolved_abs_path, posix_rel_path)。越界直接抛 SandboxViolationError。"""
        text = str(raw_path or ".").strip() or "."
        p = Path(text)
        joined = p if p.is_absolute() else (self.root / p)
        try:
            resolved = joined.resolve(strict=False)
        except OSError as exc:
            raise SandboxViolationError(f"路径解析失败: {exc}") from exc

        if not self._is_within_root(resolved):
            raise SandboxViolationError(f"拒绝访问授权工作区之外的路径: {text}")

        # 额外检查已存在的祖先或符号链接/目录联接是否跳出工作区
        probe = joined
        while True:
            is_link = _is_reparse_or_link(probe)
            if is_link or probe.exists():
                try:
                    real_probe = probe.resolve(strict=not is_link)
                except OSError as exc:
                    raise SandboxViolationError(f"检测到非法链接路径，已拒绝访问: {text}") from exc
                if not self._is_within_root(real_probe):
                    raise SandboxViolationError(f"检测到符号链接或目录联接越界，已拒绝访问: {text}")
                if not is_link:
                    break
            if probe == probe.parent:
                break
            probe = probe.parent

        if must_exist and not resolved.exists():
            raise ToolExecutionError(f"路径不存在: {text}")

        rel = resolved.relative_to(self.root).as_posix()
        return resolved, (rel or ".")

    # -------------------------------------------------------------------------
    # L1 只读工具（自动执行）
    # -------------------------------------------------------------------------

    def list_dir(self, path: str = ".", max_depth: int = 2) -> Dict[str, Any]:
        target, rel = self.resolve_path(path, must_exist=True)
        if not target.is_dir():
            raise ToolExecutionError(f"不是目录: {rel}")
        depth_limit = max(1, min(4, int(max_depth or 2)))
        entries: List[str] = []
        truncated = False
        visited_dirs: set[Path] = {target.resolve(strict=True)}

        def _walk(cur: Path, depth: int) -> None:
            nonlocal truncated
            if truncated:
                return
            try:
                children = sorted(
                    cur.iterdir(),
                    key=lambda c: (not c.is_dir(), c.name.lower()),
                )
            except OSError:
                return
            for child in children:
                if child.name in IGNORED_DIRS:
                    continue
                is_link = _is_reparse_or_link(child)
                is_dir = False
                try:
                    is_dir = child.is_dir()
                except OSError:
                    continue
                resolved_child: Optional[Path] = None
                if is_link or is_dir:
                    try:
                        resolved_child = child.resolve(strict=True)
                    except OSError:
                        continue
                    if not self._is_within_root(resolved_child):
                        continue
                rel_child = child.relative_to(self.root).as_posix()
                suffix = "/" if is_dir else ""
                entries.append(rel_child + suffix)
                if len(entries) >= MAX_LIST_ENTRIES:
                    truncated = True
                    return
                if is_dir and depth < depth_limit and resolved_child is not None:
                    if resolved_child not in visited_dirs:
                        visited_dirs.add(resolved_child)
                        _walk(child, depth + 1)

        _walk(target, 1)
        return {
            "ok": True,
            "path": rel,
            "count": len(entries),
            "truncated": truncated,
            "entries": entries,
            "summary_zh": f"{rel} · {len(entries)} 项" + ("（已截断）" if truncated else ""),
            "summary_en": f"{rel} · {len(entries)} item(s)" + (" (truncated)" if truncated else ""),
        }

    def search_files(
        self,
        query: str,
        path: str = ".",
        file_glob: str = "*",
        max_results: int = 30,
    ) -> Dict[str, Any]:
        q = str(query or "").strip()
        if not q:
            raise ToolExecutionError("搜索关键词 query 不能为空")
        target, rel = self.resolve_path(path, must_exist=True)
        if not target.is_dir():
            raise ToolExecutionError(f"搜索起始路径必须是目录: {rel}")
        limit = max(1, min(60, int(max_results or 30)))
        glob_pat = str(file_glob or "*").strip() or "*"
        q_low = q.lower()

        filename_hits: List[str] = []
        content_hits: List[Dict[str, Any]] = []
        truncated = False
        visited_dirs: set[Path] = {target.resolve(strict=True)}

        for dirpath, dirnames, filenames in os.walk(target):
            cur_dir = Path(dirpath)
            try:
                resolved_cur = cur_dir.resolve(strict=True)
            except OSError:
                dirnames[:] = []
                continue
            if not self._is_within_root(resolved_cur):
                dirnames[:] = []
                continue
            safe_dirs: List[str] = []
            for d in sorted(dirnames):
                if d in IGNORED_DIRS:
                    continue
                sub = cur_dir / d
                try:
                    resolved_sub = sub.resolve(strict=True)
                except OSError:
                    continue
                if not self._is_within_root(resolved_sub):
                    continue
                if resolved_sub in visited_dirs:
                    continue
                visited_dirs.add(resolved_sub)
                safe_dirs.append(d)
            dirnames[:] = safe_dirs
            for fname in sorted(filenames):
                if glob_pat != "*" and not fnmatch.fnmatch(fname, glob_pat):
                    continue
                fpath = cur_dir / fname
                try:
                    resolved_f = fpath.resolve(strict=True)
                except OSError:
                    continue
                if not self._is_within_root(resolved_f):
                    continue
                rel_f = resolved_f.relative_to(self.root).as_posix()
                if q_low in fname.lower() or q_low in rel_f.lower():
                    if len(filename_hits) < limit:
                        filename_hits.append(rel_f)
                try:
                    st = resolved_f.stat()
                except OSError:
                    continue
                if st.st_size > MAX_SEARCH_FILE_BYTES or st.st_size == 0:
                    continue
                try:
                    raw = resolved_f.read_bytes()
                except OSError:
                    continue
                if _looks_binary(raw[:4096]):
                    continue
                text = _decode_text_bytes(raw)
                for line_no, line in enumerate(text.splitlines(), start=1):
                    if q_low in line.lower():
                        content_hits.append({
                            "file": rel_f,
                            "line": line_no,
                            "text": line.strip()[:160],
                        })
                        if len(content_hits) >= limit:
                            truncated = True
                            break
                if truncated:
                    break
            if truncated:
                break

        total_hits = len(content_hits) + len(filename_hits)
        return {
            "ok": True,
            "query": q,
            "path": rel,
            "filename_matches": filename_hits,
            "content_matches": content_hits,
            "truncated": truncated,
            "summary_zh": f"搜索 “{q[:22]}” · 命中 {len(content_hits)} 行 / {len(filename_hits)} 个文件",
            "summary_en": f'Search "{q[:22]}" · {len(content_hits)} line(s), {len(filename_hits)} file(s)',
            "total_hits": total_hits,
        }

    def read_file(
        self,
        path: str,
        start_line: int = 1,
        end_line: int = 200,
    ) -> Dict[str, Any]:
        target, rel = self.resolve_path(path, must_exist=True)
        if not target.is_file():
            raise ToolExecutionError(f"目标不是文件: {rel}")
        # 按字节上限流式读取，避免大文件整块读入内存
        with target.open("rb") as fh:
            chunk = fh.read(MAX_READ_BYTES + 1)
        if len(chunk) > MAX_READ_BYTES:
            raw = chunk[:MAX_READ_BYTES]
            bytes_truncated = True
        else:
            raw = chunk
            bytes_truncated = False
        if _looks_binary(raw[:4096]):
            raise ToolExecutionError(f"不支持直接读取二进制文件: {rel}")

        decode_buf = _strip_incomplete_utf8_tail(raw) if bytes_truncated else raw
        text = _decode_text_bytes(decode_buf)
        lines = text.splitlines()
        total_lines = len(lines)
        s = max(1, int(start_line or 1))
        requested_end = int(end_line or (s + 199))
        e = min(total_lines, max(s, min(requested_end, s + MAX_READ_LINES - 1)))
        sliced = lines[s - 1 : e] if (total_lines > 0 and s <= total_lines) else []
        numbered = "\n".join(f"{s + idx}: {ln}" for idx, ln in enumerate(sliced))
        more_lines = e < total_lines or bytes_truncated
        if total_lines == 0:
            summary_zh = f"读取 {rel}（空文件，共 0 行）"
            summary_en = f"Read {rel} (empty file, 0 lines)"
        elif s > total_lines:
            summary_zh = f"读取 {rel}（起始行 {s} 超出总行数 {total_lines}）"
            summary_en = f"Read {rel} (L{s} exceeds total {total_lines} lines)"
        else:
            summary_zh = f"读取 {rel}（第 {s}-{e} 行 / 共 {total_lines} 行）"
            summary_en = f"Read {rel} (L{s}-{e} of {total_lines})"
        return {
            "ok": True,
            "path": rel,
            "start_line": s,
            "end_line": e,
            "total_lines": total_lines,
            "truncated": more_lines,
            "content": numbered,
            "summary_zh": summary_zh,
            "summary_en": summary_en,
        }

    # -------------------------------------------------------------------------
    # L2 变更工具：两阶段「prepare_mutation（生成 Diff 预览）」→「commit_mutation（用户批准后落盘）」
    # -------------------------------------------------------------------------

    def prepare_mutation(self, tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """预演文件写入或局部补丁，不触碰磁盘；返回带 unified diff 的审批载荷。"""
        if tool_name == "write_file":
            raw_path = str(args.get("path") or "").strip()
            if not raw_path:
                raise ToolExecutionError("write_file 缺少必需参数 path")
            if "content" not in args or args["content"] is None:
                raise ToolExecutionError("write_file 缺少必需参数 content")
            new_content = str(args["content"])
            target, rel = self.resolve_path(raw_path, must_exist=False)
            existed = target.exists()
            if existed and not target.is_file():
                raise ToolExecutionError(f"目标路径不是文件，无法覆盖: {rel}")
            prev_bytes = target.read_bytes() if existed else None
            if prev_bytes is not None and _looks_binary(prev_bytes[:4096]):
                raise ToolExecutionError(f"拒绝覆盖二进制文件: {rel}")
            if prev_bytes is not None:
                old_text, detected_enc = _decode_text_bytes_with_encoding(prev_bytes)
            else:
                old_text, detected_enc = "", "utf-8"
            diff_text, added, removed, truncated = _compute_unified_diff(
                rel, old_text, new_content, is_new=not existed
            )
            return {
                "tool": "write_file",
                "abs_path": target,
                "path": rel,
                "is_new": not existed,
                "prev_bytes": prev_bytes,
                "encoding": detected_enc,
                "new_content": new_content,
                "diff": diff_text,
                "added": added,
                "removed": removed,
                "diff_truncated": truncated,
            }

        if tool_name == "patch_file":
            raw_path = str(args.get("path") or "").strip()
            old_sub = args.get("old_text")
            new_sub = args.get("new_text")
            replace_all = bool(args.get("replace_all", False))
            if not raw_path:
                raise ToolExecutionError("patch_file 缺少必需参数 path")
            if not isinstance(old_sub, str) or not old_sub:
                raise ToolExecutionError("patch_file 的 old_text 必须为非空字符串")
            if not isinstance(new_sub, str):
                raise ToolExecutionError("patch_file 的 new_text 必须为字符串")
            target, rel = self.resolve_path(raw_path, must_exist=True)
            if not target.is_file():
                raise ToolExecutionError(f"目标路径不是文件: {rel}")
            prev_bytes = target.read_bytes()
            if _looks_binary(prev_bytes[:4096]):
                raise ToolExecutionError(f"拒绝修改二进制文件: {rel}")
            old_text, detected_enc = _decode_text_bytes_with_encoding(prev_bytes)
            count = old_text.count(old_sub)
            if count == 0:
                raise ToolExecutionError(f"在 {rel} 中未找到完全匹配的 old_text，请先 read_file 核对精确文本。")
            if count > 1 and not replace_all:
                raise ToolExecutionError(
                    f"old_text 在 {rel} 中匹配到 {count} 处，请提供更多上下文确保唯一匹配，或设置 replace_all=true。"
                )
            new_content = old_text.replace(old_sub, new_sub) if replace_all else old_text.replace(old_sub, new_sub, 1)
            diff_text, added, removed, truncated = _compute_unified_diff(
                rel, old_text, new_content, is_new=False
            )
            return {
                "tool": "patch_file",
                "abs_path": target,
                "path": rel,
                "is_new": False,
                "prev_bytes": prev_bytes,
                "encoding": detected_enc,
                "new_content": new_content,
                "diff": diff_text,
                "added": added,
                "removed": removed,
                "diff_truncated": truncated,
            }

        raise ToolExecutionError(f"未知的变更工具: {tool_name}")

    def commit_mutation(self, call_id: str, prepared: Dict[str, Any]) -> Dict[str, Any]:
        """在用户点击「允许写入」后校验未发生外部并发变更，原子落盘成功后再记录 Undo 快照。"""
        target: Path = prepared["abs_path"]
        rel: str = prepared["path"]
        existed = not bool(prepared["is_new"])
        prev_bytes: Optional[bytes] = prepared.get("prev_bytes")
        new_content: str = str(prepared.get("new_content") or "")
        encoding: str = str(prepared.get("encoding") or "utf-8")

        # 写入前再次校验路径安全与链接边界
        resolved_target, _ = self.resolve_path(rel, must_exist=False)
        if resolved_target != target or _is_reparse_or_link(target):
            raise SandboxViolationError(f"目标路径在审批期间发生变化或为链接，已拒绝写入: {rel}")

        # TOCTOU 保护：确认磁盘文件在等待审批期间未被外部修改、删除或新建
        if existed:
            if not target.exists() or not target.is_file():
                raise ToolExecutionError(
                    f"文件 {rel} 在等待审批期间已被外部删除或不再是文件，请重新 read_file 后再操作。"
                )
            current_bytes = target.read_bytes()
            if prev_bytes is not None and current_bytes != prev_bytes:
                raise ToolExecutionError(
                    f"文件 {rel} 在等待审批期间已被外部修改，为防静默覆盖已取消写入，请重新 read_file 核对后再操作。"
                )
        else:
            if target.exists():
                raise ToolExecutionError(
                    f"目标文件 {rel} 在等待审批期间已被外部创建，为防覆盖已取消写入，请先 read_file 核对。"
                )

        try:
            new_bytes = new_content.encode(encoding)
        except (LookupError, UnicodeEncodeError):
            new_bytes = new_content.encode("utf-8")

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Optional[Path] = None
        try:
            fd, raw_tmp = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=str(target.parent),
            )
            tmp_path = Path(raw_tmp)
            with os.fdopen(fd, "wb") as fh:
                fh.write(new_bytes)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, target)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        # 仅在原子落盘彻底成功后才登记撤销快照，避免失败时残留虚假 Undo 记录
        self.undo_manager.record(
            call_id,
            abs_path=target,
            workspace_root=self.root,
            rel_path=rel,
            existed=existed,
            prev_bytes=prev_bytes,
            written=new_bytes,
        )
        added = int(prepared.get("added", 0))
        removed = int(prepared.get("removed", 0))
        action_zh = "已创建" if not existed else "已更新"
        action_en = "Created" if not existed else "Updated"
        return {
            "ok": True,
            "path": rel,
            "is_new": not existed,
            "added": added,
            "removed": removed,
            "undo_id": call_id,
            "summary_zh": f"{action_zh} {rel}（+{added} / -{removed}）",
            "summary_en": f"{action_en} {rel} (+{added} / -{removed})",
        }

    @staticmethod
    def _safe_int(val: Any, default: int) -> int:
        if val is None or isinstance(val, bool):
            return default
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    def execute_l1(self, tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """执行只读 L1 工具。"""
        if tool_name == "list_dir":
            return self.list_dir(
                path=str(args.get("path") or "."),
                max_depth=self._safe_int(args.get("max_depth"), 2),
            )
        if tool_name == "search_files":
            return self.search_files(
                query=str(args.get("query") or ""),
                path=str(args.get("path") or "."),
                file_glob=str(args.get("file_glob") or "*"),
                max_results=self._safe_int(args.get("max_results"), 30),
            )
        if tool_name == "read_file":
            return self.read_file(
                path=str(args.get("path") or ""),
                start_line=self._safe_int(args.get("start_line"), 1),
                end_line=self._safe_int(args.get("end_line"), 200),
            )
        raise ToolExecutionError(f"未知的只读工具: {tool_name}")


# -----------------------------------------------------------------------------
# 多模型统一工具 Schema（OpenAI / DeepSeek / Ollama & Google Gemini）
# -----------------------------------------------------------------------------

_TOOL_DEFS: List[Dict[str, Any]] = [
    {
        "name": "list_dir",
        "description": "List files and subdirectories inside the authorized workspace directory.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative directory path inside workspace, default '.'.",
                },
                "max_depth": {
                    "type": "integer",
                    "description": "Directory traversal depth from 1 to 4, default 2.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "search_files",
        "description": "Search filenames and UTF-8 text content recursively inside the workspace.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Case-insensitive keyword to search for.",
                },
                "path": {
                    "type": "string",
                    "description": "Relative subdirectory to narrow search, default '.'.",
                },
                "file_glob": {
                    "type": "string",
                    "description": "Optional filename glob filter like '*.py' or '*.ts', default '*'.",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Max matching lines to return (1-60), default 30.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_file",
        "description": "Read a UTF-8 text file with line numbers inside the workspace.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative file path inside workspace.",
                },
                "start_line": {
                    "type": "integer",
                    "description": "1-based start line number, default 1.",
                },
                "end_line": {
                    "type": "integer",
                    "description": "1-based inclusive end line number (up to 260 lines per call), default 200.",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "patch_file",
        "description": "Apply a targeted search-and-replace edit to an existing workspace file (requires user diff approval).",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative file path inside workspace.",
                },
                "old_text": {
                    "type": "string",
                    "description": "Exact existing text snippet to replace.",
                },
                "new_text": {
                    "type": "string",
                    "description": "Replacement text.",
                },
                "replace_all": {
                    "type": "boolean",
                    "description": "Replace all occurrences if true, otherwise requires unique match.",
                },
            },
            "required": ["path", "old_text", "new_text"],
        },
    },
    {
        "name": "write_file",
        "description": "Create a new file or replace the full content of an existing workspace file (requires user diff approval).",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative file path inside workspace.",
                },
                "content": {
                    "type": "string",
                    "description": "Full UTF-8 file content to write.",
                },
            },
            "required": ["path", "content"],
        },
    },
]


_ASK_QUESTION_DEF: Dict[str, Any] = {
    "name": ASK_QUESTION_TOOL,
    "description": (
        "Present one or more structured multiple-choice questions to the user in an inline interactive card "
        "and wait for their selection before continuing. Use this only when there is a meaningful decision, "
        "direction choice, or ambiguity to clarify — never for trivial yes/no or rhetorical questions."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "questions": {
                "type": "array",
                "description": "Ordered list of 1 to 5 concise questions to ask the user.",
                "items": {
                    "type": "object",
                    "properties": {
                        "question": {
                            "type": "string",
                            "description": "Clear, concise question text (without 'select all that apply').",
                        },
                        "options": {
                            "type": "array",
                            "description": (
                                "2 to 6 unnumbered answer choices (do NOT include an 'Other' option; "
                                "the UI adds numbering and a custom 'Other' input automatically). "
                                "Put the recommended option first prefixed with '(Recommended) '."
                            ),
                            "items": {"type": "string"},
                        },
                        "is_multi_select": {
                            "type": "boolean",
                            "description": "Whether the user can pick multiple options. Defaults to false.",
                        },
                    },
                    "required": ["question", "options"],
                },
            },
        },
        "required": ["questions"],
    },
}


def normalize_ask_question_args(args: Dict[str, Any]) -> List[Dict[str, Any]]:
    """校验并规范化 ask_question 参数，剥离模型多余序号与自带 Other 项。"""
    import re

    raw_qs = args.get("questions") if isinstance(args, dict) else None
    if not isinstance(raw_qs, list):
        # 容错：部分小模型可能直接传单题顶层字段
        if isinstance(args, dict) and isinstance(args.get("question"), str) and isinstance(args.get("options"), list):
            raw_qs = [args]
        else:
            return []

    prefix_re = re.compile(r"^(?:[A-Za-z]|[1-9]\d?)\s*[\.\)\-、:：]\s*")
    other_re = re.compile(r"^(?:other(?:\s*\(.*\))?|其他(?:[（(].*[）)])?|自定义(?:输入)?)$", re.IGNORECASE)

    normalized: List[Dict[str, Any]] = []
    for item in raw_qs[:6]:
        if not isinstance(item, dict):
            continue
        q_text = str(item.get("question") or "").strip()
        raw_opts = item.get("options")
        if not q_text or not isinstance(raw_opts, list):
            continue
        opts: List[str] = []
        seen_lower: set[str] = set()
        for raw_opt in raw_opts:
            opt = str(raw_opt or "").strip()
            if not opt:
                continue
            opt = prefix_re.sub("", opt).strip()
            if not opt or other_re.match(opt):
                continue
            key = opt.lower()
            if key in seen_lower:
                continue
            seen_lower.add(key)
            opts.append(opt[:220])
            if len(opts) >= 8:
                break
        if len(opts) < 2:
            continue
        normalized.append({
            "question": q_text[:300],
            "options": opts,
            "is_multi_select": bool(item.get("is_multi_select", False)),
        })
    return normalized


def _format_openai_tools(defs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": td["name"],
                "description": td["description"],
                "parameters": td["parameters"],
            },
        }
        for td in defs
    ]


def get_openai_tools_schema(*, include_ask_question: bool = True) -> List[Dict[str, Any]]:
    """导出 OpenAI Chat Completions 兼容工具定义（适用 OpenAI / DeepSeek / OpenRouter / Ollama）。"""
    defs = [*_TOOL_DEFS, _ASK_QUESTION_DEF] if include_ask_question else list(_TOOL_DEFS)
    return _format_openai_tools(defs)


def get_openai_choice_tools_schema() -> List[Dict[str, Any]]:
    """仅导出 ask_question 工具，用于普通对话模式中的交互式选择题弹窗。"""
    return _format_openai_tools([_ASK_QUESTION_DEF])


def _to_gemini_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    tmap = {
        "object": "OBJECT",
        "string": "STRING",
        "integer": "INTEGER",
        "number": "NUMBER",
        "boolean": "BOOLEAN",
        "array": "ARRAY",
    }
    out: Dict[str, Any] = {}
    if "type" in schema:
        out["type"] = tmap.get(str(schema["type"]).lower(), str(schema["type"]).upper())
    if "description" in schema:
        out["description"] = schema["description"]
    if "properties" in schema and isinstance(schema["properties"], dict):
        out["properties"] = {k: _to_gemini_schema(v) for k, v in schema["properties"].items()}
    if "items" in schema and isinstance(schema["items"], dict):
        out["items"] = _to_gemini_schema(schema["items"])
    if "required" in schema and schema["required"]:
        out["required"] = list(schema["required"])
    return out


def _format_gemini_tools(defs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    decls = [
        {
            "name": td["name"],
            "description": td["description"],
            "parameters": _to_gemini_schema(td["parameters"]),
        }
        for td in defs
    ]
    return [{"functionDeclarations": decls}]


def get_gemini_tools_schema(*, include_ask_question: bool = True) -> List[Dict[str, Any]]:
    """导出 Google Gemini v1beta functionDeclarations 工具定义。"""
    defs = [*_TOOL_DEFS, _ASK_QUESTION_DEF] if include_ask_question else list(_TOOL_DEFS)
    return _format_gemini_tools(defs)


def get_gemini_choice_tools_schema() -> List[Dict[str, Any]]:
    """仅导出 Gemini 版 ask_question 工具，用于普通对话模式。"""
    return _format_gemini_tools([_ASK_QUESTION_DEF])


def build_chat_choice_instruction(lang: str = "zh") -> str:
    """普通 API 对话的轻量选择弹窗提示：仅在有明确分支/需求澄清时调用 ask_question。"""
    if lang == "en":
        return (
            "Interactive choice tool: You have the `ask_question` tool to present an inline multiple-choice card "
            "when the user's request has meaningful ambiguity, multiple directions, or needs a preference pick. "
            "Put the recommended choice first with `(Recommended) ` prefix, do not number options, and do not add an 'Other' option. "
            "If the user's intent is already clear, answer directly without calling `ask_question`."
        )
    return (
        "交互选择卡片能力：当你遇到需求存在明显歧义、需要用户确认方向/方案偏好或主动让你出选择题时，可调用 `ask_question` 工具弹出内联选择卡片等待用户选择。"
        "选项不加编号、不写“其他”（界面自动提供），推荐项放第一条并以 `(Recommended) ` 开头。"
        "如果用户意图已经明确，请直接回答，不要滥用选择卡片。"
    )


def build_cli_choice_instruction(lang: str = "zh") -> str:
    """本地 CLI 通道（无工具回调）的轻量 qa-choice 协议说明，前端将渲染成同款内联选择卡片。"""
    if lang == "en":
        return (
            "When you genuinely need the user to choose between options or clarify direction, append a single fenced JSON block "
            "with language `qa-choice` at the end of your reply:\n"
            "```qa-choice\n"
            "{\"questions\":[{\"question\":\"...\",\"options\":[\"(Recommended) Option A\",\"Option B\"],\"is_multi_select\":false}]}\n"
            "```\n"
            "Rules: omit option numbers and 'Other' (UI adds both). Only emit this block when a choice is truly needed."
        )
    return (
        "仅当确实需要用户做方向选择、偏好确认或用户要求出选择题时，可在回复末尾附带一个 `qa-choice` JSON 代码块，界面会自动渲染为可点击选择卡片：\n"
        "```qa-choice\n"
        "{\"questions\":[{\"question\":\"你想优先解决哪一项？\",\"options\":[\"(Recommended) 方案一\",\"方案二\"],\"is_multi_select\":false}]}\n"
        "```\n"
        "规则：选项不写序号、不写“其他”（界面自动补齐）；意图明确时直接回答，不要输出此代码块。"
    )


def build_agent_system_instruction(workspace_dir: str, lang: str = "zh") -> str:
    """构建轻量、克制的 Agent 模式系统指令，引导模型先查后改并尊重用户审批。"""
    if lang == "en":
        return (
            f"You are operating in QuickAsk Agent Mode with access to local file tools inside the authorized workspace: {workspace_dir}\n"
            "Rules:\n"
            "1. Always inspect files (list_dir / search_files / read_file) before editing; never guess file contents.\n"
            "2. Prefer minimal targeted edits via patch_file over rewriting whole files with write_file.\n"
            "3. File edits require explicit user approval via an inline diff card. If the user denies a change, respect the decision and adjust or explain concisely.\n"
            "4. When a task has meaningful design ambiguity or multiple valid directions, call `ask_question` to present an inline multiple-choice card (put recommended option first with `(Recommended) `, no numbers or 'Other').\n"
            "5. Never attempt to access paths outside the workspace. Keep final answers concise and direct."
        )
    return (
        f"你当前处于 QuickAsk Agent 模式，可使用工具操作已授权工作区目录内的文件：{workspace_dir}\n"
        "请严格遵守以下规则：\n"
        "1. 修改任何文件前先调用 list_dir / search_files / read_file 核实真实内容，绝不凭空臆测。\n"
        "2. 局部修改优先使用 patch_file；仅新建文件或大幅重写时使用 write_file。\n"
        "3. 所有写入都会以 Diff 审批卡交给用户确认；如果用户拒绝某次修改，请尊重决定并简洁说明或提出替代方案。\n"
        "4. 当需求存在明显歧义、方案分支或需要用户拍板时，可调用 `ask_question` 弹出内联选择卡片（推荐项放第一条并加 `(Recommended) ` 前缀，不加编号和“其他”）。\n"
        "5. 严禁尝试访问工作区之外的路径。最终回答保持简洁清晰、直奔结论。"
    )
