"""Zero-dependency MCP server (stdio, JSON-RPC 2.0) bridging AI clients to Blender.

Token budget is a design goal: 6 tools with terse schemas (~450 tokens total, vs
several thousand for typical Blender MCP servers), compact text results, small images.

Run:  python -m vibeblend mcp     (or the `vibeblend-mcp` script)
Env:  VIBEBLEND_PORT (fixed port), VIBEBLEND_AUTOLAUNCH=0 (never start headless Blender),
      VIBEBLEND_BLENDER (path to blender), VIBEBLEND_PYTHON (python with bpy), VIBEBLEND_TOKEN,
      VIBEBLEND_TIMEOUT (seconds per call, default 600; a hung headless Blender is restarted)

If the headless Blender started by this bridge crashes or hangs, it is restarted and the scene is restored
from the snapshot taken before the failing call; the model gets a short report instead of a dead tool.
"""
import glob
import json
import os
import re
import socket
import sys
import tempfile
import threading

from . import __version__
from .client import HEADLESS_PORT, Client, try_connect

def _load_spec():
    """Load blender_addon/mcp_spec.py without importing the add-on package (which needs bpy)."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blender_addon", "mcp_spec.py")
    spec = importlib.util.spec_from_file_location("vibeblend_mcp_spec", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SPEC = _load_spec()
SUPPORTED, INSTRUCTIONS, TOOLS = SPEC.SUPPORTED, SPEC.INSTRUCTIONS, SPEC.TOOLS


def _log(*a):
    print("[vibeblend]", *a, file=sys.stderr, flush=True)


def _timeout():
    try:
        return float(os.environ.get("VIBEBLEND_TIMEOUT", 600))
    except ValueError:
        return 600.0


def _ckpt_dir():
    return os.path.join(tempfile.gettempdir(), "vibeblend", "checkpoints")


def _log_tail(port, n=3):
    """Last meaningful lines of the headless log (crash reason)."""
    try:
        with open(os.path.join(tempfile.gettempdir(), f"vibeblend_headless_{port}.log"), errors="replace") as f:
            lines = [ln.strip() for ln in f.read().splitlines()[-40:] if ln.strip()]
    except OSError:
        return ""
    keys = ("fault", "fatal", "error", "abort", "signal", "killed", "memory", "crash")
    hits = [ln for ln in lines if any(k in ln.lower() for k in keys)]
    return " | ".join(x[:160] for x in hits[-n:])


class BlenderBusy(RuntimeError):
    pass


def _port_open(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


class Bridge:
    def __init__(self):
        self.client = None
        self.proc = None
        self.port = None
        self.announced = False
        self.recovery = None
        self.lock = threading.Lock()

    def _start(self):
        from .launcher import start_headless
        self.port = int(os.environ.get("VIBEBLEND_PORT", HEADLESS_PORT))
        _log(f"starting headless Blender on {self.port}")
        self.proc = start_headless(port=self.port, blend_file=os.environ.get("VIBEBLEND_FILE"))
        c = Client(port=self.port, timeout=_timeout())
        c.connect(timeout=10)
        try:  # Blender's own pid names its snapshot files (differs from proc.pid behind a wrapper script)
            self.bpid = int(c.call("ping").get("pid") or self.proc.pid)
        except Exception:
            self.bpid = self.proc.pid
        return c

    def _connect(self):
        if self.client is not None and self.client.alive():
            return self.client
        had = self.client is not None
        c = None
        if self.proc is not None:  # our own headless instance: never switch to another Blender
            if self.proc.poll() is None:
                c = Client(port=self.port, timeout=_timeout())
                if not c.alive():
                    c = None
            if c is None:
                c = self._restart("stopped answering (crashed?)", "idle")
        else:
            if had and _port_open(self.client.port):  # a GUI Blender that is still busy: never replace it
                raise BlenderBusy(f"Blender is still busy with an earlier request (no answer within {_timeout():.0f}s). "
                                  "Wait and retry, or interrupt it in Blender.")
            c = try_connect()
            if c is not None:
                c.timeout = _timeout()
                if c.sock is not None:
                    c.sock.settimeout(c.timeout)
            elif os.environ.get("VIBEBLEND_AUTOLAUNCH", "1") != "0":
                c = self._start()
            if c is not None and had:
                self.recovery = ("The Blender this session was using is gone (closed or crashed); now connected to "
                                 f"{'a fresh headless Blender' if self.proc is not None else 'another Blender'}: re-check the scene.")
        if c is None:
            raise ConnectionError(
                "Blender not reachable. Start Blender with the VibeBlend add-on enabled (it listens on 127.0.0.1:9877), "
                "or allow auto-launch (unset VIBEBLEND_AUTOLAUNCH=0, set VIBEBLEND_BLENDER=/path/to/blender).")
        self.client = c
        return c

    def _restart(self, what, cmd):
        """Kill our headless Blender, start a fresh one and restore the last snapshot. Returns the client,
        or a result dict describing what happened when called for a failed call."""
        pid, port = getattr(self, "bpid", None) or self.proc.pid, self.port
        tail = _log_tail(port)
        info = None
        try:
            with open(os.path.join(_ckpt_dir(), f"_safe_{pid}.json"), encoding="utf-8") as f:
                info = json.load(f)
            for f in (info["path"], info["path"] + ".fake"):  # keep the new instance's stale-file sweep away
                if os.path.exists(f):
                    os.utime(f)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            if os.name != "nt":
                import signal
                os.killpg(self.proc.pid, signal.SIGKILL)  # started in its own session: kills wrappers' children too
            else:
                self.proc.kill()
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        try:
            self.proc.wait(timeout=10)
        except Exception:
            pass
        self.client, self.proc = None, None
        c = self._start()
        restored = ""
        if info and os.path.exists(info.get("path", "")):
            try:
                r = c.call("recover", path=info["path"], label=info.get("label", "the last snapshot"))
                if r.get("ok", True) and r.get("text", "").startswith("restored"):
                    restored = info.get("label", "the last snapshot")
            except Exception as e:  # noqa: BLE001
                _log(f"recover failed: {e}")
        if restored or not info:  # keep the only copy if restoring failed
            for f in glob.glob(os.path.join(_ckpt_dir(), f"_undo_{pid}_*")) + [os.path.join(_ckpt_dir(), f"_safe_{pid}.json")]:
                try:
                    os.remove(f)
                except OSError:
                    pass
        self.client = c
        when = "between calls" if cmd == "idle" else f"during '{cmd}'"
        self.recovery = (f"Blender {what} {when}" + (f" ({tail})" if tail and "crash" in what else "")
                         + ". Restarted headless Blender; " + (f"scene restored to {restored}." if restored else
                         "the scene could not be restored (no snapshot; big scenes: use checkpoint save).")
                         + " Undo history was reset; named checkpoints are kept."
                         + ("" if cmd == "idle" else " Do not repeat the same code unchanged."))
        _log(self.recovery)
        return c

    def call(self, cmd, **args):
        with self.lock:
            self.recovery = None
            try:
                c = self._connect()
            except BlenderBusy as e:
                return {"ok": False, "text": str(e)}
            try:
                res = c.call(cmd, **args)
            except (socket.timeout, TimeoutError, ConnectionError, OSError) as e:
                hung = isinstance(e, (socket.timeout, TimeoutError))
                if self.proc is None:  # GUI Blender we did not start: never kill it
                    if hung:
                        return {"ok": False, "text": f"Blender did not answer within {c.timeout:.0f}s (endless loop or long "
                                                     "render?). It may still be busy: wait, or interrupt it in Blender."}
                    raise
                what = f"did not answer within {c.timeout:.0f}s (endless loop?)" if hung else "crashed"
                self._restart(what, cmd)
                return {"ok": False, "text": self.recovery}
            if self.recovery:
                res["text"] = self.recovery + "\n" + res.get("text", "")
            if not self.announced:
                self.announced = True
                try:
                    info = c.call("ping")["text"]
                    res["text"] = f"[{info}]{version_note(info)}\n" + res.get("text", "")
                except Exception:
                    pass
            return res


BRIDGE = Bridge()


def version_note(ping_text):
    """'' when the add-on that answered ping is this package's version, else a line telling how to update it (an
    add-on installed into Blender's GUI stays at its old version when the package is updated)."""
    m = re.match(r"VibeBlend (\S+)", ping_text or "")
    if not m or m.group(1) == __version__:
        return ""
    return (f"\nadd-on {m.group(1)} in this Blender, bridge {__version__}: newer commands may be missing. "
            "Update: `vibeblend install-addon`, then restart Blender.")


def handle(msg):
    """Handle one JSON-RPC message (None for notifications)."""
    return SPEC.handle_rpc(msg, lambda cmd, args: BRIDGE.call(cmd, **args))


def serve(stdin=None, stdout=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}) + "\n")
            stdout.flush()
            continue
        msgs = msg if isinstance(msg, list) else [msg]
        out = [r for r in (handle(m) for m in msgs) if r is not None]
        if not out:
            continue
        payload = out if isinstance(msg, list) else out[0]
        stdout.write(json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n")
        stdout.flush()


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        serve()
    except KeyboardInterrupt:
        pass
    finally:
        if BRIDGE.proc is not None:
            try:
                BRIDGE.client.call("quit")
            except Exception:
                BRIDGE.proc.terminate()


if __name__ == "__main__":
    main()
