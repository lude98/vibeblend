"""Version shims so helpers work on Blender 4.2 LTS ... 5.x."""
import bpy

V = bpy.app.version
IS5 = V >= (5, 0, 0)
# 4.2-4.5 used 'BLENDER_EEVEE_NEXT'; 5.0 renamed it back to 'BLENDER_EEVEE'.
EEVEE = "BLENDER_EEVEE_NEXT" if (4, 2, 0) <= V < (5, 0, 0) else "BLENDER_EEVEE"

ENGINE_ALIASES = {
    "EEVEE": EEVEE, "BLENDER_EEVEE": EEVEE, "BLENDER_EEVEE_NEXT": EEVEE, "EEVEE_NEXT": EEVEE,
    "CYCLES": "CYCLES", "WORKBENCH": "BLENDER_WORKBENCH", "BLENDER_WORKBENCH": "BLENDER_WORKBENCH",
    "SOLID": "BLENDER_WORKBENCH",
}


def engine_id(name):
    return ENGINE_ALIASES.get(str(name).upper(), name)


def action_fcurves(action, slot=None):
    """All F-Curves of an action, legacy (<4.4) or slotted/layered (4.4+, mandatory in 5.0)."""
    if action is None:
        return []
    if hasattr(action, "layers") and len(getattr(action, "layers", ())):
        out = []
        for layer in action.layers:
            for strip in layer.strips:
                if not hasattr(strip, "channelbags"):
                    continue
                for bag in strip.channelbags:
                    if slot is not None and getattr(bag, "slot", None) != slot:
                        continue
                    out.extend(bag.fcurves)
        return out
    if hasattr(action, "fcurves"):
        return list(action.fcurves)
    return []


def id_fcurves(idblock):
    ad = getattr(idblock, "animation_data", None)
    if not ad or not ad.action:
        return []
    return action_fcurves(ad.action, getattr(ad, "action_slot", None))


def assign_action(idb, action, slot=None):
    """Make `action` the active action of idb (4.4+: also its slot: the given one, else the action's first slot for
    this ID type, else a new one)."""
    ad = idb.animation_data or idb.animation_data_create()
    ad.action = action
    if action is None or not hasattr(ad, "action_slot"):
        return
    if slot is None:
        slot = next((s for s in action.slots if s.target_id_type == idb.id_type), None)
        if slot is None:
            slot = action.slots.new(idb.id_type, idb.name)
    ad.action_slot = slot


def has_window():
    if bpy.app.background:
        return False
    try:
        return bool(bpy.context.window_manager and bpy.context.window_manager.windows)
    except Exception:
        return False


def view3d_override():
    """kwargs for context.temp_override() targeting the biggest 3D viewport (GUI only)."""
    wm = bpy.context.window_manager
    if not wm:
        return None
    best = None
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region and (best is None or area.width * area.height > best[3]):
                    best = (win, area, region, area.width * area.height)
    if not best:
        return None
    win, area, region, _ = best
    return {"window": win, "screen": win.screen, "area": area, "region": region,
            "space_data": area.spaces.active, "scene": win.scene}


def gn_inputs(md):
    """[(interface_item, value)] for a Geometry Nodes modifier (handles 5.2+ md.properties API)."""
    out = []
    g = md.node_group
    if g is None:
        return out
    for it in g.interface.items_tree:
        if getattr(it, "item_type", "") != "SOCKET" or it.in_out != "INPUT" or it.socket_type == "NodeSocketGeometry":
            continue
        try:
            out.append((it, gn_input_get(md, it.identifier)))
        except Exception:
            pass
    return out


def gn_input_get(md, identifier):
    props = getattr(md, "properties", None)
    if props is not None:
        return getattr(props.inputs, identifier).value
    return md[identifier]


def gn_input_set(md, identifier, value):
    """Set a Geometry Nodes modifier input. 5.2+: md.properties.inputs.<id>.value; older: md[id]."""
    props = getattr(md, "properties", None)
    if props is not None:
        getattr(props.inputs, identifier).value = value
    else:
        md[identifier] = value
