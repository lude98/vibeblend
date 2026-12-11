"""Khronos glTF Validator as a QA check: find it (VIBEBLEND_GLTF_VALIDATOR or gltf_validator in PATH), run it on a GLB
without a window and at low priority, and reduce its JSON report to counts and the first messages. Never downloaded,
never installed. Standard library only (no bpy): tests load this file by path."""
import json
import os
import shutil
import subprocess
import tempfile

ENV = "VIBEBLEND_GLTF_VALIDATOR"
TIMEOUT_S = 60.0
MAX_MESSAGES = 20
_CACHE = {}  # (exe, exe mtime, path, key) -> result: a second vb.qa on the same published file does not start it again


def find_validator():
    """(path, problem): the configured validator, a problem text when the variable points nowhere, or the PATH one;
    (None, None) when none is installed."""
    value = os.environ.get(ENV)
    if value:
        if os.path.isfile(value):
            return value, None
        return None, f"{ENV}: no file {value}"
    return shutil.which("gltf_validator"), None


def _first_line(text):
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:120]
    return ""


def _run(path, exe, timeout):
    args = [exe, path, "-o"]
    if os.name == "nt":
        kw = {"creationflags": 0x08000000 | 0x00004000}  # CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS
    else:
        kw = {"preexec_fn": lambda: os.nice(10)}
    return subprocess.run(args, capture_output=True, timeout=timeout, **kw)


def _text(b):
    return (b or b"").decode("utf-8", "replace")


def validate(path, exe, key=None, timeout=TIMEOUT_S, report_dir=None):
    """Run the validator on a GLB. Returns {'errors', 'warnings', 'version', 'messages', 'report'} (a non-zero exit
    with a JSON report is a result: the validator exits non-zero whenever it finds an error) or {'failed': reason}.
    key (e.g. the file hash) caches a successful result."""
    ck = None
    if key is not None:
        try:
            ck = (exe, os.path.getmtime(exe), path, key)
        except OSError:
            ck = None
        if ck in _CACHE:
            return _CACHE[ck]
    try:
        p = _run(path, exe, timeout)
    except subprocess.TimeoutExpired:
        return {"failed": f"timed out after {timeout:g} s"}
    except OSError as e:
        return {"failed": f"cannot start: {e}"}
    out, err = _text(p.stdout), _text(p.stderr)
    try:
        rep = json.loads(out)
    except ValueError:
        return {"failed": f"exit {p.returncode}: {_first_line(err) or _first_line(out)}"}
    issues = rep.get("issues") if isinstance(rep, dict) else None
    if not isinstance(issues, dict):
        return {"failed": "no issues in the report"}
    msgs = [m for m in issues.get("messages") or [] if isinstance(m, dict) and m.get("severity") in (0, 1)]
    msgs.sort(key=lambda m: m["severity"])
    keep = [{"severity": m["severity"], "code": m.get("code", ""),
             "pointer": m.get("pointer") or f"byte {m.get('offset', 0)}", "message": m.get("message", "")}
            for m in msgs[:MAX_MESSAGES]]
    folder = report_dir or os.path.join(tempfile.gettempdir(), "vibeblend", "gltf_validator")
    report = os.path.join(folder, os.path.basename(path) + ".report.json")
    try:
        os.makedirs(folder, exist_ok=True)
        with open(report, "w", encoding="utf-8") as f:
            f.write(out)
    except OSError as e:
        return {"failed": f"cannot write the report: {e}"}
    res = {"errors": int(issues.get("numErrors") or 0), "warnings": int(issues.get("numWarnings") or 0),
           "version": str(rep.get("validatorVersion", "")), "messages": keep, "report": report}
    if ck is not None:
        _CACHE[ck] = res
    return res
