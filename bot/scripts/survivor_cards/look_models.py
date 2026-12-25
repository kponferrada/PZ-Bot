"""Read Project Zomboid's character models without the game: .x (text) and .fbx (binary) meshes, .x animations.

Everything comes back in one shape, in the space of the game's .x files (left-handed, y up):
  corners  pos (T,3,3), nrm (T,3,3), uv (T,3,2) with v from the top of the picture
  skin     {bone name: offset matrix}, weights as (T,3,4) and bone numbers (T,3,4)
Matrices are for column vectors. No game file is copied or stored.
"""
import re
import struct
import zlib

import numpy as np

_NUM = re.compile(rb"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


class Mesh:
    def __init__(self, pos, nrm, uv, bones=None, weights=None, idx=None, transform=None):
        self.pos, self.nrm, self.uv = pos, nrm, uv
        self.bones = bones or []          # [(name, offset 4x4)]
        self.weights, self.idx = weights, idx
        self.transform = np.eye(4) if transform is None else transform


def _nums(b):
    return np.array(_NUM.findall(b), dtype=np.float64)


def _mat(v):
    return np.asarray(v, dtype=np.float64).reshape(4, 4).T


def _four(nv, clusters):
    """[(vertex numbers, weights)] of each bone -> the four strongest a vertex, as the game keeps them."""
    w = np.zeros((nv, max(4, len(clusters))), np.float32)
    for b, (i, x) in enumerate(clusters):
        np.add.at(w[:, b], i, x)
    order = np.argsort(-w, axis=1)[:, :4]
    top = np.take_along_axis(w, order, 1)
    s = top.sum(1, keepdims=True)
    return np.where(s > 0, top / np.maximum(s, 1e-9), 0), order


# ---------------------------------------------------------------- .x text files
class XNode:
    __slots__ = ("kind", "name", "body", "kids")

    def __init__(self, kind, name):
        self.kind, self.name, self.body, self.kids = kind, name, b"", []

    def all(self, kind):
        return [k for k in self.kids if k.kind == kind]


_XTOK = re.compile(rb"(?:([A-Za-z_][\w\-]*)(?:[ \t]+([\w\-.]+))?)?\s*\{|\}")


def read_x(path):
    data = open(path, "rb").read()
    data = re.sub(rb"template\s+\w+\s*\{[^}]*\}", b"", data[16:])
    root = XNode("root", "")
    stack, last = [root], 0
    for m in _XTOK.finditer(data):
        stack[-1].body += data[last:m.start()]
        last = m.end()
        if m.group(0) == b"}":
            n = stack.pop()
            if n.kind == "ref":
                n.name = n.body.strip().decode("latin1")
            continue
        kind = (m.group(1) or b"ref").decode()
        n = XNode(kind, (m.group(2) or b"").decode("latin1"))
        stack[-1].kids.append(n)
        stack.append(n)
    return root


def _faces(v, at, n):
    """n faces 'count; a, b, c;' from v[at:] -> triangles (fans)."""
    tri = v[at:at + n * 4]
    if len(tri) == n * 4 and np.all(tri[::4] == 3):
        return tri.reshape(n, 4)[:, 1:].astype(int), at + n * 4
    out = []
    for _ in range(n):
        c = int(v[at])
        p = v[at + 1:at + 1 + c].astype(int)
        out += [(p[0], p[i], p[i + 1]) for i in range(1, c - 1)]
        at += 1 + c
    return np.array(out, int), at


def x_skeleton(root):
    """-> [(name, parent number, local matrix)], parents first."""
    out = []

    def walk(n, parent):
        for f in n.all("Frame"):
            t = f.all("FrameTransformMatrix")
            out.append((f.name, parent, _mat(_nums(t[0].body)[:16]) if t else np.eye(4)))
            walk(f, len(out) - 1)
    walk(root, -1)
    return out


def x_mesh(root):
    found = []

    def walk(n, world):
        for f in n.all("Frame"):
            t = f.all("FrameTransformMatrix")
            w = world @ (_mat(_nums(t[0].body)[:16]) if t else np.eye(4))
            found.extend((m, w) for m in f.all("Mesh"))
            walk(f, w)
    found.extend((m, np.eye(4)) for m in root.all("Mesh"))
    walk(root, np.eye(4))
    if not found:
        raise ValueError("no mesh")
    found.sort(key=lambda e: not e[0].all("SkinWeights"))
    m, world = found[0]
    v = _nums(m.body)
    nv = int(v[0])
    pos = v[1:1 + nv * 3].reshape(nv, 3)
    tri, _ = _faces(v, 2 + nv * 3, int(v[1 + nv * 3]))
    nn = m.all("MeshNormals")
    if nn:
        v = _nums(nn[0].body)
        c = int(v[0])
        nrm = v[1:1 + c * 3].reshape(c, 3)
        ntri, _ = _faces(v, 2 + c * 3, int(v[1 + c * 3]))
        nrm = nrm[ntri]
    else:
        nrm = None
    tc = m.all("MeshTextureCoords")
    uv = _nums(tc[0].body)[1:1 + nv * 2].reshape(nv, 2)[tri] if tc else np.zeros((len(tri), 3, 2))
    bones, clusters = [], []
    for s in m.all("SkinWeights"):
        name = re.search(rb'"([^"]+)"', s.body)
        v = _nums(s.body[name.end():])
        c = int(v[0])
        bones.append((name.group(1).decode("latin1"), _mat(v[1 + 2 * c:17 + 2 * c])))
        clusters.append((v[1:1 + c].astype(int), v[1 + c:1 + 2 * c]))
    return _build(pos, tri, nrm, uv, bones, clusters, world)


def _build(pos, tri, nrm, uv, bones, clusters, world):
    p = pos[tri]
    if nrm is None:
        n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        nrm = np.repeat(n[:, None], 3, 1)
    w = i = None
    if bones:
        w, i = _four(len(pos), clusters)
        w, i = w[tri], i[tri]
    return Mesh(p, nrm, uv, bones, w, i, world)


def x_pose(root, at=0.0):
    """A .x animation at a share 0..1 of its length -> {bone: local matrix}."""
    sets = root.all("AnimationSet")
    out = {}
    for a in sets[0].all("Animation"):
        name = next((k.name for k in a.kids if k.kind == "ref"), None)
        got = {}
        for k in a.all("AnimationKey"):
            v = _nums(k.body)
            kind, n = int(v[0]), int(v[1])
            size = {0: 4, 1: 3, 2: 3}.get(kind, 16)
            rows = v[2:2 + n * (size + 2)].reshape(n, size + 2)
            t = rows[0, 0] + at * (rows[-1, 0] - rows[0, 0])
            hi = min(int(np.searchsorted(rows[:, 0], t)), n - 1)
            lo = max(hi - 1, 0)
            span = rows[hi, 0] - rows[lo, 0]
            f = (t - rows[lo, 0]) / span if span else 0
            a0, a1 = rows[lo, 2:], rows[hi, 2:]
            if kind == 0 and a0 @ a1 < 0:
                a1 = -a1
            got[kind] = a0 + f * (a1 - a0)
        if name is None or not got:
            continue
        if 4 in got or 3 in got:
            out[name] = _mat(got.get(4, got.get(3)))
            continue
        m = np.eye(4)
        w, x, y, z = got.get(0, (1, 0, 0, 0)) / max(np.linalg.norm(got.get(0, (1, 0, 0, 0))), 1e-9)
        w = -w                                         # the files keep the turn the other way round
        m[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
        m[:3, :3] *= np.asarray(got.get(1, (1, 1, 1)))
        m[:3, 3] = got.get(2, (0, 0, 0))
        out[name] = m
    return out


# ---------------------------------------------------------------- .fbx binary files
class FNode:
    __slots__ = ("name", "props", "kids")

    def __init__(self, name, props, kids):
        self.name, self.props, self.kids = name, props, kids

    def get(self, name):
        return next((k for k in self.kids if k.name == name), None)

    def all(self, name):
        return [k for k in self.kids if k.name == name]

    def val(self, name, d=None):
        k = self.get(name)
        return k.props[0] if k and k.props else d


def read_fbx(path):
    d = open(path, "rb").read()
    if d[:18] != b"Kaydara FBX Binary":
        raise ValueError("not a binary fbx")
    big = struct.unpack_from("<I", d, 23)[0] >= 7500
    head, hs = ("<QQQB", 25) if big else ("<IIIB", 13)
    plain = {"Y": ("<h", 2), "C": ("<?", 1), "I": ("<i", 4), "F": ("<f", 4), "D": ("<d", 8), "L": ("<q", 8)}
    arr = {"f": "<f4", "d": "<f8", "l": "<i8", "i": "<i4", "b": "?"}

    def node(p):
        end, n, _, ln = struct.unpack_from(head, d, p)
        if end == 0:
            return None, p + hs
        p += hs
        name = d[p:p + ln].decode("latin1")
        p += ln
        props = []
        for _ in range(n):
            t = chr(d[p])
            p += 1
            if t in plain:
                f, s = plain[t]
                props.append(struct.unpack_from(f, d, p)[0])
                p += s
            elif t in arr:
                c, enc, size = struct.unpack_from("<III", d, p)
                raw = d[p + 12:p + 12 + size]
                props.append(np.frombuffer(zlib.decompress(raw) if enc else raw, arr[t], c))
                p += 12 + size
            else:
                s = struct.unpack_from("<I", d, p)[0]
                raw = d[p + 4:p + 4 + s]
                props.append(raw.decode("latin1") if t == "S" else raw)
                p += 4 + s
        kids = []
        while p < end:
            k, p = node(p)
            if k is None:
                break
            kids.append(k)
        return FNode(name, props, kids), end

    p, top = 27, []
    while p < len(d) - hs:
        n, p = node(p)
        if n is None:
            break
        top.append(n)
    return FNode("root", [], top)


_FLIP = np.diag([1.0, 1.0, -1.0, 1.0])               # .fbx is right-handed, the game's .x space is not


def _layer(el, key, idxkey, size, pvi, count):
    data = np.asarray(el.val(key)).reshape(-1, size)
    how, ref = el.val("MappingInformationType"), el.val("ReferenceInformationType")
    index = el.val(idxkey) if ref != "Direct" else None
    if how == "ByPolygonVertex":
        return data[index] if index is not None else data
    if how in ("ByVertice", "ByVertex"):
        return data[index[pvi] if index is not None else pvi]
    return np.repeat(data[:1], count, 0)


def _euler(v):
    x, y, z = np.radians(np.asarray(v, float))
    cx, sx, cy, sy, cz, sz = np.cos(x), np.sin(x), np.cos(y), np.sin(y), np.cos(z), np.sin(z)
    m = np.eye(4)
    m[:3, :3] = (np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]]) @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
                 @ np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]]))
    return m


def _local(model):
    pr = {p.props[0]: p.props[4:] for p in (model.get("Properties70").kids if model.get("Properties70") else [])}
    t, s = np.eye(4), np.eye(4)
    t[:3, 3] = pr.get("Lcl Translation", (0, 0, 0))
    s[[0, 1, 2], [0, 1, 2]] = pr.get("Lcl Scaling", (1, 1, 1))
    return t @ _euler(pr.get("PreRotation", (0, 0, 0))) @ _euler(pr.get("Lcl Rotation", (0, 0, 0))) @ s


def fbx_mesh(root):
    objs = root.get("Objects")
    byid = {k.props[0]: k for k in objs.kids if k.props}
    up, down = {}, {}
    for c in root.get("Connections").kids:
        up.setdefault(c.props[1], []).append(c.props[2])
        down.setdefault(c.props[2], []).append(c.props[1])
    geos = [g for g in objs.all("Geometry") if g.get("Vertices")]
    skins = {g.props[0]: [s for s in down.get(g.props[0], []) if byid.get(s) and byid[s].props[2] == "Skin"] for g in geos}
    geos.sort(key=lambda g: not skins[g.props[0]])
    g = geos[0]
    pos = np.asarray(g.val("Vertices")).reshape(-1, 3)
    raw = np.asarray(g.val("PolygonVertexIndex"))
    last = raw < 0
    pvi = np.where(last, ~raw, raw)
    ends = np.flatnonzero(last) + 1
    starts = np.r_[0, ends[:-1]]
    tri = np.array([(s, i, i + 1) for s, e in zip(starts, ends) for i in range(s + 1, e - 1)], int)
    ln, lu = g.get("LayerElementNormal"), g.get("LayerElementUV")
    nrm = _layer(ln, "Normals", "NormalsIndex", 3, pvi, len(pvi))[tri] if ln else None
    uv = _layer(lu, "UV", "UVIndex", 2, pvi, len(pvi))[tri] * [1, -1] + [0, 1] if lu else np.zeros((len(tri), 3, 2))
    world, at = np.eye(4), g.props[0]
    while True:
        at = next((u for u in up.get(at, []) if u in byid and byid[u].name == "Model"), None)
        if at is None:
            break
        world = _local(byid[at]) @ world
    unit = 1.0
    gs = root.get("GlobalSettings")
    if gs and gs.get("Properties70"):
        unit = next((p.props[4] for p in gs.get("Properties70").kids if p.props[0] == "UnitScaleFactor"), 1.0)
    bones, clusters = [], []
    for s in skins[g.props[0]][:1]:
        for c in down.get(s, []):
            c = byid.get(c)
            if c is None or c.props[2] != "Cluster" or c.get("Indexes") is None:
                continue
            bone = next(byid[b] for b in down.get(c.props[0], []) if b in byid and byid[b].name == "Model")
            link = _mat(c.val("TransformLink"))
            offset = np.linalg.inv(link) @ link @ _mat(c.val("Transform"))
            bones.append((bone.props[1].split("\0")[0], _FLIP @ offset @ _FLIP))
            clusters.append((np.asarray(c.val("Indexes")), np.asarray(c.val("Weights"))))
    f = np.array([1, 1, -1])
    m = _build(pos * f, pvi[tri], None if nrm is None else nrm * f, uv, bones, clusters, _FLIP @ world @ _FLIP)
    m.unit = unit
    return m


def load_mesh(path):
    return x_mesh(read_x(path)) if str(path).lower().endswith(".x") else fbx_mesh(read_fbx(path))
