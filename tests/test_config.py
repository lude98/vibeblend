"""`vibeblend config` for Codex, Gemini CLI, OpenCode and Cline (no Blender needed)."""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from vibeblend import cli  # noqa: E402

SRC = os.path.join(ROOT, "src")
EXE = r"C:\Program Files\Py 3\python.exe"
URL = "http://127.0.0.1:9999/mcp"


def toml(text):
    """tomllib where available (3.11+), else the subset config_snippet writes: [table] lines, key = <JSON value>."""
    try:
        import tomllib
        return tomllib.loads(text)
    except ImportError:
        pass
    out, cur = {}, None
    for line in filter(None, (s.strip() for s in text.splitlines())):
        if line.startswith("["):
            cur = out
            for k in line.strip("[]").split("."):
                cur = cur.setdefault(k, {})
        else:
            k, v = line.split(" = ", 1)
            cur[k] = json.loads(v)
    return out


class ClientConfigs(unittest.TestCase):
    def snip(self, kind, http=False, which=None):
        with mock.patch.object(cli.shutil, "which", return_value=which), \
                mock.patch.object(sys, "executable", EXE), mock.patch.dict(os.environ, {"VIBEBLEND_PORT": "9999"}):
            return cli.config_snippet(kind, http)

    def test_src_matches_cli_layout(self):
        self.assertEqual(SRC, os.path.dirname(os.path.dirname(os.path.abspath(cli.__file__))))

    def test_codex_toml_keeps_windows_paths(self):
        self.assertEqual(toml(self.snip("codex"))["mcp_servers"]["blender"],
                         {"command": EXE, "args": ["-m", "vibeblend", "mcp"], "env": {"PYTHONPATH": SRC}})

    def test_codex_installed_has_no_env(self):
        self.assertEqual(toml(self.snip("codex", which=r"C:\Tools\vibeblend-mcp.exe"))["mcp_servers"]["blender"],
                         {"command": r"C:\Tools\vibeblend-mcp.exe", "args": []})

    def test_codex_http(self):
        self.assertEqual(toml(self.snip("codex", http=True)), {"mcp_servers": {"blender": {"url": URL}}})

    def test_gemini(self):
        self.assertEqual(json.loads(self.snip("gemini"))["mcpServers"]["blender"],
                         {"command": EXE, "args": ["-m", "vibeblend", "mcp"], "env": {"PYTHONPATH": SRC}})
        self.assertEqual(json.loads(self.snip("gemini", http=True)), {"mcpServers": {"blender": {"httpUrl": URL}}})

    def test_opencode(self):
        d = json.loads(self.snip("opencode"))
        self.assertEqual(d["$schema"], "https://opencode.ai/config.json")
        self.assertEqual(d["mcp"]["servers"]["blender"], {"type": "local", "command": [EXE, "-m", "vibeblend", "mcp"],
                                                          "environment": {"PYTHONPATH": SRC}})
        self.assertEqual(json.loads(self.snip("opencode", http=True))["mcp"]["servers"]["blender"],
                         {"type": "remote", "url": URL})

    def test_cline(self):
        self.assertEqual(json.loads(self.snip("cline"))["mcpServers"]["blender"]["command"], EXE)
        self.assertEqual(json.loads(self.snip("cline", http=True)),
                         {"mcpServers": {"blender": {"type": "streamableHttp", "url": URL}}})

    def test_cli_prints_the_file_on_stderr(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            cli.main(["config", "codex"])
        self.assertTrue(out.getvalue().startswith("[mcp_servers.blender]"))
        self.assertIn("~/.codex/config.toml", err.getvalue())
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            cli.main(["config", "json"])
        self.assertEqual(err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
