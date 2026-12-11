"""Tiny client for the VibeBlend add-on server (no dependencies)."""
import itertools
import json
import os
import socket

GUI_PORT = 9877
HEADLESS_PORT = 9878


class BlenderError(RuntimeError):
    pass


class Client:
    def __init__(self, host="127.0.0.1", port=GUI_PORT, token=None, timeout=900.0):
        self.host, self.port = host, port
        self.token = token if token is not None else os.environ.get("VIBEBLEND_TOKEN", "")
        self.timeout = timeout
        self.sock = None
        self.buf = b""
        self._ids = itertools.count(1)

    def connect(self, timeout=2.0):
        self.close()
        try:
            s = socket.create_connection((self.host, self.port), timeout=timeout)
        except (socket.timeout, TimeoutError):
            # nothing accepted in time (Windows retries refused localhost connects for ~2s): not reachable, not busy
            raise ConnectionRefusedError(f"no VibeBlend server answered on {self.host}:{self.port}") from None
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.settimeout(self.timeout)
        self.sock = s
        self.buf = b""
        return self

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def _roundtrip(self, req):
        data = (json.dumps(req, separators=(",", ":")) + "\n").encode()
        self.sock.sendall(data)
        while b"\n" not in self.buf:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("Blender closed the connection")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line)

    def call(self, cmd, **args):
        req = {"id": next(self._ids), "cmd": cmd, "args": args}
        if self.token:
            req["token"] = self.token
        for attempt in (0, 1):
            try:
                if self.sock is None:
                    self.connect()
                return self._roundtrip(req)
            except (socket.timeout, TimeoutError):  # Blender is busy: re-sending would run the request twice
                self.close()
                raise
            except (ConnectionError, OSError):
                self.close()
                if attempt:
                    raise
        raise ConnectionError("unreachable")

    def alive(self):
        try:
            if self.sock is None:
                self.connect(timeout=0.5)
            r = self._roundtrip({"id": 0, "cmd": "ping", "args": {}, "token": self.token})
            return bool(r.get("ok"))
        except Exception:
            self.close()
            return False


def try_connect(host="127.0.0.1", ports=None, token=None):
    """Return a connected Client for the first port that answers ping, else None."""
    env_port = os.environ.get("VIBEBLEND_PORT")
    ports = ports or ([int(env_port)] if env_port else [GUI_PORT, HEADLESS_PORT])
    for p in ports:
        c = Client(host, p, token)
        if c.alive():
            return c
    return None
