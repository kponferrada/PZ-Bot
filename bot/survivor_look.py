"""survivor_look.py: a simple survivor for a player whose clothes the bot does not know.

BLib2's character file says what a character looks like, and a player can choose a design in the survivor studio. Until
there is one of the two, everybody still gets a person on their card: plain clothes, picked from the player's key, so it
is the same person every time and not the same for everyone. What the death log told (a man or a woman, the occupation)
is used; nothing else about the character is claimed.
"""

from __future__ import annotations

import hashlib
import random
from typing import Optional

HAIR = {True: ("PonyTail", "Bob", "Bun", "Long2", "CentreParting", "Braids", "Rachel", "Kate"),
        False: ("Messy", "Short", "CrewCut", "LeftParting", "RightParting", "Fresh", "GreasedBack", "Recede")}
BEARDS = ("Full", "Goatee", "Moustache", "Chin")
HAIR_COLOURS = ([.10, .07, .05], [.16, .10, .07], [.30, .18, .10], [.42, .28, .15], [.55, .42, .24])
CLOTH = ([.78, .75, .68], [.35, .42, .50], [.45, .22, .20], [.30, .38, .28], [.25, .25, .28], [.62, .48, .28])
TOPS = ("Tshirt_WhiteTINT", "Tshirt_PoloTINT", "Tshirt_WhiteLongSleeveTINT", "Shirt_Lumberjack_TINT", "Shirt_FormalWhite_ShortSleeveTINT")
OVER = ("HoodieDOWN_WhiteTINT", "Jumper_RoundNeck", "Jacket_WhiteTINT")
LEGS = ("Trousers_Denim", "Trousers_JeanBaggy", "Trousers_WhiteTINT", "Trousers_Black")
SHOES = ("Shoes_WorkBoots", "Shoes_BlueTrainers", "Shoes_RedTrainers", "Shoes_Brown", "Shoes_HikingBoots")
# occupations one knows by their clothes: a word of the name -> what they wear
WORK = (
    ("police", ("Trousers_Police", "Shirt_PoliceBlue", "Shoes_Black")),
    ("ranger", ("Trousers_Ranger", "Shirt_Ranger", "Shoes_HikingBoots")),
    ("nurse", ("Trousers_Scrubs", "Shirt_Scrubs", "Shoes_BlueTrainers")),
    ("doctor", ("Trousers_Scrubs", "Shirt_Scrubs", "Shoes_Black")),
    ("chef", ("Trousers_Chef", "Jacket_Chef", "Shoes_Black")),
    ("veteran", ("Trousers_OliveDrab", "Tshirt_OliveDrab", "Shoes_ArmyBoots")),
    ("lumberjack", ("Trousers_Denim", "Shirt_Lumberjack", "Shoes_WorkBoots")),
)


def simple_look(seed: str, female: Optional[bool] = None, work: str = "") -> dict:
    """The look (as in BLib2's character file) of the plain survivor that belongs to `seed`."""
    rng = random.Random(hashlib.sha256(f"survivor {seed}".encode()).digest())
    woman, skin = rng.random() < .5, rng.randint(1, 5)        # always drawn, so knowing more changes nothing else
    hair, beard, colour = rng.random(), rng.random(), rng.choice(HAIR_COLOURS)
    clothes = [rng.choice(LEGS), rng.choice(TOPS), rng.choice(SHOES)] + ([rng.choice(OVER)] if rng.random() < .4 else [])
    tints = [rng.choice(CLOTH) for _ in range(4)]
    if female is not None:
        woman = bool(female)
    uniform = next((c for word, c in WORK if word in (work or "").lower()), None)
    styles = HAIR[woman]
    look = {"female": woman, "skin": f"{'Female' if woman else 'Male'}Body{skin:02d}", "held": [],
            "hair": {"style": styles[int(hair * len(styles))], "color": colour},
            "worn": [{"type": f"Base.{c}", **({"tint": t} if "TINT" in c or c.startswith("Jumper") else {})}
                     for c, t in zip(uniform or clothes, tints)]}
    if not woman and beard < .4:
        look["beard"] = {"style": BEARDS[int(beard * 10)], "color": colour}
    return look
