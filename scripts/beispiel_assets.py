"""Example assets (spec 23): the three bake ways (and a hammer built with vb.loft) from blockout to checked export
for Unreal and Godot, through vb.finalize, in a headless Blender of its own. Counts what the AI reads back
(tokens = characters / 4) against the budget of spec 20 (<= 3000 tokens per asset, images excluded).

    python scripts/beispiel_assets.py [--quick] [--out DIR] [--doc docs/beispiel-assets.md] [--only ammo_box]
                                      [--beauty docs/bilder]

Per asset: build() from examples/game_assets/<name>.py, vb.finalize until done (each call waits at most
budget_s for a job, as an AI would call it), vb.export_game(engine='godot'), then a change (one part moved
1 cm, a highlow part with its authored high) and vb.finalize again, then vb.finalize without a change (1 line).
--quick: 256 px textures, temporary folder (the test). --beauty DIR: scripts/beauty.py renders the exported GLBs
(Cycles, two views each), the report shows them."""
import argparse
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # beauty.py

from vibeblend.client import Client  # noqa: E402
from vibeblend.launcher import start_headless  # noqa: E402

EXAMPLES = os.path.join(ROOT, "examples", "game_assets")
# the part moved 1 cm; a highlow part moves with its authored high (alone the low is 1 cm off its high: bake.miss)
ASSETS = [("ammo_box", "midpoly", "Latch"), ("toolbox", "bevelbake", "ClaspL"),
          ("gas_canister", "highlow", ("Cap", "Cap_high")), ("hammer", "midpoly, vb.loft", "Head")]
BUDGET_TOKENS = 3000
BUSY = ("waits for ", "paused before ")


def tok(s):
    return round(len(s) / 4)


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def call(c, expr):
    """Evaluate one vb call in Blender -> (its text, seconds)."""
    t0 = time.perf_counter()
    r = c.call("exec", code=f"_r = {expr}\nprint('<<' + _r + '>>')", diff=False, max_out=1_000_000)
    if not r.get("ok"):
        raise SystemExit(f"Blender: {expr}: " + r["text"][-2000:])
    return r["text"].split("<<", 1)[1].rsplit(">>", 1)[0], time.perf_counter() - t0


def until_done(c, expr, log, rounds=200):
    for _ in range(rounds):
        text, s = call(c, expr)
        log.append((expr, text, s))
        if not any(b in text.split("\n", 1)[0] for b in BUSY):
            return text
        time.sleep(1.0)
    raise SystemExit(f"{expr}: still waiting after {rounds} rounds")


def run_asset(c, name, way, move, out, res):
    src = open(os.path.join(EXAMPLES, name + ".py"), encoding="utf-8").read()
    r = c.call("exec", code=src + f"\nbuild()\nimport bpy\nbpy.ops.wm.save_as_mainfile(filepath="
                                  f"{os.path.join(out, name + '.blend')!r})\nprint('<<' + NAME + '>>')",
               diff=False, max_out=100_000)
    if not r.get("ok"):
        raise SystemExit(f"{name}: build failed: " + r["text"][-2000:])
    asset = r["text"].split("<<", 1)[1].rsplit(">>", 1)[0]
    t = f"'#{asset}'"
    if res:
        call(c, f"vb.asset({t}, res={res})")
    log = []
    t0 = time.perf_counter()
    first = until_done(c, f"vb.finalize({t})", log)
    text, s = call(c, f"vb.export_game({t}, engine='godot')")
    log.append(("vb.export_game(godot)", text, s))
    full_s = time.perf_counter() - t0
    full_tok = sum(tok(x) for _e, x, _s in log)
    calls = len(log)
    for mv in (move,) if isinstance(move, str) else move:
        call(c, f"(setattr(__import__('bpy').data.objects[{mv!r}], 'location', __import__('bpy').data.objects[{mv!r}].location + "
                "__import__('mathutils').Vector((0.01, 0, 0))) or '')")
    inc = []
    t1 = time.perf_counter()
    again = until_done(c, f"vb.finalize({t})", inc)
    inc_s = time.perf_counter() - t1
    same, same_s = call(c, f"vb.finalize({t})")
    return {"name": name, "way": way, "asset": asset, "calls": calls, "tokens": full_tok, "seconds": full_s,
            "first": first, "godot": text, "log": log, "again": again, "again_s": inc_s,
            "again_tok": sum(tok(x) for _e, x, _s in inc), "same": same, "same_s": same_s}


def report(rows, res, images=None, doc=None):
    lines = ["# Beispiel-Assets", "",
             "`python scripts/beispiel_assets.py` baut die Beispiele aus `examples/game_assets/` "
             "(je ein Bake-Weg; der Hammer ohne Vorlagemodell aus `vb.loft`) von der Grobform bis zum geprüften "
             "Export für Unreal und Godot, über "
             f"`vb.finalize` (Texturen {res or 1024} px). Tokens = Zeichen / 4 aller Tool-Ausgaben, ohne Bilder; "
             f"Ziel ≤ {BUDGET_TOKENS} je Asset (Spezifikation §20).", "",
             "| Asset | Weg | Aufrufe | Tokens | s | Teil 1 cm verschoben: s / Tokens | ohne Änderung |",
             "|---|---|---:|---:|---:|---|---|"]
    for r in rows:
        lines.append(f"| {r['asset']} | {r['way']} | {r['calls']} | {r['tokens']} | {r['seconds']:.0f} | "
                     f"{r['again_s']:.0f} / {r['again_tok']} | `{r['same']}` |")
    for r in rows:
        lines += ["", f"## {r['asset']} ({r['way']})", ""]
        img = (images or {}).get(r["asset"])
        if img:
            rel = os.path.relpath(img, os.path.dirname(os.path.abspath(doc))) if doc else img
            alt = f"{r['asset']}: vorn 3/4 und hinten 3/4, exportiertes GLB in Cycles"
            lines += [f"![{alt}]({rel.replace(os.sep, '/')})", ""]
        lines += ["```"]
        for expr, text, s in r["log"]:
            lines.append(f">>> {expr}   # {s:.1f}s")
            lines.append(text)
        lines.append("```")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--quick", action="store_true", help="256 px textures, temporary folder")
    ap.add_argument("--out", help="folder for the .blend files and exports")
    ap.add_argument("--doc", help="write the report (markdown) here")
    ap.add_argument("--only", help="one example by file name")
    ap.add_argument("--beauty", help="folder for beauty renders of the exported GLBs (scripts/beauty.py)")
    args = ap.parse_args(argv)
    out = args.out or tempfile.mkdtemp(prefix="vb_examples_")
    os.makedirs(out, exist_ok=True)
    res = 256 if args.quick else None
    port = free_port()
    proc = start_headless(port=port, wait=180)
    c = Client(port=port)
    c.connect(timeout=10)
    rows = []
    try:
        for name, way, move in ASSETS:
            if args.only and name != args.only:
                continue
            r = run_asset(c, name, way, move, out, res)
            rows.append(r)
            print(f"{r['asset']} ({way}): {r['calls']} calls, {r['tokens']} tokens, {r['seconds']:.0f}s | "
                  f"moved: {r['again_s']:.0f}s, {r['again_tok']} tokens | unchanged: {r['same']}", flush=True)
    finally:
        try:
            c.call("quit")
        except Exception:  # noqa: BLE001
            pass
        c.close()
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            proc.kill()
    images = {}
    if args.beauty and rows:
        import beauty
        glbs = [os.path.join(out, "export", "godot", r["asset"], r["asset"] + ".glb") for r in rows]
        small = ["--size", "160", "--samples", "4"] if args.quick else []
        for r, jpg in zip(rows, beauty.main(glbs + ["--out", args.beauty] + small)):
            images[r["asset"]] = jpg
    text = report(rows, res, images, args.doc)
    if args.doc:
        with open(args.doc, "w", encoding="utf-8") as f:
            f.write(text)
    print(f"out: {out}")
    over = [r["asset"] for r in rows if r["tokens"] > BUDGET_TOKENS]
    if over:
        print("over the token budget: " + ", ".join(over))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
