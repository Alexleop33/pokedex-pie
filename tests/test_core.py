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
