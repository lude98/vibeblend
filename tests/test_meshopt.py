"""Mesh optimisation (game/meshopt.py), without Blender: python -m unittest tests.test_meshopt -v"""
import importlib.util
import os
import time
import unittest

import numpy as np

GAME = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vibeblend", "blender_addon",
                    "game")


def _load(name):
    spec = importlib.util.spec_from_file_location("vb_" + name, os.path.join(GAME, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


meshopt = _load("meshopt")


def grid(n):
    """n x n quads as 2 n^2 triangles over (n + 1)^2 vertices, counter-clockwise."""
    v = np.arange((n + 1) ** 2).reshape(n + 1, n + 1)
    a, b, c, d = v[:-1, :-1].ravel(), v[:-1, 1:].ravel(), v[1:, 1:].ravel(), v[1:, :-1].ravel()
    tri = np.concatenate([np.c_[a, b, c], np.c_[a, c, d]])
    xy = np.stack(np.meshgrid(np.arange(n + 1), np.arange(n + 1)), -1).reshape(-1, 2)
    return tri, np.c_[xy, np.zeros(len(xy))].astype(float)


def cube_grid(n):
    """The 6 faces of a unit cube, each an n x n grid with outward winding, vertices not shared between faces."""
    tri0, co0 = grid(n)
    nv = len(co0)
    s, t = co0[:, 0] / n, co0[:, 1] / n
    one, zero = np.ones(nv), np.zeros(nv)
    # (u, v, w) axes: u x v points outward; w is the fixed coordinate
    faces = [
        (np.c_[s, t, one]),        # +z: u=x, v=y
        (np.c_[t, s, zero]),       # -z: u=y, v=x
        (np.c_[one, s, t]),        # +x: u=y, v=z
        (np.c_[zero, t, s]),       # -x: u=z, v=y
        (np.c_[t, one, s]),        # +y: u=z, v=x
        (np.c_[s, zero, t]),       # -y: u=x, v=z
    ]
    tris = [tri0 + i * nv for i in range(len(faces))]
    return np.concatenate(tris), np.concatenate(faces)


def canon(tri):
    """Triangles as rotation-normalised tuples (winding kept), sorted."""
    out = []
    for t in tri:
        k = int(np.argmin(t))
        out.append(tuple(np.roll(t, -k)))
    return sorted(out)


class Tipsify(unittest.TestCase):
    def test_shuffled_grid_gets_cache_friendly(self):
        tri, co = grid(48)
        tri = tri[np.random.default_rng(1).permutation(len(tri))]
        before = meshopt.acmr(tri)
        order, remap = meshopt.optimize(tri, co)
        new = remap[tri[order]]
        self.assertGreater(before, 1.5)
        self.assertLess(meshopt.acmr(new), 0.9)

    def test_same_triangles_same_winding(self):
        tri, co = grid(10)
        tri = tri[np.random.default_rng(2).permutation(len(tri))]
        order, remap = meshopt.optimize(tri, co)
        inv = np.argsort(remap)
        self.assertEqual(sorted(order.tolist()), list(range(len(tri))))
        self.assertEqual(canon(inv[remap[tri[order]]]), canon(tri))

    def test_vertices_numbered_by_first_use(self):
        tri, co = grid(6)
        order, remap = meshopt.optimize(tri, co)
        first = []
        for v in remap[tri[order]].ravel():
            if v not in first:
                first.append(int(v))
        self.assertEqual(first, list(range(len(first))))

    def test_unused_vertices_last_in_old_order(self):
        tri = np.array([[3, 1, 4]])
        _order, remap = meshopt.optimize(tri, np.zeros((6, 3)))
        self.assertEqual(remap.tolist(), [3, 1, 4, 0, 2, 5])

    def test_clusters_sorted_outside_in(self):
        # nested cubes, inner first in the input: every outer triangle must come before every inner one
        tri, co = cube_grid(4)
        nv, nt = len(co), len(tri)
        centre = np.array([0.5, 0.5, 0.5])
        both_tri = np.concatenate([tri, tri + nv])  # inner cube (scaled 0.4, first coords) first
        both_co = np.concatenate([(co - centre) * 0.4 + centre, co])
        order, starts, keys = meshopt._plan(both_tri, both_co)
        self.assertEqual(sorted(order.tolist()), list(range(2 * nt)))
        self.assertTrue(all(i >= nt for i in order[:nt].tolist()), "outer cube not first")
        self.assertTrue(all(i < nt for i in order[nt:].tolist()))
        self.assertTrue(all(a >= b - 1e-9 for a, b in zip(keys, keys[1:])), keys)
        self.assertGreater(max(keys) - min(keys), 0.1)
        self.assertEqual(len(starts), len(keys))
        np.testing.assert_allclose(keys, meshopt.cluster_keys(both_tri[order], both_co, starts), atol=1e-9)

    def test_single_cube_cluster_keys_consistent(self):
        tri, co = cube_grid(8)
        order, starts, keys = meshopt._plan(tri, co)
        np.testing.assert_allclose(keys, meshopt.cluster_keys(tri[order], co, starts), atol=1e-9)
        self.assertTrue(all(a >= b - 1e-9 for a, b in zip(keys, keys[1:])))

    def test_cluster_keys_outward_facing(self):
        tri, co = cube_grid(2)
        keys = meshopt.cluster_keys(tri, co, [0])
        self.assertEqual(len(keys), 1)
        inner = meshopt.cluster_keys(tri[:, ::-1], co, [0])
        self.assertAlmostEqual(keys[0], -inner[0])

    def test_tiny_and_degenerate_meshes(self):
        one = np.array([[0, 1, 2]])
        co = np.eye(3)
        self.assertEqual(meshopt.optimize(one, co)[0].tolist(), [0])
        empty = np.zeros((0, 3), int)
        o, r = meshopt.optimize(empty, co)
        self.assertEqual((len(o), r.tolist()), (0, [0, 1, 2]))
        deg = np.array([[0, 1, 1], [0, 1, 2], [2, 2, 2]])
        self.assertEqual(sorted(meshopt.optimize(deg, co)[0].tolist()), [0, 1, 2])
        self.assertEqual(meshopt.acmr(empty), 0.0)
        for t in (one, empty, deg):
            for n in (3, 7):
                _o, r = meshopt.optimize(t, np.zeros((n, 3)))
                self.assertEqual(sorted(r.tolist()), list(range(n)))

    def test_speed_100k_triangles(self):
        tri, co = grid(224)  # 100352 triangles
        tri = tri[np.random.default_rng(3).permutation(len(tri))]
        t0 = time.perf_counter()
        order, remap = meshopt.optimize(tri, co)
        dt = time.perf_counter() - t0
        print("meshopt.optimize %d triangles: %.2f s" % (len(tri), dt))
        self.assertEqual(len(order), len(tri))
        self.assertLess(dt, 20.0)
        self.assertLess(meshopt.acmr(remap[tri[order]]), 0.9)


if __name__ == "__main__":
    unittest.main()
