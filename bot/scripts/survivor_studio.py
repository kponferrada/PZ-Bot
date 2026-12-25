"""Survivor studio: dress and pose a survivor in the browser, and keep the design and its picture.

    python scripts/survivor_studio.py --media <game's media folder> [<mod's media folder> ...]
    python scripts/survivor_studio.py                      the folders of the last time

It answers this computer only. Designs (the same "look" the cards use) and pictures are
kept in bot/studio, which git ignores: the pictures show the game's and mods' art and must not go into the repository.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE / "survivor_cards")]

from PIL import Image  # noqa: E402

import draft_cards  # noqa: E402
import look_render as R  # noqa: E402
import materials as M  # noqa: E402
import templates as T  # noqa: E402

KEEP = HERE.parent / "studio"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _\-]{0,47}")
POSES = {
    "Standing": "Bob_Idle", "Shifting weight": "Bob_EmoteShiftWeight", "Shifting weight, two hands": "Bob_EmoteShiftWeight2H",
    "Thumbs up": "Bob_EmoteThumbsUp", "Thumbs down": "Bob_EmoteThumbsDown", "Waving": "Bob_EmoteWaveHi", "Waving goodbye": "Bob_EmoteWaveBye",
    "Salute": "Bob_EmoteSalute_Casual", "Formal salute": "Bob_EmoteSalute_Formal", "Clapping": "Bob_EmoteClap", "Shrug": "Bob_EmoteShrug",
    "Come here": "Bob_EmoteComeHere", "Stop": "Bob_EmoteStop", "Shouting": "Bob_EmoteShout", "Hands up": "Bob_EmoteSurrender",
    "Undecided": "Bob_EmoteUndecided", "Stretching": "Bob_EmoteTiredStretch", "Wiping the brow": "Bob_EmoteWipeBrow", "Out of breath": "Bob_EmoteBentDouble",
    "Shivering": "Bob_EmoteShiver", "On the back": "Bob_Deadbody_OnBack", "On the front": "Bob_Deadbody_OnFront",
}
BACKDROPS = {"Clear": None, "Paper": "paper", "Boards": "boards", "Height wall": "wall", "Studio grey": (142, 138, 130),
             **{M.RANKS[i].name: M.mix(M.RANKS[i].rgb, M.INK, .3) for i in range(1, 7)}}
SIZES = {"quick": (210, 315, 1), "preview": (420, 630, 1), "sharp": (420, 630, 2), "share": (800, 1200, 1), "large": (1200, 1800, 2)}
SEEN_ON = {"memorial": "portrait", "milestone": "face", "id": "figure", "resident": "figure"}


class Refused(ValueError):
    """What was asked for cannot be done; the text is shown in the page."""


# ---- what there is to choose from -------------------------------------------------------------------------------------

def words(name):
    """Hat_BaseballCap -> Baseball Cap (for what has no English name)."""
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name.split(".")[-1])
    return " ".join(name.replace("_", " ").split())


def english(roots):
    out = {}
    for root in reversed(roots):
        p = Path(root) / "lua/shared/Translate/EN/ItemName.json"
        if p.is_file():
            try:
                out |= {k.removeprefix("ItemName_"): v for k, v in json.loads(p.read_text(encoding="utf-8-sig")).items() if isinstance(v, str)}
            except ValueError:
                print(f"not read: {p}")
    return out


def draw_order(roots):
    """Body places, the innermost first, and which cannot be worn together: as the game and its mods declare them."""
    order, apart, label = [], set(), {}
    for root in reversed(roots):
        top = Path(root) / "lua/shared"
        for p in [top / "NPCs/BodyLocations.lua", *sorted(top.glob("*BodyLocations*.lua"))]:
            if not p.is_file():
                continue
            t = p.read_text(encoding="utf8", errors="replace")
            for loc in re.findall(r"getOrCreateLocation\(\s*ItemBodyLocation\.(\w+)", t):
                loc, label[loc.replace("_", "").lower()] = loc.replace("_", "").lower(), loc.replace("_", " ").capitalize()
                if loc not in order:
                    order.append(loc)
            for a, b in re.findall(r"^\s*\w+:setExclusive\(\s*ItemBodyLocation\.(\w+)\s*,\s*ItemBodyLocation\.(\w+)", t, re.M):
                a, b = a.replace("_", "").lower(), b.replace("_", "").lower()
                apart |= {(a, b), (b, a)}
    return order, apart, label


class Closet:
    """Everything a survivor can be made of, found once."""

    def __init__(self, roots):
        self.assets = a = R.Assets(roots)
        names = english(roots)
        self.order, self.apart, self.label = draw_order(roots)
        self.clothes, self.held = {}, {}
        for key, (item, loc) in a.items.items():
            c = a.clothing(item)
            if not loc or not c or not (c["m"] or c["f"] or c["base"]):
                continue
            self.clothes[key] = {"type": key, "name": names.get(key) or words(key), "loc": loc,
                                 "tex": max(1, len(c["tex"])), "base": max(1, len(c["base"])), "tint": c["tint"],
                                 "sexes": "".join(s for s in "mf" if c[s] or c["base"])}
        for key, model in a.held.items():
            if a.models.get(model, ({},))[0].get("mesh"):
                self.held[key] = {"type": key, "name": names.get(key) or words(key)}
        self.skins = sorted((re.sub("^(fe)?male", lambda m: m.group(0).capitalize(), Path(k).stem).replace("body", "Body") for k in a.files
                             if re.fullmatch(r"media/textures/body/(fe)?malebody\d\d\.png", k)), key=lambda s: (s[0], s))
        self.hair = {s: sorted(n for t, n in a.hair if t == s and n) for s in ("male", "female")}
        self.beards = sorted(n for t, n in a.beards if n)
        self.poses = {n: p for n, p in POSES.items() if f"media/anims_x/bob/{p.lower()}.x" in a.files}
        self.spots = ["primary", "secondary", *sorted(a.hung)]
        a.missing.clear()

    def layer(self, key):
        loc = self.clothes[key]["loc"]
        return self.order.index(loc) if loc in self.order else self.order.index("back") - .5 if "back" in self.order else 0

    def catalog(self):
        return {"clothes": sorted(self.clothes.values(), key=lambda c: c["name"].lower()), "held": sorted(self.held.values(), key=lambda c: c["name"].lower()),
                "order": self.order, "places": self.label, "apart": sorted(f"{a}|{b}" for a, b in self.apart), "skins": self.skins, "hair": self.hair, "beards": self.beards,
                "decals": sorted(self.assets.decals), "poses": list(self.poses), "spots": self.spots, "blood": R.BLOOD, "lights": list(R.LIGHTS),
                "backdrops": list(BACKDROPS), "cards": list(SEEN_ON), "designs": designs()}

    def clean(self, look):
        """A look from outside -> only what is known here, in the order it is worn."""
        if not isinstance(look, dict):
            raise Refused("That is not a design.")
        sex = "female" if look.get("female") else "male"
        out = {"female": sex == "female", "worn": [], "held": []}
        mine = [s for s in self.skins if s.lower().startswith(sex)]
        out["skin"] = look.get("skin") if look.get("skin") in mine else next(iter(mine), "")
        for what, styles in (("hair", self.hair[sex]), ("beard", [] if out["female"] else self.beards)):
            h = look.get(what)
            if isinstance(h, dict) and h.get("style") in styles:
                out[what] = {"style": h["style"], "color": colour(h.get("color"), (.2, .13, .09))}
        for what in ("blood", "dirt"):
            out[what] = stains(look.get(what))
        for w in listed(look.get("worn"))[:40]:
            c = isinstance(w, dict) and self.clothes.get(str(w.get("type")))
            if not c or any(v["type"] == c["type"] for v in out["worn"]):
                continue
            n = {"type": c["type"]}
            for k in ("tex", "base"):
                v = w.get(k)
                if isinstance(v, int) and 0 < v < c[k]:
                    n[k] = v
            if w.get("tint"):
                n["tint"] = colour(w["tint"], (1, 1, 1))
                n["dyed"] = True
            if w.get("decal") in self.assets.decals:
                n["decal"] = w["decal"]
            n |= {k: v for k in ("blood", "dirt") if (v := stains(w.get(k)))}
            out["worn"].append(n)
        out["worn"].sort(key=lambda w: self.layer(w["type"]))
        for h in listed(look.get("held"))[:12]:
            if isinstance(h, dict) and h.get("type") in self.held and h.get("at") in self.spots and h["at"] not in [v["at"] for v in out["held"]]:
                out["held"].append({"at": h["at"], "type": h["type"]})
        return out


def listed(v):
    return v if isinstance(v, list) else []


def number(v, least, most, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return min(most, max(least, v)) if v == v else default


def colour(v, default):
    v = v if isinstance(v, list) and len(v) == 3 else default
    return [round(number(c, 0, 1, 1), 3) for c in v]


def stains(v):
    return {k: round(number(a, 0, 1, 0), 2) for k, a in v.items() if k in R.BLOOD and number(a, 0, 1, 0) > 0} if isinstance(v, dict) else {}


# ---- pictures ---------------------------------------------------------------------------------------------------------

class Studio:
    def __init__(self, closet):
        self.closet, self.busy = closet, threading.Lock()

    def shot(self, look, size, ss, pose="Standing", at=0, yaw=20, pitch=4, view="body", light="studio"):
        anim = self.closet.poses.get(pose) or self.closet.poses.get("Standing") or "Bob_Idle"
        with self.busy:                                        # one at a time: the computer has other work
            self.closet.assets.missing.clear()
            return R.render(self.closet.assets, look, size, anim, at, yaw, pitch, view, light, ss)

    def picture(self, ask):
        look = self.closet.clean(ask.get("look"))
        w, h, ss = SIZES.get(ask.get("size"), SIZES["preview"])
        view = "bust" if ask.get("view") == "bust" else "body"
        im = self.shot(look, (w, h if view == "body" else round(w * 1.2)), ss, ask.get("pose"), number(ask.get("at"), 0, 1, 0),
                       number(ask.get("yaw"), -360, 360, 20), number(ask.get("pitch"), -30, 80, 4), view,
                       ask.get("light") if ask.get("light") in R.LIGHTS else "studio")
        return backdrop(im, ask.get("backdrop"), view)

    def card(self, ask):
        """The design on a card, beside sample figures."""
        card = ask.get("card")
        if card not in SEEN_ON:
            raise Refused("There is no such card.")
        slot, d = SEEN_ON[card], draft_cards.samples()[card]
        d.pop("shots", None)
        look, want = self.closet.clean(ask.get("look")), dict(T.SHOTS[SEEN_ON[card]])
        full = want.pop("view", "body") == "body"
        shots = {slot: self.shot(look, want["size"], 1, ask.get("pose"), number(ask.get("at"), 0, 1, 0), number(ask.get("yaw"), -360, 360, 20),
                                 want.get("pitch", 4), "body" if full else "bust", want.get("light", "studio"))}
        return T.draw(card, {**d, "sample": True}, shots)


def packed(im, size):
    """-> (bytes, content type). WebP on the way to the page: a tenth of a PNG, and it keeps what is clear."""
    out = io.BytesIO()
    if size in ("share", "large"):
        im.save(out, "PNG", optimize=True)
        return out.getvalue(), "image/png"
    im.save(out, "WEBP", quality=70 if size == "quick" else 84, method=1)
    return out.getvalue(), "image/webp"


def backdrop(im, name, view):
    b = BACKDROPS.get(name)
    if b is None:
        return im
    w, h = im.size
    if b == "wall":
        ground = M.Sheet(Image.new("RGB", (w, h), (164, 159, 143)))
        for i in range(12):
            y = round(h * (.04 + i * .083))
            ground.rule(0, y, w, (130, 125, 110), 2 if i % 2 else 1)
    elif isinstance(b, str):
        small = min(1, 900 / h)
        ground = getattr(M, b)(round(w * small), round(h * small)).convert("RGB")
        ground = M.Sheet(ground.resize((w, h), Image.LANCZOS))
    else:
        import numpy as np
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        a = np.array(b, np.float32) * (1.25 - .6 * np.hypot((xx - w * .4) / w, (yy - h * .3) / h))[..., None]
        ground = M.Sheet(Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)))
    ground.lay(im, w / 2, h / 2, 0, .8, h / 900)
    return ground.im


# ---- what is kept -------------------------------------------------------------------------------------------------------

def file_name(name):
    name = str(name or "").strip()
    if not NAME.fullmatch(name):
        raise Refused("Use letters, digits, spaces, - and _ for the name, 48 at most.")
    return name


def designs():
    return sorted(p.stem for p in (KEEP / "designs").glob("*.json"))


def save(folder, name, data):
    p = KEEP / folder / name
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return p


# ---- the page -----------------------------------------------------------------------------------------------------------

PAGE = HERE / "studio_page"
FILES = {"/": (PAGE / "index.html", "text/html; charset=utf-8"), "/studio.css": (PAGE / "studio.css", "text/css; charset=utf-8"),
         "/studio.js": (PAGE / "studio.js", "text/javascript; charset=utf-8"),
         "/oswald.ttf": (HERE.parent / "assets/fonts/Oswald.ttf", "font/ttf"),
         "/slab.ttf": (HERE.parent / "assets/fonts/RobotoSlab-Bold.ttf", "font/ttf")}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self' blob:; "
          "base-uri 'none'; form-action 'none'; frame-ancestors ")


class Handler(BaseHTTPRequestHandler):
    studio: Studio
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def reply(self, code, body, kind="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                     ("Content-Security-Policy", POLICY + "'none'")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def ours(self):
        """Only this page, on this computer: another site open in the browser must not reach in."""
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (not origin or origin.removeprefix("http://") in hosts)

    def do_GET(self):
        if not self.ours():
            return self.reply(403, {"error": "This computer only."})
        if self.path in FILES:
            p, kind = FILES[self.path]
            return self.reply(200, p.read_bytes(), kind)
        if self.path == "/api/start":
            return self.reply(200, {"mode": "local"})
        if self.path == "/api/catalog":
            return self.reply(200, self.studio.closet.catalog())
        self.reply(404, {"error": "Not here."})

    def do_POST(self):
        self.close_connection = True
        if not self.ours() or self.headers.get_content_type() != "application/json":
            return self.reply(403, {"error": "This page only."})
        size = int(number(self.headers.get("Content-Length"), 0, 1e12, 0))
        if not 0 < size <= 200_000:
            return self.reply(413, {"error": "Too large."})
        try:
            ask = json.loads(self.rfile.read(size))
            work = {"/api/render": self.render, "/api/card": self.card, "/api/save": self.save, "/api/open": self.open,
                    "/api/delete": self.delete, "/api/export": self.export}.get(self.path)
            if not work or not isinstance(ask, dict):
                return self.reply(404, {"error": "Not here."})
            self.reply(200, *work(ask))
        except Refused as e:
            self.reply(400, {"error": str(e)})
        except ValueError:
            self.reply(400, {"error": "That could not be read."})
        except ConnectionError:
            pass
        except Exception as e:                                 # noqa: BLE001  one odd model must not end the session
            print(f"{self.path}: {type(e).__name__}: {e}")
            self.reply(500, {"error": f"This could not be drawn ({type(e).__name__})."})

    def render(self, ask):
        size = ask.get("size") if ask.get("size") in ("quick", "sharp") else "preview"
        return packed(self.studio.picture({**ask, "size": size}), size)

    def card(self, ask):
        out = io.BytesIO()
        self.studio.card(ask).save(out, "JPEG", quality=88)
        return out.getvalue(), "image/jpeg"

    def save(self, ask):
        name = file_name(ask.get("name"))
        d = {"look": self.studio.closet.clean(ask.get("look")), "stage": stage(ask)}
        save("designs", f"{name}.json", json.dumps(d, indent=1).encode())
        return ({"saved": name, "designs": designs()},)

    def open(self, ask):
        p = KEEP / "designs" / f"{file_name(ask.get('name'))}.json"
        if not p.is_file():
            raise Refused("There is no design of that name.")
        d = json.loads(p.read_text(encoding="utf8"))
        return ({"look": self.studio.closet.clean(d.get("look")), "stage": stage(d.get("stage") or {})},)

    def delete(self, ask):
        name = file_name(ask.get("name"))
        (KEEP / "designs" / f"{name}.json").unlink(missing_ok=True)
        return ({"deleted": name, "designs": designs()},)

    def export(self, ask):
        name = file_name(ask.get("name"))
        out = io.BytesIO()
        if ask.get("card"):
            name += f" {ask['card']}"
            self.studio.card(ask).save(out, "PNG", optimize=True)
        else:
            self.studio.picture({**ask, "size": "large"}).save(out, "PNG", optimize=True)
        p = save("pictures", f"{file_name(name)}.png", out.getvalue())
        return ({"file": f"bot/studio/pictures/{p.name}"},)


def stage(d):
    return {"pose": d.get("pose") if d.get("pose") in POSES else "Standing", "at": number(d.get("at"), 0, 1, 0), "yaw": number(d.get("yaw"), -360, 360, 20),
            "pitch": number(d.get("pitch"), -30, 80, 4), "view": "bust" if d.get("view") == "bust" else "body",
            "light": d.get("light") if d.get("light") in R.LIGHTS else "studio", "backdrop": d.get("backdrop") if d.get("backdrop") in BACKDROPS else "Clear"}


def serve(studio, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), type("Page", (Handler,), {"studio": studio}))
    server.daemon_threads = True
    return server


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--media", nargs="+", help="media folders: the game's, and those of mods")
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)
    known = KEEP / "folders.json"
    roots = a.media or (json.loads(known.read_text(encoding="utf8")) if known.is_file() else None)
    if not roots:
        ap.error("give the game's media folder once: --media <...>/ProjectZomboid/media")
    lost = [r for r in roots if not os.path.isdir(r)]
    if lost:
        ap.error("not a folder: " + ", ".join(lost))
    game = [r for r in roots if os.path.isfile(os.path.join(r, "lua/shared/NPCs/BodyLocations.lua"))]
    if not game:
        ap.error("none of these is the game's own media folder")
    roots = [r for r in roots if r not in game] + game         # the first wins: mods before the game
    save("", "folders.json", json.dumps(roots, indent=1).encode())
    t = time.time()
    closet = Closet(roots)
    print(f"{len(closet.clothes)} clothes, {len(closet.held)} things to hold, read in {time.time() - t:.0f} s")
    server = serve(Studio(closet), a.port)
    url = f"http://127.0.0.1:{a.port}/"
    print(f"Survivor studio: {url}  (Ctrl+C ends it)")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
