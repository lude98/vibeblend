"""MCP spec handling without Blender: python -m unittest tests.test_mcp_spec -v"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src", "vibeblend", "blender_addon"))

import mcp_spec  # noqa: E402


class Resources(unittest.TestCase):
    def rpc(self, method, params=None, answer=None):
        seen = []

        def call(cmd, args):
            seen.append((cmd, args))
            return answer or {"ok": True, "text": "TEXT"}
        return mcp_spec.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, call), seen

    def test_capability_and_list(self):
        r, _ = self.rpc("initialize", {"protocolVersion": "2025-06-18"})
        self.assertIn("resources", r["result"]["capabilities"])
        r, _ = self.rpc("resources/list")
        self.assertEqual(r["result"]["resources"][0]["uri"], "blender://scene")
        r, _ = self.rpc("resources/templates/list")
        self.assertEqual({t["uriTemplate"] for t in r["result"]["resourceTemplates"]},
                         {"blender://object/{name}", "blender://material/{name}", "blender://collection/{name}"})

    def test_read_maps_to_commands(self):
        r, seen = self.rpc("resources/read", {"uri": "blender://object/My%20Cube"})
        self.assertEqual(seen, [("resource", {"kind": "object", "name": "My Cube"})])
        self.assertEqual(r["result"]["contents"][0]["text"], "TEXT")
        _, seen = self.rpc("resources/read", {"uri": "blender://material/Wood"})
        self.assertEqual(seen, [("resource", {"kind": "material", "name": "Wood"})])
        _, seen = self.rpc("resources/read", {"uri": "blender://scene"})
        self.assertEqual(seen, [("resource", {"kind": "scene", "name": ""})])
        _, seen = self.rpc("resources/read", {"uri": "blender://collection/Props"})
        self.assertEqual(seen, [("resource", {"kind": "collection", "name": "Props"})])

    def test_existence_is_decided_by_the_call(self):
        existing = {("object", "scene"), ("material", "Bare"), ("collection", "Empty")}

        def call(cmd, args):
            if (args["kind"], args["name"]) in existing:
                return {"ok": True, "text": "FOUND"}
            return {"ok": False, "missing": True, "text": "no such"}

        def read(uri):
            return mcp_spec.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "resources/read",
                                        "params": {"uri": uri}}, call)
        for uri in ("blender://object/Nope", "blender://material/Nope", "blender://collection/Nope"):
            self.assertEqual(read(uri)["error"]["code"], -32002)
        for uri in ("blender://object/scene", "blender://material/Bare", "blender://collection/Empty"):
            self.assertEqual(read(uri)["result"]["contents"][0]["text"], "FOUND")

    def test_raising_call_is_internal_error(self):
        def call(cmd, args):
            raise RuntimeError("boom")
        r = mcp_spec.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "resources/read",
                                 "params": {"uri": "blender://object/X"}}, call)
        self.assertEqual(r["error"]["code"], -32603)
        self.assertIn("boom", r["error"]["message"])

    def test_unknown_or_failing_is_an_error(self):
        r, _ = self.rpc("resources/read", {"uri": "blender://camera/X"})
        self.assertEqual(r["error"]["code"], -32002)
        r, _ = self.rpc("resources/read", {"uri": "http://x/y"})
        self.assertEqual(r["error"]["code"], -32002)
        r, _ = self.rpc("resources/read", {"uri": "blender://object/Nope"},
                        {"ok": False, "missing": True, "text": "no object 'Nope'"})
        self.assertEqual(r["error"]["code"], -32002)
        self.assertIn("resource not found: blender://object/Nope", r["error"]["message"])

    def test_other_failures_are_internal_errors_with_the_text(self):
        # Blender busy, crash recovery, an add-on without the `resource` command: not "resource not found"
        for text in ("Blender is still busy with an earlier request (no answer within 60s).",
                     "Blender crashed (segfault); restored the scene from before the call.",
                     "ERR ValueError: unknown command 'resource'. commands: ping exec scene"):
            r, _ = self.rpc("resources/read", {"uri": "blender://object/H"}, {"ok": False, "text": text})
            self.assertEqual(r["error"]["code"], -32603, text)
            self.assertIn(text, r["error"]["message"])

    def test_fixed_context_budget(self):
        # ruling: 5000 chars including JSON structure (the plan's 4800 counted without it)
        self.assertLessEqual(len(json.dumps(mcp_spec.TOOLS)) + len(mcp_spec.INSTRUCTIONS), 5000)


if __name__ == "__main__":
    unittest.main()
