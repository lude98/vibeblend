"""vibeblend command line - the most token-efficient way for agents with a shell (Claude Code, Codex, ...).

  vibeblend py <<'EOF'            run Python in Blender (stdin, file, or -c CODE)
  vibeblend scene [filter] [-d 2] compact scene overview
  vibeblend inspect TARGET         object / material / node group / 'render' / expression
  vibeblend api QUERY              live API lookup ('Object.location', '?bevel', 'Principled')
  vibeblend view [-v persp] [-s 512] [--shading solid] [-t Obj] [-o out.jpg]   image + exposure; --text: frame check only
  vibeblend view --qa ID|#Asset    marked crop of a qa finding, or the asset's check sheet
  vibeblend ckpt save|restore|list|delete [NAME]      checkpoints;  vibeblend undo [N]
  vibeblend start [--file f.blend] [--port 9878]       headless Blender server;  vibeblend stop
  vibeblend status | doctor | install-addon | addon-zip [PATH] | config [claude|desktop|cursor|vscode|codex|gemini|opencode|cline]
  vibeblend mcp                    run the MCP server (stdio)
  vibeblend ue-import EXPORT_DIR --project P.uproject [--dest /Game/..]   import + save a game export (Unreal)
  vibeblend godot-import EXPORT_DIR --project DIR [--dest res://..]       import a game export (Godot)
"""
import argparse
import base64
import errno
import json
import os
import shlex
import shutil
import subprocess
import sys

from . import __version__
from .client import GUI_PORT, HEADLESS_PORT, Client, try_connect


def _client(autostart=True):
    c = try_connect()
    if c is None and autostart and os.environ.get("VIBEBLEND_AUTOLAUNCH", "1") != "0":
        from .launcher import start_headless
        port = int(os.environ.get("VIBEBLEND_PORT", HEADLESS_PORT))
        print(f"(starting headless Blender on :{port} ...)", file=sys.stderr)
        start_headless(port=port, blend_file=os.environ.get("VIBEBLEND_FILE"))
        c = Client(port=port)
        c.connect(timeout=10)
    if c is None:
        sys.exit("Blender not reachable: open Blender with the VibeBlend add-on, or run `vibeblend start`.")
    return c


def _utf8_stdio():
    """Write UTF-8. Windows gives a pipe or file (Claude Code's shell, `> out.txt`) the ANSI code page, cp1252, which
    cannot encode most symbols that come back from Blender ('→', '≈', '✓' printed by the code, object names):
    print() would raise UnicodeEncodeError after the code already ran. A console and Linux/macOS are UTF-8 already."""
    for s in (sys.stdout, sys.stderr):
        enc = (getattr(s, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if enc != "utf8" and hasattr(s, "reconfigure"):
            try:
                s.reconfigure(encoding="utf-8", errors="backslashreplace")
            except (ValueError, OSError):
                pass


def _decode_code(data):
    """Code from a file or stdin as bytes: UTF-8 (without the BOM PowerShell 5 and Notepad put in front, which
    Python rejects as 'invalid non-printable character'); else the locale's encoding (a file saved as ANSI).
    Newlines as text mode reads them."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        import locale
        text = data.decode(locale.getpreferredencoding(False) or "utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _out(r, code_on_err=1):
    txt = r.get("text", "")
    if txt:
        try:
            print(txt, flush=True)
        except OSError as e:  # e.g. `vibeblend scene | head` (Windows reports EINVAL for the closed pipe)
            if e.errno not in (errno.EPIPE, errno.EINVAL):
                raise
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    if not r.get("ok", True):
        sys.exit(code_on_err)


def _read_code(a):
    if a.c:
        return a.c
    if a.file and a.file != "-":
        with open(a.file, "rb") as f:
            return _decode_code(f.read())
    # bytes, not sys.stdin's text: Windows decodes a pipe with cp1252 (a heredoc's 'Größe' would arrive as 'GrÃ¶ÃŸe')
    stdin = getattr(sys.stdin, "buffer", None)
    return _decode_code(stdin.read()) if stdin is not None else sys.stdin.read()


CONFIG_WHERE = {  # stderr hint: which file a snippet goes into
    "codex": "add to ~/.codex/config.toml (per project: .codex/config.toml, trusted projects only)",
    "gemini": "merge into ~/.gemini/settings.json (per project: .gemini/settings.json)",
    "opencode": "merge into ~/.config/opencode/opencode.json (per project: opencode.json)",
    "cline": "Cline panel > MCP Servers > Configure > Configure MCP Servers "
             "(Cline CLI: ~/.cline/data/settings/cline_mcp_settings.json)",
}


def _server():
    """(command, args, env) of the stdio MCP server; env has PYTHONPATH for a source checkout, not a pip install."""
    exe = shutil.which("vibeblend-mcp")
    if exe:
        return exe, [], {}
    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {} if any(x in pkg_parent for x in ("site-packages", "dist-packages")) else {"PYTHONPATH": pkg_parent}
    return sys.executable, ["-m", "vibeblend", "mcp"], env


def _toml_config(url=None):
    # json.dumps for every value: its escapes (\\, \", \uXXXX) are valid TOML basic-string escapes
    if url:
        return f"[mcp_servers.blender]\nurl = {json.dumps(url)}"
    cmd, args, env = _server()
    text = f"[mcp_servers.blender]\ncommand = {json.dumps(cmd)}\nargs = {json.dumps(args)}"
    if env:
        text += "\n\n[mcp_servers.blender.env]\n" + "\n".join(f"{k} = {json.dumps(v)}" for k, v in env.items())
    return text


def _new_client_config(kind, http):
    url = f"http://127.0.0.1:{os.environ.get('VIBEBLEND_PORT', GUI_PORT)}/mcp"
    if kind == "codex":
        return _toml_config(url if http else None)
    cmd, args, env = _server()
    stdio = dict({"command": cmd, "args": args}, **({"env": env} if env else {}))
    if kind == "gemini":
        d = {"mcpServers": {"blender": {"httpUrl": url} if http else stdio}}
    elif kind == "cline":
        d = {"mcpServers": {"blender": {"type": "streamableHttp", "url": url} if http else stdio}}
    else:  # opencode
        local = dict({"type": "local", "command": [cmd, *args]}, **({"environment": env} if env else {}))
        d = {"$schema": "https://opencode.ai/config.json",
             "mcp": {"servers": {"blender": {"type": "remote", "url": url} if http else local}}}
    return json.dumps(d, indent=2)


def config_snippet(kind, http=False):
    """MCP client config for this installation (adds PYTHONPATH when running from a source checkout)."""
    if kind in CONFIG_WHERE:
        return _new_client_config(kind, http)
    if http:
        url = f"http://127.0.0.1:{os.environ.get('VIBEBLEND_PORT', GUI_PORT)}/mcp"
        if kind == "claude":
            return f"claude mcp add --transport http blender {url}"
        if kind == "vscode":
            return json.dumps({"servers": {"blender": {"type": "http", "url": url}}}, indent=2)
        if kind == "desktop":
            return "Claude Desktop's config file only takes stdio servers: use `vibeblend config desktop` (without --http)."
        return json.dumps({"mcpServers": {"blender": {"url": url}}}, indent=2)
    cmd, args, env = _server()
    server = {"command": cmd, "args": args}
    if env:
        server["env"] = env
    if kind == "claude":
        return _shell_line(claude_add_argv())
    if kind == "vscode":
        return json.dumps({"servers": {"blender": dict(server, type="stdio")}}, indent=2)
    return json.dumps({"mcpServers": {"blender": server}}, indent=2)


def claude_add_argv(scope=None):
    """argv for `claude mcp add` registering this installation's stdio MCP server."""
    cmd, args, env = _server()
    argv = ["claude", "mcp", "add"] + (["--scope", scope] if scope else [])
    for k, v in env.items():
        argv += ["--env", f"{k}={v}"]
    return argv + ["--transport", "stdio", "blender", "--", cmd] + args


def _shell_line(argv):
    return subprocess.list2cmdline(argv) if os.name == "nt" else " ".join(shlex.quote(a) for a in argv)


def setup(scope="user", show_only=False):
    """Register VibeBlend with Claude Code using this Python (fallback when the plugin cannot start python3)."""
    argv = claude_add_argv(scope)
    shown = _shell_line(argv)
    if show_only:
        print(shown)
        return 0
    claude = shutil.which("claude")
    if not claude:
        print("claude CLI not found on PATH; run this yourself: " + shown)
        return 1
    r = subprocess.run([claude] + argv[1:])
    print(("registered: " if r.returncode == 0 else "FAILED: ") + shown)
    return r.returncode


def doctor():
    from . import launcher
    ok = True
    print(f"vibeblend {__version__} | python {sys.version.split()[0]} | {sys.platform}")
    exe = launcher.find_blender()
    py = launcher.find_bpy_python()
    if exe:
        print(f"blender: {exe} ({launcher.blender_version(exe) or '?'})")
    elif py:
        print(f"bpy python: {py}")
    else:
        print("blender: NOT FOUND (set VIBEBLEND_BLENDER) - only an already running Blender with the add-on can be used")
        ok = False
    for p, label in ((GUI_PORT, "GUI add-on"), (HEADLESS_PORT, "headless")):
        c = Client(port=p)
        if c.alive():
            from .mcp_server import version_note
            info = c.call('ping')['text']
            print(f":{p} {label}: {info}{version_note(info)}")
        else:
            print(f":{p} {label}: not running")
    print(f"add-on zip: {launcher.build_addon_zip()}")
    return ok


def _hosts():
    """The add-on's engine host module, loaded by path (no Blender needed)."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blender_addon", "game", "engines", "hosts.py")
    spec = importlib.util.spec_from_file_location("vibeblend_engine_hosts", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _project_version(engine, project):
    """'M.m' the project was made with (Unreal EngineAssociation, Godot config/features), or None (source build,
    custom association, no features entry)."""
    import re
    if engine == "unreal":
        with open(project, encoding="utf-8") as f:
            assoc = str(json.load(f).get("EngineAssociation") or "")
        return assoc if re.fullmatch(r"\d+\.\d+", assoc) else None
    with open(os.path.join(project, "project.godot"), encoding="utf-8") as f:
        m = re.search(r"^config/features=PackedStringArray\(([^)]*)\)", f.read(), re.M)
    v = re.search(r'"(\d+\.\d+)"', m.group(1)) if m else None
    return v.group(1) if v else None


def engine_import(engine, export_dir, project, dest=None):
    """ue-import / godot-import: import every asset the export folder's manifest holds for the engine into the
    project and save it there (with the metadata check, no render). One line per asset; returns the exit code."""
    import tempfile
    import time
    cmd = "ue-import" if engine == "unreal" else "godot-import"
    project, export_dir = os.path.abspath(project), os.path.abspath(export_dir)

    def fail(msg):
        print(f"{cmd}: {msg}")
        return 1
    if engine == "unreal":
        if not (project.lower().endswith(".uproject") and os.path.isfile(project)):
            return fail(f"no project {project}")
        if dest and not dest.startswith("/Game/"):
            return fail("--dest must start with /Game/")
    else:
        if not os.path.isfile(os.path.join(project, "project.godot")):
            return fail(f"no project.godot in {project}")
        if dest and not dest.startswith("res://"):
            return fail("--dest must start with res://")
    man = os.path.join(export_dir, "manifest.json")
    if not os.path.isfile(man):
        return fail(f"no manifest.json in {export_dir}")
    with open(man, encoding="utf-8") as f:
        entries = [e for k, e in json.load(f).get("exports", {}).items() if k.startswith(engine + "/")]
    if not entries:
        return fail(f"no {engine} export in {export_dir}")
    if engine == "unreal":
        with open(project, encoding="utf-8") as f:
            plugins = {p.get("Name"): p.get("Enabled") for p in json.load(f).get("Plugins", [])}
        if not plugins.get("PythonScriptPlugin"):
            return fail(f"enable the plugin Python Editor Script Plugin (PythonScriptPlugin) in {project}")
    H = _hosts()
    eng = H.find_unreal() if engine == "unreal" else H.find_godot()
    var = f"VIBEBLEND_{'UE' if engine == 'unreal' else 'GODOT'}"
    if eng is None:
        return fail(f"{engine} not found (set {var})")
    want = _project_version(engine, project)  # assets saved by another engine version may not load in the project
    if want and want != ".".join(str(eng["version"]).split(".")[:2]):
        return fail(f"project is for {'Unreal' if engine == 'unreal' else 'Godot'} {want}, found {eng['version']} "
                    f"(set {var})")
    why = H.busy()  # an import compiles materials and shaders: not while the user plays
    if why:
        return fail(f"{why}: nothing imported, run again later")
    work = os.path.join(H.engine_home(), "imports")
    os.makedirs(work, exist_ok=True)
    code = 0
    for e in entries:
        name = e.get("asset", "?")
        out = tempfile.mkdtemp(prefix=f"{engine}-", dir=work)
        try:
            job = H.make_job(engine, export_dir, out, render=False, save=True, dest=dest,
                             asset_uid=e.get("asset_uid"), project=project)
        except ValueError as ex:
            print(f"{cmd} {name}: {ex}")
            shutil.rmtree(out, ignore_errors=True)
            code = 1
            continue
        t0 = time.time()
        rep = H.run_unreal(job, eng) if engine == "unreal" else H.run_godot(job, eng, renderers=())
        with open(job, encoding="utf-8") as f:
            where = json.load(f)["dest"]
        meta = rep.get("meta") or {}
        if rep.get("error"):
            print(f"{cmd} {name}: failed: {H.error_line(rep)}")
            code = 1
        elif meta.get("result") != "pass":
            found = meta.get("findings") or []
            print(f"{cmd} {name}: meta {meta.get('result')} -> {where}: {len(found)} findings, first: "
                  f"{found[0] if found else '-'} (report: {os.path.join(out, 'report.json')})")
            if meta.get("result") != "warn":   # warn: the findings are printed, the exit code stays 0
                code = 1
        else:
            print(f"{cmd} {name}: meta pass -> {where} ({time.time() - t0:.1f} s)")
            shutil.rmtree(out, ignore_errors=True)
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vibeblend", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("py", aliases=["exec", "run"], help="run python")
    p.add_argument("file", nargs="?")
    p.add_argument("-c")
    p.add_argument("--no-diff", action="store_true")
    p = sub.add_parser("scene")
    p.add_argument("filter", nargs="?", default="")
    p.add_argument("-d", "--detail", type=int, default=1)
    p.add_argument("-n", "--limit", type=int, default=150)
    p = sub.add_parser("inspect")
    p.add_argument("target", nargs="?", default="")
    p.add_argument("-d", "--depth", type=int, default=1)
    p = sub.add_parser("api")
    p.add_argument("query", nargs="+")
    p = sub.add_parser("view", aliases=["shot"])
    p.add_argument("-v", "--view", default="auto")
    p.add_argument("-s", "--size", type=int, default=512)
    p.add_argument("--shading", default="solid")
    p.add_argument("-t", "--target", default=None, help="frame these objects (names, globs, 'selected')")
    p.add_argument("--text", action="store_true", help="no image: camera frame analysis as text")
    p.add_argument("--qa", default=None, help="qa finding id (marked crop) or '#Asset' (check sheet)")
    p.add_argument("-o", "--out", default=None)
    p = sub.add_parser("ckpt", aliases=["checkpoint"])
    p.add_argument("action", choices=["save", "restore", "list", "delete"])
    p.add_argument("name", nargs="?", default="auto")
    p = sub.add_parser("undo")
    p.add_argument("steps", nargs="?", type=int, default=1)
    p = sub.add_parser("redo")
    p.add_argument("steps", nargs="?", type=int, default=1)
    p = sub.add_parser("start")
    p.add_argument("--file", default=None)
    p.add_argument("--port", type=int, default=HEADLESS_PORT)
    sub.add_parser("stop")
    sub.add_parser("status")
    sub.add_parser("doctor")
    sub.add_parser("install-addon")
    p = sub.add_parser("addon-zip")
    p.add_argument("path", nargs="?", default="vibeblend_addon.zip")
    p = sub.add_parser("config")
    p.add_argument("kind", nargs="?", default="claude", choices=["claude", "desktop", "cursor", "vscode", "json", *CONFIG_WHERE])
    p.add_argument("--http", action="store_true", help="connect directly to the add-on's HTTP endpoint (no bridge process)")
    p = sub.add_parser("setup", help="register the MCP server with Claude Code (claude mcp add)")
    p.add_argument("--scope", default="user", choices=["user", "local", "project"])
    p.add_argument("--print", dest="show_only", action="store_true", help="only print the command")
    p = sub.add_parser("help")
    p.add_argument("name", nargs="?")
    sub.add_parser("mcp")
    p = sub.add_parser("ue-import", help="import an export folder into an Unreal project and save the assets")
    p.add_argument("export_dir")
    p.add_argument("--project", required=True, help="the .uproject (Python Editor Script Plugin enabled)")
    p.add_argument("--dest", help="content folder (default /Game/VibeBlend/<asset>)")
    p = sub.add_parser("godot-import", help="import an export folder into a Godot project (post-import script)")
    p.add_argument("export_dir")
    p.add_argument("--project", required=True, help="the folder with project.godot")
    p.add_argument("--dest", help="resource folder (default res://vb/<asset>)")
    _utf8_stdio()
    a = ap.parse_args(argv)

    if a.cmd is None:
        ap.print_help()
        return
    if a.cmd == "mcp":
        from .mcp_server import main as mcp_main
        mcp_main()
        return
    if a.cmd == "config":
        print(config_snippet(a.kind, a.http))
        if a.kind in CONFIG_WHERE:
            print(CONFIG_WHERE[a.kind], file=sys.stderr)
        return
    if a.cmd == "setup":
        sys.exit(setup(a.scope, a.show_only))
    if a.cmd == "doctor":
        sys.exit(0 if doctor() else 1)
    if a.cmd in ("ue-import", "godot-import"):
        sys.exit(engine_import("unreal" if a.cmd == "ue-import" else "godot", a.export_dir, a.project, a.dest))
    if a.cmd == "addon-zip":
        from .launcher import build_addon_zip
        print(build_addon_zip(os.path.abspath(a.path)))
        return
    if a.cmd == "install-addon":
        from .launcher import install_addon
        ok, log, z = install_addon()
        print(log)
        print(("installed + enabled: " if ok else "FAILED - install manually: Preferences > Get Extensions > Install from Disk: ") + z)
        sys.exit(0 if ok else 1)
    if a.cmd == "start":
        from .launcher import start_headless
        c = Client(port=a.port)
        if c.alive():
            print(f"already running on :{a.port}")
            return
        start_headless(port=a.port, blend_file=a.file)
        print(f"headless Blender ready on :{a.port}")
        return
    if a.cmd == "stop":
        c = Client(port=int(os.environ.get("VIBEBLEND_PORT", HEADLESS_PORT)))
        if c.alive():
            print(c.call("quit").get("text", "bye"))
        else:
            print("not running")
        return
    if a.cmd == "status":
        c = try_connect()
        print(c.call("ping")["text"] if c else "no Blender connected")
        return

    c = _client()
    if a.cmd in ("py", "exec", "run"):
        _out(c.call("exec", code=_read_code(a), diff=not a.no_diff))
    elif a.cmd == "scene":
        _out(c.call("scene", filter=a.filter, detail=a.detail, limit=a.limit))
    elif a.cmd == "inspect":
        _out(c.call("inspect", target=a.target, depth=a.depth))
    elif a.cmd == "api":
        _out(c.call("api", query=" ".join(a.query)))
    elif a.cmd in ("view", "shot"):
        if a.qa:
            r = c.call("view", view=a.view, size=a.size, shading=a.shading, target=a.qa, mode="qa")
        else:
            r = c.call("view", view=a.view, size=a.size, shading=a.shading, target=a.target,
                       mode="text" if a.text else "image")
        if r.get("image") and a.out:
            with open(a.out, "wb") as f:
                f.write(base64.b64decode(r["image"]))
            import re
            r["text"] = re.sub(r" file:\S+", " file:" + os.path.abspath(a.out).replace("\\", "/"), r.get("text", ""), count=1)
        _out(r)
    elif a.cmd in ("ckpt", "checkpoint"):
        _out(c.call("checkpoint", action=a.action, name=a.name))
    elif a.cmd in ("undo", "redo"):
        _out(c.call(a.cmd, steps=a.steps))
    elif a.cmd == "help":
        _out(c.call("help", name=a.name))


if __name__ == "__main__":
    main()
