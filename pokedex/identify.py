"""Card image -> card record. OCR first, image hash as fallback."""
import re

import cv2
from dataclasses import dataclass, field

from . import api, hashmatch, ocr


@dataclass
class Result:
    card: dict = None            # pokemontcg.io card JSON (or local row as dict)
    method: str = "none"         # 'ocr', 'ocr+hash', 'hash', 'none'
    ocr: dict = field(default_factory=dict)
    note: str = ""

    @property
    def ok(self):
        return self.card is not None


def _pick(cands, ocr_res):
    """Prefer exact number + set total match."""
    num, total = ocr_res.get("number"), ocr_res.get("set_total")
    exact = [c for c in cands
             if num and c.get("number", "").lstrip("0") == num
             and (not total or str(c.get("set", {}).get("printedTotal")) == total.lstrip("0"))]
    return exact or cands


def rank_by_text(cands, text, number=None):
    """Sort candidates by how many of their attack/ability names appear in the text."""
    squash = lambda t: re.sub(r"[^a-z]", "", t.lower())
    blob = squash(text)
    for c in cands:
        score = sum(2 for a in c.get("attacks", []) if len(squash(a)) >= 4 and squash(a) in blob)
        if number and c.get("number", "").lstrip("0") == number.lstrip("0"):
            score += 3
        c["_text_score"] = score
    return sorted(cands, key=lambda c: -c["_text_score"])


def identify(store, card_bgr):
    res = Result()
    if ocr.available():
        res.ocr = ocr.read_card(card_bgr)
        name, number = res.ocr["name"], res.ocr["number"]
        if name:  # trust the name box only if it reads as a real Pokémon name
            from . import names
            known, score = names.find_in_text(name)
            if known and score >= 0.84:  # keep suffixes like "ex" when the base name is right
                name = name if names._key(known) in names._key(name) else known
            elif names.all_names():
                name = None
        if name or number:
            try:
                cands = api.search(name or None, number, res.ocr["set_total"])
            except api.Offline as e:
                cands, res.note = [], f"offline: {e}"
                local = store.find_local(name, number) if name else []
                if local:
                    res.card, res.method = dict(local[0]), "ocr"
                    return res
            if cands:
                cands = _pick(cands, res.ocr)
                if len(cands) > 1:
                    cands = hashmatch.rank_candidates(card_bgr, cands)
                    res.method = "ocr+hash"
                else:
                    res.method = "ocr"
                res.card = cands[0]
                return res

    # Fallback 1: read the whole card (works when the crop isn't exact or the
    # card is upside down), then use attack names to pick the exact printing.
    if ocr.available():
        full = ocr.read_anywhere(card_bgr)
        res.ocr["full_text"] = " ".join(full["text"].split())[:400]
        res.ocr["full_name"], res.ocr["full_number"] = full["name"], full["number"]
        if full["name"] or full["number"]:
            try:
                cands = api.search(full["name"], full["number"], full["set_total"],
                                   max_details=12)
            except api.Offline as e:
                cands, res.note = [], f"offline: {e}"
            if cands:
                cands = rank_by_text(cands, full["text"], full["number"])
                img = cv2.rotate(card_bgr, cv2.ROTATE_180) if full["flipped"] else card_bgr
                top = [c for c in cands if c.get("_text_score") == cands[0].get("_text_score")]
                if len(top) > 1:
                    top = hashmatch.rank_candidates(img, top)
                res.card, res.method = top[0], "full-ocr"
                return res

    # Fallback 2: compare against hashes of cards seen/indexed before
    card_id, dist = hashmatch.best_match(store, card_bgr)
    if card_id:
        row = store.get_card(card_id)
        try:
            res.card = api.get_card(card_id)
        except api.Offline:
            res.card = dict(row) if row else {"id": card_id, "name": card_id}
        res.method, res.note = "hash", f"hash distance {dist}"
    elif not res.note:
        res.note = "card not recognised"
    return res
