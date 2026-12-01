"""Local stand-in for Artlist's MCP server + OAuth server + file storage, for tests only."""
import base64
import hashlib
import http.server
import json
import os
import threading
import urllib.parse
import uuid

TOOLS = ["get_balance", "list_models", "get_model_config", "upload_image", "confirm_upload",
         "get_generation_cost", "generate_image", "generate_video", "generate_3d_model",
         "get_generation_status", "download_generation"]


class Mock:
    def __init__(self, fixtures):
        self.fixtures = fixtures
        self.calls = []          # (tool, arguments)
        self.uploads = {}        # uploadId -> bytes
        self.challenges = {}     # code -> code_challenge
        self.generations = {}    # id -> {"kind", "polls"}
        self.tokens = {"static-test"}
        self.base = ""

    def tool(self, name, a):
        self.calls.append((name, a))
        b = self.base
        if name == "get_balance":
            return {"status": "ok", "planName": "Test Plan", "creditsLeft": 1234}
        if name == "list_models":
            kind = a.get("kind", "image")
            if kind == "image":
                return {"models": [
                    {"modelId": 1, "displayName": "Alpha T2I - 1K", "modelGroupName": "Alpha", "feature": "text-to-image", "modelGroupId": 10, "status": "ON_AIR"},
                    {"modelId": 2, "displayName": "Alpha I2I - 1K", "modelGroupName": "Alpha", "feature": "image-to-image", "modelGroupId": 10, "status": "ON_AIR"},
                    {"modelId": 3, "displayName": "[Lab] - Beta T2I", "feature": "text-to-image", "modelGroupId": 11, "status": "ON_AIR"}]}
            feat = {"video": "image-to-video", "model3d": "text-to-3d"}[kind]
            return {"models": [{"modelId": 5, "displayName": "Gamma", "modelGroupName": "Gamma", "feature": feat, "modelGroupId": 20, "status": "ON_AIR"},
                               {"modelId": 6, "displayName": "Gamma T", "modelGroupName": "Gamma", "feature": feat.replace("image-to", "text-to"), "modelGroupId": 20, "status": "ON_AIR"}]}
        if name == "get_model_config":
            return {"status": "ok", "settings": [
                {"key": "image_url", "type": "image_upload", "required": True, "options": []},
                {"key": "aspect_ratio", "type": "dropdown_list", "options": [
                    {"value": "1:1", "label": "Square", "isDefault": False},
                    {"value": "16:9", "label": "Wide", "isDefault": True}]},
                {"key": "num_images", "type": "number", "options": []},
                {"key": "prompt", "type": "free_text", "options": []}]}
        if name == "upload_image":
            uid = str(uuid.uuid4())
            return {"status": "awaiting_upload", "uploadId": uid, "uploadUrl": "%s/upload/%s" % (b, uid)}
        if name == "confirm_upload":
            if a.get("uploadId") not in self.uploads:
                return {"status": "error", "message": "no bytes uploaded"}
            return {"status": "ok", "assetId": "asset-" + a["uploadId"][:8]}
        if name == "get_generation_cost":
            return {"status": "quoted", "cost": 12, "originalCost": 12}
        if name in ("generate_image", "generate_video", "generate_3d_model"):
            if "expensive" in a.get("prompt", "") and not a.get("confirmCost"):
                return {"status": "confirmation_required", "cost": 500, "message": "High cost."}
            gid = str(uuid.uuid4())
            kind = {"generate_image": "image", "generate_video": "video", "generate_3d_model": "model3d"}[name]
            self.generations[gid] = {"kind": kind, "polls": 0}
            return {"status": "queued", "generationId": gid, "price": 40}
        if name == "get_generation_status":
            g = self.generations[a["generationId"]]
            g["polls"] += 1
            if g["polls"] < 2:
                return {"status": "pending"}
            gid = a["generationId"]

            def finished(ext, **extra):
                # shape of a real finished generation: no "status", outputs under "assets"
                url = "%s/files/out%s?Expires=1&Signature=x" % (b, ext)
                asset = {"assetUrl": url, "generationId": gid, "kind": g["kind"], "outputIndex": 0,
                         "downloadUrl": "%s/mcp/download?u=%s&name=out%s" % (b, urllib.parse.quote(url, safe=""), ext),
                         "thumbnailUrl": b + "/files/out.png?Expires=1"}
                return dict({"generationId": gid, "id": gid, "kind": g["kind"], "assets": [asset],
                             "modelName": "Mock"}, **extra)
            if g["kind"] == "image":
                return finished(".png")
            if g["kind"] == "video":  # older-style shape, kept to cover status-bearing results
                return {"status": "completed", "posterUrl": b + "/files/out.png", "url": b + "/files/out.mp4"}
            return finished(".glb", formats=[{"format": "obj", "url": b + "/files/out.obj"}])
        if name == "download_generation":
            return {"status": "ok", "url": b + "/files/out.png"}
        raise KeyError(name)


def make_handler(mock):
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body=b"", ctype="application/json", headers=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def _authed(self):
            auth = self.headers.get("Authorization", "")
            return auth.startswith("Bearer ") and auth[7:] in mock.tokens

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            if url.path == "/.well-known/oauth-protected-resource":
                return self._send(200, {"resource": mock.base + "/", "authorization_servers": [mock.base + "/"]})
            if url.path == "/.well-known/oauth-authorization-server":
                return self._send(200, {"issuer": mock.base + "/", "authorization_endpoint": mock.base + "/authorize",
                                        "token_endpoint": mock.base + "/oauth/token"})
            if url.path == "/authorize":
                if q.get("client_id") != "test-client" or q.get("code_challenge_method") != "S256":
                    return self._send(400, b"unknown client", "text/plain")
                code = uuid.uuid4().hex
                mock.challenges[code] = q["code_challenge"]
                loc = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": code, "state": q["state"]})
                return self._send(302, b"", headers={"Location": loc})
            if url.path.startswith("/files/"):
                path = os.path.join(mock.fixtures, os.path.basename(url.path))
                if os.path.isfile(path):
                    with open(path, "rb") as f:
                        return self._send(200, f.read(), "application/octet-stream")
            if url.path == "/mcp":
                return self._send(405, b"")
            self._send(404, b"")

        def do_PUT(self):
            if self.path.startswith("/upload/"):
                mock.uploads[self.path.split("/")[-1]] = self._body()
                return self._send(200, b"")
            self._send(404, b"")

        def do_POST(self):
            body = self._body()
            if self.path == "/oauth/token":
                f = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}
                if f.get("grant_type") == "authorization_code":
                    want = mock.challenges.pop(f.get("code"), None)
                    got = base64.urlsafe_b64encode(hashlib.sha256(f.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
                    if want != got:
                        return self._send(400, {"error": "invalid_grant"})
                    mock.tokens.add("tok1")
                    # expires_in 1 forces the client to use its refresh token on the next call
                    return self._send(200, {"access_token": "tok1", "refresh_token": "r1", "expires_in": 1})
                if f.get("grant_type") == "refresh_token" and f.get("refresh_token") == "r1":
                    mock.tokens.discard("tok1")
                    mock.tokens.add("tok2")
                    return self._send(200, {"access_token": "tok2", "expires_in": 3600})
                return self._send(400, {"error": "invalid_grant"})
            if self.path != "/mcp":
                return self._send(404, b"")
            if not self._authed():
                return self._send(401, {"error": "invalid_token"})
            msg = json.loads(body)
            method = msg.get("method")
            if "id" not in msg:
                return self._send(202, b"")
            if method == "initialize":
                result = {"protocolVersion": msg["params"]["protocolVersion"], "capabilities": {"tools": {}},
                          "serverInfo": {"name": "mock-artlist", "version": "0"}}
                return self._send(200, {"jsonrpc": "2.0", "id": msg["id"], "result": result},
                                  headers={"Mcp-Session-Id": "sess-1"})
            if method == "tools/list":
                # typed like the real server's schemas, so a relaying model sees the same types
                props = {"modelGroupId": {"type": "integer"}, "modelId": {"type": "integer"},
                         "confirmCost": {"type": "boolean"}, "prompt": {"type": "string"},
                         "kind": {"type": "string"}, "settings": {"type": "object", "additionalProperties": {}},
                         "input": {"type": "object"}, "generationId": {"type": "string"},
                         "maxWaitSeconds": {"type": "number"}, "uploadId": {"type": "string"},
                         "mimeType": {"type": "string"}, "fileName": {"type": "string"}}
                tools = [{"name": t, "description": "Artlist " + t,
                          "inputSchema": {"type": "object", "properties": props}} for t in TOOLS]
                return self._send(200, {"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": tools}})
            if method == "tools/call":
                p = msg["params"]
                try:
                    data = mock.tool(p["name"], p.get("arguments") or {})
                    result = {"content": [{"type": "text", "text": json.dumps(data)}]}
                except Exception as e:
                    result = {"content": [{"type": "text", "text": repr(e)}], "isError": True}
                reply = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
                if p["name"] == "get_generation_status":  # exercise the SSE response path
                    sse = ("event: message\ndata: %s\n\n" % json.dumps(reply)).encode()
                    return self._send(200, sse, "text/event-stream")
                return self._send(200, reply)
            if method == "ping":
                return self._send(200, {"jsonrpc": "2.0", "id": msg["id"], "result": {}})
            self._send(200, {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "no such method"}})
    return H


def start(fixtures):
    mock = Mock(fixtures)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(mock))
    mock.base = "http://127.0.0.1:%d" % server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return mock, server
