"""Find Blender and start it headless with the VibeBlend server (no add-on install needed)."""
import glob
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

ADDON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blender_addon")
HEADLESS = os.path.join(ADDON_DIR, "headless.py")
CACHE_DIR = os.path.join(os.path.expanduser("~"), ".cache", "vibeblend")


def _ver_key(path):
    """(major, minor) of the Blender at path: its version folder ('4.5' next to the executable, or in
    Contents/Resources of a macOS bundle; a Steam install has no version in its path), else the last 'M.m' in it."""
    d = os.path.dirname(path)
    for base in (d, os.path.join(os.path.dirname(d), "Resources")):
        try:
            vers = [tuple(int(x) for x in n.split(".")) for n in os.listdir(base) if re.fullmatch(r"\d+\.\d+", n)]
        except OSError:
            continue
        if vers:
            return max(vers)
    nums = re.findall(r"(\d+)\.(\d+)", path)
    return tuple(int(x) for x in nums[-1]) if nums else (0, 0)


def _exe_in(p):
    """The Blender executable p names: p itself, or the one inside a folder or a macOS .app bundle (a path copied
    with Explorer's 'Copy as path' keeps its quotes)."""
    p = p.strip().strip('"')
    if os.path.isdir(p):
        for sub in ("blender.exe", "blender", os.path.join("Contents", "MacOS", "Blender")):
            if os.path.isfile(os.path.join(p, sub)):
                return os.path.join(p, sub)
        return None
    return p if os.path.exists(p) else None


def find_blender():
    """Path to a Blender executable, or None. Honours $VIBEBLEND_BLENDER / $BLENDER_PATH."""
    for env in ("VIBEBLEND_BLENDER", "BLENDER_PATH", "BLENDER"):
        p = os.environ.get(env)
        p = _exe_in(p) if p else None
        if p:
            return p
    cands = []
    sysname = platform.system()
    if sysname == "Darwin":
        cands += glob.glob("/Applications/Blender*.app/Contents/MacOS/Blender")
        cands += glob.glob(os.path.expanduser("~/Applications/Blender*.app/Contents/MacOS/Blender"))
        for lib in steam_libraries([os.path.expanduser("~/Library/Application Support/Steam")]):
            cands += glob.glob(os.path.join(lib, "steamapps", "common", "Blender", "Blender.app", "Contents", "MacOS",
                                            "Blender"))
    elif sysname == "Windows":
        reg = _registry_blend_exe()
        if reg and os.path.exists(reg):
            return reg
        cands += _windows_candidates()
    else:
        cands += glob.glob(os.path.expanduser("~/blender*/blender")) + glob.glob(os.path.expanduser("~/Downloads/blender*/blender"))
        cands += glob.glob("/opt/blender*/blender")
        for lib in steam_libraries([os.path.expanduser("~/.local/share/Steam")]):
            cands += glob.glob(os.path.join(lib, "steamapps", "common", "Blender", "blender"))
        cands += ["/snap/bin/blender"]
    cands = [c for c in cands if os.path.exists(c)]
    if cands:
        return sorted(cands, key=_ver_key)[-1]
    w = shutil.which("blender")
    return w


def _registry_blend_exe():
    """Blender registered for .blend files (Blender's 'Register' / installer), or None."""
    try:
        import winreg
    except ImportError:
        return None
    for root, key in ((winreg.HKEY_CURRENT_USER, r"Software\Classes\blendfile\shell\open\command"),
                      (winreg.HKEY_CLASSES_ROOT, r"blendfile\shell\open\command")):
        try:
            with winreg.OpenKey(root, key) as k:
                cmd = winreg.QueryValue(k, None)
        except OSError:
            continue
        m = re.match(r'\s*"([^"]+)"', cmd) or re.match(r"\s*(\S+)", cmd)
        if m:
            exe = m.group(1)
            if os.path.basename(exe).lower() == "blender-launcher.exe":
                exe = os.path.join(os.path.dirname(exe), "blender.exe")
            return exe
    return None


_VDF_PATH = re.compile(r'"(?:path|\d+)"\s+"((?:[^"\\]|\\.)+)"')


def steam_libraries(roots):
    """Steam library folders: each root (a Steam install) and the libraries its libraryfolders.vdf lists (other
    drives the user added in Steam; old and new vdf format), without duplicates."""
    out = []
    for r in roots:
        if not r:
            continue
        out.append(r)
        for vdf in (os.path.join(r, "steamapps", "libraryfolders.vdf"), os.path.join(r, "config", "libraryfolders.vdf")):
            try:
                with open(vdf, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            for v in _VDF_PATH.findall(text):
                v = v.replace("\\\\", "\\")
                if any(c in v for c in ":/\\"):  # a path, not an app id or a size
                    out.append(v)
    seen, uniq = set(), []
    for d in out:
        k = os.path.normcase(d.rstrip("\\/"))
        if k not in seen:
            seen.add(k)
            uniq.append(d)
    return uniq


def _steam_roots():
    """Steam installs on Windows: the registry's SteamPath / InstallPath, then the default folders."""
    roots = []
    try:
        import winreg
    except ImportError:
        winreg = None
    if winreg is not None:
        for hive, key, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                               (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    roots.append(str(winreg.QueryValueEx(k, val)[0]).replace("/", "\\"))
            except OSError:
                pass
    for env in ("ProgramFiles(x86)", "ProgramFiles"):
        if os.environ.get(env):
            roots.append(os.environ[env].rstrip("\\") + "\\Steam")
    return roots


def local_drives():
    """Roots of the local fixed and removable Windows drives (C:\\ ...) from GetLogicalDrives/GetDriveTypeW, which
    touch no disk: a network drive is skipped (a disconnected one blocks a path lookup for half a minute), so are
    optical drives (an empty one can raise a "no disk" prompt)."""
    import ctypes
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
        mask = int(k.GetLogicalDrives())
    except (AttributeError, OSError):
        return [f"{d}:\\" for d in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{d}:\\")]
    return [f"{d}:\\" for i, d in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
            if d not in "AB" and mask >> i & 1 and k.GetDriveTypeW(f"{d}:\\") in (2, 3)]  # REMOVABLE, FIXED


def _windows_candidates():
    """blender.exe in the usual install places on every drive (zip builds unpacked to X:\\Blender*, Steam)."""
    cands = []
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
        if root:
            cands += glob.glob(os.path.join(root, "Blender Foundation", "Blender*", "blender.exe"))
    cands += glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Blender Foundation\Blender*\blender.exe"))
    for drive in local_drives():
        for pat in (r"Blender*\blender.exe", r"Blender*\*\blender.exe",
                    r"Program Files\Blender Foundation\Blender*\blender.exe",
                    r"Program Files (x86)\Steam\steamapps\common\Blender\blender.exe",
                    r"SteamLibrary\steamapps\common\Blender\blender.exe"):
            cands += glob.glob(drive + pat)
    for lib in steam_libraries(_steam_roots()):  # libraries on any drive and folder (libraryfolders.vdf)
        cands += glob.glob(lib.rstrip("\\/") + r"\steamapps\common\Blender\blender.exe")
    seen, out = set(), []
    for c in cands:
        k = os.path.normcase(c)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def find_bpy_python():
    """A Python interpreter with the `bpy` module (pip install bpy) - alternative to a Blender binary."""
    p = os.environ.get("VIBEBLEND_PYTHON")
    if p and os.path.exists(p):
        return p
    return None


def _gpu_ok(cmd_prefix, key, is_python=False):
    """Probe once whether Workbench/EEVEE can render (GPU/EGL available). Cached."""
    if os.environ.get("VIBEBLEND_NO_GPU"):
        return os.environ["VIBEBLEND_NO_GPU"] != "1"
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, "gpu_probe.json")
    data = {}
    try:
        with open(cache) as f:
            data = json.load(f)
    except Exception:
        pass
    if key in data:
        return data[key]
    out = os.path.join(tempfile.gettempdir(), "vibeblend_probe.png")
    code = ("import bpy;s=bpy.context.scene;s.render.engine='BLENDER_WORKBENCH';s.render.resolution_x=32;"
            "s.render.resolution_y=32;s.render.filepath=%r;bpy.ops.render.render(write_still=True)" % out)
    try:
        if os.path.exists(out):
            os.remove(out)
        if is_python:
            r = subprocess.run(cmd_prefix + ["-c", code], capture_output=True, timeout=120)
        else:
            r = subprocess.run(cmd_prefix + ["-b", "--factory-startup", "--python-expr", code], capture_output=True, timeout=120)
        ok = r.returncode == 0 and os.path.exists(out)
    except Exception:
        ok = False
    data[key] = ok
    with open(cache, "w") as f:
        json.dump(data, f)
    return ok


def start_headless(port=9878, blend_file=None, wait=90, log=None):
    """Spawn headless Blender serving VibeBlend on port. Returns Popen. Raises if Blender is not found."""
    # explicit env wins: VIBEBLEND_BLENDER > VIBEBLEND_PYTHON > auto-discovered Blender
    explicit_exe = any(os.environ.get(e) for e in ("VIBEBLEND_BLENDER", "BLENDER_PATH", "BLENDER"))
    py = find_bpy_python()
    exe = find_blender() if (explicit_exe or not py) else None
    ready = os.path.join(tempfile.gettempdir(), f"vibeblend_ready_{port}")
    if os.path.exists(ready):
        os.remove(ready)
    env = dict(os.environ)
    if exe:
        key = f"{exe}:{os.path.getmtime(exe) if os.path.exists(exe) else 0}"
        if not _gpu_ok([exe], key):
            env["VIBEBLEND_NO_GPU"] = "1"
        cmd = [exe, "-b"] + ([blend_file] if blend_file else ["--factory-startup"]) + [
            "--python", HEADLESS, "--", "--port", str(port), "--ready-file", ready]
    elif py:
        key = f"{py}:bpy"
        if not _gpu_ok([py], key, is_python=True):
            env["VIBEBLEND_NO_GPU"] = "1"
        cmd = [py, HEADLESS, "--port", str(port), "--ready-file", ready] + (["--file", blend_file] if blend_file else [])
    else:
        raise FileNotFoundError(
            "Blender not found. Set VIBEBLEND_BLENDER=/path/to/blender (or VIBEBLEND_PYTHON=python-with-bpy), "
            "or start Blender with the VibeBlend add-on enabled.")
    logf = open(log or os.path.join(tempfile.gettempdir(), f"vibeblend_headless_{port}.log"), "w")
    kw = {}
    if platform.system() == "Windows":
        # own process group (Ctrl+C in the terminal stays there) and own hidden console: like the new session on
        # POSIX, the server outlives the terminal `vibeblend start` ran in, and no console window pops up
        kw["creationflags"] = 0x00000200 | 0x08000000  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, **kw)
    except BaseException:
        logf.close()
        raise
    t0 = time.time()
    while time.time() - t0 < wait:
        if os.path.exists(ready):
            return proc
        if proc.poll() is not None:
            logf.flush()
            raise RuntimeError(f"headless Blender exited ({proc.returncode}); see {logf.name}")
        time.sleep(0.1)
    proc.kill()
    raise TimeoutError(f"headless Blender did not start within {wait}s; see {logf.name}")


def blender_version(exe):
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=60).stdout
        m = re.search(r"Blender (\d+\.\d+(?:\.\d+)?)", out)
        return m.group(1) if m else None
    except Exception:
        return None


def build_addon_zip(dest=None):
    """Zip the add-on folder (extension format, manifest at zip root)."""
    import zipfile
    dest = dest or os.path.join(tempfile.gettempdir(), "vibeblend_addon.zip")
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(ADDON_DIR):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                if f.endswith((".pyc",)):
                    continue
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, ADDON_DIR))
    return dest


def install_addon(exe=None):
    """Install + enable the extension via Blender's command line (4.2+)."""
    exe = exe or find_blender()
    if not exe:
        raise FileNotFoundError("Blender not found (set VIBEBLEND_BLENDER)")
    z = build_addon_zip()
    # Blender prints UTF-8 (paths with umlauts): the default code page on Windows would garble or reject it
    r = subprocess.run([exe, "--command", "extension", "install-file", "-r", "user_default", "--enable", z],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    return r.returncode == 0, (r.stdout + r.stderr)[-2000:], z


if __name__ == "__main__":  # pragma: no cover
    print(find_blender(), file=sys.stderr)
