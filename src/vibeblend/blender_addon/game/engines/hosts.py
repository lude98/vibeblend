"""Engine processes for engine_verify and the import commands: find Unreal and Godot, keep one test project per
engine version, run engine processes without disturbing the user. No bpy: the bake worker and the CLI load this
file by path.

Windows: every engine process runs on the separate desktop "vibeblend_render" (its windows never appear on the
user's desktop and cannot take the focus) inside a job object (a timeout ends the whole process tree), with below
normal priority and without a console. busy() reports a fullscreen app (game, presentation): callers then skip
renders. Paths: VIBEBLEND_UE (engine folder or UnrealEditor-Cmd), VIBEBLEND_GODOT (Godot executable),
VIBEBLEND_ENGINE_HOME (test projects; default %LOCALAPPDATA%/vibeblend/engines)."""
import contextlib
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))


def _load_texcomp():
    spec = importlib.util.spec_from_file_location("vb_texcomp", os.path.join(HERE, "..", "texcomp.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


texcomp = _load_texcomp()
SCRIPTS = os.path.join(HERE, "scripts")
DESKTOP = "vibeblend_render"
FREE_STATES = {1, 5, 6}  # QUNS: not present (locked), accepts notifications, quiet time
BUSY_NAMES = {2: "fullscreen app", 3: "fullscreen game", 4: "presentation", 7: "fullscreen app"}

UE_INI = """[/Script/Engine.RendererSettings]
r.DynamicGlobalIlluminationMethod=0
r.ReflectionMethod=0
r.AntiAliasingMethod=0
r.Shadow.Virtual.Enable=0
r.DefaultFeature.AutoExposure=False
r.DefaultFeature.Bloom=False
r.DefaultFeature.MotionBlur=False
r.DefaultFeature.LensFlare=False
r.GenerateMeshDistanceFields=False
r.VirtualTextures=True
"""

GODOT_PROJECT = """config_version=5

[application]
config/name="VibeBlend Verify"

[display]
window/size/viewport_width=64
window/size/viewport_height=64
window/size/no_focus=true
window/size/borderless=true

[rendering]
textures/vram_compression/import_etc2_astc=false
"""


def godot_project_text(etc2_astc):
    """GODOT_PROJECT with the ETC2/ASTC import switch (mobile) on or off."""
    return GODOT_PROJECT.replace("import_etc2_astc=false", "import_etc2_astc=" + ("true" if etc2_astc else "false"))


# ---------------------------------------------------------------- locations
def engine_home():
    env = os.environ.get("VIBEBLEND_ENGINE_HOME")
    if env:
        return env
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "vibeblend", "engines")


def _drives():
    if os.name != "nt":
        return ["/"]
    return local_drives()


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


def _vkey(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "0"))


def _ue_from(path):
    """{'cmd', 'version', 'root'} for an engine folder or a path to UnrealEditor-Cmd, else None."""
    if not path:
        return None
    path = os.path.abspath(path)
    if os.path.isfile(path):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(path))))
    else:
        root = path
    for sub in ("Win64/UnrealEditor-Cmd.exe", "Linux/UnrealEditor-Cmd", "Mac/UnrealEditor-Cmd"):
        cmd = os.path.join(root, "Engine", "Binaries", *sub.split("/"))
        if os.path.isfile(cmd):
            break
    else:
        return None
    try:
        with open(os.path.join(root, "Engine", "Build", "Build.version"), encoding="utf-8") as f:
            b = json.load(f)
        version = f"{b['MajorVersion']}.{b['MinorVersion']}.{b.get('PatchVersion', 0)}"
    except (OSError, ValueError, KeyError):
        return None
    return {"cmd": cmd, "version": version, "root": root}


def find_unreal():
    env = os.environ.get("VIBEBLEND_UE")
    if env:
        return _ue_from(env)
    cands = []
    for d in _drives():
        cands += glob.glob(os.path.join(d, "UE_5*"))
    for pf in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")):
        if pf:
            cands += glob.glob(os.path.join(pf, "Epic Games", "UE_5*"))
    found = [u for u in (_ue_from(c) for c in sorted(set(cands))) if u]
    return max(found, key=lambda u: _vkey(u["version"])) if found else None


def _godot_from(path):
    if not path or not os.path.isfile(path):
        return None
    d, base = os.path.split(os.path.abspath(path))
    m = re.match(r"(Godot_v(\d+(?:\.\d+)*)[^_]*_\w+?)(_console)?(\.exe)?$", base)
    exe = path
    console = None
    version = None
    if m:
        version = m.group(2)
        gui = os.path.join(d, m.group(1) + (m.group(4) or ""))
        con = os.path.join(d, m.group(1) + "_console" + (m.group(4) or ""))
        exe = gui if os.path.isfile(gui) else path
        console = con if os.path.isfile(con) else None
    if version is None:
        try:
            out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30).stdout
            version = re.match(r"(\d+(?:\.\d+)*)", out.strip()).group(1)
        except (OSError, subprocess.SubprocessError, AttributeError):
            return None
    return {"exe": exe, "console": console, "version": version}


def find_godot():
    env = os.environ.get("VIBEBLEND_GODOT")
    if env:
        return _godot_from(env)
    pats = [os.path.join(engine_home(), "godot-*", "Godot_v4*")]  # VibeBlend's own copy from an earlier run
    for d in _drives():
        pats += [os.path.join(d, "Godot*", "Godot_v4*_win64.exe"), os.path.join(d, "Godot_v4*_win64.exe")]
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles")):
        if base:
            pats.append(os.path.join(base, "Programs", "Godot*", "Godot_v4*_win64.exe"))
            pats.append(os.path.join(base, "Godot*", "Godot_v4*_win64.exe"))
    found = [g for g in (_godot_from(p) for pat in pats for p in glob.glob(pat)) if g]
    return max(found, key=lambda g: _vkey(g["version"])) if found else None


# ---------------------------------------------------------------- user state
_TEST_CHECKS = [0]


def busy(real=True):
    """Reason string when the user runs a fullscreen app (game, presentation), else None. Test hook
    VIBEBLEND_TEST_BUSY: '1' busy, 'after:N' free for the first N checks of this module, then busy. real=False
    (runs with a fake engine) reads only the hook, not the desktop: such tests pass while the user plays."""
    test = os.environ.get("VIBEBLEND_TEST_BUSY") or ""
    if test == "1":
        return "user busy (test)"
    if test.startswith("after:"):
        _TEST_CHECKS[0] += 1
        return "user busy (test)" if _TEST_CHECKS[0] > int(test[6:]) else None
    if not real or os.name != "nt":
        return None
    import ctypes
    s = ctypes.c_int()
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(s)) != 0:
            return None
    except (AttributeError, OSError):
        return None
    return None if s.value in FREE_STATES else f"user busy ({BUSY_NAMES.get(s.value, s.value)})"


def render_blocked(engine, osname=None):
    """Reason when the engine cannot render without disturbing the user, else None: Godot renders in a window,
    hidden only on a separate Windows desktop; Unreal renders in its commandlet without a window."""
    if engine == "godot" and (osname or os.name) != "nt":
        return "no hidden desktop"
    return None


def error_line(rep):
    """One line for a failed engine run: the error's last line (a traceback's exception) and the log path."""
    lines = [x.strip() for x in (rep.get("error") or "").splitlines() if x.strip()]
    last = lines[-1] if lines else "unknown error"
    return last if "log:" in last or not rep.get("log") else f"{last} (log: {rep['log']})"


# ---------------------------------------------------------------- processes
def run_hidden(cmd, timeout, env=None, cwd=None, log=None, stop=None):
    """Run cmd (list) to completion; {'rc', 'timed_out', 'stopped', 's', 'fg_changes'}. env adds variables; log
    receives stdout and stderr; stop() returning true ends the run early (cancel). Windows: separate desktop +
    job object (timeout and stop kill the process tree)."""
    if os.name == "nt":
        return _run_windows(cmd, timeout, env, cwd, log, stop)
    t0 = time.time()
    full = dict(os.environ, **(env or {}))
    out = open(log, "ab") if log else subprocess.DEVNULL
    try:
        if isinstance(cmd, str):
            import shlex
            cmd = shlex.split(cmd)
        p = subprocess.Popen(cmd, cwd=cwd, env=full, stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                             preexec_fn=lambda: os.nice(10))
        rc, timed_out, stopped = None, False, False
        while rc is None:
            try:
                rc = p.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                stopped = bool(stop and stop())
                timed_out = not stopped and time.time() - t0 > timeout
                if stopped or timed_out:
                    import signal
                    os.killpg(p.pid, signal.SIGKILL)
                    rc = p.wait()
    finally:
        if log:
            out.close()
    return {"rc": rc, "timed_out": timed_out, "stopped": stopped, "s": round(time.time() - t0, 1), "fg_changes": 0}


def _run_windows(cmd, timeout, env, cwd, log, stop=None):
    import ctypes
    import ctypes.wintypes as W
    import msvcrt
    k32, u32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32", use_last_error=True)

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR), ("lpTitle", W.LPWSTR),
                    ("dwX", W.DWORD), ("dwY", W.DWORD), ("dwXSize", W.DWORD), ("dwYSize", W.DWORD),
                    ("dwXCountChars", W.DWORD), ("dwYCountChars", W.DWORD), ("dwFillAttribute", W.DWORD),
                    ("dwFlags", W.DWORD), ("wShowWindow", W.WORD), ("cbReserved2", W.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", W.HANDLE), ("hStdOutput", W.HANDLE),
                    ("hStdError", W.HANDLE)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE), ("dwProcessId", W.DWORD),
                    ("dwThreadId", W.DWORD)]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", W.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount",
                                                   "OtherOperationCount", "ReadTransferCount",
                                                   "WriteTransferCount", "OtherTransferCount")]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    u32.CreateDesktopW.restype = W.HANDLE
    u32.CreateDesktopW.argtypes = [W.LPCWSTR, W.LPCWSTR, ctypes.c_void_p, W.DWORD, W.DWORD, ctypes.c_void_p]
    u32.CloseDesktop.argtypes = [W.HANDLE]
    u32.GetForegroundWindow.restype = W.HWND
    k32.CreateJobObjectW.restype = W.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, W.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    k32.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    k32.TerminateJobObject.argtypes = [W.HANDLE, W.UINT]
    k32.CreateProcessW.argtypes = [W.LPCWSTR, W.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, W.BOOL, W.DWORD,
                                   ctypes.c_void_p, W.LPCWSTR, ctypes.POINTER(STARTUPINFOW),
                                   ctypes.POINTER(PROCESS_INFORMATION)]
    k32.ResumeThread.argtypes = [W.HANDLE]
    k32.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    k32.WaitForSingleObject.restype = W.DWORD
    k32.GetExitCodeProcess.argtypes = [W.HANDLE, ctypes.POINTER(W.DWORD)]
    k32.TerminateProcess.argtypes = [W.HANDLE, W.UINT]
    k32.CloseHandle.argtypes = [W.HANDLE]

    desk = u32.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)  # GENERIC_ALL; opens it if it exists
    if not desk:
        raise OSError(f"CreateDesktop failed ({ctypes.get_last_error()})")
    job = k32.CreateJobObjectW(None, None)
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))  # ExtendedLimitInformation
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(si)
    si.lpDesktop = DESKTOP
    out = open(log, "ab") if log else open(os.devnull, "wb")
    h = msvcrt.get_osfhandle(out.fileno())
    os.set_handle_inheritable(h, True)
    si.dwFlags = 0x100  # STARTF_USESTDHANDLES
    si.hStdInput, si.hStdOutput, si.hStdError = None, h, h
    full = dict(os.environ, **(env or {}))
    block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in full.items()) + "\0")
    pi = PROCESS_INFORMATION()
    flags = 0x4 | 0x4000 | 0x08000000 | 0x400  # SUSPENDED, BELOW_NORMAL_PRIORITY, NO_WINDOW, UNICODE_ENVIRONMENT
    fg0 = u32.GetForegroundWindow()
    t0 = time.time()
    try:
        line = cmd if isinstance(cmd, str) else subprocess.list2cmdline(cmd)
        ok = k32.CreateProcessW(None, ctypes.create_unicode_buffer(line), None, None, True,
                                flags, block, cwd, ctypes.byref(si), ctypes.byref(pi))
        if not ok:
            raise OSError(f"cannot start {line[:120]} ({ctypes.get_last_error()})")
        k32.AssignProcessToJobObject(job, pi.hProcess)
        k32.ResumeThread(pi.hThread)
        changes, timed_out, stopped = 0, False, False
        while k32.WaitForSingleObject(pi.hProcess, 100) == 0x102:  # WAIT_TIMEOUT
            if u32.GetForegroundWindow() != fg0:
                changes += 1
                fg0 = u32.GetForegroundWindow()  # count changes, not the time spent elsewhere
            stopped = bool(stop and stop())
            timed_out = not stopped and time.time() - t0 > timeout
            if stopped or timed_out:
                k32.TerminateJobObject(job, 1)
                k32.WaitForSingleObject(pi.hProcess, 10000)
                break
        code = W.DWORD()
        k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        k32.TerminateJobObject(job, 1)  # leftovers (e.g. shader compile workers) end with the run
        for hh in (pi.hProcess, pi.hThread):
            if hh:
                k32.CloseHandle(hh)
    finally:
        out.close()
        k32.CloseHandle(job)
        u32.CloseDesktop(desk)
    # foreground changes caused by this run cannot come from the hidden desktop; report them for the caller's log
    return {"rc": code.value, "timed_out": timed_out, "stopped": stopped, "s": round(time.time() - t0, 1),
            "fg_changes": changes}


# ---------------------------------------------------------------- test projects
def _write_if_changed(path, text):
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def ensure_unreal_project(ue):
    """Path of the persistent verify project for this engine version (created on first use; its DDC and shader
    cache stay between runs)."""
    mm = ".".join(ue["version"].split(".")[:2])
    d = os.path.join(engine_home(), f"ue-{mm}", "VBVerify")
    up = {"FileVersion": 3, "EngineAssociation": mm, "Category": "", "Description": "VibeBlend engine_verify",
          "Plugins": [{"Name": "PythonScriptPlugin", "Enabled": True},
                      {"Name": "EditorScriptingUtilities", "Enabled": True}]}
    _write_if_changed(os.path.join(d, "VBVerify.uproject"), json.dumps(up, indent="\t") + "\n")
    _write_if_changed(os.path.join(d, "Config", "DefaultEngine.ini"), UE_INI)
    os.makedirs(os.path.join(d, "Content"), exist_ok=True)
    return os.path.join(d, "VBVerify.uproject")


def _copy_if_changed(src, dst):
    if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(src) and \
            os.path.getmtime(dst) >= os.path.getmtime(src):
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)


def ensure_godot(godot, etc2_astc=False, write_project=True):
    """Own copy of the Godot executable (self-contained: its editor data stay in VibeBlend's folder, never in the
    user's installation) plus the verify project with the current VibeBlend scripts. etc2_astc: mobile export, the
    project also imports ETC2/ASTC textures. write_project=False leaves the shared verify project.godot alone (a job
    for a user project must not flip a verify run that holds the verify project)."""
    d = os.path.join(engine_home(), f"godot-{godot['version']}")
    exe = os.path.join(d, os.path.basename(godot["exe"]))
    _copy_if_changed(godot["exe"], exe)
    console = None
    if godot.get("console"):
        console = os.path.join(d, os.path.basename(godot["console"]))
        _copy_if_changed(godot["console"], console)
    open(os.path.join(d, "._sc_"), "a").close()
    project = os.path.join(d, "project")
    if write_project:
        _write_if_changed(os.path.join(project, "project.godot"), godot_project_text(etc2_astc))
    src = os.path.join(SCRIPTS, "godot")
    current = [f for f in sorted(os.listdir(src)) if f.endswith(".gd")] if os.path.isdir(src) else []
    for f in current:
        with open(os.path.join(src, f), encoding="utf-8") as fh:
            _write_if_changed(os.path.join(project, "vibeblend", f), fh.read())
    own = os.path.join(project, "vibeblend")
    for f in os.listdir(own) if os.path.isdir(own) else []:
        if f.endswith(".gd") and f not in current:  # scripts of an older VibeBlend version
            os.remove(os.path.join(own, f))
    return {"exe": exe, "console": console, "project": project, "version": godot["version"]}


# ---------------------------------------------------------------- jobs
class EngineMissing(Exception):
    pass


def texture_sets(asset, files, engine):
    """{texset: {"BaseColor"|"Normal"|"ORM"|"Emissive"|"Height": file}} from the export's texture names
    T_<asset>_<Map> (set 'main') and T_<asset>_<texset>_<Map>. Unreal takes the DirectX normal map as is (no further
    green flip). UDIM tiles (T_<asset>_<Map>.<1001 + k>): the file of tile 1001 (Unreal finds the others by name)."""
    maps = (("BaseColor", "BaseColor"), ("ORM", "ORM"), ("Normal_DX" if engine == "unreal" else "Normal", "Normal"),
            ("Emissive", "Emissive"), ("Height", "Height"))
    pre, sets = f"T_{asset}_", {}
    for f in sorted(files):
        stem = os.path.splitext(f)[0]
        head, _dot, num = stem.rpartition(".")
        if head and num.isdigit() and len(num) == 4:
            if num != "1001":
                continue
            stem = head
        if not stem.startswith(pre):
            continue
        rest = stem[len(pre):]
        for suffix, key in maps:
            if rest == suffix:
                sets.setdefault("main", {})[key] = f
            elif rest.endswith("_" + suffix):
                sets.setdefault(rest[:-len(suffix) - 1], {})[key] = f
            else:
                continue
            break
    return sets


def make_job(engine, export_dir, out, views=(), res=256, faults=(), render=True, save=False, dest=None,
             asset_uid=None, project=None):
    """Write <out>/job.json for one asset of the export folder (its manifest entry) and return the path."""
    with open(os.path.join(export_dir, "manifest.json"), encoding="utf-8") as f:
        man = json.load(f)
    entries = [e for k, e in man.get("exports", {}).items()
               if k.startswith(engine + "/") and (asset_uid is None or e.get("asset_uid") == asset_uid)]
    if not entries:
        raise ValueError(f"no {engine} export in {export_dir}")
    e = entries[0]
    meshes = [{"name": m["name"], "file": m["name"] + ".fbx" if m["name"] + ".fbx" in m["files"] else next(iter(m["files"])),
               "install": m["install"], "group": m.get("group"), "expect": m.get("expect", {})}
              for m in e["meshes"].values()]  # Unreal: the base FBX (the LOD files go to the LOD slots)
    sets = texture_sets(e["asset"], e.get("textures", {}), engine)
    tex = sets.get("main") or (sets[min(sets)] if sets else {})
    job = {"engine": engine, "asset": e["asset"], "asset_uid": e.get("asset_uid"), "export_dir": export_dir,
           "dest": dest or f"/Game/VibeBlend/{e['asset']}", "meshes": meshes, "textures": tex,
           "texsets": sets, "scales": e.get("texture_scales") or {}, "nanite": bool(e.get("nanite")),
           "udim": e.get("udim") or {}, "lightmap": e.get("lightmap") or {},
           "views": list(views), "res": int(res), "faults": list(faults), "render": bool(render and views),
           "save": bool(save), "out": out, "digest": (e.get("export") or {}).get("digest"), "project": project,
           "compress": texcomp.job(e.get("compress"), e.get("platform"))}
    for k in ("skeleton", "animations"):   # jointed props only: the rig and clips the scripts check
        if e.get(k):
            job[k] = e[k]
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "job.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(job, f, indent=1)
    return path


def _report(out, run, log):
    try:
        with open(os.path.join(out, "report.json"), encoding="utf-8") as f:
            rep = json.load(f)
    except (OSError, ValueError):
        why = "stopped" if run.get("stopped") else ("timeout" if run["timed_out"] else f"exit code {run['rc']}")
        rep = {"error": f"engine run ended without a report ({why}); log: {log}"}
    rep["run"] = run
    rep["log"] = log
    return rep


MASTER_REV = 2   # revision of the master materials ue_verify.py builds (2: Emissive); raise it when they change


def _master(project):
    return os.path.join(os.path.dirname(project), "Content", "VibeBlend", "M_VB_Master.uasset")


def _master_current(project):
    """The project's master material exists and has this revision (vb_master_rev.txt, written after a run with a
    renderer built or upgraded it). An older master is upgraded on the next run, which needs a renderer to compile it."""
    rev = _master_rev_file(project)
    try:
        with open(rev, encoding="utf-8") as f:
            return os.path.isfile(_master(project)) and f.read().strip() == str(MASTER_REV)
    except OSError:
        return False


def _master_rev_file(project):
    return os.path.join(os.path.dirname(project), "Content", "VibeBlend", "vb_master_rev.txt")


def unreal_prepared(ue):
    """True once the verify project holds the current master material: its first run (shaders, minutes) is done."""
    return _master_current(ensure_unreal_project(ue))


LOCK_NAME = ".vibeblend.lock"
LOCK_WAIT = 1800.0   # s a run waits for another one in the same project
LOCK_STALE = 86400.0  # s after which a lock counts as left over (its holder cannot be asked)


class ProjectBusy(Exception):
    pass


def _alive(pid):
    """Process exists? (Windows: OpenProcess + exit code; os.kill(pid, 0) would terminate it there.)"""
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return k.GetLastError() == 5  # access denied: exists
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False
    except PermissionError:
        return True
    return True


def _stale(path, holder):
    try:
        age = time.time() - os.path.getmtime(path)
    except OSError:
        return False  # gone meanwhile: try again
    if not isinstance(holder, dict) or not isinstance(holder.get("pid"), int):
        return age > 10.0  # unreadable: left over by a crash, or just being written
    if holder.get("host") == _hostname() and not _alive(holder["pid"]):
        return True
    return age > LOCK_STALE


def _hostname():
    import socket
    return socket.gethostname()


@contextlib.contextmanager
def project_lock(project_dir, wait=None, stop=None, poll=1.0):
    """One engine run per project at a time (two Blender sessions, Blender and the CLI): an exclusive file
    <project>/.vibeblend.lock with the holder's pid and host. A lock whose process is gone on this host, or older than
    LOCK_STALE, is taken over. Waits up to wait s (LOCK_WAIT), then raises ProjectBusy; stop() ends the wait."""
    path = os.path.join(project_dir, LOCK_NAME)
    os.makedirs(project_dir, exist_ok=True)
    wait = LOCK_WAIT if wait is None else wait
    t0 = time.time()
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            holder = _read_json(path)
            if _stale(path, holder):
                try:
                    os.remove(path)
                except OSError:
                    pass
                continue
            if stop is not None and stop():
                raise ProjectBusy("stopped (cancelled) while waiting for the engine project") from None
            if time.time() - t0 >= wait:
                who = f"pid {holder.get('pid')} on {holder.get('host')}" if isinstance(holder, dict) else "?"
                raise ProjectBusy(f"engine project busy: another VibeBlend run ({who}) holds {path}; it ends by "
                                  f"itself, or delete the file if that run is gone") from None
            time.sleep(poll)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "host": _hostname(), "t": time.time()}, f)
        break
    try:
        yield path
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _locked(project_dir, stop, fn):
    """fn() under the project's lock; a busy or cancelled wait gives an error report."""
    try:
        with project_lock(project_dir, stop=stop):
            return fn()
    except ProjectBusy as e:
        return {"error": str(e), "run": None, "log": None, "meta": None, "images": {}}


def run_unreal(job_path, ue=None, timeout=1800, stop=None):
    """Run the import and check script for job_path in Unreal (verify project unless job['project'])."""
    ue = ue or find_unreal()
    if ue is None:
        raise EngineMissing("unreal not found (set VIBEBLEND_UE)")
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    project = job.get("project") or ensure_unreal_project(ue)
    return _locked(os.path.dirname(project), stop, lambda: _run_unreal(job_path, job, ue, project, timeout, stop))


def _run_unreal(job_path, job, ue, project, timeout, stop):
    if not job.get("project"):
        scratch_map = os.path.join(os.path.dirname(project), "Content", "VibeBlend", "VerifyMap.umap")
        if os.path.isfile(scratch_map):
            os.remove(scratch_map)
    out = job["out"]
    for f in os.listdir(out):
        if f.endswith(".f32") or f == "report.json":
            os.remove(os.path.join(out, f))
    log = os.path.join(out, "unreal.log")
    script = os.path.join(SCRIPTS, "ue_verify.py")
    # compiling a material needs an RHI: renders, imports into a project (their instances) and the first run in a
    # project or after a master revision (the master material) start with one, a check-only run in a prepared
    # project without
    rhi = job.get("render") or job.get("save") or not _master_current(project)
    # the value of -script= must carry its own quotes: Unreal reads the raw command line
    cmd = (f'"{ue["cmd"]}" "{project}" -run=pythonscript -script="{script}" -unattended -nosplash -nop4 '
           f'-abslog="{log}" ' + ("-AllowCommandletRendering -dx12" if rhi else "-nullrhi"))
    run = run_hidden(cmd, timeout, env={"VB_JOB": job_path}, stop=stop)
    rep = _report(out, run, log)
    if rhi and not rep.get("error") and os.path.isfile(_master(project)):  # the masters are built and saved
        with open(_master_rev_file(project), "w", encoding="utf-8") as f:
            f.write(str(MASTER_REV))
    return rep


GLB_IMPORT = """[remap]

importer="scene"
type="PackedScene"

[params]

import_script/path="res://vibeblend/vb_post_import.gd"
"""


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _set_import_param(path, key, value):
    """Set key=value in the [params] section of an .import file; True when the file content changed."""
    with open(path, encoding="utf-8") as f:
        old = f.read()
    lines = old.splitlines()
    out, done, in_params = [], False, False
    for ln in lines:
        if ln.startswith("["):
            if in_params and not done:
                out.append(f"{key}={value}")
                done = True
            in_params = ln.strip() == "[params]"
        if in_params and ln.split("=", 1)[0] == key:
            ln, done = f"{key}={value}", True
        out.append(ln)
    if not done:
        out.append(f"{key}={value}")
    text = "\n".join(out) + "\n"
    if text == old.replace("\r\n", "\n"):
        return False
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return True


def _texture_params(dest, params, only=None):
    """Set the compression table (params: map -> {key: value}) in the .png.import files of dest; only: restrict to
    these file names. Returns the paths whose content changed (a file that already holds the table is left alone)."""
    changed = []
    for f in sorted(os.listdir(dest)):
        if not f.endswith(".png.import") or (only is not None and f not in only):
            continue
        table = params.get(texcomp.map_of(f))
        if not table:
            continue
        path = os.path.join(dest, f)
        if any([_set_import_param(path, k, v) for k, v in table.items()]):
            changed.append(path)
    return changed


def _drop_imported(project, imp):
    """Godot reimports a file only when its source or an imported file changed, not on edited settings: remove
    the imported files (and their .md5) that imp names."""
    with open(imp, encoding="utf-8") as f:
        text = f.read()
    for m in re.finditer(r'"res://(\.godot/imported/[^"]+)"', text):
        p = os.path.join(project, *m.group(1).split("/"))
        for q in (p, os.path.splitext(p)[0] + ".md5"):
            if os.path.isfile(q):
                os.remove(q)


def run_godot(job_path, godot=None, renderers=("forward_plus", "mobile"), timeout=600, stop=None):
    """Import the GLB into the verify project (or job['project']) with VibeBlend's post-import script, check the
    metadata headless and, when job['render'], capture per renderer on the hidden desktop."""
    godot = godot or find_godot()
    if godot is None:
        raise EngineMissing("godot not found (set VIBEBLEND_GODOT)")
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    etc2_astc = bool(not job.get("project") and (job.get("compress") or {}).get("etc2_astc"))
    project = job.get("project") or os.path.join(engine_home(), f"godot-{godot['version']}", "project")

    def work():  # inside the lock: the verify project's project.godot depends on the job (etc2_astc)
        g = ensure_godot(godot, etc2_astc=etc2_astc, write_project=not job.get("project"))
        return _run_godot(job_path, job, g, project, renderers, timeout, stop)
    return _locked(project, stop, work)


def _run_godot(job_path, job, g, project, renderers, timeout, stop):
    if job.get("project"):  # user project: the post-import and the check script go along (res://vibeblend/)
        for f in ("vb_post_import.gd", "vb_meta.gd"):
            _copy_if_changed(os.path.join(SCRIPTS, "godot", f), os.path.join(project, "vibeblend", f))
    res_dir = job["dest"] if job["dest"].startswith("res://") else f"res://vb/{job['asset']}"
    if res_dir != job["dest"]:
        job["dest"] = res_dir
        with open(job_path, "w", encoding="utf-8") as f:
            json.dump(job, f, indent=1)
    dest = os.path.join(project, *res_dir[len("res://"):].split("/"))
    if not job.get("project"):
        shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest, exist_ok=True)
    for f in sorted({m["file"] for m in job["meshes"]}):
        shutil.copyfile(os.path.join(job["export_dir"], f), os.path.join(dest, f))
        imp = os.path.join(dest, f + ".import")
        if os.path.isfile(imp):  # user project, earlier import: keep its settings, add the post-import script
            _set_import_param(imp, "import_script/path", '"res://vibeblend/vb_post_import.gd"')
        else:
            _write_if_changed(imp, GLB_IMPORT)
        if job.get("lightmap"):  # static light baking on the import; the resolution comes from vb_post_import.gd
            _set_import_param(imp, "meshes/light_baking", "1")
    existing = {f for f in os.listdir(dest) if f.endswith(".png.import")}
    out = job["out"]
    os.makedirs(out, exist_ok=True)
    for f in os.listdir(out):
        p = os.path.join(out, f)
        if f.endswith(".f32") or f in ("report.json", "meta.json") or f.startswith("render_"):
            os.remove(p)
        elif os.path.isdir(p) and f in renderers:
            shutil.rmtree(p, ignore_errors=True)
    log = os.path.join(out, "godot.log")
    env = {"VB_JOB": job_path, "VB_FAULTS": ",".join(job.get("faults", []))}
    exe = g["exe"]
    runs = []

    def run(args, extra=None):
        if runs and runs[-1].get("stopped"):  # cancelled: no further engine runs
            return runs[-1]
        r = run_hidden([exe] + args, timeout, env=dict(env, **(extra or {})), log=log, stop=stop)
        runs.append(r)
        return r
    run(["--headless", "--path", project, "--import"])
    # Texture compression per map into the fresh .png.import files; in a user project only files the first import
    # created (an existing texture keeps the user's settings).
    new = None if not job.get("project") else {f for f in os.listdir(dest) if f.endswith(".png.import")} - existing
    changed = _texture_params(dest, (job.get("compress") or {}).get("godot") or {}, only=new)
    if "flip_green" in job.get("faults", []):  # test fault: a real import setting, the normal map's green flipped
        for f in os.listdir(dest):
            if f.endswith(".png.import") and "Normal" in f:
                if _set_import_param(os.path.join(dest, f), "process/normal_map_invert_y", "true") \
                        and os.path.join(dest, f) not in changed:
                    changed.append(os.path.join(dest, f))
    if changed:
        for p in changed:
            _drop_imported(project, p)
        run(["--headless", "--path", project, "--import"])
    run(["--headless", "--path", project, "--script", "res://vibeblend/vb_meta.gd"])
    meta = _read_json(os.path.join(out, "meta.json"))
    rep = {"engine": "godot", "engine_version": (meta or {}).get("engine_version"), "renderer": list(renderers),
           "meta": (meta or {}).get("meta") or {"result": "fail", "findings": ["no metadata report"], "values": {}},
           "posed": (meta or {}).get("posed", {}), "images": {}, "error": None}
    if meta is None:
        rep["error"] = f"metadata check ended without a report; log: {log}"
    if job.get("render") and job.get("views") and meta is not None:
        for rnd in renderers:
            run(["--path", project, "--rendering-method", rnd, "--script", "res://vibeblend/vb_render.gd"],
                {"VB_RENDERER": rnd})
            r = _read_json(os.path.join(out, f"render_{rnd}.json"))
            if r is None:
                rep["error"] = f"{rnd} render ended without a report; log: {log}"
                break
            rep["images"][rnd] = r["images"]
            rep.setdefault("channels", {})[rnd] = r.get("channels") or {}
    rep["run"] = {"rc": max(r["rc"] for r in runs), "timed_out": any(r["timed_out"] for r in runs),
                  "s": round(sum(r["s"] for r in runs), 1), "fg_changes": sum(r["fg_changes"] for r in runs)}
    if runs[-1].get("stopped"):
        rep["error"] = f"stopped (cancelled); log: {log}"
    rep["log"] = log
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    return rep


if __name__ == "__main__":  # quick manual check: python hosts.py
    print(json.dumps({"unreal": find_unreal(), "godot": find_godot(), "busy": busy(), "home": engine_home()},
                     indent=1))
    sys.exit(0)
