"""Headless entry point.

  blender -b [file.blend] --python /path/to/blender_addon/headless.py -- --port 9877
  python -c "import bpy; ..."   (pip bpy: python headless.py --port 9877)

Imports the add-on package from this folder (no installation needed) and serves until
a client sends {"cmd": "quit"}.
"""
import argparse
import importlib
import os
import sys


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("VIBEBLEND_PORT", "9877")))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--token", default=os.environ.get("VIBEBLEND_TOKEN", ""))
    ap.add_argument("--ready-file", default=None)
    ap.add_argument("--file", default=None, help=".blend to open (pip bpy mode)")
    ap.add_argument("--factory", action="store_true", help="start from factory settings (empty-ish scene)")
    ap.add_argument("--tier", default=None,
                    help="permission tier for AI code: read, scene or files (default: env VIBEBLEND_TIER, else files)")
    ap.add_argument("--allow", default=None,
                    help="folders AI code may write at tier files, separated by the path separator (default: env "
                         "VIBEBLEND_ALLOW, else * = everywhere)")
    a, _ = ap.parse_known_args(argv)
    here = os.path.dirname(os.path.abspath(__file__))
    parent, pkg = os.path.split(here)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    import bpy
    if a.file:
        bpy.ops.wm.open_mainfile(filepath=a.file)
    elif a.factory:
        bpy.ops.wm.read_factory_settings(use_empty=False)
    try:
        mod = importlib.import_module(pkg)    # a bad VIBEBLEND_TIER stops the import: one clear line
    except ValueError as e:
        sys.exit("VibeBlend: " + str(e))
    server = importlib.import_module(pkg + ".server")
    try:
        mod.apply_guard(a.tier, a.allow)      # flags win over the environment
    except ValueError as e:               # a bad tier: one clear line, nothing started
        sys.exit("VibeBlend: " + str(e))
    server.serve_blocking(a.host, a.port, a.token, a.ready_file)


if __name__ == "__main__":
    main()
