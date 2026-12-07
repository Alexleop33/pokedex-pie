"""Off-device tests: python -m pytest tests"""
import numpy as np
import cv2

from pokedex import api, card as cardmod, ocr
from pokedex.store import Store


def test_parse_number():
    assert ocr.parse_number("025/165") == ("25", "165")
    assert ocr.parse_number("  4 / 102 ") == ("4", "102")
    assert ocr.parse_number("TG05/TG30") == ("TG5", "TG30")
    assert ocr.parse_number("2O1/198") == ("201", "198")  # O misread as 0
    assert ocr.parse_number("no number") == (None, None)
    assert ocr.parse_number("CETS025/165") == ("25", "165")   # glued junk
    assert ocr.parse_number("CEEE025/1650") == ("25", "165")  # trailing junk digit


def test_clean_name():
    assert ocr.clean_name("Basic Pikachu 60 HP") == "Pikachu"
    assert ocr.clean_name("STAGE 2  Charizard ex 330HP") == "Charizard ex"
    assert ocr.clean_name("  Mr. Mime  ") == "Mr. Mime"
    assert ocr.clean_name("a= Pikachu") == "Pikachu"


def test_find_and_warp_card():
    frame = np.full((900, 1200, 3), 30, np.uint8)
    pts = np.array([[400, 100], [800, 120], [790, 680], [390, 660]], np.int32)
    cv2.fillPoly(frame, [pts], (230, 230, 230))
    corners = cardmod.find_card(frame)
    assert corners is not None
    warped = cardmod.warp_card(frame, corners)
    assert warped.shape[:2] == (880, 630)
    assert warped[440, 315].mean() > 200  # centre is the card, not background


def test_headline_price():
    p = {"tcgplayer": {"unit": "USD", "normal": {"marketPrice": 0.25},
                       "holofoil": {"marketPrice": 4.5}}}
    assert api.headline_price(p) == 4.5
    assert api.headline_price({"tcgplayer": {}, "cardmarket": {"trend": 1.2}}) == 1.2
    assert api.headline_price({}) is None


def test_num():
    assert api._num("025") == "25"
    assert api._num("TG05") == "TG5"
    assert api._num("SV100") == "SV100"


def test_collection_roundtrip(tmp_path):
    s = Store(tmp_path / "t.db")
    s.upsert_card({"id": "x-1", "name": "Wooper", "number": "1",
                   "set": {"id": "x", "name": "Test", "printedTotal": 10}})
    assert s.add_to_collection("x-1") is True
    assert s.add_to_collection("x-1") is False
    row = s.list_collection()[0]
    assert row["qty"] == 2
    s.edit_entry(row["row_id"], notes="binder", condition="LP")
    assert s.list_collection()[0]["notes"] == "binder"
    s.edit_entry(row["row_id"], qty=0)  # qty 0 deletes
    assert s.list_collection() == []


# --- multi-check scanner ------------------------------------------------------------
from pokedex import cardindex  # noqa: E402


def _index():
    rows = [
        {"id": "base1-54", "name": "Metapod", "number": "54", "total": 102, "hp": "70",
         "attacks": ["Stiffen", "Stun Spore"], "dex": 11},
        {"id": "xy12-4", "name": "Metapod", "number": "4", "total": 108, "hp": "80",
         "attacks": ["Harden"], "dex": 11},
        {"id": "base1-45", "name": "Caterpie", "number": "45", "total": 102, "hp": "40",
         "attacks": ["String Shot"], "dex": 10},
        {"id": "gym1-73", "name": "Brock's Vulpix", "number": "73", "total": 132, "hp": "50",
         "attacks": ["Ember"], "dex": 37},
        {"id": "base1-68", "name": "Vulpix", "number": "68", "total": 102, "hp": "50",
         "attacks": ["Confuse Ray"], "dex": 37},
    ]
    return cardindex.CardIndex(rows)


def _fields(**kw):
    f = dict(name=None, hp=None, number=None, total=None, dex=None, text="")
    f.update(kw)
    return f


def test_fusion_name_hp_number_pick_the_printing():
    idx = _index()
    r = cardindex.rank(idx.text_scores(_fields(name="Metapod", hp="70", number="54",
                                               total="102")))
    assert idx.rows[r[0][0]]["id"] == "base1-54"
    assert r[0][2] >= 0.8


def test_fusion_evolves_from_text_doesnt_win():
    # the whole-card text mentions Caterpie ("Evolves from Caterpie"); the name bar says Metapod
    idx = _index()
    r = cardindex.rank(idx.text_scores(_fields(name="Metapod", hp="70",
                                               text="Evolves from Caterpie Stun Spore")))
    assert idx.rows[r[0][0]]["id"] == "base1-54"


def test_fusion_keeps_owner_prefix():
    idx = _index()
    r = cardindex.rank(idx.text_scores(_fields(name="Brock's Vulpix", hp="50")))
    assert idx.rows[r[0][0]]["id"] == "gym1-73"


def test_fusion_unread_fields_rule_nothing_out():
    idx = _index()
    r = cardindex.rank(idx.text_scores(_fields(name="Metapod")))
    tops = {idx.rows[i]["id"] for i, _, _ in r[:2]}
    assert tops == {"base1-54", "xy12-4"}
    assert r[0][2] < 0.8   # two printings tie: not sure, goes to the picker


def test_picture_scores_prefer_near_hash():
    idx = _index()
    h = "ab" * 32
    idx.rows[1]["phash"], idx.rows[1]["dhash"] = h, h
    idx.rows[0]["phash"], idx.rows[0]["dhash"] = "54" * 32, "54" * 32
    idx._hashes = None
    s = idx.picture_scores(h, h)
    assert s[1] == cardindex.W_PICTURE and s[0] == 0


def test_index_roundtrip(tmp_path):
    import gzip
    import json
    p = tmp_path / "i.json.gz"
    rows = [[r.get(k) for k in cardindex.FIELDS] for r in _index().rows]
    with gzip.open(p, "wt") as f:
        json.dump({"version": 1, "fields": list(cardindex.FIELDS), "cards": rows}, f)
    idx = cardindex.CardIndex.load(p)
    assert idx.card(0)["set"]["printedTotal"] == 102


def test_add_custom_card(tmp_path):
    s = Store(tmp_path / "t.db")
    c = s.add_custom("Wooloo", "015", "015", "McDonald's 2026")
    assert c["id"].startswith("my-wooloo-015-")
    assert [r["id"] for r in s.all_custom()] == [c["id"]]
    idx = _index().with_extra([c])
    r = cardindex.rank(idx.text_scores(_fields(name="Wooloo", number="15", total="15")))
    assert idx.rows[r[0][0]]["id"] == c["id"]


def test_find_card_prefers_the_guide():
    frame = np.full((900, 1200, 3), 30, np.uint8)
    big = np.array([[40, 60], [460, 60], [460, 650], [40, 650]], np.int32)       # a box at the side
    card = np.array([[600, 150], [900, 150], [900, 570], [600, 570]], np.int32)  # card in the guide
    cv2.fillPoly(frame, [big], (200, 60, 60))
    cv2.fillPoly(frame, [card], (230, 230, 230))
    q = cardmod.find_card(frame, prefer=(560, 100, 940, 620))
    assert q is not None and q[:, 0].min() > 550


def test_paddle_model_lookup_does_not_import_package():
    import sys
    from pokedex import ocr
    sys.modules.pop("rapidocr_onnxruntime", None)
    try:
        ocr._model_path("rec")
    except RuntimeError:
        return  # not installed here: nothing more to check
    assert "rapidocr_onnxruntime" not in sys.modules


def test_number_from_detected_lines():
    import numpy as np
    from pokedex import ocr

    class Finder:
        def lines(self, img):
            return [np.zeros((10, 30, 3), np.uint8)] * 2

    class Reader(ocr.PaddleReader):
        def __init__(self):
            pass

        def read(self, crops):
            return ["Illus. Ken Sugimori", "025/165"][:len(crops)]

    old = ocr._finder
    ocr._finder = Finder()
    try:
        assert ocr._number_from_lines(np.zeros((400, 280, 3), np.uint8), Reader()) == ("25", "165")
    finally:
        ocr._finder = old


def _glare_card_frame():
    import cv2
    import numpy as np
    frame = np.full((720, 1280, 3), (40, 90, 60), np.uint8)
    corners = np.float32([[500, 120], [770, 130], [760, 600], [490, 590]])
    cv2.fillConvexPoly(frame, corners.astype(np.int32), (40, 200, 230))      # yellow border
    inner = corners.mean(0) + (corners - corners.mean(0)) * 0.9
    cv2.fillConvexPoly(frame, inner.astype(np.int32), (180, 120, 90))
    yy, xx = np.mgrid[0:720, 0:1280].astype(np.float32)
    glare = 400 * np.exp(-(((xx - 765) / 60) ** 2 + ((yy - 360) / 120) ** 2))  # over the right edge
    frame = np.clip(frame + glare[..., None], 0, 255).astype(np.uint8)
    return frame, corners


def test_snap_to_edges_recovers_outline_through_glare():
    import numpy as np
    from pokedex import card
    frame, truth = _glare_card_frame()
    rough = truth + np.float32([[15, -12], [-10, 14], [12, 10], [-14, -9]])
    q = card.snap_to_edges(frame, rough)
    assert q is not None
    assert np.abs(card._order_corners(q) - card._order_corners(truth)).max() < 6



def test_find_card_falls_back_to_contours_without_model():
    import numpy as np
    from pokedex import card, config
    frame, truth = _glare_card_frame()
    old = config.CORNER_MODEL
    config.CORNER_MODEL = False
    try:
        card.find_card(frame, prefer=(470, 100, 800, 620))  # must not raise
    finally:
        config.CORNER_MODEL = old


def test_plausible_rejects_runaway_and_crossed_quads():
    import numpy as np
    from pokedex import card
    shape = (720, 1280, 3)
    good = np.float32([[500, 120], [836, 130], [826, 600], [490, 590]])
    assert card._plausible(good, shape, 0.05)
    runaway = good.copy(); runaway[1] = [5000, 130]          # near-parallel sides met far away
    assert not card._plausible(runaway, shape, 0.05)
    crossed = good[[0, 2, 1, 3]]                              # self-crossing order
    assert card._plausible(crossed, shape, 0.05)              # re-ordered, so still the card
    tiny = good * 0.2
    assert not card._plausible(tiny, shape, 0.05)


def test_trainer_label_is_not_a_name():
    for t in ("TRAINER", "Supporter", "Pokémon Tool", "ITEM", "Special Energy"):
        assert ocr.is_label(t)
    for t in ("Bill", "Professor Oak", "Energy Removal", "Pikachu"):
        assert not ocr.is_label(t)


def test_name_from_lines_under_the_trainer_label():
    rows = [{"id": "base1-91", "name": "Bill", "number": "91", "total": 102, "hp": None,
             "attacks": [], "dex": None},
            {"id": "base1-88", "name": "Professor Oak", "number": "88", "total": 102,
             "hp": None, "attacks": [], "dex": None}]
    idx = cardindex.CardIndex(_index().rows + rows)
    # name box read the banner; the lines under it hold the real name
    f = _fields(name="", name_alts=["Professor0ak"], number="88", total="102")
    r = cardindex.rank(idx.text_scores(f))
    assert idx.rows[r[0][0]]["id"] == "base1-88"
    assert idx.name_match("TOOINCO") < 0.86 <= idx.name_match("Metapod")
