"""The survivor studio against a tiny made-up game folder: what it finds, what it lets in, who may ask."""

import http.client
import json
import os
import sys
import threading

import pytest

pytest.importorskip("numpy")
BOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [BOT, os.path.join(BOT, "scripts")]

import survivor_studio as S  # noqa: E402
from PIL import Image  # noqa: E402

ITEMS = """module Base {
 item Shirt_A { BodyLocation = base:tshirt, ClothingItem = Shirt_A, }
 item Coat_B { BodyLocation = base:jacket, ClothingItem = Coat_B, }
 item Suit_C { BodyLocation = base:full_suit, ClothingItem = Suit_C, }
 item Case_D { ClothingItem = Shirt_A, }
 item Axe { StaticModel = Axe, }
 model Axe { mesh = weapons/axe, }
}"""
PLACES = """group:getOrCreateLocation(ItemBodyLocation.TSHIRT)
group:getOrCreateLocation(ItemBodyLocation.JACKET)
group:getOrCreateLocation(ItemBodyLocation.FULL_SUIT)
group:setExclusive(ItemBodyLocation.FULL_SUIT, ItemBodyLocation.JACKET)
"""


@pytest.fixture(scope="module")
def closet(tmp_path_factory):
    root = tmp_path_factory.mktemp("media")

    def put(path, text):
        p = root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf8")
    put("scripts/clothing.txt", ITEMS)
    put("lua/shared/NPCs/BodyLocations.lua", PLACES)
    put("lua/shared/NPCs/AttachedLocations.lua", 'group:getOrCreateLocation("Belt Left"):setAttachmentName("belt_left")')
    put("lua/shared/Translate/EN/ItemName.json", '{"Base.Shirt_A": "Plain Shirt"}')
    for n in ("Shirt_A", "Coat_B", "Suit_C"):
        put(f"clothing/clothingItems/{n}.xml", "<clothingItem><m_BaseTextures>a</m_BaseTextures><m_BaseTextures>b</m_BaseTextures></clothingItem>")
    put("hairStyles/hairStyles.xml", "<h><male><name>Messy</name></male><female><name>Long</name></female></h>")
    put("hairStyles/beardStyles.xml", "<h><style><name>Goatee</name></style></h>")
    put("anims_X/Bob/Bob_Idle.x", "")
    for n in ("MaleBody01", "FemaleBody01"):
        put(f"textures/body/{n}.png", "")
    return S.Closet([str(root)])


@pytest.fixture
def page(closet, tmp_path, monkeypatch):
    monkeypatch.setattr(S, "KEEP", tmp_path / "studio")
    studio = S.Studio(closet)
    studio.shot = lambda look, size, *a, **k: Image.new("RGBA", size, (90, 60, 40, 255))
    server = S.serve(studio, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=20)
        raw = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
        c.request(method, path, raw, {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, json.loads(data) if r.getheader("Content-Type") == "application/json" else data
    yield ask
    server.shutdown()
    server.server_close()


def test_closet(closet):
    assert closet.clothes["Base.Shirt_A"]["name"] == "Plain Shirt" and closet.clothes["Base.Coat_B"]["name"] == "Coat B"
    assert "Base.Case_D" not in closet.clothes                  # a case is carried, not worn
    assert closet.order == ["tshirt", "jacket", "fullsuit"] and ("jacket", "fullsuit") in closet.apart
    assert list(closet.held) == ["Base.Axe"] and list(closet.poses) == ["Standing"]
    json.dumps(closet.catalog())


def test_a_look_from_outside_is_cleaned(closet):
    got = closet.clean({"female": False, "skin": "../../x", "hair": {"style": "Messy", "color": [5, "x", 0]}, "beard": {"style": "No such"}, "blood": {"Head": 9, "Tail": 1},
                        "worn": [{"type": "Base.Coat_B", "base": 1, "tint": [0, 0, 0]}, {"type": "Base.Nope"}, "junk", {"type": "Base.Shirt_A", "base": 99}],
                        "held": [{"at": "primary", "type": "Base.Axe"}, {"at": "moon", "type": "Base.Axe"}, None], "extra": "x"})
    assert got == {"female": False, "skin": "MaleBody01", "hair": {"style": "Messy", "color": [1, 1, 0]}, "blood": {"Head": 1}, "dirt": {},
                   "worn": [{"type": "Base.Shirt_A"}, {"type": "Base.Coat_B", "base": 1, "tint": [0, 0, 0], "dyed": True}],
                   "held": [{"at": "primary", "type": "Base.Axe"}]}
    assert closet.clean({"worn": 7, "held": {"a": 1}, "blood": [1]})["worn"] == []
    assert closet.clean(got) == got
    with pytest.raises(S.Refused):
        closet.clean("x")


def test_beards_and_hair_follow_the_sex(closet):
    got = closet.clean({"female": True, "hair": {"style": "Messy"}, "beard": {"style": "Goatee"}})
    assert got["skin"] == "FemaleBody01" and "hair" not in got and "beard" not in got


@pytest.mark.parametrize("name", ["", " ", "..", "../x", "a/b", "a\\b", "C:x", "a.json", "-x", "x" * 49, None, "a\n"])
def test_bad_names(name):
    if name == "a\n":
        assert S.file_name(name) == "a"
        return
    with pytest.raises(S.Refused):
        S.file_name(name)


def test_only_this_computer_and_this_page(page):
    assert page("GET", "/api/catalog")[0] == 200
    assert page("GET", "/api/catalog", Host="evil.test")[0] == 403
    assert page("POST", "/api/render", {}, Origin="http://evil.test")[0] == 403
    assert page("POST", "/api/render", {}, Content_Type="text/plain")[0] == 403
    assert page("GET", "/../config.env")[0] == 404 and page("POST", "/api/other", {})[0] == 404
    assert page("POST", "/api/render", b"{oops")[0] == 400 and page("POST", "/api/render", [1])[0] == 404
    assert page("POST", "/api/render", b"x" * 200_001)[0] == 413


def test_draw_save_open_export(page, tmp_path):
    ask = {"look": {"worn": [{"type": "Base.Shirt_A"}]}, "yaw": 45, "view": "bust", "backdrop": "Flame"}
    assert page("POST", "/api/render", ask)[1][:4] == b"\x89PNG"
    assert page("POST", "/api/card", {**ask, "card": "id"})[1][:2] == b"\xff\xd8"
    assert page("POST", "/api/card", {**ask, "card": "treasury"})[0] == 400
    assert page("POST", "/api/save", {**ask, "name": "My survivor"})[1] == {"saved": "My survivor", "designs": ["My survivor"]}
    code, got = page("POST", "/api/open", {"name": "My survivor"})
    assert code == 200 and got["look"]["worn"] == [{"type": "Base.Shirt_A"}] and (got["stage"]["yaw"], got["stage"]["backdrop"]) == (45, "Flame")
    assert page("POST", "/api/open", {"name": "Other"})[0] == 400 and page("POST", "/api/save", {**ask, "name": "../x"})[0] == 400
    assert page("POST", "/api/export", {**ask, "name": "My survivor"})[1] == {"file": "bot/studio/pictures/My survivor.png"}
    im = Image.open(tmp_path / "studio/pictures/My survivor.png")
    assert im.size == (1200, 1440)


@pytest.mark.parametrize("name", list(S.BACKDROPS))
def test_backdrops(name):
    assert S.backdrop(Image.new("RGBA", (120, 180)), name, "body").size == (120, 180)
