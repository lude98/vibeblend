"""Compact, token-lean formatting helpers."""
import math

PREC = 3


def num(x, p=PREC):
    """1.0 -> '1', 0.30000001 -> '0.3', -0.0 -> '0'."""
    if isinstance(x, bool):
        return "1" if x else "0"
    if isinstance(x, int):
        return str(x)
    try:
        x = float(x)
    except (TypeError, ValueError):
        return str(x)
    if math.isnan(x) or math.isinf(x):
        return str(x)
    s = f"{x:.{p}f}".rstrip("0").rstrip(".")
    if s in ("-0", ""):
        s = "0"
    return s


def vec(v, p=PREC):
    return "(" + ",".join(num(c, p) for c in v) + ")"


def deg(v, p=1):
    return "(" + ",".join(num(math.degrees(c), p) for c in v) + ")"


def is_zero(v, eps=1e-6):
    return all(abs(c) < eps for c in v)


def is_one(v, eps=1e-6):
    return all(abs(c - 1.0) < eps for c in v)


def trunc(s, n):
    """Keep head and tail of long text; tell how much was cut."""
    if n <= 0 or len(s) <= n:
        return s
    head = int(n * 0.7)
    tail = n - head
    cut = len(s) - n
    return f"{s[:head]}\n...[{cut} chars cut]...\n{s[-tail:]}"


def short_repr(v, depth=0, maxlen=400):
    """Repr that is compact for Blender/mathutils types."""
    try:
        import bpy
        import mathutils
    except ImportError:  # pragma: no cover
        return repr(v)[:maxlen]
    if v is None:
        return "None"
    if isinstance(v, float):
        return num(v, 4)
    if isinstance(v, (int, bool, str)):
        r = repr(v)
        return r if len(r) <= maxlen else r[:maxlen] + "..."
    if isinstance(v, (mathutils.Vector, mathutils.Euler, mathutils.Quaternion, mathutils.Color)):
        return type(v).__name__[0] + vec(v, 4)
    if isinstance(v, mathutils.Matrix):
        return "M[" + ";".join(vec(r, 3) for r in v) + "]"
    if isinstance(v, bpy.types.ID):
        return f"{type(v).__name__}'{v.name}'"
    if isinstance(v, bpy.types.bpy_prop_collection):
        items = list(v)
        names = [short_repr(i, depth + 1, 60) for i in items[:30]]
        more = f",+{len(items) - 30}" if len(items) > 30 else ""
        return f"[{len(items)}: " + ",".join(names) + more + "]"
    if isinstance(v, bpy.types.bpy_struct):
        nm = getattr(v, "name", None)
        if isinstance(nm, str) and nm:
            return f"{type(v).__name__}'{nm}'"
        try:
            return repr(v)[:maxlen]
        except Exception:
            return type(v).__name__
    if hasattr(v, "__len__") and type(v).__name__ == "bpy_prop_array":
        return vec(v, 4)
    if isinstance(v, (list, tuple, set)) and depth < 3:
        items = list(v)
        inner = ",".join(short_repr(i, depth + 1, 80) for i in items[:50])
        more = f",+{len(items) - 50}" if len(items) > 50 else ""
        o, c = ("[", "]") if isinstance(v, list) else (("(", ")") if isinstance(v, tuple) else ("{", "}"))
        r = o + inner + more + c
        return r if len(r) <= maxlen * 3 else r[: maxlen * 3] + "..."
    if isinstance(v, dict) and depth < 3:
        items = list(v.items())[:40]
        r = "{" + ",".join(f"{short_repr(k, depth + 1, 40)}:{short_repr(x, depth + 1, 80)}" for k, x in items) + ("" if len(v) <= 40 else f",+{len(v) - 40}") + "}"
        return r if len(r) <= maxlen * 3 else r[: maxlen * 3] + "..."
    r = repr(v)
    return r if len(r) <= maxlen else r[:maxlen] + "..."
