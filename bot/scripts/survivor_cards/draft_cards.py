"""Fill the card templates with samples, to look at. Every name and figure here is made up.

    python draft_cards.py <folder with renders> <folder for the cards> [card ...]

The renders show the game's and mods' art: never commit them, nor cards made with them.
"""

import json
import random
import sys
from pathlib import Path

from PIL import Image

from templates import STEPS, draw

FILES = {"memorial": "1-memorial", "milestone": "2-milestone", "id": "3-barangay-id", "resident": "4-resident-record", "board": "5-notice-board",
         "treasury": "6-treasury"}


def purses(n=312):
    """Sample wallets; every figure on the treasury card is counted from them, as the real one will be."""
    rng = random.Random(11)
    v = sorted([0] * 38 + [round(min(41000, rng.lognormvariate(6.7, 1.45))) for _ in range(n - 38)], reverse=True)
    v[0] = 48250
    return v


def samples():
    d = json.loads(Path(__file__).with_name("samples.json").read_text(encoding="utf8"))
    own, t = purses(), d["treasury"]
    t["top"] = [[name, v] for name, v in zip(t["top"], own)]
    t["me"]["wallet"] = d["resident"]["wallet"] = own[21]
    t.update(wallets=len(own), total=sum(own), middle=own[len(own) // 2], spread=[sum(a <= v <= b for v in own) for _, a, b in STEPS],
             half=next(i for i in range(1, len(own)) if sum(own[:i]) * 2 >= sum(own)))
    d["board"]["boards"]["wallet"]["top"] = t["top"][:6]
    return d


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    pics, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for card, d in samples().items():
        if len(sys.argv) > 3 and card not in sys.argv[3:]:
            continue
        shots = {k: Image.open(pics / f"{v}.png").convert("RGBA") for k, v in d.pop("shots").items() if (pics / f"{v}.png").is_file()}
        draw(card, {**d, "sample": True}, shots).save(out / f"{FILES[card]}.jpg", quality=91, optimize=True)
        print(FILES[card], len(shots), "shots")


if __name__ == "__main__":
    main()
