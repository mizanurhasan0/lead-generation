"""Tiny parser/serializer for Google's ``!``-delimited "pb" URL parameter.

Each token is ``<field><type><value>``. Type ``m`` is a message whose value is
the number of *flattened* descendant tokens that follow. We parse into a tree
so blocks can be removed or edited and the ``m`` counts recomputed.
"""
from __future__ import annotations

import re

TOK = re.compile(r"^(\d+)([a-zA-Z])(.*)$", re.S)


def parse(pb: str) -> list:
    toks = [t for t in pb.split("!") if t]
    pos = 0

    def take(n: int) -> list:
        nonlocal pos
        out, used = [], 0
        while used < n:
            f, typ, val = TOK.match(toks[pos]).groups()
            pos += 1
            used += 1
            if typ == "m":
                start = pos
                kids = take(int(val))
                used += pos - start
                out.append([int(f), "m", kids])
            else:
                out.append([int(f), typ, val])
        return out

    return take(len(toks))


def count(nodes: list) -> int:
    return sum(1 + (count(v) if t == "m" else 0) for _, t, v in nodes)


def dump(nodes: list) -> str:
    s = ""
    for f, t, v in nodes:
        s += f"!{f}{t}{count(v) if t == 'm' else v}"
        if t == "m":
            s += dump(v)
    return s


def get(nodes: list, *path: int):
    """Return the first node matching the field path, e.g. get(tree, 4, 1, 2)."""
    cur = nodes
    node = None
    for f in path:
        node = next((n for n in cur if n[0] == f), None)
        if node is None:
            return None
        cur = node[2] if node[1] == "m" else []
    return node


def remove(nodes: list, *path: int) -> bool:
    parent = nodes if len(path) == 1 else get(nodes, *path[:-1])[2]
    for i, n in enumerate(parent):
        if n[0] == path[-1]:
            del parent[i]
            return True
    return False


def setv(nodes: list, path: tuple, typ: str, val: str) -> None:
    node = get(nodes, *path)
    if node is None:
        parent = nodes if len(path) == 1 else get(nodes, *path[:-1])[2]
        parent.append([path[-1], typ, val])
        parent.sort(key=lambda n: n[0])
    else:
        node[1], node[2] = typ, val


def outline(nodes: list, depth: int = 0, maxdepth: int = 2) -> list[str]:
    lines = []
    for f, t, v in nodes:
        if t == "m":
            lines.append("  " * depth + f"{f}m ({count(v)} tokens)")
            if depth < maxdepth:
                lines += outline(v, depth + 1, maxdepth)
        else:
            lines.append("  " * depth + f"{f}{t} = {v[:60]}")
    return lines
