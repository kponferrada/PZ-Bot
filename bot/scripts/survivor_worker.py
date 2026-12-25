"""The process that draws: survivor cards, the people on them, and the pictures of the survivor studio.

`survivor_draw.py` starts it with the bot's own Python and talks to it over stdin and stdout; it is not run by hand.
A request is one line of JSON. The answer is one line of JSON ({"id", "ok", "size", "kind", ...}) and then `size` bytes.

It is a process of its own because drawing takes seconds of a whole core and up to about 350 MB: here it runs at low
priority, a crash does not touch the bot, and it is stopped when nobody asks for pictures.

    python scripts/survivor_worker.py <folder for drawn people> [<media folder> ...]
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sys
import time
from pathlib import Path

for _n in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_n, "1")                             # one core is enough: the bot shares the machine

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE / "survivor_cards"), str(HERE)]

from PIL import Image, ImageDraw, ImageOps  # noqa: E402

import look_render as R  # noqa: E402
import materials as M  # noqa: E402
import survivor_studio as S  # noqa: E402
import templates as T  # noqa: E402

VERSION = 1                                                    # goes up when the same look must be drawn anew
LYING = ("On the back", "On the front")                        # not on a card where one stands
KEPT = 400                                                     # drawn people kept on disk (about 0.3 MB each)
# where each picture of a card goes, when the place has another name than the shot
PLACE = {("board", k): "leader" for k in T.BOARDS}


class Drawer:
    def __init__(self, cache, roots):
        self.cache, self.roots = Path(cache), [r for r in roots if os.path.isdir(r)]
        self.cache.mkdir(parents=True, exist_ok=True)
        self._closet = self._studio = None

    @property
    def closet(self):
        if self._closet is None:
            if not self.roots:
                raise S.Refused("The survivor's clothes are not on this server yet.")
            self._closet = S.Closet(self.roots)
        return self._closet

    @property
    def studio(self):
        self._studio = self._studio or S.Studio(self.closet)
        return self._studio

    # ---- people ------------------------------------------------------------------------

    def person(self, look, shot, pose="", at=0):
        """A look as `shot` wants it, in the pose of a studio design; drawn once, then kept."""
        look, at = self.closet.clean(look), S.number(at, 0, 1, 0)
        anim = None if "anim" in T.SHOTS[shot] or pose in LYING else self.closet.poses.get(pose)
        want = json.dumps([VERSION, shot, look, *([anim, at] if anim else [])], sort_keys=True).encode()
        p = self.cache / f"{hashlib.sha256(want).hexdigest()[:32]}.png"
        if p.is_file():
            os.utime(p)
            return Image.open(p).convert("RGBA")
        opt = {**T.SHOTS[shot], **({"anim": anim, "at": at} if anim else {})}
        im = R.render(self.closet.assets, look, opt.pop("size"), ss=1, **opt)
        tmp = p.with_suffix(".tmp")
        im.save(tmp, "PNG", compress_level=3)
        os.replace(tmp, p)
        self.tidy()
        return im

    def thing(self, name):
        """The picture of a weapon by its English name or its item id."""
        a, name = self.closet.assets, str(name).lower()
        key = next((k for k, v in self.closet.held.items() if name in (v["name"].lower(), k.lower(), k.split(".")[-1].lower())), None)
        if not key:
            return None
        opt = dict(T.SHOTS["prop"])
        return R.render(a, None, opt.pop("size"), ss=2, props=[(a.held[key], 0, 0, 0, 1)], **opt)

    def tidy(self):
        files = sorted(self.cache.glob("*.png"), key=lambda p: p.stat().st_mtime)
        for p in files[:-KEPT]:
            p.unlink(missing_ok=True)

    # ---- requests ------------------------------------------------------------------------

    def card(self, ask):
        """`cast`: {place: {name, look, face}}. What cannot be drawn in `seconds` gets the Discord picture."""
        end, shots, late = time.monotonic() + ask.get("seconds", 10), {}, []
        card = ask["card"]
        for place, who in ask.get("cast", {}).items():
            shot, im = PLACE.get((card, place), place), None
            if who.get("look") and self.roots:
                if time.monotonic() < end:
                    im = attempt(self.person, who["look"], shot, who.get("pose"), who.get("at"))
                else:
                    late.append(place)
            shots[place] = im or stand_in(who.get("name") or "?", who.get("face"), T.SHOTS[shot]["size"])
        if ask.get("prop") and self.roots:
            shots["prop"] = attempt(self.thing, ask["prop"])
        out = io.BytesIO()
        T.draw(card, ask["record"], {k: v for k, v in shots.items() if v}).save(out, "JPEG", quality=88, optimize=True)
        return out.getvalue(), {"kind": "image/jpeg", "late": late}

    def catalog(self, _ask):
        c = self.closet.catalog()
        c.pop("designs")
        return json.dumps(c, separators=(",", ":")).encode(), {"kind": "application/json"}

    def clean(self, ask):
        return json.dumps(self.closet.clean(ask.get("look"))).encode(), {"kind": "application/json"}

    def picture(self, ask):
        data, kind = S.packed(self.studio.picture(ask), ask.get("size"))
        return data, {"kind": kind}

    def tried(self, ask):
        out = io.BytesIO()
        self.studio.card(ask).save(out, "JPEG", quality=86)
        return out.getvalue(), {"kind": "image/jpeg"}


def attempt(f, *args):
    try:
        return f(*args)
    except Exception as e:                                     # noqa: BLE001  one odd item must not cost the card
        print(f"not drawn: {type(e).__name__}: {e}")
        return None


def stand_in(name, face, size):
    """The Discord picture as a print, else the first letter of the name."""
    w, h = size
    q = min(w, round(h * .62))
    if face:
        try:
            im = ImageOps.fit(Image.open(io.BytesIO(base64.b64decode(face))).convert("RGB"), (q, q), Image.LANCZOS)
        except Exception:                                      # noqa: BLE001  not a picture
            face = None
    if not face:
        tone = M.RANKS[sum(map(ord, name)) % 6 + 1].rgb
        im = Image.new("RGB", (q, q), M.mix(tone, M.INK, .45))
        first = next((c for c in name if c.isalnum()), "?").upper()
        ImageDraw.Draw(im).text((q / 2, q / 2), first, fill=M.CREAM, font=M.font("s", round(q * .6)), anchor="mm")
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    out.paste(im, ((w - q) // 2, h - q - round(h * .12)))
    return out


def main():
    pipe, sys.stdout = sys.stdout.buffer, sys.stderr           # prints must never get between the answers
    if hasattr(os, "nice"):
        os.nice(10)
    drawer = Drawer(sys.argv[1], sys.argv[2:])
    work = {n: getattr(drawer, n) for n in ("card", "catalog", "clean", "picture", "tried")}
    for line in sys.stdin.buffer:
        ask, data = {}, b""
        try:
            ask = json.loads(line)
            data, head = work[ask["do"]](ask)
            head |= {"ok": True}
        except S.Refused as e:
            head = {"ok": False, "refused": str(e)}
        except Exception as e:                                 # noqa: BLE001
            print(f"{ask.get('do')}: {type(e).__name__}: {e}")
            head = {"ok": False, "error": type(e).__name__}
        pipe.write(json.dumps({**head, "id": ask.get("id"), "size": len(data)}).encode() + b"\n" + data)
        pipe.flush()


if __name__ == "__main__":
    main()
