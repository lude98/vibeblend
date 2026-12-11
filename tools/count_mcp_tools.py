"""Static count of FastMCP tools in an installed MCP package (parses the source, never imports or runs it).

Usage: python3 -I tools/count_mcp_tools.py path/to/site-packages/<package>
"""
import ast, json, os, sys
root = sys.argv[1]
tools = []
for dp, _, fns in os.walk(root):
    for fn in fns:
        if not fn.endswith(".py"):
            continue
        path = os.path.join(dp, fn)
        try:
            tree = ast.parse(open(path, encoding="utf-8").read())
        except Exception:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in node.decorator_list:
                    f = d.func if isinstance(d, ast.Call) else d
                    if isinstance(f, ast.Attribute) and f.attr == "tool":
                        doc = ast.get_docstring(node) or ""
                        args = [a.arg for a in node.args.args if a.arg not in ("ctx", "self")]
                        tools.append({"name": node.name, "file": os.path.relpath(path, root), "doc_chars": len(doc), "args": args})
docs = sum(t["doc_chars"] for t in tools)
# rough JSON schema size: name + description(doc) + ~60 chars per argument
schema = sum(len(t["name"]) + t["doc_chars"] + 60 * len(t["args"]) + 80 for t in tools)
print(json.dumps({"tools": len(tools), "doc_chars": docs, "approx_schema_chars": schema,
                  "names": sorted(t["name"] for t in tools)}, indent=None))
