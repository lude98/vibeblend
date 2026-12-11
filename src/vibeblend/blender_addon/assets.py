"""Free CC0 assets from Poly Haven (https://polyhaven.com): HDRIs, PBR textures, models.

Downloads are cached in ~/.cache/vibeblend/polyhaven (override: VIBEBLEND_CACHE) and reused. The maps of a texture
and the files of a model download in parallel; each file is checked against the size and MD5 the API lists.
API docs: https://api.polyhaven.com - assets are CC0; please credit/support Poly Haven when you can.
"""
import concurrent.futures
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request

import bpy

API = "https://api.polyhaven.com"
UA = "VibeBlend/1.0 (Blender add-on; +https://polyhaven.com/our-api)"
TYPES = {"hdri": "hdris", "hdris": "hdris", "texture": "textures", "textures": "textures",
         "model": "models", "models": "models"}


def cache_dir(*parts):
    root = os.environ.get("VIBEBLEND_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "vibeblend")
    p = os.path.join(root, "polyhaven", *parts)
    os.makedirs(p, exist_ok=True)
    return p


def _check_online():
    """Respect Blender's 'Allow Online Access' preference in the GUI (headless has no preference UI:
    downloads only happen on an explicit vb.ph_* call). VIBEBLEND_OFFLINE=1 blocks them everywhere."""
    if os.environ.get("VIBEBLEND_OFFLINE", "") not in ("", "0"):
        raise PermissionError("Poly Haven disabled by VIBEBLEND_OFFLINE")
    if not bpy.app.background and getattr(bpy.app, "online_access", True) is False:
        raise PermissionError("Blender's online access is off: Preferences > System > Network > Allow Online Access "
                              "(needed for Poly Haven downloads; cached assets still work)")


def _get(url, timeout=60):
    _check_online()
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:
        raise ConnectionError(f"Poly Haven not reachable ({type(e).__name__}: {e}) for {url}") from None


def _json(path_q, max_age=86400):
    """GET api.polyhaven.com/<path_q> as JSON, cached on disk for a day."""
    fn = os.path.join(cache_dir("api"), re.sub(r"[^\w.-]+", "_", path_q) + ".json")
    if os.path.exists(fn) and time.time() - os.path.getmtime(fn) < max_age:
        with open(fn, encoding="utf-8") as f:
            return json.load(f)
    try:
        data = json.loads(_get(f"{API}/{path_q}"))
    except (ConnectionError, PermissionError):
        if os.path.exists(fn):  # offline: a stale listing is better than nothing
            with open(fn, encoding="utf-8") as f:
                return json.load(f)
        raise
    with open(fn, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return data


def _cached(dest, size=None):
    """A complete earlier download: present, not empty, and of the listed size (a cut-off file is fetched again)."""
    return os.path.exists(dest) and os.path.getsize(dest) > 0 and (not size or os.path.getsize(dest) == size)


def _fetch(f, dest):
    """Stream the file entry f ({'url', 'size', 'md5'}) to dest via a .part file; size and MD5 are checked before
    it is moved in place. No bpy here: runs in worker threads."""
    url = f["url"]
    tmp = f"{dest}.{os.getpid()}.{id(f)}.part"
    h, n = hashlib.md5(), 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as out:
            for chunk in iter(lambda: r.read(1 << 20), b""):
                out.write(chunk)
                h.update(chunk)
                n += len(chunk)
    except Exception as e:
        _remove(tmp)
        raise ConnectionError(f"Poly Haven not reachable ({type(e).__name__}: {e}) for {url}") from None
    bad = (f"{n} bytes, listed {f['size']}" if f.get("size") and n != f["size"] else
           "MD5 differs from the listing" if f.get("md5") and h.hexdigest() != f["md5"] else None)
    if bad:
        _remove(tmp)
        raise ConnectionError(f"Poly Haven download broken ({bad}) for {url}; nothing cached, try again")
    os.replace(tmp, dest)
    return dest


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _download(f, dest):
    """One file entry to dest (cached)."""
    return _download_all([(f, dest)])[0]


def _download_all(jobs, workers=4):
    """[(file entry, dest)] -> [dest], the missing ones fetched in parallel. All fetches run to the end (what
    arrived stays cached); then the first error is raised."""
    todo = [(f, d) for f, d in jobs if not _cached(d, f.get("size"))]
    if todo:
        _check_online()  # bpy: main thread only
        for _f, d in todo:
            os.makedirs(os.path.dirname(d), exist_ok=True)
        if len(todo) == 1:
            _fetch(*todo[0])
        else:
            with concurrent.futures.ThreadPoolExecutor(min(workers, len(todo))) as ex:
                futs = [ex.submit(_fetch, f, d) for f, d in todo]
                errs = [fu.exception() for fu in futs]
            err = next((e for e in errs if e is not None), None)
            if err is not None:
                raise err
    return [d for _f, d in jobs]


def _type(t):
    try:
        return TYPES[t.lower()]
    except (KeyError, AttributeError):
        raise ValueError(f"type must be hdri|texture|model, got {t!r}") from None


def search(query="", type="hdri", limit=8, category=None):
    """Rank Poly Haven assets by match against id/name/tags/categories, then popularity.
    Returns list of (id, name, categories, score)."""
    t = _type(type)
    q = f"assets?t={t}" + (f"&c={urllib.parse.quote(category)}" if category else "")
    assets = _json(q)
    words = [w for w in re.split(r"[\s,_-]+", (query or "").lower()) if w]
    rows = []
    for aid, a in assets.items():
        hay_id = aid.lower()
        name = (a.get("name") or aid).lower()
        tags = [x.lower() for x in a.get("tags", [])]
        cats = [x.lower() for x in a.get("categories", [])]
        score = 0.0
        for w in words:
            if w == hay_id or w == name:
                score += 10
            elif w in hay_id or w in name:
                score += 5
            if w in tags:
                score += 3
            elif any(w in x for x in tags):
                score += 1.5
            if w in cats:
                score += 3
            elif any(w in x for x in cats):
                score += 1
        if words and score == 0:
            continue
        pop = a.get("download_count", 0) or 0
        rows.append((aid, a.get("name") or aid, a.get("categories", [])[:4], score + min(pop, 1e6) / 1e6))
    rows.sort(key=lambda r: -r[3])
    return rows[:limit]


def info(aid, type):
    """Asset metadata from the cached listing (name, categories, tags, dimensions in mm for textures...)."""
    return _json(f"assets?t={_type(type)}").get(aid, {})


def tile_size_m(aid):
    """Real-world (width, height) of one texture tile in metres, or None."""
    d = info(aid, "texture").get("dimensions")
    return (d[0] / 1000.0, d[1] / 1000.0) if d and d[0] and d[1] else None


def search_text(query="", type="hdri", limit=8, category=None):
    rows = search(query, type, limit, category)
    if not rows:
        return f"no Poly Haven {type} for {query!r}"
    out = []
    for aid, name, cats, _ in rows:
        size = ""
        if _type(type) == "textures":
            t = tile_size_m(aid)
            size = f"  {t[0]:.2g}x{t[1]:.2g}m" if t else ""
        out.append(f"{aid}  {name}  [{', '.join(cats)}]{size}")
    return "\n".join(out)


def _resolve(id_or_query, type):
    t = _type(type)
    assets = _json(f"assets?t={t}")
    if id_or_query in assets:
        return id_or_query
    low = {k.lower(): k for k in assets}
    if id_or_query.lower() in low:
        return low[id_or_query.lower()]
    rows = search(id_or_query, type, 1)
    if not rows:
        raise ValueError(f"no Poly Haven {type} matches {id_or_query!r}; try vb.ph_search('...', '{type}')")
    return rows[0][0]


def _files(aid):
    return _json(f"files/{aid}", max_age=7 * 86400)


def _pick_res(entry, res):
    """Closest available resolution key (e.g. '2k') <= requested, else the smallest."""
    if res in entry:
        return res

    def k(r):
        m = re.match(r"(\d+)k", r)
        return int(m.group(1)) if m else 0
    want = k(res)
    keys = sorted(entry, key=k)
    below = [r for r in keys if k(r) <= want]
    return below[-1] if below else keys[0]


def hdri_file(id_or_query, res="2k", fmt="hdr"):
    aid = _resolve(id_or_query, "hdri")
    ent = _files(aid)["hdri"]
    r = _pick_res(ent, res)
    f = ent[r].get(fmt) or ent[r].get("hdr") or ent[r].get("exr")
    dest = os.path.join(cache_dir("hdris", aid), os.path.basename(urllib.parse.urlparse(f["url"]).path))
    return aid, _download(f, dest)


_MAPS = [  # (Poly Haven key, preferred format, role)
    ("Diffuse", "jpg", "color"), ("Rough", "jpg", "rough"), ("nor_gl", "jpg", "normal"),
    ("Metal", "jpg", "metal"), ("Displacement", "jpg", "disp"),
]


def texture_files(id_or_query, res="1k", displacement=False):
    aid = _resolve(id_or_query, "texture")
    files = _files(aid)
    roles, jobs = [], []
    for key, fmt, role in _MAPS:
        if key not in files or (role == "disp" and not displacement):
            continue
        ent = files[key]
        r = _pick_res(ent, res)
        f = ent[r].get(fmt) or next(iter(ent[r].values()))
        roles.append(role)
        name = os.path.basename(urllib.parse.urlparse(f["url"]).path)
        jobs.append((f, os.path.join(cache_dir("textures", aid, r), name)))
    if "color" not in roles:
        raise ValueError(f"{aid}: no diffuse map available")
    return aid, dict(zip(roles, _download_all(jobs)))


def model_file(id_or_query, res="1k"):
    aid = _resolve(id_or_query, "model")
    ent = _files(aid)["gltf"]
    r = _pick_res(ent, res)
    g = ent[r]["gltf"]
    base = cache_dir("models", aid, r)
    jobs = [(g, os.path.join(base, os.path.basename(urllib.parse.urlparse(g["url"]).path)))]
    jobs += [(f, os.path.join(base, *rel.split("/"))) for rel, f in g.get("include", {}).items()]
    return aid, _download_all(jobs)[0]


def load_image(path, non_color=False):
    img = bpy.data.images.load(path, check_existing=True)
    if non_color:
        try:
            img.colorspace_settings.name = "Non-Color"
        except Exception:
            pass
    return img
