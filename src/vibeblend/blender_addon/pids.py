"""Process liveness without signals (no bpy).

os.kill(pid, 0) is the POSIX idiom, but on Windows os.kill calls TerminateProcess for any signal number that is not a
console control event: the "is it alive?" check would end the process."""
import os


def alive(pid):
    """True while process pid exists (an unknown or invalid pid: False)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        return pid <= 0xFFFFFFFF and _alive_windows(pid)  # a DWORD; ctypes would truncate a bigger number
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):  # OverflowError: no valid pid (> 2**31 - 1)
        return False
    except PermissionError:  # exists, owned by another user
        return True
    except OSError:
        return False
    return True


def _alive_windows(pid):
    import ctypes
    from ctypes import wintypes as W
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = W.HANDLE
    k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    k.GetExitCodeProcess.argtypes = [W.HANDLE, ctypes.POINTER(W.DWORD)]
    k.CloseHandle.argtypes = [W.HANDLE]
    try:
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    except (ctypes.ArgumentError, OverflowError):
        return False
    if not h:
        return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: exists (another user's / protected process)
    try:
        code = W.DWORD()
        return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        k.CloseHandle(h)
