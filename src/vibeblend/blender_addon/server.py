"""TCP server on 127.0.0.1 speaking line-JSON *and* MCP-over-HTTP on the same port (see proto.py).

GUI mode: socket I/O on background threads; every command executes on Blender's main
thread via bpy.app.timers (bpy is not thread safe).
Headless mode (blender -b / pip bpy): a select() loop on the main thread.
"""
import os
import queue
import selectors
import socket
import threading
import time

import bpy

from . import core
from .proto import Conn

DEFAULT_PORT = int(os.environ.get("VIBEBLEND_PORT", "9877"))
_server = None


def _listen(host, port):
    """Listening socket. SO_REUSEADDR only on POSIX, where it lets a restarted server rebind while old connections
    sit in TIME_WAIT. On Windows it would let a second socket bind the port this one listens on: a second Blender
    with the add-on, or a fresh headless one next to a leftover, would share the port silently (requests reach
    either) instead of failing. socket.create_server applies exactly this rule."""
    return socket.create_server((host, port), backlog=16)


class GuiServer:
    def __init__(self, host="127.0.0.1", port=DEFAULT_PORT, token=""):
        self.host, self.port, self.token = host, port, token
        self.q = queue.Queue()
        self.sock = None
        self.running = False
        self.clients = 0
        self._last_cmd = 0.0
        self._last_redraw = 0.0
        self._dirty = False

    def start(self):
        s = _listen(self.host, self.port)
        s.settimeout(0.5)
        self.sock = s
        self.running = True
        threading.Thread(target=self._accept_loop, daemon=True, name="vibeblend-accept").start()
        if not bpy.app.timers.is_registered(self._tick):
            bpy.app.timers.register(self._tick, first_interval=0.05, persistent=True)
        if _on_depsgraph not in bpy.app.handlers.depsgraph_update_post:
            bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph)

    def stop(self):
        self.running = False
        if _on_depsgraph in bpy.app.handlers.depsgraph_update_post:
            bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph)
        try:
            self.sock.close()
        except Exception:
            pass
        if bpy.app.timers.is_registered(self._tick):
            bpy.app.timers.unregister(self._tick)

    def _accept_loop(self):
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._client_loop, args=(conn,), daemon=True, name="vibeblend-client").start()

    def _main_thread_dispatch(self, req):
        """Called from a client thread: run on Blender's main thread and wait."""
        done = threading.Event()
        slot = {}
        self.q.put((req, slot, done))
        while not done.wait(0.5):
            if not self.running:
                return {"id": req.get("id"), "ok": False, "text": "ERR server stopped"}
        return slot["res"]

    def _client_loop(self, conn):
        self.clients += 1
        handler = Conn(self._main_thread_dispatch, self.token)
        try:
            conn.settimeout(None)
            while self.running and not handler.close:
                chunk = conn.recv(1 << 16)
                if not chunk:
                    break
                for out in handler.feed(chunk):
                    conn.sendall(out)
        except (ConnectionError, OSError):
            pass
        finally:
            self.clients -= 1
            try:
                conn.close()
            except Exception:
                pass

    def _tick(self):
        n = 0
        while True:
            try:
                req, slot, done = self.q.get_nowait()
            except queue.Empty:
                break
            try:
                slot["res"] = core.dispatch(req)
            except SystemExit:
                slot["res"] = {"id": req.get("id"), "ok": False, "text": "quit is ignored in GUI mode"}
            except BaseException as e:  # never leave a client hanging
                slot["res"] = {"id": req.get("id"), "ok": False, "text": f"ERR {type(e).__name__}: {e}"}
            done.set()
            n += 1
        now = time.monotonic()
        if n:
            self._last_cmd = now
        # Redraw only if something changed, and not after every command: viewport redraws can cost
        # tens of ms and would block the next request. Trailing edge after a quiet gap, or every 0.5 s in bursts.
        if self._dirty and (now - self._last_cmd > 0.15 or now - self._last_redraw > 0.5):
            self._dirty = False
            self._last_redraw = now
            _redraw()
        # fast polling while a client is active, relaxed when idle (saves CPU)
        return 0.002 if now - self._last_cmd < 2.0 else 0.05


@bpy.app.handlers.persistent
def _on_depsgraph(*_):
    if _server is not None:
        _server._dirty = True


def _redraw():
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                area.tag_redraw()
    except Exception:
        pass


class _Quit(Exception):
    pass


def serve_blocking(host="127.0.0.1", port=DEFAULT_PORT, token="", ready_file=None):
    """Headless server on the main thread. Returns when a client sends {"cmd":"quit"}."""
    sel = selectors.DefaultSelector()
    srv = _listen(host, port)
    srv.setblocking(False)
    sel.register(srv, selectors.EVENT_READ, None)
    conns = {}

    def dispatch(req):
        try:
            return core.dispatch(req)
        except SystemExit:
            raise _Quit(req.get("id"))

    try:
        from . import gpu
        gpu.setup()
    except Exception as e:  # never block the server on device probing
        print(f"VibeBlend: GPU setup failed: {e}", flush=True)
    print(f"VibeBlend headless server on {host}:{port} (Blender {bpy.app.version_string}); MCP: http://{host}:{port}/mcp", flush=True)
    if ready_file:
        with open(ready_file, "w") as f:
            f.write(str(port))
    try:
        while True:
            for key, _ in sel.select(timeout=1.0):
                if key.data is None:
                    c, _ = srv.accept()
                    c.setblocking(True)
                    c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sel.register(c, selectors.EVENT_READ, "c")
                    conns[c] = Conn(dispatch, token)
                    continue
                c = key.fileobj
                try:
                    chunk = c.recv(1 << 16)
                except (ConnectionError, OSError):
                    chunk = b""
                h = conns.get(c)
                if not chunk or h is None:
                    sel.unregister(c)
                    conns.pop(c, None)
                    c.close()
                    continue
                try:
                    for out in h.feed(chunk):
                        c.sendall(out)
                except _Quit as q:
                    import json
                    c.sendall((json.dumps({"id": q.args[0], "ok": True, "text": "bye"}) + "\n").encode())
                    return
                except (ConnectionError, OSError):
                    pass
                if h.close:
                    sel.unregister(c)
                    conns.pop(c, None)
                    c.close()
    finally:
        for c in list(conns):
            try:
                c.close()
            except Exception:
                pass
        srv.close()


def start(host="127.0.0.1", port=DEFAULT_PORT, token=""):
    global _server
    if _server and _server.running:
        return _server
    _server = GuiServer(host, port, token)
    _server.start()
    return _server


def stop():
    global _server
    if _server:
        _server.stop()
    _server = None


def is_running():
    return bool(_server and _server.running)
