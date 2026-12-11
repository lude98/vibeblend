"""VibeBlend - fast, token-efficient AI bridge for vibecoding in Blender (4.2 LTS - 5.x).

Install as extension (Blender 4.2+: Edit > Preferences > Get Extensions > Install from Disk)
or as legacy add-on zip. Starts a local server (127.0.0.1:9877) that the VibeBlend MCP
server / CLI talk to.
"""
bl_info = {
    "name": "VibeBlend",
    "author": "VibeBlend contributors",
    "version": (2, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > VibeBlend",
    "description": "Fast, token-efficient AI bridge (MCP) for vibecoding",
    "category": "Development",
}

import os

import bpy
from bpy.app.handlers import persistent

from . import guard

guard.check_env()                     # a bad VIBEBLEND_TIER stops here, before game installs its handlers

from . import server  # noqa: E402
from . import game  # noqa: E402,F401  (installs its handlers on import)


def _prefs():
    try:
        return bpy.context.preferences.addons[__package__].preferences
    except Exception:
        return None


class VIBEBLEND_Prefs(bpy.types.AddonPreferences):
    bl_idname = __package__

    port: bpy.props.IntProperty(name="Port", default=server.DEFAULT_PORT, min=1024, max=65535)
    autostart: bpy.props.BoolProperty(name="Start server automatically", default=True)
    token: bpy.props.StringProperty(name="Token (optional)", default="", subtype="PASSWORD",
                                    description="If set, clients must send this token (env VIBEBLEND_TOKEN)")
    undo_steps: bpy.props.BoolProperty(name="Undo step per AI command", default=True,
                                       description="Every AI exec becomes one Ctrl+Z step")
    tier: bpy.props.EnumProperty(
        name="Permission tier", default="files", update=lambda self, context: _prefs_update(self, context),
        items=[("read", "Read", "AI code may look but not change the scene (changes are undone)"),
               ("scene", "Scene", "AI code may change the scene, but write no files outside the managed folders"),
               ("files", "Files", "AI code may also write files (limited by the allowlist)")],
        description="What AI-written code may do (a guardrail against mistakes, not a sandbox). Env VIBEBLEND_TIER "
                    "applies while this is Files")
    allow: bpy.props.StringProperty(
        name="Allowed folders", default="*", update=lambda self, context: _prefs_update(self, context),
        description="Folders AI code may write to at tier Files, separated by the path separator; * = everywhere. "
                    "Env VIBEBLEND_ALLOW applies while this is *")

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "port")
        col.prop(self, "autostart")
        col.prop(self, "token")
        col.prop(self, "undo_steps")
        col.prop(self, "tier")
        col.prop(self, "allow")


class VIBEBLEND_OT_start(bpy.types.Operator):
    bl_idname = "vibeblend.start"
    bl_label = "Start VibeBlend Server"
    bl_description = "Start the local AI bridge server"

    def execute(self, context):
        p = _prefs()
        try:
            server.start(port=p.port if p else server.DEFAULT_PORT, token=p.token if p else "")
        except OSError as e:
            self.report({"ERROR"}, f"VibeBlend: port busy? {e}")
            return {"CANCELLED"}
        self.report({"INFO"}, "VibeBlend server running")
        return {"FINISHED"}


class VIBEBLEND_OT_stop(bpy.types.Operator):
    bl_idname = "vibeblend.stop"
    bl_label = "Stop VibeBlend Server"

    def execute(self, context):
        server.stop()
        return {"FINISHED"}


class VIBEBLEND_PT_panel(bpy.types.Panel):
    bl_label = "VibeBlend"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "VibeBlend"

    def draw(self, context):
        from . import core
        lay = self.layout
        running = server.is_running()
        p = _prefs()
        row = lay.row()
        row.label(text=("Running on :%d" % (p.port if p else server.DEFAULT_PORT)) if running else "Stopped",
                  icon="CHECKMARK" if running else "X")
        if running:
            lay.operator("vibeblend.stop", icon="PAUSE")
            s = core.STATS
            lay.label(text=f"calls {s['calls']}  errors {s['errors']}  last {s['last']}")
            if server._server:
                lay.label(text=f"clients {server._server.clients}")
        else:
            lay.operator("vibeblend.start", icon="PLAY")


_classes = (VIBEBLEND_Prefs, VIBEBLEND_OT_start, VIBEBLEND_OT_stop, VIBEBLEND_PT_panel)


_OPS = {"orig": None}


def _ops_gate(idname, kw):
    """Permission check of a file operator called by user code (never our own trusted code); returns the keywords to
    call it with. A '//' path is made absolute here: save_as_mainfile resolves it against the working folder, so the
    folder judged and the folder written must be one and the same."""
    if not guard.active():
        return kw
    guard.count_op()
    if not guard.checked(idname):                 # operators ops_check ignores are passed on untouched
        return kw
    for key in ("filepath", "directory"):
        v = kw.get(key)
        if isinstance(v, str) and v.startswith("//"):
            kw = dict(kw, **{key: bpy.path.abspath(v)})
    path = kw.get("filepath") or kw.get("directory")
    if not path:
        if idname in ("wm.save_mainfile", "wm.save_as_mainfile"):    # Blender falls back to the open file's path
            path = bpy.data.filepath
        elif idname in ("render.render", "render.opengl") and (kw.get("write_still") or kw.get("animation")):
            sc = kw.get("scene")                 # render(scene='Name') renders (and writes) that scene
            sc = bpy.data.scenes.get(sc) if isinstance(sc, str) else None
            path = (sc or bpy.context.scene).render.filepath
            if path and not path.endswith(("/", "\\")):
                path = os.path.dirname(bpy.path.abspath(path))   # animation files are <prefix>0001.png: judge the folder
    if path:
        path = bpy.path.abspath(path)             # '//x' is next to the .blend (as UNC it would read as a share)
    msg = guard.ops_check(idname, path)
    if msg:
        guard.record(msg)
        raise PermissionError(msg)
    return kw


class _GuardedOp:
    # bpy.ops.<module>.<name> with a permission check in front (Blender 5.x: operators are C callables)
    __slots__ = ("_op", "_id")

    @property
    def __doc__(self):
        return self._op.__doc__

    def __init__(self, op, idname):
        self._op, self._id = op, idname

    def __call__(self, *args, **kw):
        return self._op(*args, **_ops_gate(self._id, kw))

    def __getattr__(self, name):
        return getattr(self._op, name)

    def __repr__(self):
        return repr(self._op)


def _install_ops_patch():
    """Wrap bpy.ops so user code's file operators go through guard.ops_check. Only installed off the defaults.
    Idempotent: a wrapper left by an earlier load of this module (add-on reload) is unwrapped first."""
    ops = vars(bpy.ops)
    cls = ops.get("_BPyOpsSubModOp")               # Blender 4.2: a Python class per operator
    if cls is not None:
        orig = getattr(cls.__call__, "_vb_orig", cls.__call__)

        def __call__(self, *args, **kw):
            return orig(self, *args, **_ops_gate("%s.%s" % (self._module, self._func), kw))

        __call__._vb_orig = orig
        cls.__call__ = __call__
        _OPS["orig"] = orig
    elif "_bpy_ops_submodule__getattr__" in ops:   # Blender 5.x: the submodule getattr creates C callables
        orig = getattr(ops["_bpy_ops_submodule__getattr__"], "_vb_orig", ops["_bpy_ops_submodule__getattr__"])

        def getter(module, func):
            op = orig(module, func)
            return _GuardedOp(op, "%s.%s" % (module, func)) if not func.startswith("__") else op

        getter._vb_orig = orig
        bpy.ops._bpy_ops_submodule__getattr__ = getter
        _OPS["orig"] = orig
    else:  # pragma: no cover - unknown bpy.ops layout: refuse to run without the check
        raise RuntimeError("VibeBlend guard: cannot hook bpy.ops on this Blender")


def _remove_ops_patch():
    """Put bpy.ops back as it was (unregister)."""
    ops = vars(bpy.ops)
    cls = ops.get("_BPyOpsSubModOp")
    if cls is not None:
        orig = getattr(cls.__call__, "_vb_orig", None)
        if orig is not None:
            cls.__call__ = orig
    elif hasattr(ops.get("_bpy_ops_submodule__getattr__"), "_vb_orig"):
        bpy.ops._bpy_ops_submodule__getattr__ = ops["_bpy_ops_submodule__getattr__"]._vb_orig
    _OPS["orig"] = None


def apply_guard(tier=None, allow=None):
    """Configure the permission guard (flags/preferences first, then the environment) and hook bpy.ops when needed."""
    guard.configure(tier, allow)
    if not guard.is_default():
        _install_ops_patch()


_PREF_BUSY = []


def _prefs_update(prefs, context=None):
    """A preference changed in the window: apply it now. While user code runs the guard cannot be changed: the
    property goes back to what is in force."""
    if _PREF_BUSY:
        return
    _PREF_BUSY.append(1)
    try:
        apply_guard(prefs.tier if prefs.tier != "files" else None, prefs.allow if prefs.allow != "*" else None)
    except OSError as e:                  # PermissionError (user code running) and anything the checks hit on the disk
        print(f"VibeBlend: permission setting not applied: {e}")
        st = guard.state()
        prefs.tier = st["tier"]
        prefs.allow = st["allow"] if st["allow"] == "*" else os.pathsep.join(st["allow"])
    finally:
        _PREF_BUSY.pop()


def _apply_prefs():
    p = _prefs()
    # a preference left at its default does not override the environment
    apply_guard(p.tier if p and p.tier != "files" else None, p.allow if p and p.allow != "*" else None)


def _autostart():
    p = _prefs()
    if bpy.app.background:
        return None
    try:  # Cycles GPU backend if the user never picked one (compute_device_type 'NONE')
        from . import gpu
        gpu.setup()
    except Exception as e:
        print(f"VibeBlend: GPU setup failed: {e}")
    if p is None or p.autostart:
        try:
            server.start(port=p.port if p else server.DEFAULT_PORT, token=p.token if p else "")
            print(f"VibeBlend: server on 127.0.0.1:{server._server.port}")
        except OSError as e:
            print(f"VibeBlend: could not start server: {e}")
    return None


@persistent
def _on_load(*_):
    from . import executor
    executor.drop_stale_refs()


@persistent
def _on_undo(*_):
    from . import executor
    executor.drop_stale_refs()


def register():
    for c in _classes:
        bpy.utils.register_class(c)
    _apply_prefs()
    bpy.app.handlers.load_post.append(_on_load)
    bpy.app.handlers.undo_post.append(_on_undo)
    bpy.app.handlers.redo_post.append(_on_undo)
    bpy.app.timers.register(_autostart, first_interval=1.0)


def unregister():
    server.stop()
    for h, f in ((bpy.app.handlers.load_post, _on_load), (bpy.app.handlers.undo_post, _on_undo), (bpy.app.handlers.redo_post, _on_undo)):
        if f in h:
            h.remove(f)
    game.remove_handlers()
    _remove_ops_patch()
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
