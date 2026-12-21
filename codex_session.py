"""Persistent stdio Codex client. One active turn, independent ephemeral threads."""
import atexit
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time

clock = time.monotonic


def _auth_stamp(env):
    home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        stat = (home / "auth.json").stat()
        return stat.st_ino, stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).digest()


def _tool_limits(env):
    """Apply per-process overrides only. An empty MCP table still inherits user entries."""
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib
    path = Path(env.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    try:
        with path.open("rb") as file:
            servers = tomllib.load(file).get("mcp_servers", {})
    except (OSError, ValueError):
        return []
    args = []
    for name in servers:
        if name.isascii() and name.replace("-", "").replace("_", "").isalnum():
            args.extend(["-c", f"mcp_servers.{name}.enabled=false"])
    return args


def quota_windows(data):
    """Use window lengths, since primary and secondary can vary by plan."""
    limits = (data.get("rateLimitsByLimitId") or {}).get("codex") or data.get("rateLimits") or {}
    if limits.get("limitId") not in (None, "codex"):
        return {}
    result = {}
    for key in ("primary", "secondary"):
        entry = limits.get(key) or {}
        name = {300: "five", 10080: "week"}.get(entry.get("windowDurationMins"))
        used = entry.get("usedPercent")
        if name and type(used) in (float, int) and 0 <= used <= 100:
            reset = entry.get("resetsAt")
            result[name] = {"left": round(100 - used, 1),
                            "reset": reset if type(reset) is int and reset > 0 else None}
    return result


class CodexPool:
    def __init__(self):
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.closed = threading.Event()
        self.proc = self.directory = self.timer = None
        self.serial = 0
        self.efforts = {}
        self.sessions = {}
        self.invalid = queue.SimpleQueue()
        self.spare = self.pending = None
        self.models = None
        self.auth_until = 0

    def _expire(self):
        with self.lock:
            if clock() - self.last_used >= 1800:
                self._close()

    def _touch(self):
        self.last_used = clock()
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(1800, self._expire)
        self.timer.daemon = True
        self.timer.start()

    def _close(self):
        self.ready.clear()
        if self.timer:
            self.timer.cancel()
        self.sessions.clear()
        self.efforts = {}
        self.models = self.pending = self.spare = None
        self.auth_until = 0
        proc, self.proc = self.proc, None
        if proc:
            try:
                proc.stdin.close()
                proc.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
            proc.stdout.close()
        if self.directory:
            self.directory.cleanup()
            self.directory = None

    def shutdown(self):
        self.closed.set()
        with self.lock:
            self._close()

    @staticmethod
    def _read(proc, inbox, auth_changed, quota_replies):
        # Each process owns its queue. Late EOFs cannot stop its replacement.
        try:
            for line in proc.stdout:
                event = json.loads(line)
                if str(event.get("id", "")).startswith("usage-") and "method" not in event:
                    quota_replies.put(event)
                    continue
                if event.get("method") == "account/updated":
                    auth_changed.set()
                if "id" in event or event.get("method") in (
                    "item/agentMessage/delta", "item/completed", "turn/started", "turn/completed",
                ):
                    inbox.put(event)
        except (ValueError, OSError):
            pass
        finally:
            inbox.put(None)

    def _send(self, method, params=None, notify=False):
        self.serial += 1
        msg = {"method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            msg["id"] = self.serial
        self._write(msg)
        return self.serial

    def _write(self, message):
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.proc.stdin.flush()

    def _release(self, tid):
        if tid and self.proc and self.proc.poll() is None:
            self._send("thread/unsubscribe", {"threadId": tid})

    def _event(self, deadline, worker=None):
        while True:
            if self.closed.is_set() or (worker is not None and worker._cancelled):
                raise InterruptedError()
            left = deadline - clock()
            if left <= 0:
                raise TimeoutError("Codex timed out")
            try:
                event = self.inbox.get(timeout=min(left, .1))
            except queue.Empty:
                continue
            if event is None:
                raise ConnectionError("Codex disconnected")
            if "method" in event and "id" in event:
                self._write({"id": event["id"], "error": {"code": -32601, "message": "Unavailable"}})
                continue
            if self.pending and event.get("id") == self.pending[0]:
                tid = (event.get("result") or {}).get("thread", {}).get("id")
                if tid:
                    self.spare = self.pending[1], tid
                self.pending = None
                return {}
            return event

    def _request(self, method, params, deadline, worker=None):
        rid = self._send(method, params)
        while True:
            event = self._event(deadline, worker)
            if event.get("id") == rid:
                if event.get("error"):
                    raise RuntimeError(event["error"]["message"])
                return event["result"]

    def _connect(self, exe, env, popen_options, deadline, worker=None):
        if self.closed.is_set():
            raise InterruptedError()
        env = env.copy()
        for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"):
            env.pop(key, None)
        limits = _tool_limits(env)
        key = (os.path.normcase(exe), _fingerprint((env, limits)), _auth_stamp(env))
        if not self.proc or self.proc.poll() is not None or self.key != key:
            self._close()
            self.directory = tempfile.TemporaryDirectory(prefix="quickask-codex-", ignore_cleanup_errors=True)
            self.proc = subprocess.Popen(
                [exe, "app-server", "--disable", "hooks", "--disable", "plugins",
                 "--disable", "apps", "--disable", "shell_tool", *limits],
                cwd=self.directory.name, env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **popen_options,
            )
            self.key = key
            self.inbox = queue.Queue()
            self.auth_changed = threading.Event()
            self.quota_replies = queue.Queue()
            threading.Thread(target=self._read, args=(self.proc, self.inbox, self.auth_changed, self.quota_replies),
                             name="QuickAsk-Codex-reader", daemon=True).start()
            self._request("initialize", {"clientInfo": {"name": "quickask", "version": "1.0"}}, deadline, worker)
            self._send("initialized", notify=True)
            self.identity = None
        if self.auth_changed.is_set() or clock() >= self.auth_until:
            account = self._request("account/read", {}, deadline, worker).get("account") or {}
            if account.get("type") != "chatgpt":
                raise PermissionError("请先在 Codex 中使用 ChatGPT 账号登录 / Sign in with ChatGPT")
            identity = _fingerprint(account)
            if self.identity and self.identity != identity:
                raise PermissionError("Codex account changed. Please retry.")
            self.auth_changed.clear()
            self.identity = identity
            self.key = key[:2] + (_auth_stamp(env),)
            self.auth_until = clock() + 600
        self._touch()
        self._forget_deleted()

    def _params(self, model):
        params = {
            "ephemeral": True, "cwd": self.directory.name, "sandbox": "read-only",
            "approvalPolicy": "never", "modelProvider": "openai",
            "config": {"features.shell_tool": False, "web_search": "disabled", "mcp_servers": {}},
            "baseInstructions": "Answer directly using the supplied text and images. Never use tools.",
        }
        if model:
            params["model"] = model
        return params

    def _new(self, model, deadline, worker=None):
        return self._request("thread/start", self._params(model), deadline, worker)["thread"]["id"]

    def warm(self, exe, env, options, model):
        with self.lock:
            try:
                deadline = clock() + 90
                self._connect(exe, env, options, deadline)
                if self.pending and self.pending[1] != model:
                    while self.pending:
                        self._event(deadline)
                if self.spare and self.spare[0] != model:
                    self._release(self.spare[1])
                    self.spare = None
                if not self.spare and not self.pending:
                    self.spare = model, self._new(model, deadline)
                self.ready.set()
            except Exception:
                self._close()

    def quota(self, exe, env, options, force=False):
        # A separate reply queue lets the turn stream progress during quota reads.
        if not self.lock.acquire(timeout=2):
            return None
        try:
            if (not self.proc or self.proc.poll() is not None or self.auth_changed.is_set()
                    or self.key[2] != _auth_stamp(env)):
                if not force:
                    return None
                try:
                    self._connect(exe, env, options, clock() + 25)
                except Exception:
                    self._close()
                    return None
            proc = self.proc
            if self.auth_changed.is_set() or self.key[2] != _auth_stamp(env):
                return None
            self.serial += 1
            rid = f"usage-{self.serial}"
            replies = self.quota_replies
            self._write({"id": rid, "method": "account/rateLimits/read", "params": {}})
        finally:
            self.lock.release()
        end = clock() + 12
        while clock() < end and not self.closed.is_set() and self.proc is proc:
            try:
                event = replies.get(timeout=.25)
            except queue.Empty:
                continue
            if event.get("id") == rid and not self.auth_changed.is_set():
                return quota_windows(event.get("result") or {})
        return None

    def scan(self, exe, env, options, force=False):
        if not self.lock.acquire(timeout=1):
            # A manual scan must never kill or delay an active answer.
            cached = self.models
            if cached and clock() < cached[0] and not self.auth_changed.is_set() and self.key[2] == _auth_stamp(env):
                return cached[1].copy()
            return []
        try:
            deadline = clock() + 20
            self._connect(exe, env, options, deadline)
            if not force and self.models and clock() < self.models[0]:
                return self.models[1].copy()
            rows = self._request("model/list", {}, deadline)["data"]
            names = [row["model"] for row in rows if row.get("model") and not row.get("hidden")]
            efforts = {}
            for row in rows:
                if row.get("model") in names:
                    levels = [v["reasoningEffort"] for v in row.get("supportedReasoningEfforts") or []
                              if v.get("reasoningEffort")]
                    efforts["codex:" + row["model"]] = levels
                    if row.get("isDefault"):
                        efforts["codex-cli"] = levels
            self.efforts = efforts
            self.models = (clock() + 600, names)
            return names.copy()
        except Exception:
            self._close()
            raise
        finally:
            self.lock.release()

    def forget(self, sid=None):
        self.invalid.put(sid)
        def drain():
            with self.lock:
                try:
                    self._forget_deleted()
                except OSError:
                    self._close()

        threading.Thread(target=drain, name="QuickAsk-Codex-forget", daemon=True).start()

    def _forget_deleted(self):
        while not self.invalid.empty():
            sid = self.invalid.get()
            for key in list(self.sessions) if sid is None else [sid]:
                old = self.sessions.pop(key, None)
                if old:
                    self._release(old[0])

    def run(self, worker, exe, env, options, prompt, inputs, model, popen_options, state):
        start = clock()
        deadline = start + max(5, int(options.get("timeout_sec", 150)))
        while not self.lock.acquire(timeout=.1):
            if worker._cancelled or self.closed.is_set():
                return
            if clock() >= deadline:
                raise TimeoutError()
        try:
            if worker._cancelled:
                return
            self._connect(exe, env, popen_options, deadline, worker)
            sid, context, history, user_text, incremental = state
            context = _fingerprint((model, context))
            old = self.sessions.pop(sid, None)
            reuse = bool(old and old[1] == context and old[2] == _fingerprint(history))
            if reuse:
                tid = old[0]
                prompt = incremental
            else:
                if old:
                    self._release(old[0])
                if self.pending:
                    # Finish the asynchronous refill only if a fresh thread is needed.
                    while self.pending:
                        self._event(deadline, worker)
                if self.spare and self.spare[0] != model:
                    self._release(self.spare[1])
                    self.spare = None
                tid = self.spare[1] if self.spare else self._new(model, deadline, worker)
                self.spare = None
            if worker._cancelled:
                self._release(tid)
                return
            inputs.append({"type": "text", "text": prompt})
            worker.codex_metrics = {"reused": reuse, "prepare_s": round(clock() - start, 3)}
            answer = self._turn(worker, tid, inputs, deadline)
            if answer and sid and not worker._cancelled:
                expected = history + [{"role": "user", "text": user_text.strip()},
                                      {"role": "assistant", "text": answer.strip()}]
                self.sessions[sid] = tid, context, _fingerprint(expected)
                if len(self.sessions) > 6:
                    self._release(self.sessions.pop(next(iter(self.sessions)))[0])
            else:
                self._release(tid)
            self._forget_deleted()
            if not self.closed.is_set() and not self.pending and not self.spare:
                self.pending = self._send("thread/start", self._params(model)), model
            self._touch()
        except Exception:
            self._close()
            if not worker._cancelled:
                raise
        finally:
            self.lock.release()

    def _turn(self, worker, tid, inputs, deadline):
        params = {"threadId": tid, "input": inputs}
        effort = worker.payload.get("reasoning_effort")
        if isinstance(effort, str) and effort:
            params["effort"] = effort
        rid = self._send("turn/start", params)
        turn = None
        streamed = set()
        chunks = []
        stop_at = None
        interrupt_sent = False
        while True:
            if worker._cancelled and stop_at is None:
                stop_at = min(deadline, clock() + 4)
            if stop_at and turn and not interrupt_sent:
                self._send("turn/interrupt", {"threadId": tid, "turnId": turn})
                interrupt_sent = True
            try:
                event = self._event(stop_at or deadline, None if stop_at else worker)
            except InterruptedError:
                if self.closed.is_set():
                    raise
                continue
            if event.get("id") == rid:
                if event.get("error"):
                    raise RuntimeError(event["error"]["message"])
                turn = event["result"]["turn"]["id"]
                continue
            method = event.get("method")
            data = event.get("params") or {}
            if data.get("threadId") != tid:
                continue
            current = data.get("turnId") or (data.get("turn") or {}).get("id")
            if turn and current and current != turn:
                continue
            if method == "turn/started":
                turn = current
            elif method == "turn/completed":
                if worker._cancelled:
                    return None
                result = data["turn"]
                if result["status"] != "completed" or not chunks:
                    raise RuntimeError((result.get("error") or {}).get("message") or
                                       ("Codex returned no answer" if worker._get_lang() == "en" else "Codex 未完成回答"))
                return "".join(chunks)
            elif not worker._cancelled:
                text = ""
                if method == "item/agentMessage/delta" and data.get("delta"):
                    streamed.add(data["itemId"])
                    text = data["delta"]
                elif method == "item/completed":
                    item = data["item"]
                    if item["type"] == "agentMessage" and item["id"] not in streamed:
                        streamed.add(item["id"])
                        text = item.get("text")
                if text:
                    chunks.append(text)
                    worker.delta_received.emit(worker.request_id, text)


POOL = CodexPool()
atexit.register(POOL.shutdown)


def run_codex(worker, exe, env, options, prompt, images, model, popen_options, state):
    inputs = []
    for path in images:
        file = Path(path).resolve()
        if not file.is_file():
            raise FileNotFoundError("Missing screenshot" if worker._get_lang() == "en" else "找不到截图，请重新截图")
        inputs.append({"type": "localImage", "path": str(file)})
    POOL.run(worker, exe, env, options, prompt, inputs, model, popen_options, state)


def list_models(exe, env, popen_options, force=False):
    return POOL.scan(exe, env, popen_options, force)
