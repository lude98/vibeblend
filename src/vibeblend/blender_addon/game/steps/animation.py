"""animation (jointed props, 13.1): the user's actions on SKEL_<Asset> become clips.

Every action named <Asset>_<Clip> counts (or the ones named in actions=). Its F-Curves may only drive pose bones of
this rig. Each clip is sampled at its first, middle and last frame (skelcheck.sample_times): the motion
pose * rest^-1 of every bone in armature space is stored, which the exporters and engine readers are compared with.
Sampling moves the scene (frame, the armature's active action and pose): everything is put back afterwards."""
import contextlib
import re

import bpy

from ... import compat
from .. import facets, skelcheck, step
from ..engines import posed
from ..txn import TxnFailed

_CLIP_NAME = re.compile(r"^[0-9A-Za-z_-]+$")
_PATH = re.compile(r'^pose\.bones\["([^"]+)"\]\.')


def _round(flat):
    return [round(v, 5) + 0.0 for v in flat]


def chosen(a, actions):
    """The actions this step reads: names given, or every action called <Asset>_<Clip>."""
    if actions is None:
        from .. import asset as _asset
        pre = a.name + "_"
        longer = [h.name + "_" for h in _asset._registered_holders(bpy.context.scene)
                  if h.name.startswith(pre)]  # an asset Crate_Big owns Crate_Big_<Clip>, not Crate
        return [x for x in sorted(bpy.data.actions, key=lambda x: x.name) if x.name.startswith(pre)
                and len(x.name) > len(pre) and not any(x.name.startswith(n) for n in longer)]
    if isinstance(actions, str):
        actions = [actions]
    out = []
    for n in actions:
        x = bpy.data.actions.get(n)
        if x is None:
            raise TxnFailed(f"no action {n!r}")
        out.append(x)
    return out


def refusal(arm_name, rig, acts):
    """Why the actions cannot become clips (an F-Curve that is not a pose bone of this rig), else None."""
    for x in acts:
        if not _CLIP_NAME.match(x.name):
            return (f"action {x.name!r} cannot be a clip: the engines rename names with other characters than letters, "
                    f"digits, _ and -; rename it (e.g. {re.sub('[^0-9A-Za-z_-]+', '_', x.name)!r})")
        for fc in compat.action_fcurves(x):
            m = _PATH.match(fc.data_path)
            if m is None:
                return f"{x.name} animates {fc.data_path} of {arm_name}: only pose bones export"
            if m.group(1) not in rig["bones"]:
                return f"{x.name} animates bone '{m.group(1)}' that {arm_name} lacks"
    return None


def problem(a, actions):
    """refusal() for asset a before the step runs (the pipeline would stop at an edited rig first, and the user
    wants to hear about the channel); None when there is nothing to say yet."""
    from .. import ledger
    rig = (ledger.current().step(a.uid, "rig") or {}).get("data") or {}
    try:
        acts = chosen(a, actions)
    except TxnFailed as e:
        return str(e)
    return refusal(rig["armature"], rig, acts) if rig.get("armature") else None


def scene_fps(fps=None):
    sc = bpy.context.scene
    return round(float(fps) if fps else sc.render.fps / sc.render.fps_base, 4)


def pose_of(arm):
    """The armature's pose; an object outside the view layer gets none: one clear failure instead of an AttributeError."""
    if arm.pose is None:
        bpy.context.view_layer.update()
    if arm.pose is None:
        raise TxnFailed(f"{arm.name} has no pose (is its collection excluded or hidden in the view layer?)")
    return arm.pose


@contextlib.contextmanager
def keep_scene(arm):
    """Frame (with subframe), the armature's animation data (action and slot) and every pose channel as they were."""
    sc = bpy.context.scene
    pose = {pb.name: (tuple(pb.location), tuple(pb.rotation_euler), tuple(pb.rotation_quaternion), tuple(pb.scale))
            for pb in pose_of(arm).bones}
    frame, sub = sc.frame_current, sc.frame_subframe
    ad = arm.animation_data
    act, slot = (ad.action, getattr(ad, "action_slot", None)) if ad is not None else (None, None)
    try:
        yield
    finally:
        if act is not None:
            compat.assign_action(arm, act, slot)
        elif arm.animation_data is not None:
            arm.animation_data.action = None
            if ad is None:
                arm.animation_data_clear()
        sc.frame_set(frame, subframe=sub)
        for pb in arm.pose.bones:  # channels the original action does not key keep what they had
            if pb.name in pose:
                pb.location, pb.rotation_euler, pb.rotation_quaternion, pb.scale = pose[pb.name]


@step.register
class Animation(step.Step):
    name = "animation"
    version = 1
    params = {"actions": None, "loop": None, "root_motion": False, "fps": None}
    pipeline = True
    order = 88
    after = ("rig",)
    asset_kinds = ("jointed",)

    def applies(self, a):
        return a.kind in self.asset_kinds

    def input_key(self, ctx):
        try:
            acts = chosen(ctx.asset, ctx.params["actions"])
        except TxnFailed as e:
            acts = [str(e)]
        rows = [x if isinstance(x, str) else x.name + "|" + facets.action(x) for x in acts]
        return facets.combine(step.default_input_key(ctx), *rows, scene_fps(ctx.params["fps"]))

    def run(self, ctx):
        a, p = ctx.asset, ctx.params
        if p["root_motion"]:
            raise TxnFailed("root motion arrives in 13.4")
        rig = ctx.upstream("rig")["data"]
        arm = bpy.data.objects.get(rig["armature"])
        if arm is None:
            raise TxnFailed(f"animation needs {rig['armature']} (vb.rig)")
        acts = chosen(a, p["actions"])
        fps = scene_fps(p["fps"])
        prefix = a.name + "_"
        bad = refusal(arm.name, rig, acts)
        if bad:
            raise TxnFailed(bad)
        clips = {}
        if acts:
            clips = self._sample(arm, rig, acts, prefix, p["loop"], fps)
        ctx.data.update({"fps": fps, "clips": clips})
        if not clips:
            return f"no clips (actions {prefix}<Clip> on {arm.name})"
        parts = ", ".join(f"{n} {c['frames'][0]}-{c['frames'][1]}" for n, c in clips.items())
        return f"{len(clips)} clip{'s' if len(clips) != 1 else ''} ({parts}, {fps:g} fps)"

    @staticmethod
    def _sample(arm, rig, acts, prefix, loop, fps):
        clips = {}
        rest = {n: [v for row in arm.data.bones[n].matrix_local for v in row] for n in rig["bones"]}
        with keep_scene(arm), posed(arm):   # the pose shows even when the armature is switched to REST
            for x in acts:
                clip = x.name[len(prefix):] if x.name.startswith(prefix) else x.name
                lp = loop.get(clip, x.use_cyclic) if isinstance(loop, dict) else (x.use_cyclic if loop is None else bool(loop))
                frames = [int(round(x.frame_range[0])), int(round(x.frame_range[1]))]
                compat.assign_action(arm, x)
                x.use_fake_user = True
                samples = {}
                for key in skelcheck.sample_times(frames, fps):
                    f = skelcheck.frame_of(key, frames[0], fps)
                    whole = int(f // 1)
                    bpy.context.scene.frame_set(whole, subframe=f - whole)
                    ev = arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
                    if ev.pose is None:
                        raise TxnFailed(f"{arm.name} has no pose (is its collection excluded or hidden?)")
                    samples[key] = {pb.name: _round(skelcheck.motion([v for row in pb.matrix for v in row], rest[pb.name]))
                                    for pb in ev.pose.bones if pb.name in rest}
                clips[clip] = {"action": x.name, "frames": frames, "fps": fps, "loop": lp, "root_motion": False,
                               "samples": samples}
        return clips

