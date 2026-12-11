"""Connection protocol handling, shared by GUI and headless servers.

One port speaks two protocols, detected from the first bytes:
  * line-delimited JSON (CLI / stdio bridge):   {"id":1,"cmd":"exec","args":{...}}\n
  * HTTP  -> MCP "Streamable HTTP" endpoint at POST /mcp (plain JSON responses, no SSE),
    so HTTP-capable MCP clients can talk to Blender directly without any bridge process:
      claude mcp add --transport http blender http://127.0.0.1:9877/mcp
"""
import json
import uuid

from . import mcp_spec

_HTTP_METHODS = (b"POST ", b"GET ", b"OPTIONS ", b"DELETE ", b"HEAD ", b"PUT ")
_LOCAL_ORIGINS = ("http://localhost", "https://localhost", "http://127.0.0.1", "https://127.0.0.1", "http://[::1]", "vscode-webview://")


def _json(obj):
    # a lone surrogate (e.g. in a path from user code) is written as an escape: it must not kill the server loop
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "backslashreplace")


def _http(status, body=b"", ctype="application/json", extra=None):
    head = [f"HTTP/1.1 {status}", f"Content-Type: {ctype}", f"Content-Length: {len(body)}",
            "Cache-Control: no-store"]
    for k, v in (extra or {}).items():
        head.append(f"{k}: {v}")
    return ("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + body


def _parse_http(buf):
    i = buf.find(b"\r\n\r\n")
    if i < 0:
        return None
    head = buf[:i].decode("latin-1")
    lines = head.split("\r\n")
    try:
        method, path, _ = lines[0].split(" ", 2)
    except ValueError:
        method, path = "BAD", "/"
    headers = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    n = int(headers.get("content-length", "0") or 0)
    if len(buf) < i + 4 + n:
        return None
    return (method, path, headers, buf[i + 4:i + 4 + n]), buf[i + 4 + n:]


class Conn:
    """Feed bytes in, get response bytes out. `dispatch(req_dict) -> res_dict` runs a command."""

    def __init__(self, dispatch, token=""):
        self.dispatch = dispatch
        self.token = token
        self.buf = b""
        self.mode = None
        self.close = False

    def feed(self, data):
        self.buf += data
        out = []
        if self.mode is None and len(self.buf) >= 4:
            self.mode = "http" if self.buf.startswith(_HTTP_METHODS) else "json"
        if self.mode == "json":
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                if line.strip():
                    out.append(self._json_line(line))
        elif self.mode == "http":
            while True:
                r = _parse_http(self.buf)
                if r is None:
                    break
                req, self.buf = r
                out.append(self._http_request(*req))
                if self.close:
                    break
        return out

    # -------------------------------------------------- raw JSON lines
    def _json_line(self, line):
        try:
            req = json.loads(line)
        except Exception as e:
            return _json({"ok": False, "text": f"ERR bad json: {e}"}) + b"\n"
        if self.token and req.get("token") != self.token:
            return _json({"id": req.get("id"), "ok": False, "text": "ERR bad token"}) + b"\n"
        return _json(self.dispatch(req)) + b"\n"

    # -------------------------------------------------- HTTP / MCP
    def _http_request(self, method, path, headers, body):
        origin = headers.get("origin")
        if origin and not origin.startswith(_LOCAL_ORIGINS):
            return _http("403 Forbidden", b'{"error":"origin not allowed"}')
        if self.token and headers.get("authorization", "") != f"Bearer {self.token}":
            return _http("401 Unauthorized", b'{"error":"bad token"}')
        if headers.get("connection", "").lower() == "close":
            self.close = True
        p = path.split("?")[0].rstrip("/") or "/"
        if method == "OPTIONS":
            return _http("204 No Content", extra={"Allow": "POST, DELETE, OPTIONS"})
        if method == "GET" and p in ("/", "/health"):
            return _http("200 OK", _json({"ok": True, "server": "vibeblend", "mcp": "/mcp"}))
        if p not in ("/mcp", "/"):
            return _http("404 Not Found", b'{"error":"use /mcp"}')
        if method == "DELETE":
            return _http("200 OK", b"{}")
        if method != "POST":
            return _http("405 Method Not Allowed", b"", extra={"Allow": "POST, DELETE"})
        try:
            msg = json.loads(body or b"null")
        except Exception:
            return _http("400 Bad Request", _json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}))

        def call(cmd, args):
            return self.dispatch({"id": 0, "cmd": cmd, "args": args})

        msgs = msg if isinstance(msg, list) else [msg]
        res = [r for r in (mcp_spec.handle_rpc(m, call) for m in msgs if isinstance(m, dict)) if r is not None]
        extra = {}
        if any(isinstance(m, dict) and m.get("method") == "initialize" for m in msgs):
            extra["Mcp-Session-Id"] = uuid.uuid4().hex
        if not res:
            return _http("202 Accepted", b"", extra=extra)
        return _http("200 OK", _json(res if isinstance(msg, list) else res[0]), extra=extra)
