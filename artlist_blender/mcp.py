"""Minimal MCP (Streamable HTTP) client with OAuth 2.1 + PKCE, standard library only.

No Blender imports here, so this module can be tested outside Blender.
"""
import base64
import hashlib
import http.server
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "artlist-blender", "version": "0.1.0"}
USER_AGENT = "artlist-blender/0.1"


class McpError(Exception):
    pass


class AuthRequired(McpError):
    """No usable token: the user has to sign in (again)."""


def _http(url, data=None, headers=None, method=None, timeout=60):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", USER_AGENT)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    return urllib.request.urlopen(req, timeout=timeout)


def _get_json(url, timeout=30):
    with _http(url, headers={"Accept": "application/json"}, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ----------------------------------------------------------------------------
# OAuth
# ----------------------------------------------------------------------------

class TokenStore:
    """Tokens in a JSON file readable only by the current user."""

    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save(self, data):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def clear(self):
        try:
            os.remove(self.path)
        except OSError:
            pass


def discover(mcp_url):
    """Return (resource, authorization-server metadata) for an MCP endpoint."""
    parts = urllib.parse.urlsplit(mcp_url)
    origin = "%s://%s" % (parts.scheme, parts.netloc)
    try:
        prm = _get_json(origin + "/.well-known/oauth-protected-resource")
    except Exception as e:
        raise McpError("Could not read OAuth metadata from %s: %s" % (origin, e))
    servers = prm.get("authorization_servers") or [origin]
    issuer = servers[0].rstrip("/")
    meta = None
    for suffix in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
        try:
            meta = _get_json(issuer + suffix)
            break
        except Exception:
            continue
    if not meta:
        raise McpError("Could not read authorization server metadata from %s" % issuer)
    return prm.get("resource") or mcp_url, meta


class OAuth:
    def __init__(self, mcp_url, client_id, store, client_secret="", redirect_port=8765,
                 scope="openid offline_access"):
        self.mcp_url = mcp_url
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_port = int(redirect_port)
        self.scope = scope
        self.store = store
        self._lock = threading.Lock()

    @property
    def redirect_uri(self):
        return "http://127.0.0.1:%d/callback" % self.redirect_port

    def _token_request(self, token_endpoint, fields):
        fields = dict(fields, client_id=self.client_id)
        if self.client_secret:
            fields["client_secret"] = self.client_secret
        body = urllib.parse.urlencode(fields).encode()
        try:
            with _http(token_endpoint, data=body, headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json"}) as r:
                tok = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise AuthRequired("Token request rejected (%s): %s" % (e.code, detail))
        if "access_token" not in tok:
            raise AuthRequired("Token response had no access_token")
        return tok

    def _remember(self, tok, token_endpoint, previous=None):
        data = {
            "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token") or (previous or {}).get("refresh_token", ""),
            "expires_at": time.time() + float(tok.get("expires_in", 3600)),
            "token_endpoint": token_endpoint,
            "client_id": self.client_id,
        }
        self.store.save(data)
        return data

    def login(self, open_browser, timeout=300, cancel=None):
        """Interactive sign-in: opens the browser and waits for the loopback redirect."""
        if not self.client_id:
            raise AuthRequired("No OAuth client ID configured (see add-on preferences).")
        resource, meta = discover(self.mcp_url)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(24)
        got = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                if not self.path.startswith("/callback"):
                    self.send_response(404)
                    self.end_headers()
                    return
                got.update({k: v[0] for k, v in q.items()})
                ok = "code" in got and got.get("state") == state
                msg = ("Signed in to Artlist. You can close this tab and return to Blender."
                       if ok else "Sign-in failed. Return to Blender for details.")
                page = ("<html><body style='font-family:sans-serif;padding:3em'>%s</body></html>" % msg).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)

            def log_message(self, *a):
                pass

        try:
            server = http.server.HTTPServer(("127.0.0.1", self.redirect_port), Handler)
        except OSError as e:
            raise McpError("Could not listen on 127.0.0.1:%d (%s)" % (self.redirect_port, e))
        server.timeout = 0.5
        try:
            url = meta["authorization_endpoint"] + "?" + urllib.parse.urlencode({
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": self.scope,
                "state": state,
                "resource": resource,
            })
            open_browser(url)
            deadline = time.time() + timeout
            while "code" not in got and "error" not in got:
                if time.time() > deadline:
                    raise AuthRequired("Sign-in timed out.")
                if cancel is not None and cancel.is_set():
                    raise AuthRequired("Sign-in cancelled.")
                server.handle_request()
        finally:
            server.server_close()
        if "error" in got:
            raise AuthRequired("Sign-in refused: %s %s" % (got["error"], got.get("error_description", "")))
        if got.get("state") != state:
            raise AuthRequired("Sign-in failed: state mismatch.")
        tok = self._token_request(meta["token_endpoint"], {
            "grant_type": "authorization_code",
            "code": got["code"],
            "redirect_uri": self.redirect_uri,
            "code_verifier": verifier,
            "resource": resource,
        })
        self._remember(tok, meta["token_endpoint"])

    def logout(self):
        self.store.clear()

    def signed_in(self):
        return bool(self.store.load().get("access_token"))

    def access_token(self, force_refresh=False):
        with self._lock:
            data = self.store.load()
            if not data.get("access_token") or data.get("client_id") != self.client_id:
                raise AuthRequired("Not signed in to Artlist.")
            if not force_refresh and data.get("expires_at", 0) - 60 > time.time():
                return data["access_token"]
            if not data.get("refresh_token"):
                raise AuthRequired("Artlist session expired. Sign in again.")
            tok = self._token_request(data["token_endpoint"], {
                "grant_type": "refresh_token",
                "refresh_token": data["refresh_token"],
            })
            return self._remember(tok, data["token_endpoint"], previous=data)["access_token"]


# ----------------------------------------------------------------------------
# MCP over Streamable HTTP
# ----------------------------------------------------------------------------

def _read_sse(resp, want_id):
    """Read an SSE stream until the JSON-RPC response with id `want_id` arrives."""
    data_lines = []
    for raw in resp:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip(" "))
        elif line == "" and data_lines:
            payload = "\n".join(data_lines)
            data_lines = []
            try:
                msg = json.loads(payload)
            except ValueError:
                continue
            for m in (msg if isinstance(msg, list) else [msg]):
                if isinstance(m, dict) and m.get("id") == want_id and ("result" in m or "error" in m):
                    return m
    raise McpError("MCP stream ended without a response.")


class McpClient:
    def __init__(self, url, token_provider):
        self.url = url
        self.token_provider = token_provider  # callable(force_refresh=False) -> str
        self.session_id = None
        self.initialized = False
        self._id = 0
        self._lock = threading.Lock()

    def _post(self, message, timeout, force_refresh=False):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + self.token_provider(force_refresh),
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return _http(self.url, data=json.dumps(message).encode(), headers=headers, timeout=timeout)

    def _rpc(self, method, params=None, timeout=90, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self._id += 1
            msg["id"] = self._id
        resp = None
        for attempt in (0, 1):
            try:
                resp = self._post(msg, timeout, force_refresh=bool(attempt))
                break
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:300]
                if e.code == 401 and attempt == 0:
                    continue
                if e.code == 401:
                    raise AuthRequired("Artlist rejected the session. Sign in again.")
                if e.code == 404 and self.session_id and method != "initialize":
                    self.session_id, self.initialized = None, False
                    raise McpError("session-expired")
                raise McpError("MCP HTTP %s: %s" % (e.code, detail))
            except urllib.error.URLError as e:
                raise McpError("Network error: %s" % e.reason)
        with resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.session_id = sid
            if notify:
                return None
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" in ctype:
                reply = _read_sse(resp, msg["id"])
            else:
                reply = json.loads(resp.read().decode("utf-8"))
        if "error" in reply:
            err = reply["error"]
            raise McpError("MCP error %s: %s" % (err.get("code"), err.get("message")))
        return reply.get("result")

    def _ensure_initialized(self):
        if self.initialized:
            return
        self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        })
        self._rpc("notifications/initialized", notify=True)
        self.initialized = True

    def call_tool(self, name, arguments=None, timeout=90):
        with self._lock:
            for attempt in (0, 1):
                try:
                    self._ensure_initialized()
                    return self._rpc("tools/call", {"name": name, "arguments": arguments or {}}, timeout=timeout)
                except McpError as e:
                    if str(e) == "session-expired" and attempt == 0:
                        continue
                    raise
