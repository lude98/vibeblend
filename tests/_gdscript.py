"""GDScript for the tests, without Godot: parse trees and gdlint problems from gdtoolkit (an independent GDScript 4
parser and linter in pure Python), and a small abstract reader of those trees.

gdtoolkit may be installed in another Python than the one running the tests. This file then runs there as a script
(`python -I _gdscript.py < request.json`); that part needs nothing but gdtoolkit and the standard library. How the
tests find gdtoolkit (VIBEBLEND_GDTOOLKIT): see tests/test_godot_scripts.py."""
import ast
import json
import sys


# ---------------------------------------------------------------- gdtoolkit side (may run in another Python)
def parse_and_lint(request):
    """request: {"files": [path, ...], "lint": None | {gdlint config overrides}} -> per file {"path", "tree" or
    "error" + "line", "problems": [[line, column, name, description], ...] (only with "lint")}."""
    from gdtoolkit.linter import DEFAULT_CONFIG, lint_code
    from gdtoolkit.parser import parser
    config = dict(DEFAULT_CONFIG)
    config.update(request.get("lint") or {})
    out = []
    for path in request["files"]:
        with open(path, encoding="utf-8") as f:
            code = f.read()
        item = {"path": path}
        try:
            item["tree"] = _plain(parser.parse(code, gather_metadata=True))
        except Exception as e:  # lark's UnexpectedInput and friends: the first line names token and position
            item["error"] = f"{type(e).__name__}: {str(e).strip().splitlines()[0]}"
            item["line"] = getattr(e, "line", None)
            out.append(item)
            continue
        if request.get("lint") is not None:
            item["problems"] = [[p.line, p.column, p.name, p.description] for p in lint_code(code, config)]
        out.append(item)
    return out


def _plain(n):
    """lark tree -> JSON: rules as {"r", "l", "c"}, tokens as {"k", "v", "l"}."""
    if hasattr(n, "children"):
        line = None if n.meta.empty else n.meta.line
        return {"r": str(n.data), "l": line, "c": [_plain(c) for c in n.children]}
    return {"k": n.type, "v": str(n), "l": n.line}


# ---------------------------------------------------------------- trees
class Node:
    __slots__ = ("rule", "line", "kids")

    def __init__(self, rule, line, kids):
        self.rule, self.line, self.kids = rule, line, kids


class Tok:
    __slots__ = ("kind", "value", "line")

    def __init__(self, kind, value, line):
        self.kind, self.value, self.line = kind, value, line


def tree(plain):
    if "r" in plain:
        return Node(plain["r"], plain["l"], [tree(c) for c in plain["c"]])
    return Tok(plain["k"], plain["v"], plain["l"])


def walk(n):
    yield n
    if isinstance(n, Node):
        for k in n.kids:
            yield from walk(k)


def text(n):
    """Source-like text of a subtree (tokens joined): equal subtrees give equal text."""
    return n.value if isinstance(n, Tok) else "".join(text(k) for k in n.kids)


def literal(tok):
    try:
        v = ast.literal_eval(tok.value)
    except (ValueError, SyntaxError):
        return tok.value[1:-1]
    return v if isinstance(v, str) else tok.value[1:-1]


def method_calls(root):
    """(function, method, receiver text, argument nodes, line) for every call x.method(...)."""
    def visit(n, fn):
        if isinstance(n, Tok):
            return
        if n.rule == "func_def":
            fn = n.kids[0].kids[0].value
        if n.rule == "getattr_call" and isinstance(n.kids[0], Node) and n.kids[0].rule == "getattr":
            ck = n.kids[0].kids
            yield fn, ck[-1].value, "".join(text(k) for k in ck[:-2]), n.kids[1:], n.line
        for k in n.kids:
            yield from visit(k, fn)
    yield from visit(root, None)


def assignments(root):
    """(function, target node, value node, conditions, loops, line) for every plain assignment `target = value`:
    conditions are the tests of the enclosing if/elif branches, loops the enclosing for loops as (variable,
    iterated expression)."""
    def visit(n, fn, conds, loops):
        if isinstance(n, Tok):
            return
        if n.rule == "func_def":
            fn, conds, loops = n.kids[0].kids[0].value, (), ()
        elif n.rule == "for_stmt":
            parts = [k for k in n.kids[1:] if isinstance(k, Node)]
            for k in parts[1:]:
                yield from visit(k, fn, conds, loops + ((n.kids[0].value, parts[0]),))
            return
        elif n.rule in ("if_branch", "elif_branch"):
            for k in n.kids[1:]:
                yield from visit(k, fn, conds + (n.kids[0],), loops)
            return
        elif n.rule == "assnmnt_expr" and getattr(n.kids[1], "value", None) == "=":
            yield fn, n.kids[0], n.kids[2], conds, loops, n.line
        for k in n.kids:
            yield from visit(k, fn, conds, loops)
    yield from visit(root, None, (), ())


# ---------------------------------------------------------------- abstract reader
TOP = ("top",)
MAX_PATH = 12
WRITE_MODES = {"FileAccess.WRITE", "FileAccess.READ_WRITE", "FileAccess.WRITE_READ"}


class Reader:
    """What a script does with its job, its environment and its reports, read from the parse tree without running
    it. Flow-insensitive: a variable holds the union of everything ever assigned to it; container literals are boxes
    that collect what is stored in them; parameters collect the arguments of every call; iterated to a fixpoint.

    Abstract values: ("job", path) a value in the job (path of keys; "[]" a list element, "*" any element or key),
    ("key", path) a key of the job dict at path, ("env", name), ("str", s), ("num", n), ("dict"|"arr", site) a
    container, ("fmt", template, args), ("join", a, b) a path_join, ("file", a) a file's text, ("json", a),
    ("wfile", a) a file open for writing, ("meta", name) a node's metadata entry, ("cls", "A.B"), TOP.

    Results: reads {(path, how, line)} (how: [] get has), env {(name, line)}, extras {(meta name, key, line)},
    meta {(name, line)}, writes {(file values, JSON values, line)}, types (classes in `is` tests).
    shape(path) -> {"dict", "list"}: what the real jobs hold at a path (a for loop over a dict gives its keys)."""

    def __init__(self, root, shape):
        self.shape = shape
        self.members, self.consts, self.funcs, self.params, self.declared = {}, {}, {}, {}, {}
        self.locals, self.returns, self.boxes = {}, {}, {}
        self.reads, self.env, self.extras, self.meta, self.writes, self.types = set(), set(), set(), set(), set(), set()
        for st in root.kids:
            if st.rule == "func_def":
                header = st.kids[0]
                name = header.kids[0].value
                self.funcs[name] = st
                args = [k for k in header.kids if isinstance(k, Node) and k.rule == "func_args"]
                self.params[name] = [a.kids[0].value for a in (args[0].kids if args else [])]
                self.declared[name] = set(self.params[name]) | {
                    n.kids[0].kids[0].value if n.rule == "func_var_stmt" else n.kids[0].value
                    for b in st.kids[1:] for n in walk(b)
                    if isinstance(n, Node) and n.rule in ("func_var_stmt", "for_stmt")}
            elif st.rule in ("class_var_stmt", "const_stmt"):
                (self.consts if st.rule == "const_stmt" else self.members).setdefault(st.kids[0].kids[0].value, set())
        for _ in range(50):
            self.changed = False
            for st in root.kids:
                if st.rule in ("class_var_stmt", "const_stmt"):
                    self.stmt(st, None)
            for name, fd in self.funcs.items():
                for st in fd.kids[1:]:
                    self.stmt(st, name)
            if not self.changed:
                break
        else:
            raise RuntimeError("abstract reading did not settle")

    # -- state
    def add(self, d, key, vals):
        cur = d.setdefault(key, set())
        new = set(vals) - cur
        if new:
            cur |= new
            self.changed = True

    def scope(self, name, fn):
        if fn is not None and name in self.declared.get(fn, ()):
            return self.locals.setdefault(fn, {})
        if name in self.members:
            return self.members
        return self.locals.setdefault(fn, {})

    def lookup(self, name, fn):
        if fn is not None and name in self.declared.get(fn, ()):
            return set(self.locals.get(fn, {}).get(name, ()))
        for d in (self.members, self.consts):
            if name in d:
                return set(d[name])
        if name in ("true", "false", "null", "self") or name in self.funcs:
            return {TOP}
        return {("cls", name)}

    # -- statements
    def stmt(self, n, fn):
        r = n.rule
        if r in ("class_var_stmt", "const_stmt", "func_var_stmt"):
            d = n.kids[0]
            vals = set()
            for e in d.kids[1:]:
                if isinstance(e, Node):
                    vals |= self.expr(e, fn)
            name = d.kids[0].value
            target = self.consts if r == "const_stmt" else (self.members if r == "class_var_stmt" else
                                                            self.locals.setdefault(fn, {}))
            self.add(target, name, vals)
        elif r == "for_stmt":
            rest = [k for k in n.kids[1:] if isinstance(k, Node)]
            self.add(self.locals.setdefault(fn, {}), n.kids[0].value, self.items(self.expr(rest[0], fn)))
            for st in rest[1:]:
                self.stmt(st, fn)
        elif r == "return_stmt":
            vals = self.expr(n.kids[0], fn) if n.kids else {TOP}
            self.add(self.returns, fn, vals)
        elif r == "expr_stmt":
            self.expr(n.kids[0], fn)
        elif r == "func_def":
            pass
        else:  # if/elif/else, while, match, pass, ...: statements and conditions inside
            for k in n.kids:
                if isinstance(k, Node):
                    if k.rule.endswith(("_stmt", "_branch")):
                        self.stmt(k, fn)
                    else:
                        self.expr(k, fn)

    def items(self, vals):
        """What a for loop variable takes from the iterated values."""
        out = set()
        for v in vals:
            if v[0] == "job":
                kinds = self.shape(v[1])
                if "list" in kinds:
                    out.add(("job", v[1] + ("[]",)))
                if "dict" in kinds:
                    out.add(("key", v[1]))
                if not kinds:
                    out.add(TOP)
            elif v[0] == "arr":
                for s in self.boxes.get(v, {}).values():
                    out |= s
            elif v[0] == "dict":
                out |= {("str", k) if k != "*" else TOP for k in self.boxes.get(v, {})}
            else:
                out.add(TOP)
        return out

    # -- expressions
    def expr(self, n, fn):
        if isinstance(n, Tok):
            if n.kind == "NAME":
                return self.lookup(n.value, fn)
            if n.kind == "NUMBER":
                try:
                    return {("num", int(n.value, 0))}
                except ValueError:
                    return {("num", float(n.value))}
            return {TOP}
        r, kids = n.rule, n.kids
        nodes = [k for k in kids if isinstance(k, Node) or k.kind in ("NAME", "NUMBER")]
        if r in ("expr", "par_expr") and len(nodes) == 1:
            return self.expr(nodes[0], fn)
        if r == "string":
            return {("str", literal(kids[0]))}
        if r == "array":
            site = ("arr", id(n))
            box = self.boxes.setdefault(site, {})
            for i, k in enumerate(nodes):
                self.add(box, i, self.expr(k, fn))
            return {site}
        if r == "dict":
            site = ("dict", id(n))
            box = self.boxes.setdefault(site, {})
            for el in nodes:
                key = ({("str", el.kids[0].value)} if el.rule == "eq_dict_element"
                       else self.expr(el.kids[0], fn))
                val = self.expr(el.kids[-1], fn)
                for k in self.keys(key):
                    self.add(box, k, val)
            return {site}
        if r == "subscr_expr":
            return self.index(self.expr(nodes[0], fn), self.expr(nodes[1], fn), n.line)
        if r == "getattr":
            return self.attrs(kids, fn)
        if r == "getattr_call":
            return self.call(n, fn)
        if r == "standalone_call":
            name = kids[0].value
            args = [self.expr(a, fn) for a in kids[1:]]
            if name in self.funcs:
                for p, a in zip(self.params[name], args):
                    self.add(self.locals.setdefault(name, {}), p, a)
                return set(self.returns.get(name, ())) or {TOP}
            return {TOP}
        if r == "assnmnt_expr":
            return self.assign(kids, fn)
        if r == "test_expr":  # a if cond else b
            self.expr(nodes[1], fn)
            return self.expr(nodes[0], fn) | self.expr(nodes[2], fn)
        if r in ("type_test", "asless_type_test"):
            self.types |= {k.value for k in kids if isinstance(k, Tok) and k.kind == "TYPE_HINT"}
        if r in ("mdr_expr", "asless_mdr_expr") and len(kids) == 3 and getattr(kids[1], "kind", "") == "PERCENT":
            left, right = self.expr(kids[0], fn), self.expr(kids[2], fn)
            boxes = [v for v in right if v[0] == "arr"]
            if len(right) == 1 and boxes:
                box = self.boxes.get(boxes[0], {})
                args = tuple(frozenset(box.get(i, ())) for i in range(len(box)))
            else:
                args = (frozenset(right),)
            return {("fmt", v[1], args) for v in left if v[0] == "str"} or {TOP}
        for k in nodes:  # comparisons, boolean and arithmetic operators, `in`: read what they touch
            self.expr(k, fn)
        return {TOP}

    def keys(self, vals):
        return {v[1] if v[0] == "str" else "*" for v in vals}

    def read(self, path, how, line):
        if len(path) <= MAX_PATH:
            self.reads.add((path, how, line))
            return True
        return False

    def index(self, bases, idxs, line):
        out = set()
        for b in bases:
            if b[0] == "job":
                for i in idxs:
                    p = b[1] + (i[1] if i[0] == "str" else ("[]" if i[0] == "num" else "*"),)
                    if self.read(p, "[]", line):
                        out.add(("job", p))
            elif b[0] in ("dict", "arr"):
                box = self.boxes.get(b, {})
                for i in idxs:
                    if i[0] in ("str", "num") and (b[0] == "dict") == (i[0] == "str"):
                        out |= box.get(i[1], set()) | box.get("*" if b[0] == "dict" else "[]", set())
                    else:
                        for s in box.values():
                            out |= s
            else:
                out.add(TOP)
        return out or {TOP}

    def attrs(self, kids, fn):
        vals = self.expr(kids[0], fn)
        for k in kids[1:]:
            if isinstance(k, Tok) and k.kind != "DOT":
                vals = {("cls", v[1] + "." + k.value) if v[0] == "cls" else TOP for v in vals}
        return vals

    def assign(self, kids, fn):
        target, op, value = kids[0], kids[1], kids[2]
        vals = self.expr(value, fn)
        if op.value != "=":
            vals = {TOP}
        if isinstance(target, Tok):
            self.add(self.scope(target.value, fn), target.value, vals)
        elif target.rule == "subscr_expr":
            bases = self.expr(target.kids[0], fn)
            idx = self.expr(target.kids[1], fn)
            for b in bases:
                if b[0] in ("dict", "arr"):
                    box = self.boxes.setdefault(b, {})
                    for k in (self.keys(idx) if b[0] == "dict" else {"[]"}):
                        self.add(box, k, vals)
        else:
            self.expr(target, fn)
        return vals

    def call(self, n, fn):
        callee = n.kids[0]
        args = [self.expr(a, fn) for a in n.kids[1:]]
        if not (isinstance(callee, Node) and callee.rule == "getattr"):
            self.expr(callee, fn)
            return {TOP}
        ck = callee.kids
        method = ck[-1].value
        recv = self.expr(ck[0], fn) if len(ck) == 3 else self.attrs(ck[:-2], fn)
        strs = [v[1] for v in (args[0] if args else ()) if v[0] == "str"]
        out = set()
        for r in recv:
            q = r[1] + "." + method if r[0] == "cls" else None
            if q == "OS.get_environment":
                self.env |= {(s, n.line) for s in strs}
                out |= {("env", s) for s in strs}
            elif q == "FileAccess.get_file_as_string":
                out.add(("file", frozenset(args[0])))
            elif q == "JSON.parse_string":
                job = any(v[0] == "file" and ("env", "VB_JOB") in v[1] for v in args[0])
                out.add(("job", ()) if job else TOP)
            elif q == "JSON.stringify":
                out.add(("json", frozenset(args[0])))
            elif q == "FileAccess.open":
                mode = {v[1] for v in (args[1] if len(args) > 1 else ()) if v[0] == "cls"}
                out.add(("wfile", frozenset(args[0])) if mode & WRITE_MODES else TOP)
            elif method == "path_join":
                out.add(("join", frozenset({r}), frozenset(args[0])))
            elif method == "get_meta":
                self.meta |= {(s, n.line) for s in strs}
                out |= {("meta", s) for s in strs}
            elif r[0] == "job" and method in ("get", "has"):
                for s in strs:
                    if self.read(r[1] + (s,), method, n.line) and method == "get":
                        out.add(("job", r[1] + (s,)))
                if method == "get" and len(args) > 1:
                    out |= args[1]
            elif r[0] == "job" and method == "keys":
                out.add(("key", r[1]))
            elif r[0] == "meta" and method in ("get", "has"):
                self.extras |= {(r[1], s, n.line) for s in strs}
                out.add(TOP)
            elif r[0] == "wfile" and method == "store_string":
                self.writes.add((r[1], frozenset(args[0]), n.line))
            elif r[0] == "arr" and method in ("append", "push_back"):
                self.add(self.boxes.setdefault(r, {}), "[]", args[0])
            elif r[0] == "dict" and method == "get":
                box = self.boxes.get(r, {})
                for s in strs:
                    out |= box.get(s, set()) | box.get("*", set())
                if len(args) > 1:
                    out |= args[1]
            else:
                out.add(TOP)
        return out or {TOP}

    # -- results
    def schema(self, vals, depth=0):
        """Structure of a written value: {"dict": {key: schema}} ("*": keys from data), {"list": schema},
        {"leaf": [string literals]}."""
        dicts = [v for v in vals if v[0] == "dict"]
        lists = [v for v in vals if v[0] == "arr"]
        if dicts and depth < 10:
            merged = {}
            for d in dicts:
                for k, s in self.boxes.get(d, {}).items():
                    merged.setdefault(k, set()).update(s)
            return {"dict": {k: self.schema(s, depth + 1) for k, s in merged.items()}}
        if lists and depth < 10:
            merged = set()
            for a in lists:
                for s in self.boxes.get(a, {}).values():
                    merged |= s
            return {"list": self.schema(merged, depth + 1)}
        return {"leaf": sorted(v[1] for v in vals if v[0] == "str")}

    def reports(self):
        """[(file values, schema of the JSON written, line)] for every JSON.stringify stored into a file."""
        out = []
        for fvals, svals, line in sorted(self.writes, key=lambda w: w[2]):
            payload = set()
            for v in svals:
                if v[0] == "json":
                    payload |= v[1]
            if payload:
                out.append((fvals, self.schema(payload), line))
        return out

    def const_strings(self, name):
        """The string literals of an array constant, in order."""
        for v in self.consts.get(name, ()):
            if v[0] == "arr":
                box = self.boxes.get(v, {})
                return [next(iter(s))[1] for _i, s in sorted((i, s) for i, s in box.items() if isinstance(i, int))
                        if len(s) == 1 and next(iter(s))[0] == "str"]
        return None


def concrete(vals, job, env):
    """The one value a set of abstract file-name values has for this job and environment (None: unknown). Literal
    alternatives (a variable's initial "") give way to values from the job or the environment."""
    def one(v):
        if v[0] == "str":
            return v[1]
        if v[0] == "env":
            return env.get(v[1])
        if v[0] == "job":
            d = job
            for k in v[1]:
                if not isinstance(d, dict) or k not in d:
                    return None
                d = d[k]
            return d if isinstance(d, str) else None
        if v[0] == "fmt":
            args = [concrete(a, job, env) for a in v[2]]
            return None if None in args else v[1] % tuple(args)
        if v[0] == "join":
            a, b = concrete(v[1], job, env), concrete(v[2], job, env)
            return None if None in (a, b) else a.rstrip("/") + "/" + b
        return None
    got = {one(v) for v in vals if v[0] != "str"} - {None} or {one(v) for v in vals} - {None}
    return got.pop() if len(got) == 1 else None


if __name__ == "__main__":
    json.dump(parse_and_lint(json.load(sys.stdin)), sys.stdout)
    sys.exit(0)
