"""Draw a survivor's look from the game's own files, without the game, a GPU or a window: numpy and Pillow only.

    Assets([mod media folders..., game media folder])   finds items, clothing, models and textures (the first folder wins)
    render(assets, look, ...)                            -> RGBA picture with a clear background

How a character is put together (which clothes hide which skin, hair under hats, tint, blood) follows the game's own
rules as read in 42.23: PopTemplateManager, ModelInstanceTextureCreator, CharacterMask. The code is ours. Pictures made
of game or mod art must not go into this public repository.
"""
import os
import re
import xml.etree.ElementTree as ET
from functools import lru_cache

import numpy as np
from PIL import Image

import look_models as LM

PARTS = ["Head", "Torso", "Pelvis", "LeftArm", "LeftHand", "RightArm", "RightHand", "LeftLeg", "LeftFoot", "RightLeg",
         "RightFoot", "Dress", "Chest", "Waist", "Belt", "Crotch"]
SPLIT = {1: (12, 13), 2: (14, 15)}                    # torso = chest + waist, pelvis = belt + crotch
LEAVES = [i for i in range(16) if i not in SPLIT]
BLOOD = ["HandL", "HandR", "LArmL", "LArmR", "UArmL", "UArmR", "Chest", "Stomach", "Head", "Neck", "Groin", "ULegL",
         "ULegR", "LLegL", "LLegR", "FootL", "FootR", "Back"]
BODY_MASKS = "media/textures/body/masks"


def _norm(p):
    return p.replace("\\", "/").strip().lower()


def _pairs(text):
    return {k.strip().lower(): v.strip() for k, _, v in (e.partition("=") for e in text.split(",")) if v}


def _turn(kv):
    """An attachment's place: offset, then turns about x, y, z (degrees), then scale."""
    def three(k, d):
        return [float(v) for v in kv.get(k, d).split()]
    x, y, z = np.radians(three("rotate", "0 0 0"))
    cx, sx, cy, sy, cz, sz = np.cos(x), np.sin(x), np.cos(y), np.sin(y), np.cos(z), np.sin(z)
    m = np.eye(4)
    m[:3, :3] = (np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]]) @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
                 @ np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])) * float(kv.get("scale", 1))
    m[:3, 3] = three("offset", "0 0 0")
    return m


class Assets:
    """Where things are. Later: the same index made once from the server's mod list."""

    def __init__(self, roots):
        self.files, self.items, self.models = {}, {}, {}
        self.decals, self.hung, self.held = {}, {}, {}
        self.missing = []
        for root in reversed(roots):
            for sub in ("models_X", "textures", "clothing", "hairStyles", "anims_X"):
                for d, _, names in os.walk(os.path.join(root, sub)):
                    rel = _norm(os.path.relpath(d, root))
                    for n in names:
                        self.files[f"media/{rel}/{n.lower()}"] = os.path.join(d, n)
            for d, _, names in os.walk(os.path.join(root, "scripts")):
                for n in names:
                    if n.endswith(".txt"):
                        self._script(os.path.join(d, n))
        self.hair, self.beards = {}, {}               # every mod adds its own styles to the game's
        for root in reversed(roots):
            self.hair |= self._styles(os.path.join(root, "hairStyles/hairStyles.xml"))
            self.beards |= self._styles(os.path.join(root, "hairStyles/beardStyles.xml"))
        for key, path in self.files.items():
            if key.startswith("media/clothing/clothingdecals/"):
                e = ET.parse(path).getroot()
                self.decals[key.rsplit("/", 1)[1][:-4]] = (e.findtext("texture"),) + tuple(
                    int(e.findtext(k) or 0) for k in ("x", "y", "width", "height"))
        self.hide = set()
        for root in reversed(roots):
            p = os.path.join(root, "lua/shared/NPCs/AttachedLocations.lua")
            if os.path.isfile(p):
                self.hung |= dict(re.findall(r'getOrCreateLocation\("([^"]+)"\):setAttachmentName\("([^"]+)"\)',
                                             open(p, encoding="utf8", errors="replace").read()))
            p = os.path.join(root, "lua/shared/NPCs/BodyLocations.lua")
            if os.path.isfile(p):
                t = open(p, encoding="utf8", errors="replace").read()
                self.hide |= {(a.replace("_", "").lower(), b.replace("_", "").lower()) for a, b in re.findall(
                    r"^\s*\w+:setHideModel\(\s*ItemBodyLocation\.(\w+)\s*,\s*ItemBodyLocation\.(\w+)", t, re.M)}

    def _script(self, path):
        t = open(path, encoding="utf8", errors="replace").read()
        if not re.search(r"ClothingItem|WeaponSprite|(?m:^\s*model\s)", t):
            return
        t = re.sub(r"/\*.*?\*/", "", t, flags=re.S)
        for mod in re.split(r"(?m)^\s*module\s+", t)[1:]:
            module = re.match(r"[\w\-]+", mod).group(0)
            for m in re.finditer(r"(?m)^\s*model\s+([\w\-]+)\s*\{((?:[^{}]|\{[^{}]*\})*)\}", mod):
                own = re.sub(r"attachment\s+[\w\-]+\s*\{[^}]*\}", "", m.group(2))
                self.models[m.group(1).lower()] = (_pairs(own), {
                    a.lower(): _pairs(b) for a, b in re.findall(r"attachment\s+([\w\-]+)\s*\{([^}]*)\}", m.group(2))})
            for m in re.finditer(r"(?m)^\s*item\s+([\w\-]+)\s*\{([^}]*)\}", mod):
                kv = _pairs(m.group(2))
                held = kv.get("weaponsprite") or kv.get("staticmodel")
                if held:
                    self.held[f"{module}.{m.group(1)}"] = held.split(".")[-1].lower()
                if "clothingitem" in kv:
                    loc = kv.get("bodylocation") or kv.get("canbeequipped") or ""
                    self.items[f"{module}.{m.group(1)}"] = (kv["clothingitem"], loc.split(":")[-1].replace("_", "").lower())

    def _styles(self, path):
        out = {}
        if os.path.isfile(path):
            for e in ET.parse(path).getroot():
                out[(e.tag, e.findtext("name"))] = {
                    "model": e.findtext("model") or "", "tex": e.findtext("texture") or "",
                    "alt": {(a.get("category") or "").lower(): a.get("style") for a in e.findall("alternate")}}
        return out

    @lru_cache(256)
    def clothing(self, name):
        p = self.files.get(f"media/clothing/clothingitems/{name.lower()}.xml")
        if not p:
            self.missing.append(f"clothing {name}")
            return None
        t = open(p, encoding="utf-8-sig", errors="replace").read()
        r = ET.fromstring(t[t.index("<clothingItem"):])

        def one(k, d=""):
            return (r.findtext(k) or d).strip()

        def many(k):
            return [e.text.strip() for e in r.findall(k) if e.text]
        return {"m": one("m_MaleModel"), "f": one("m_FemaleModel"), "bone": one("m_AttachBone"),
                "hat": one("m_HatCategory").lower(), "masks": [int(v) for v in many("m_Masks")],
                "folder": _norm(one("m_MasksFolder", BODY_MASKS)), "under": _norm(one("m_UnderlayMasksFolder", BODY_MASKS)),
                "tex": many("textureChoices"), "base": many("m_BaseTextures"),
                "tint": one("m_AllowRandomTint").lower() == "true", "hue": one("m_AllowRandomHue").lower() == "true"}

    @lru_cache(64)
    def picture(self, key):
        p = self.files.get(_norm(key))
        if not p:
            self.missing.append(key)
            return None
        return np.asarray(Image.open(p).convert("RGBA"), np.float32) / 255

    @lru_cache(64)
    def mesh(self, name):
        name = re.sub(r"^(\w+:)?(media/)?(models_x/)?", "", _norm(name))
        name = re.sub(r"\.(x|fbx|glb)$", "", name)
        for ext in (".fbx", ".x"):                    # (the game's order; .glb: not read yet)
            p = self.files.get(f"media/models_x/{name}{ext}")
            if p:
                return LM.load_mesh(p)
        self.missing.append(f"model {name}")
        return None


# ------------------------------------------------------------------ textures, as the game mixes them
def _fit(a, n):
    if a.shape[0] == n and a.shape[1] == n:
        return a
    img = Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8), "RGBA").resize((n, n), Image.BILINEAR)
    return np.asarray(img, np.float32) / 255


def _over(dst, src, alpha):
    a = alpha[..., None]
    dst[..., :3] = src[..., :3] * a + dst[..., :3] * (1 - a)
    dst[..., 3] = alpha + dst[..., 3] * (1 - alpha)


def _visible(assets, mask, folder, n):
    if all(mask[i] for i in LEAVES):
        return np.ones((n, n), np.float32)
    out = np.zeros((n, n), np.float32)
    for i in LEAVES:
        if mask[i]:
            m = assets.picture(f"{folder}/{PARTS[i]}.png")
            if m is not None:
                out = np.maximum(out, _fit(m, n)[..., 3])
    return out


def _stain(assets, dst, amounts, dirt):
    n = dst.shape[0]
    o = assets.picture("media/textures/bloodtextures/" + ("grimeoverlay.png" if dirt else "bloodoverlay.png"))
    if o is None:
        return
    o = _fit(o, n)
    for part, x in amounts.items():
        m = assets.picture(f"media/textures/bloodtextures/bloodmask{part}.png")
        if m is None or x <= 0:
            continue
        fa = (1 - (1 - o[..., 3]) ** 3) * (1 - (1 - _fit(m, n)[..., 3]) ** 3)
        x = min(x, 1.0)
        fa = np.clip(fa - (1 - x), 0, 1) / x
        col = o[..., :3].copy()
        if not dirt:
            col[..., 0] = 0.5
        dst[..., :3] = np.clip(col * fa[..., None] * dst[..., :3] + dst[..., :3] * (1 - fa[..., None]), 0, 1)


def _hide(mask, parts):
    for p in parts:
        for i in SPLIT.get(p, (p,)):
            mask[i] = False


def dress(assets, look):
    """The look -> [(mesh, bone, picture, tint)], body first."""
    female = bool(look.get("female"))
    worn = []
    for w in look.get("worn", []):
        it = assets.items.get(w["type"])
        c = assets.clothing(it[0]) if it else None
        if c is None:
            assets.missing.append(f"item {w['type']}")
            continue
        worn.append((w, c, it[1]))
    locs = [loc for _, _, loc in worn]
    worn = [e for e in worn if not any((o, e[2]) in assets.hide for o in locs)]

    mask, folder = [True] * 16, BODY_MASKS
    plan = []
    for w, c, _ in reversed(worn):                    # the outermost first: it hides what is under it
        mine, f = list(mask), c["folder"]
        if f == BODY_MASKS:
            f = folder
        if f == "none" or "clothes/hat/masks" in f:
            mine = [True] * 16
        plan.append((w, c, mine, f))
        _hide(mask, c["masks"])
        if c["under"] != BODY_MASKS:
            folder = c["under"]

    skin = assets.picture(f"media/textures/body/{look['skin']}.png")
    pics, out = [], []
    for w, c, m, f in plan:
        model = c["f" if female else "m"]
        names = c["tex"] if model else c["base"]
        if not names:
            continue
        i = w.get("tex" if model else "base", 0)
        t = assets.picture(f"media/textures/{names[i if 0 <= i < len(names) else 0]}.png")
        if t is None:
            continue
        tint = np.array(w.get("tint") or (1, 1, 1), np.float32) if c["tint"] or w.get("dyed") else np.ones(3, np.float32)
        pics.append((w, c, m, f, model, t, tint))
    n = max([skin.shape[0]] + [p[5].shape[0] for p in pics if not p[4]])
    body = _fit(skin, n).copy()
    _stain(assets, body, look.get("dirt", {}), True)
    _stain(assets, body, look.get("blood", {}), False)
    vis = _visible(assets, mask, folder, n)
    skin_only = body
    body = np.zeros_like(body)
    _over(body, skin_only, skin_only[..., 3] * vis)
    for w, c, m, f, model, t, tint in reversed(pics):
        size = max(t.shape[0], 256)
        t = _fit(t, size).copy()
        if not model:
            t[..., :3] *= tint
        d = assets.decals.get((w.get("decal") or "").lower())
        d_pic = d and assets.picture(f"media/textures/{d[0]}.png")
        if d_pic is not None:                         # (placed on a 256 picture, counted from its bottom)
            k = size / 256
            x, y, dw, dh = (round(v * k) for v in (d[1], 256 - d[2] - d[4], d[3], d[4]))
            img = Image.fromarray((d_pic * 255).astype(np.uint8), "RGBA").resize((dw, dh), Image.BILINEAR)
            img = np.asarray(img, np.float32) / 255
            _over(t[y:y + dh, x:x + dw], img, img[..., 3])
        _stain(assets, t, w.get("dirt", {}), True)
        _stain(assets, t, w.get("blood", {}), False)
        if model:
            t[..., 3] *= _visible(assets, m, f, size)
            mesh = assets.mesh(model)
            if mesh is not None:
                out.append((mesh, c["bone"], t, tint))
        else:
            t = _fit(t, n)
            _over(body, t, t[..., 3] * _visible(assets, m, f, n))
    # in the hands, and hung on belt or back
    me = assets.models.get("femalebody" if female else "malebody", ({}, {}))[1]
    for h in look.get("held", []):
        spot = {"primary": "Bip01_Prop1", "secondary": "Bip01_Prop2"}.get(h["at"]) or assets.hung.get(h["at"], "")
        own, marks = assets.models.get(assets.held.get(h["type"], ""), (None, None))
        mesh = own and assets.mesh(own.get("mesh", ""))
        t = own and assets.picture(f"media/textures/{own.get('texture') or own.get('mesh')}.png")
        if not mesh or t is None:
            assets.missing.append(f"held {h['type']}")
            continue
        at = me.get(spot.lower())
        out.append((mesh, (at["bone"] if at else spot, (_turn(at) if at else np.eye(4))
                           @ _turn(marks.get(spot.lower(), {})), float(own.get("scale", 1))), t, np.ones(3, np.float32)))
    first = assets.mesh("skinned/femalebody" if female else "skinned/malebody")
    out.insert(0, (first, "", body, np.ones(3, np.float32)))

    if mask[0]:
        hat = next((c["hat"] for _, c, _ in worn if c["hat"] and c["hat"] != "nobeard"), None)
        nobeard = any("nobeard" in c["hat"] for _, c, _ in worn)
        for what, table, tag in (("hair", assets.hair, "female" if female else "male"), ("beard", assets.beards, "style")):
            h = look.get(what)
            s = h and table.get((tag, h["style"]))
            if not s or (what == "beard" and (female or nobeard)):
                continue
            if what == "hair" and hat is not None:
                s = table.get((tag, "Bald")) if "nohair" in hat else table.get((tag, s["alt"].get(hat) or s["alt"].get("default")), s)
            if s and s["model"]:
                mesh, t = assets.mesh(s["model"]), assets.picture(f"media/textures/{s['tex']}.png")
                if mesh is not None and t is not None:
                    out.append((mesh, "", t, np.array(h["color"], np.float32)))
    return out


# ------------------------------------------------------------------ pose
def skeleton(assets, look, anim, at):
    p = assets.files["media/models_x/skinned/" + ("femalebody.x" if look.get("female") else "malebody.x")]
    pose = LM.x_pose(LM.read_x(assets.files[f"media/anims_x/bob/{anim.lower()}.x"]), at)
    world, names = [], {}
    for name, parent, local in LM.x_skeleton(LM.read_x(p)):
        names[name] = len(world)
        world.append((world[parent] if parent >= 0 else np.eye(4)) @ pose.get(name, local))
    return {n: world[i] for n, i in names.items()}


def place(mesh, bone, bones):
    """-> corners and normals in the world."""
    one = np.ones(mesh.pos.shape[:2] + (1,))
    p = np.concatenate([mesh.pos, one], 2)
    if bone or not mesh.bones:
        extra, scale = np.eye(4), 1
        if isinstance(bone, tuple):
            bone, extra, scale = bone
        m = bones.get(bone or "Bip01", np.eye(4)) @ extra @ mesh.transform @ np.diag([scale, scale, scale, 1])
        return (p @ m.T)[..., :3], mesh.nrm @ m[:3, :3].T
    pal = np.stack([bones.get(n, np.eye(4)) @ o for n, o in mesh.bones] + [np.eye(4)] * 4)
    m = np.einsum("tck,tckij->tcij", mesh.weights, pal[mesh.idx])
    return np.einsum("tcij,tcj->tci", m, p)[..., :3], np.einsum("tcij,tcj->tci", m[..., :3, :3], mesh.nrm)


# ------------------------------------------------------------------ drawing
def _sample(tex, uv):
    h, w = tex.shape[:2]
    x, y = (uv[:, 0] % 1) * w - .5, (uv[:, 1] % 1) * h - .5
    x0, y0 = np.floor(x).astype(np.int32), np.floor(y).astype(np.int32)
    fx, fy = (x - x0)[:, None].astype(np.float32), (y - y0)[:, None].astype(np.float32)
    a, b, c, d = (tex[(y0 + j) % h, (x0 + i) % w] for j in (0, 1) for i in (0, 1))
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def _raster(scr, inv, w, h, zbuf, hit, step=250_000):
    """Triangles on the screen (T,3,2), 1/depth at the corners (T,3). hit(tri, bary) -> kept?; writes the nearest."""
    a, b, c = scr[:, 0], scr[:, 1], scr[:, 2]
    area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    lo = np.clip(np.floor(scr.min(1)), 0, [w, h]).astype(np.int64)
    hi = np.clip(np.ceil(scr.max(1)) + 1, 0, [w, h]).astype(np.int64)
    size = np.maximum(hi - lo, 0)
    count = np.where(np.abs(area) > 1e-9, size[:, 0] * size[:, 1], 0)
    order = np.flatnonzero(count)
    if not len(order):
        return
    # the two weights are planes over the screen, counted from the corner of the triangle's box
    with np.errstate(divide="ignore", invalid="ignore"):
        f = 1 / area
        dx1, dy1 = (c[:, 1] - a[:, 1]) * f, -(c[:, 0] - a[:, 0]) * f
        dx2, dy2 = -(b[:, 1] - a[:, 1]) * f, (b[:, 0] - a[:, 0]) * f
        ox, oy = lo[:, 0] + .5 - a[:, 0], lo[:, 1] + .5 - a[:, 1]
        plane = np.stack([dx1, dy1, ox * dx1 + oy * dy1, dx2, dy2, ox * dx2 + oy * dy2]).astype(np.float32)
    group = np.cumsum(count[order]) // step
    cuts = np.flatnonzero(np.diff(group)) + 1
    for t in np.split(order, cuts):
        n = count[t]
        tri = np.repeat(t.astype(np.int32), n)
        k = (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)).astype(np.int32)
        wide = np.repeat(size[t, 0].astype(np.int32), n)
        qy = k // wide
        qx = k - qy * wide
        g1, g2, g3, g4, g5, g6 = (np.repeat(e[t], n) for e in plane)
        w1 = g1 * qx + g2 * qy + g3
        w2 = g4 * qx + g5 * qy + g6
        ok = np.flatnonzero((w1 >= 0) & (w2 >= 0) & (w1 + w2 <= 1))
        tri, w1, w2 = tri[ok], w1[ok], w2[ok]
        px, py = qx[ok] + lo[tri, 0], qy[ok] + lo[tri, 1]
        i = inv[tri]
        q = i[:, 0] * (1 - w1 - w2) + i[:, 1] * w1 + i[:, 2] * w2
        at = py * w + px
        ok = q > zbuf[at]
        tri, at, q, w1, w2 = tri[ok], at[ok], q[ok], w1[ok], w2[ok]
        i = inv[tri]
        bary = np.stack([i[:, 0] * (1 - w1 - w2) / q, i[:, 1] * w1 / q, i[:, 2] * w2 / q], 1).astype(np.float32)
        keep = hit(tri, bary)
        if keep is not None:
            tri, at, q, bary = tri[keep], at[keep], q[keep], bary[keep]
        near = np.argsort(q, kind="stable")           # the nearest is written last
        at = at[near]
        zbuf[at] = q[near]
        hit.write(at, tri[near], bary[near])


class _Hit:
    def __init__(self, uv, tex, base, tid, bar):
        self.uv, self.tex, self.base, self.tid, self.bar = uv, tex, base, tid, bar

    def __call__(self, tri, bary):
        if self.tex is None:
            return None
        return _sample(self.tex[..., 3:], np.einsum("ij,ijk->ik", bary, self.uv[tri]))[:, 0] > .45

    def write(self, at, tri, bary):
        if self.tid is not None:
            self.tid[at] = tri + self.base
            self.bar[at] = bary[:, 1:]


LIGHTS = {  # direction the light comes from (right, up, toward the camera), colour
    "studio": {"key": ((-.55, .75, .75), (1.0, .95, .86)), "fill": ((.9, .2, .5), (.24, .28, .36)),
               "rim": ((.65, .55, -.9), (.55, .62, .75)), "ambient": (.33, .33, .37)},
    "warm": {"key": ((-.55, .7, .7), (1.08, .88, .62)), "fill": ((.9, .1, .5), (.24, .2, .2)),
             "rim": ((.7, .5, -.9), (.8, .5, .28)), "ambient": (.30, .27, .27)},
}


def render(assets, look, size=(600, 900), anim="Bob_Idle", at=0.0, yaw=20, pitch=4, view="body", light="studio", ss=2,
           info=None, props=()):
    """props: things standing round the figure, [(model in the game's scripts, right, forward, turn, scale)], in metres
    of the game's models (a person is about 1 high) and seen from the camera's side."""
    parts = dress(assets, look) if look else []            # no look: the props alone, as for a weapon's picture
    bones = skeleton(assets, look, anim, at) if look else {}
    P, N, UV, meta, base = [], [], [], [], 0
    for mesh, bone, tex, tint in parts:
        p, n = place(mesh, bone, bones)
        P.append(p), N.append(n), UV.append(mesh.uv.astype(np.float32))
        meta.append((base, len(p), tex, tint))
        base += len(p)
    figure = base
    floor = min((p[..., 1].min() for p in P), default=0.0)
    ca, sa = np.cos(np.radians(yaw + 180)), np.sin(np.radians(yaw + 180))
    for name, side, ahead, turn, scale in props:
        own = (assets.models.get(name.lower()) or [{}])[0]
        if "mesh" not in own:                    # a model made from another one, or none of that name
            assets.missing.append(name) if isinstance(assets.missing, list) else assets.missing.add(name)
            continue
        mesh, tex = assets.mesh(own["mesh"]), assets.picture(f"media/textures/{own.get('texture') or own['mesh']}.png")
        if mesh is None or tex is None:
            continue
        size_ = scale * float(own.get("scale", 1))
        m = mesh.transform @ np.diag([size_, size_, size_, 1.0])
        t = np.radians(turn)
        spin = np.array([[np.cos(t), 0, np.sin(t)], [0, 1, 0], [-np.sin(t), 0, np.cos(t)]])
        p = (np.concatenate([mesh.pos, np.ones(mesh.pos.shape[:2] + (1,))], 2) @ m.T)[..., :3] @ spin.T
        p -= [(p[..., 0].min() + p[..., 0].max()) / 2, p[..., 1].min(), (p[..., 2].min() + p[..., 2].max()) / 2]
        p += [-ca * side + sa * ahead, floor, sa * side + ca * ahead]
        P.append(p), N.append(mesh.nrm @ (spin @ m[:3, :3]).T), UV.append(mesh.uv.astype(np.float32))
        meta.append((base, len(p), tex, np.ones(3, np.float32)))
        base += len(p)
    pos, nrm, uv = np.concatenate(P), np.concatenate(N), np.concatenate(UV)
    # the camera: the figure looks along -z; yaw 0 is its front
    ya, pi = np.radians(yaw + 180), np.radians(pitch)
    back = np.array([np.sin(ya) * np.cos(pi), np.sin(pi), np.cos(ya) * np.cos(pi)])
    right = np.cross(-back, [0, 1, 0])
    right = -right / np.linalg.norm(right)            # (left-handed space)
    up = np.cross(-back, right)
    cam = np.stack([right, up, back])
    v = pos @ cam.T
    all_v, v = v, v[:figure or None]                          # the picture is set by the figure alone
    w, h = size[0] * ss, size[1] * ss
    if view == "bust":
        head = cam @ bones["Bip01_Head"][:3, 3]
        near = v[np.abs(v[..., 1] - head[1]) < .17]
        cx, top = head[0], near[:, 1].max()
        span = .44
        lo_y, hi_y = top - span * .93, top + span * .07
    else:
        lo_y, hi_y = v[..., 1].min() - .02, v[..., 1].max() + .02
        cx = (v[..., 0].min() + v[..., 0].max()) / 2
        wide = (v[..., 0].max() - v[..., 0].min() + .04) * h / w
        if wide > hi_y - lo_y:
            hi_y, lo_y = (hi_y + lo_y + wide) / 2, (hi_y + lo_y - wide) / 2
    v = all_v
    dist = 4.2 if view == "body" else 2.4
    scale = h / (hi_y - lo_y)
    cy = (lo_y + hi_y) / 2
    depth = dist - v[..., 2]
    f = dist / depth
    scr = np.stack([w / 2 + (v[..., 0] - cx) * f * scale, h / 2 - (v[..., 1] - cy) * f * scale], 2)
    zbuf = np.zeros(w * h)
    tid, bar = np.full(w * h, -1, np.int32), np.zeros((w * h, 2), np.float32)
    for start, n, tex, _ in meta:
        s = slice(start, start + n)
        _raster(scr[s], 1 / depth[s], w, h, zbuf, _Hit(uv[s], tex, start, tid, bar))

    rig = LIGHTS[light]

    def world(d):
        d = np.asarray(d, float) @ cam
        return d / np.linalg.norm(d)
    # a shadow from the main light
    key = world(rig["key"][0])
    r2 = np.cross(key, [0, 1, 0])
    r2 /= np.linalg.norm(r2)
    sm = np.stack([r2, np.cross(r2, key), key])
    q = pos @ sm.T
    lo, hi = q.reshape(-1, 3).min(0) - .01, q.reshape(-1, 3).max(0) + .01
    S = 768
    k = S / max(hi[0] - lo[0], hi[1] - lo[1])
    sz = np.zeros(S * S)
    _raster((q[..., :2] - lo[:2]) * k, 1 / (hi[2] + 1 - q[..., 2]), S, S, sz, _Hit(None, None, 0, None, None))

    at = np.flatnonzero(tid >= 0)
    t = tid[at]
    b = np.concatenate([1 - bar[at].sum(1, keepdims=True), bar[at]], 1)
    n = np.einsum("ij,ijk->ik", b, nrm[t])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    n[(n @ back) < -.15] *= -1
    p = np.einsum("ij,ijk->ik", b, pos[t])
    tuv = np.einsum("ij,ijk->ik", b, uv[t])
    col = np.zeros((len(at), 3), np.float32)
    for start, cnt, tex, tint in meta:
        m = (t >= start) & (t < start + cnt)
        col[m] = _sample(tex[..., :3], tuv[m]) * tint
    q = (p + n * .006) @ sm.T
    sx, sy, me = (q[:, 0] - lo[0]) * k, (q[:, 1] - lo[1]) * k, 1 / (hi[2] + 1 - q[:, 2])
    lit = np.zeros(len(at), np.float32)
    for dx in (-1.6, 0, 1.6):
        for dy in (-1.6, 0, 1.6):
            i = np.clip((sy + dy).astype(int), 0, S - 1) * S + np.clip((sx + dx).astype(int), 0, S - 1)
            lit += sz[i] <= me + .004
    lit /= 9
    # creases: darker where the neighbourhood stands nearer to the camera
    z = np.where(tid >= 0, dist - 1 / np.maximum(zbuf, 1e-9), -9).reshape(h, w).astype(np.float32)
    lowz = z[:h // 4 * 4, :w // 4 * 4].reshape(h // 4, 4, w // 4, 4)
    cover = (lowz > -8).mean((1, 3))
    mean = np.where(cover > 0, np.where(lowz > -8, lowz, 0).sum((1, 3)) / np.maximum((lowz > -8).sum((1, 3)), 1), 0)
    r = max(2, int(scale * .022 / 4))

    def blur(a):
        for axis in (0, 1):
            c = np.cumsum(np.pad(a, [(r + 1, r) if i == axis else (0, 0) for i in (0, 1)], mode="edge"), axis, np.float64)
            hi, lo = (c[2 * r + 1:], c[:-2 * r - 1]) if axis == 0 else (c[:, 2 * r + 1:], c[:, :-2 * r - 1])
            a = (hi - lo) / (2 * r + 1)
        return a.astype(np.float32)
    near = blur(mean * cover) / np.maximum(blur(cover), 1e-3)
    near = np.asarray(Image.fromarray(near, "F").resize((w, h), Image.BILINEAR), np.float32).reshape(-1)[at]
    ao = 1 - np.clip((near - z.reshape(-1)[at]) * 14, 0, .5)
    L = np.tile(np.array(rig["ambient"], np.float32), (len(at), 1)) * (.75 + .25 * n[:, 1:2])
    L += np.clip(n @ key, 0, 1)[:, None] * lit[:, None] * np.array(rig["key"][1]) * .82
    L += np.clip(n @ world(rig["fill"][0]), 0, 1)[:, None] * np.array(rig["fill"][1])
    rim = np.clip(n @ world(rig["rim"][0]), 0, 1) * (1 - np.clip(n @ back, 0, 1)) ** 1.5
    L += rim[:, None] * np.array(rig["rim"][1]) * 1.4
    c = np.clip(col * L * ao[:, None] * 1.12, 0, 1)
    pic = np.zeros((h * w, 4), np.float32)
    pic[at, :3], pic[at, 3] = c, 1
    pic = pic.reshape(h, w, 4).reshape(size[1], ss, size[0], ss, 4).mean((1, 3))
    pic[..., :3] /= np.maximum(pic[..., 3:], 1e-6)
    if info is not None:
        info.update(triangles=len(pos), parts=len(meta), pixels=len(at))
    return Image.fromarray((np.clip(pic, 0, 1) * 255 + .5).astype(np.uint8), "RGBA")
