"""Diff two rna_dump.py outputs -> compact text report of API changes (removed/added/changed).

Usage: python rna_diff.py old.json new.json [--added] > report.txt
"""
import json
import sys


def load(p):
    with open(p) as f:
        return json.load(f)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    show_added = "--added" in sys.argv
    a, b = load(args[0]), load(args[1])
    print(f"# API diff {a['version']} -> {b['version']}")
    ta, tb = a["types"], b["types"]
    rem_types = sorted(set(ta) - set(tb))
    add_types = sorted(set(tb) - set(ta))
    print(f"\n## Removed types ({len(rem_types)})")
    print(" ".join(rem_types))
    if show_added:
        print(f"\n## Added types ({len(add_types)})")
        print(" ".join(add_types))
    print("\n## Changed members (- removed, + added, ~ changed)")
    for name in sorted(set(ta) & set(tb)):
        sa, sb = ta[name], tb[name]
        if "err" in sa or "err" in sb:
            continue
        lines = []
        pa, pb = sa["props"], sb["props"]
        # skip props inherited from base: only report if base struct itself doesn't report
        base = sb.get("base")
        basep = tb.get(base, {}).get("props", {}) if base else {}
        basepa = ta.get(sa.get("base"), {}).get("props", {}) if sa.get("base") else {}
        for p in sorted(set(pa) - set(pb)):
            if p in basepa:
                continue
            lines.append(f"-{p}")
        if show_added:
            for p in sorted(set(pb) - set(pa)):
                if p in basep:
                    continue
                lines.append(f"+{p}")
        for p in sorted(set(pa) & set(pb)):
            if p in basep and p in basepa:
                continue
            x, y = pa[p], pb[p]
            if x.get("t") != y.get("t"):
                lines.append(f"~{p} type {x.get('t')}->{y.get('t')}")
            elif x.get("t") == "ENUM":
                ia, ib = set(x.get("items", [])), set(y.get("items", []))
                r = sorted(ia - ib)
                ad = sorted(ib - ia)
                if r or (ad and show_added):
                    s = f"~{p} enum"
                    if r:
                        s += " -" + ",".join(r)
                    if ad and show_added:
                        s += " +" + ",".join(ad)
                    lines.append(s)
            elif x.get("ft") != y.get("ft"):
                lines.append(f"~{p} ft {x.get('ft')}->{y.get('ft')}")
        fa, fb = sa["funcs"], sb["funcs"]
        for f in sorted(set(fa) - set(fb)):
            lines.append(f"-{f}()")
        if show_added:
            for f in sorted(set(fb) - set(fa)):
                lines.append(f"+{f}({','.join(fb[f])})")
        for f in sorted(set(fa) & set(fb)):
            if fa[f] != fb[f]:
                lines.append(f"~{f}({','.join(fa[f])}) -> ({','.join(fb[f])})")
        if lines:
            print(f"{name}: " + " | ".join(lines))
    oa, ob = a["ops"], b["ops"]
    print(f"\n## Removed operators")
    print(" ".join(sorted(set(oa) - set(ob))))
    if show_added:
        print(f"\n## Added operators")
        print(" ".join(sorted(set(ob) - set(oa))))
    print("\n## Changed operator params")
    for op in sorted(set(oa) & set(ob)):
        ra = sorted(set(oa[op]) - set(ob[op]))
        ad = sorted(set(ob[op]) - set(oa[op]))
        enum_ch = []
        for p in set(oa[op]) & set(ob[op]):
            if oa[op][p].get("t") == "ENUM" == ob[op][p].get("t"):
                r = sorted(set(oa[op][p].get("items", [])) - set(ob[op][p].get("items", [])))
                if r:
                    enum_ch.append(f"{p}:-{','.join(r)}")
        if ra or (ad and show_added) or enum_ch:
            s = f"{op}:"
            if ra:
                s += " -" + ",".join(ra)
            if ad and show_added:
                s += " +" + ",".join(ad)
            if enum_ch:
                s += " ~" + ";".join(enum_ch)
            print(s)
    na, nb = a["nodes"], b["nodes"]
    print("\n## Removed node types")
    print(" ".join(sorted(set(na) - set(nb))))
    print("\n## Node socket changes (inputs/outputs by name)")
    for n in sorted(set(na) & set(nb)):
        for tree in sorted(set(na[n]) & set(nb[n])):
            for io in ("in", "out"):
                xa = [s[0] for s in na[n][tree][io]]
                xb = [s[0] for s in nb[n][tree][io]]
                r = [s for s in dict.fromkeys(xa) if s not in xb]
                ad = [s for s in dict.fromkeys(xb) if s not in xa]
                if r or (ad and show_added):
                    print(f"{n}[{tree[:-8]}].{io}: -{r} +{ad}")
            break


if __name__ == "__main__":
    main()
