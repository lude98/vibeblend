"""Run the test suite in parallel: one process per test class (each class starts its own Blender), longest first.

    python tools/run_tests.py                 # everything, -j = half the CPUs
    python tools/run_tests.py -j 3 tests.test_game_bake tests.test_game_qa.BakeCompare
    python tools/run_tests.py --failed        # only the classes that failed last time

Environment as for `python -m unittest` (VIBEBLEND_PYTHON / VIBEBLEND_BLENDER, VIBEBLEND_NO_GPU, ...). Durations of
each class are kept in .test_times.json at the repo root and order the next run, so the longest classes start first
and the wall time approaches (sum of durations) / j. Each class logs to its own file; the summary lists failures with
the tail of their log. Exit code 1 when anything failed."""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMES = os.path.join(ROOT, ".test_times.json")
RAN = re.compile(r"^Ran (\d+) tests? in ([\d.]+)s", re.M)
STATUS = re.compile(r"^(OK|FAILED)(?: \((.*)\))?\s*$", re.M)


def units(names):
    """Test classes (module.Class) under the given modules or classes (all tests/test_*.py without names); a module
    that does not import stays one unit, so its error shows."""
    if not names:
        names = sorted("tests." + f[:-3] for f in os.listdir(os.path.join(ROOT, "tests"))
                       if f.startswith("test_") and f.endswith(".py"))
    out = []
    for name in names:
        if name.count(".") >= 2:  # tests.module.Class (or .method): as given
            out.append(name)
            continue
        try:
            suite = unittest.defaultTestLoader.loadTestsFromName(name)
        except Exception:
            out.append(name)
            continue
        seen = []
        for t in _flat(suite):
            cls = type(t)
            if cls.__module__ != name:  # a loader error (_FailedTest) or an imported base class
                full = name
            else:
                full = f"{name}.{cls.__name__}"
            if full not in seen:
                seen.append(full)
        out.extend(seen or [name])
    return out


def _flat(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from _flat(t)
        else:
            yield t


def descendants(pid):
    """PIDs of all processes below pid (POSIX, via pgrep; empty elsewhere)."""
    if os.name == "nt":
        return []
    out, todo = [], [pid]
    while todo:
        try:
            kids = [int(x) for x in subprocess.run(["pgrep", "-P", str(todo.pop())], capture_output=True,
                                                   text=True).stdout.split()]
        except (OSError, ValueError):
            kids = []
        out += kids
        todo += kids
    return out


def parse(log):
    """(tests run, 'OK' | 'FAILED' | None, {failures, errors, skipped})."""
    ran = RAN.findall(log)
    st = STATUS.findall(log)
    counts = {"failures": 0, "errors": 0, "skipped": 0}
    if st:
        for part in (st[-1][1] or "").split(","):
            k, _, v = part.strip().partition("=")
            if k in counts and v.isdigit():
                counts[k] = int(v)
    return (int(ran[-1][0]) if ran else 0), (st[-1][0] if st else None), counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("names", nargs="*", help="modules or classes (default: all of tests/)")
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) // 2), help="parallel processes")
    ap.add_argument("--log", help="folder for the per-class logs (default: a new temporary folder)")
    ap.add_argument("--timeout", type=float, default=3600.0, help="seconds per class before it is stopped")
    ap.add_argument("--failed", action="store_true", help="only the classes that failed in the last run")
    args = ap.parse_args(argv)
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    try:
        with open(TIMES, encoding="utf-8") as f:
            times = json.load(f)
    except (OSError, ValueError):
        times = {}
    todo = [u for u in units(args.names) if not args.failed or times.get(u, {}).get("failed")]
    known = sorted(v["s"] for v in times.values() if "s" in v)
    guess = known[len(known) // 2] if known else 60.0
    todo.sort(key=lambda u: -times.get(u, {}).get("s", guess * 2))  # unknown ones early: they may be long
    logdir = args.log or tempfile.mkdtemp(prefix="vibeblend-tests-")
    os.makedirs(logdir, exist_ok=True)
    print(f"{len(todo)} classes, -j {args.j}, logs in {logdir}", flush=True)

    lock = threading.Lock()
    results, queue = {}, list(todo)
    t0 = time.time()

    def worker():
        while True:
            with lock:
                if not queue:
                    return
                u = queue.pop(0)
            path = os.path.join(logdir, u + ".log")
            start = time.time()
            with open(path, "w", encoding="utf-8") as f:
                p = subprocess.Popen([sys.executable, "-m", "unittest", u], cwd=ROOT, stdout=f,
                                     stderr=subprocess.STDOUT)
                try:
                    p.wait(timeout=args.timeout)
                    timed_out = False
                except subprocess.TimeoutExpired:
                    kids = descendants(p.pid)  # the class's Blender runs in its own session: kill() alone leaves it
                    p.kill()
                    for k in kids:
                        try:
                            os.kill(k, signal.SIGKILL)
                        except OSError:
                            pass
                    p.wait()
                    timed_out = True
            dur = time.time() - start
            with open(path, encoding="utf-8", errors="replace") as f:
                log = f.read()
            n, status, counts = parse(log)
            ok = status == "OK" and p.returncode == 0 and not timed_out
            with lock:
                results[u] = (ok, n, counts, dur, path, timed_out)
                done = len(results)
                tag = "ok  " if ok else ("TIME" if timed_out else "FAIL")
                skip = f", {counts['skipped']} skipped" if counts["skipped"] else ""
                print(f"[{done}/{len(todo)}] {tag} {dur:7.1f}s  {u} ({n} tests{skip})", flush=True)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, args.j))]
    for t in threads:
        t.start()
    try:
        for t in threads:
            t.join()
    except KeyboardInterrupt:
        print("interrupted: the running classes finish on their own; partial results below", flush=True)

    for u, (ok, _n, _c, dur, _p, _t) in results.items():
        times[u] = {"s": round(dur, 1), "failed": not ok}
    with open(TIMES, "w", encoding="utf-8") as f:
        json.dump(times, f, indent=1, sort_keys=True)

    wall = time.time() - t0
    ran = sum(r[1] for r in results.values())
    skipped = sum(r[2]["skipped"] for r in results.values())
    bad = [u for u, r in results.items() if not r[0]]
    total = sum(r[3] for r in results.values())
    print(f"\nRan {ran} tests in {len(results)} classes: wall {wall / 60:.1f} min, sum {total / 60:.1f} min"
          f"{f', {skipped} skipped' if skipped else ''}")
    for u in bad:
        ok, n, c, dur, path, timed_out = results[u]
        why = "timed out" if timed_out else f"{c['failures']} failures, {c['errors']} errors"
        print(f"\nFAILED {u}: {why} ({path})")
        with open(path, encoding="utf-8", errors="replace") as f:
            tail = f.read()[-1500:]
        print("    " + tail.replace("\n", "\n    "))
    missing = len(todo) - len(results)
    if bad or missing:
        print(f"FAILED ({len(bad)} classes" + (f", {missing} not run" if missing else "") + ")")
    else:
        print("OK")
    return 0 if not bad and not missing else 1


if __name__ == "__main__":
    sys.exit(main())
