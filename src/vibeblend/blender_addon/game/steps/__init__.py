"""Hard-surface prop pipeline steps (registered on import)."""


def fmt_count(n):
    return str(n) if n < 1000 else f"{n / 1000:.1f}k"


from . import (animation, bake, bake_compare, clean, collision, engine_verify, export, freeze, hardsurface,  # noqa: F401,E402
               highpoly, lod, lowpoly, merge, pivot, plan, rig, skin, texture, unwrap)
