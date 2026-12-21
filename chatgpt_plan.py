"""ChatGPT plan access for QuickAsk. Credentials never cross the Qt bridge."""
import base64
import ctypes
import hashlib
import http.server
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser

from platform_utils import get_user_config_dir

AUTH = "https://auth.openai.com"
API = "https://api.openai.com/v1"
TOKEN = AUTH + "/api/accounts/oauth/token"
DYNAMIC = "dynamic_agent_client"
SCOPE = "chatgpt.tokens.use.direct"
USAGE = "https://chatgpt.com/settings/usage"
PREFIX = "chatgpt:"
LOCK = threading.RLock()


class PlanError(RuntimeError):
    pass


def _protect(data, decrypt):
    if os.name != "nt":
        from cryptography.fernet import Fernet
        import keyring
        service = "QuickAsk.ChatGPT"
        key = keyring.get_password(service, "vault")
        if not key:
            if decrypt:
                raise PlanError("ChatGPT · 无法读取系统钥匙串 / Keyring unavailable")
            key = Fernet.generate_key().decode()
            keyring.set_password(service, "vault", key)
        cipher = Fernet(key)
        return cipher.decrypt(data) if decrypt else cipher.encrypt(data)

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("ptr", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    output = Blob()
    dll = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = dll.CryptUnprotectData if decrypt else dll.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise PlanError("ChatGPT · 系统加密存储不可用 / Secure storage unavailable")
    try:
        return ctypes.string_at(output.ptr, output.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(output.ptr))


def _path():
    return get_user_config_dir() / "chatgpt-plan.bin"


def _read():
    path = _path()
    if not path.exists():
        return {}
    return json.loads(_protect(path.read_bytes(), True))


def _save(data):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    encrypted = _protect(json.dumps(data).encode(), False)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(encrypted)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _open(url, *, form=None, body=None, token=None, timeout=25):
    from providers import _codex_environment
    proxy = _codex_environment({}).get("HTTPS_PROXY")
    handlers = [_NoRedirect()]
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"https": proxy}))
    headers = {"Accept": "application/json", "User-Agent": "QuickAsk/1.0"}
    data = None
    if token:
        headers["Authorization"] = "Bearer " + token
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    if body is not None:
        data = json.dumps(body).encode()
        headers.update({"Content-Type": "application/json", "Accept": "text/event-stream"})
    req = urllib.request.Request(url, data, headers)
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def _json(url, **kw):
    for attempt in range(3):
        try:
            with _open(url, **kw) as response:
                return json.load(response)
        except urllib.error.HTTPError:
            raise
        except OSError:
            if attempt == 2 or (kw.get("form") and url == TOKEN):
                raise
            time.sleep(.4 * (attempt + 1))


def _metadata():
    meta = _json(AUTH + "/.well-known/openid-configuration")
    if meta.get("issuer") != AUTH or not meta.get("jwks_uri", "").startswith(AUTH + "/"):
        raise PlanError("OpenAI · Invalid issuer")
    return meta


def _validate(raw, cid, nonce, jwks):
    import jwt
    kid = jwt.get_unverified_header(raw)["kid"]
    keys = jwt.PyJWKSet.from_dict(jwks)
    claims = jwt.decode(raw, keys[kid].key, algorithms=["RS256"], audience=cid, issuer=AUTH,
                        options={"require": ["exp", "sub", "iat"]}, leeway=30)
    if nonce and not secrets.compare_digest(claims.get("nonce", ""), nonce):
        raise PlanError("ChatGPT · Invalid nonce")
    if claims.get("azp", cid) != cid:
        raise PlanError("ChatGPT · Invalid authorized party")
    return claims


class _Callback(http.server.BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def do_GET(self):
        srv = self.server
        parsed = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(parsed.query)
        if (parsed.path != "/auth/callback" or self.headers.get("Host") != srv.expected_host
                or q.get("state") != [srv.state] or any(len(v) != 1 for v in q.values())):
            self.send_error(400)
            return
        srv.result = {k: values[0] for k, values in q.items()}
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.end_headers()
        self.wfile.write("<title>QuickAsk</title><h2>QuickAsk</h2>请返回 QuickAsk 查看授权结果。 You can close this tab.".encode())


def _authorize(record, cancel):
    if cancel.is_set():
        raise PlanError("登录已取消 / Sign-in cancelled")
    jwks = _json(_metadata()["jwks_uri"])
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    nonce = secrets.token_urlsafe(32)
    with http.server.HTTPServer(("127.0.0.1", 0), _Callback) as server:
        server.timeout = .25
        server.expected_host = f"127.0.0.1:{server.server_port}"
        uri = "http://" + server.expected_host + "/auth/callback"
        server.state = secrets.token_urlsafe(32)
        server.result = None
        query = dict(client_id=record.get("client_id") or DYNAMIC, response_type="code",
                     redirect_uri=uri, resource=API, state=server.state, nonce=nonce,
                     ext_agent_host_id=record["host"], code_challenge_method="S256",
                     code_challenge=challenge, scope="openid profile email offline_access resource.invoke " + SCOPE)
        if not record.get("client_id"):
            query["agent_name_hint"] = "QuickAsk"
        if cancel.is_set():
            raise PlanError("登录已取消 / Sign-in cancelled")
        if not webbrowser.open(AUTH + "/api/accounts/authorize?" + urllib.parse.urlencode(query)):
            raise PlanError("无法打开浏览器 / Browser unavailable")
        end = time.monotonic() + 420
        while server.result is None and not cancel.is_set() and time.monotonic() < end:
            server.handle_request()
        result = server.result or {}
    if cancel.is_set() or result.get("error") or not result.get("code"):
        raise PlanError("登录取消或超时 / Sign-in cancelled or timed out")
    cid = result.get("client_id") or record.get("client_id")
    if not cid or cid == DYNAMIC or record.get("client_id", cid) != cid:
        raise PlanError("ChatGPT · Invalid client registration")
    if not record.get("client_id"):
        with LOCK:
            if not _read().get("client_id"):
                _save(dict(record, client_id=cid))
    tokens = _json(TOKEN, timeout=60, form=dict(grant_type="authorization_code", code=result["code"],
                                   code_verifier=verifier, client_id=cid, redirect_uri=uri, resource=API))
    claims = _validate(tokens["id_token"], cid, nonce, jwks)
    if record.get("sub", claims["sub"]) != claims["sub"]:
        raise PlanError("ChatGPT · 账号不匹配 / Account mismatch")
    return dict(record, client_id=cid, sub=claims["sub"], email=claims.get("email", "")), tokens


def _tokens(record, data):
    scopes = data.get("scope", record.get("scope", "")).split()
    if SCOPE not in scopes or not data.get("refresh_token") or not data.get("access_token"):
        raise PlanError("请授权 ChatGPT 订阅用量 / Enable ChatGPT plan usage")
    if data.get("token_type", "").lower() != "bearer":
        raise PlanError("ChatGPT · Invalid token type")
    return dict(record, access=data["access_token"], refresh=data["refresh_token"],
                scope=" ".join(scopes), expires=time.time() + int(data["expires_in"]),
                id_token=data.get("id_token") or record.get("id_token"))


def _signed_out(record):
    return {k: record[k] for k in ("host", "client_id", "sub", "welcomed") if k in record}


def access(force=False, previous=None):
    with LOCK:
        record = _read()
        if not record.get("refresh") or SCOPE not in record.get("scope", "").split():
            raise PlanError("请在模型设置中登录 ChatGPT / Sign in to ChatGPT in Models")
        if previous and previous != record["access"]:
            raise PlanError("ChatGPT 授权已更改，请重试 / Authorization changed. Retry.")
        if force or time.time() >= record["expires"] - 90:
            try:
                data = _json(TOKEN, form=dict(grant_type="refresh_token", client_id=record["client_id"],
                                             refresh_token=record["refresh"], resource=API))
            except urllib.error.HTTPError as exc:
                if exc.code in (400, 401) and b"invalid_grant" in exc.read(4096):
                    _save(_signed_out(record))
                    raise PlanError("请重新登录 ChatGPT / Sign in again") from None
                raise
            record = _tokens(record, data)
            _save(record)
        return record["access"]


def _api(route, body=None):
    token = access()
    for attempt in range(2):
        try:
            return _open(API + route, body=body, token=token, timeout=150 if body else 30)
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and not attempt:
                token = access(True, token)
                continue
            if exc.code == 429:
                raise PlanError("ChatGPT 用量或速率受限 / Check ChatGPT usage limits") from None
            raise PlanError(f"ChatGPT HTTP {exc.code} · 请检查订阅授权和模型权限 / Check plan and model access") from None


def status():
    with LOCK:
        record = _read()
        return dict(connected=bool(record.get("refresh")), email=record.get("email", ""),
                    returning=bool(record.get("client_id")),
                    first=bool(record.get("refresh") and not record.get("welcomed")))


def login(cancel, *, new_account=False):
    with LOCK:
        record = _read()
        if not record.get("host"):
            record["host"] = uuid.uuid4().urn
            _save(record)
    if new_account:
        record = {"host": record["host"]}
    record, data = _authorize(record, cancel)
    with LOCK:
        if not cancel.is_set():
            _save(_tokens(record, data))


def logout():
    with LOCK:
        record = _read()
        if not record.get("refresh"):
            return
        confirmed = False
        try:
            for i in range(2):
                try:
                    url = _metadata()["revocation_endpoint"]
                    if not url.startswith(AUTH + "/"):
                        break
                    with _open(url, form=dict(token=record["refresh"], token_type_hint="refresh_token",
                                              client_id=record["client_id"])) as response:
                        confirmed = response.status == 200
                    break
                except (OSError, ValueError):
                    time.sleep(.5)
        finally:
            _save(_signed_out(record))
        if not confirmed:
            raise PlanError("已在本机退出，远端撤销未确认 / Local sign-out only. Check ChatGPT settings.")


def catalog():
    with _api("/models") as response:
        rows = json.load(response)["models"]
    models = [{"id": PREFIX + row["slug"], "provider": "chatgpt_plan", "model": row["slug"],
               "efforts": [v["effort"] for v in row.get("supported_reasoning_levels") or []
                           if isinstance(v, dict) and isinstance(v.get("effort"), str)],
               "label": "ChatGPT · " + (row.get("display_name") or row["slug"])}
              for row in rows if row.get("visibility") == "list" and row.get("slug")]
    if not models:
        raise PlanError("当前账号没有可用模型 / No eligible models")
    return models




def action(name, cancel):
    result = {}
    try:
        if name in ("login", "new"):
            login(cancel, new_account=name == "new")
        elif name == "logout":
            logout()
        elif name == "welcome":
            with LOCK:
                record = _read()
                if record.get("refresh"):
                    _save(dict(record, welcomed=True))
        if name in ("refresh", "login", "new") and not cancel.is_set():
            result["catalog"] = catalog()
    except PlanError as exc:
        result["error"] = str(exc)
    except urllib.error.HTTPError as exc:
        result["error"] = f"ChatGPT HTTP {exc.code} · 请重新授权 / Try signing in again"
    except Exception as exc:
        result["error"] = f"ChatGPT · {type(exc).__name__} · 请检查网络或系统凭据库 / Check network or secure storage"
    try:
        result.update(status())
        if name == "logout" and not result["connected"]:
            result["catalog"] = []
    except Exception:
        result.update(connected=False, error="ChatGPT · 无法读取凭据 / Cannot read credentials")
    return result


def _events(response):
    lines = []
    for raw in response:
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("data:"):
            lines.append(line[5:].lstrip())
        elif not line and lines:
            value = "\n".join(lines)
            lines.clear()
            if value == "[DONE]":
                break
            yield json.loads(value)
    if lines:
        yield json.loads("\n".join(lines))


def run(worker, model):
    started = time.monotonic()
    from providers import _read_image_b64, build_prompt_text, extract_payload_image_paths

    messages = [{"role": m["role"], "content": m["text"]} for m in worker._get_history()]
    parts = []
    for path in extract_payload_image_paths(worker.payload):
        image = _read_image_b64(path)
        if not image:
            raise PlanError("找不到图片 / Cannot read image")
        mime, b64 = image
        parts.append({"type": "input_image", "image_url": f"data:{mime};base64,{b64}"})
    parts.append({"type": "input_text", "text": build_prompt_text(worker.payload)})
    messages.append({"role": "user", "content": parts})
    body = {"model": model, "store": False, "stream": True, "input": messages,
            "instructions": worker._get_system_prompt() or "Answer the user's question directly."}
    if worker.payload.get("reasoning_effort"):
        body["reasoning"] = {"effort": worker.payload["reasoning_effort"]}
    if worker._cancelled:
        return
    prepared = time.monotonic()
    with _api("/responses", body) as response:
        headers = time.monotonic()
        worker._active_resp = response
        got = False
        for event in _events(response):
            if worker._cancelled:
                return
            kind = event.get("type")
            if kind in ("response.output_text.delta", "response.refusal.delta") and event.get("delta"):
                if not got:
                    worker.plan_timing = {
                        "prepare": round(prepared - started, 2),
                        "headers": round(headers - prepared, 2),
                        "stream": round(time.monotonic() - headers, 2),
                    }
                got = True
                worker.delta_received.emit(worker.request_id, event["delta"])
            elif kind in ("response.failed", "response.incomplete", "error"):
                error = (event.get("response") or {}).get("error") or event.get("error") or event
                code = str(error.get("code") or "request_failed")
                if "usage_limit" in code or "rate_limit" in code:
                    raise PlanError("ChatGPT 用量已受限，请在设置中管理用量 / Check ChatGPT usage limits")
                raise PlanError("ChatGPT · " + (code if code.isidentifier() and len(code) < 80 else "request_failed"))
            elif kind == "response.completed":
                result = event["response"]
                usage = result.get("usage") or {}
                worker._usage.append({key: usage[key + "_tokens"] for key in ("input", "output", "total")
                                      if type(usage.get(key + "_tokens")) is int})
                if not got:
                    for item in result.get("output", []):
                        for part in item.get("content", []):
                            if part.get("type") == "output_text" and part.get("text"):
                                worker.delta_received.emit(worker.request_id, part["text"])
                                got = True
                if not got:
                    raise PlanError("ChatGPT · 没有返回文本 / No text returned")
                return
    raise PlanError("ChatGPT · 回答中断 / Stream interrupted")

