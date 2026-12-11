"""Content-addressed file store and per-transaction staging folders inside the ledger directory.

Stored files are read-only: images point at them, and Image > Save after painting into a merged map would
otherwise change a file under its content hash (paint.backup() catches the pixels either way)."""
import glob
import os
import shutil
import stat
import uuid

from . import facets


class Store:
    def __init__(self, root):
        self.root = root

    def _dir(self, h):
        return os.path.join(self.root, "store", h[:2])

    def put_file(self, path, ext=None):
        """Copy path into the store (once per content). Returns its hash."""
        h = facets.file(path)
        ext = ext if ext is not None else os.path.splitext(path)[1].lower()
        dest = os.path.join(self._dir(h), h + ext)
        if not os.path.exists(dest):
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = f"{dest}.{uuid.uuid4().hex[:8]}.tmp"
            shutil.copyfile(path, tmp)
            os.replace(tmp, dest)
            read_only(dest)
        return h

    def path(self, h):
        """Absolute path of the stored file with hash h, or None."""
        hits = [p for p in glob.glob(os.path.join(self._dir(h), h + "*")) if not p.endswith(".tmp")]
        return hits[0] if hits else None

    def discard(self, h):
        """Remove stored file h (its content no longer matches its name: something wrote into the store)."""
        p = self.path(h)
        if p is not None:
            try:
                os.chmod(p, stat.S_IREAD | stat.S_IWRITE)
                os.remove(p)
            except OSError:
                pass

    def staging(self, txn_id):
        d = os.path.join(self.root, "staging", txn_id)
        os.makedirs(d, exist_ok=True)
        return d

    def drop_staging(self, txn_id):
        shutil.rmtree(os.path.join(self.root, "staging", txn_id), ignore_errors=True)


def read_only(path):
    try:
        os.chmod(path, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
    except OSError:
        pass


def copy_new(src, dst):
    """copytree copy function: a read-only file already there (a stored file: same name, same content) stays."""
    if os.path.exists(dst) and not os.access(dst, os.W_OK):
        return dst
    return shutil.copy2(src, dst)


def remove_tree(path):
    """rmtree that also removes read-only files (Windows refuses them otherwise)."""
    def again(func, p, *_exc):
        try:
            os.chmod(p, stat.S_IREAD | stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    import sys
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=again)
    else:
        shutil.rmtree(path, onerror=again)
