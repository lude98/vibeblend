"""Game-asset pipeline: assets, steps, ledger, transactions (see docs/entwurf.md)."""
import bpy
from bpy.app.handlers import persistent

from .. import guard
from . import asset, facets, ids, ledger, paint, profile, protect, raster, status, step, store, texset, txn, worker  # noqa: F401
from . import engines, filecheck, lightcheck, lightmap  # noqa: F401,E402
from . import steps  # noqa: F401,E402  (registers the pipeline steps)
from . import checks, uvchecks  # noqa: F401,E402  (register the checks without render)
from . import rigchecks  # noqa: F401,E402  (checks of jointed props)
from . import bakemaps, bakechecks, calibrate, converge, qaview, refcompare, texchecks, transfer  # noqa: F401,E402
from . import setchecks  # noqa: F401,E402  (cross-asset checks)
from . import lookchecks  # noqa: F401,E402  (realism checks, after texchecks)
from . import intakechecks  # noqa: F401,E402  (AI mesh intake checks, only for intake assets)


@persistent
def vb_game_save_pre(*args):
    ledger.on_save_pre(next((a for a in args if isinstance(a, str) and a), None))


@persistent
def vb_game_save_post(*args):
    with guard.trusted():            # moving the ledger next to a file the user code may save is our own work
        ledger.on_save_post(next((a for a in args if isinstance(a, str) and a), None))


@persistent
def vb_game_load_post(*_):
    ledger.on_load_post()
    protect.runtime.edits.clear()  # changes from before loading have unknown origin -> treated as human


@persistent
def vb_game_depsgraph(scene, depsgraph=None):
    if depsgraph is not None:
        protect.on_depsgraph(scene, depsgraph)


_HANDLERS = ((bpy.app.handlers.save_pre, vb_game_save_pre), (bpy.app.handlers.save_post, vb_game_save_post), (bpy.app.handlers.load_post, vb_game_load_post),
             (bpy.app.handlers.depsgraph_update_post, vb_game_depsgraph))


def install_handlers():
    """Idempotent (add-on reloads replace the old functions)."""
    for lst, fn in _HANDLERS:
        for f in list(lst):
            if getattr(f, "__name__", "") == fn.__name__:
                lst.remove(f)
        lst.append(fn)


def remove_handlers():
    for lst, fn in _HANDLERS:
        for f in list(lst):
            if getattr(f, "__name__", "") == fn.__name__:
                lst.remove(f)


install_handlers()
