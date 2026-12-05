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


def squash_hit(phrase, text):
    sq = lambda t: re.sub(r"[^a-z]", "", t.lower())
    p = sq(phrase)
    return len(p) >= 4 and p in sq(text)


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


def _known_name(raw):
    """Cleaned name if it reads as a real Pokémon (keeps 'ex', 'V'...), else None."""
    from . import names
    if not raw:
        return None
    if not names.all_names():
        return raw  # no dictionary (offline first run): trust the OCR
    known, score = names.find_in_text(raw)
    if known and score >= 0.84:
        return raw if names._key(known) in names._key(raw) else known
    return None


def _mismatch_note(card, number, total):
    """Explain when the read collector number isn't the one on the matched card
    (usually a new promo or set the card database doesn't have yet)."""
    if not number:
        return ""
    same_num = card.get("number", "").lstrip("0") == number.lstrip("0")
    printed = str((card.get("set") or {}).get("printedTotal") or "")
    same_total = not total or not printed or printed == total.lstrip("0")
    if same_num and same_total:
        return ""
    read = f"{number}/{total}" if total else number
    return (f"Closest match. Your card reads {read}, which isn't in the card "
            f"database yet. Same Pokémon and attacks, different printing.")


def identify(store, card_bgr):
    """Name + collector number are the key.

    1. OCR the whole card both ways up: finds the Pokémon name anywhere (checked
       against the list of all Pokémon), the number if legible, and which way up
       the card is. Cheap (~2 s on the Pi Zero) and doesn't need a perfect crop.
    2. If the number is still missing, read the bottom-corner number box on the
       right-way-up card; if the name is missing, read the name box.
    3. Look the card up on TCGdex by name + number; when several printings
       match, the attack names in the OCR text, then the image hash, pick one.
    """
    res = Result()
    if ocr.available():
        full = ocr.read_anywhere(card_bgr)
        img = cv2.rotate(card_bgr, cv2.ROTATE_180) if full["flipped"] else card_bgr
        name, number, total = full["name"], full["number"], full["set_total"]
        name_sure = full["name_source"] == "text"
        res.ocr = dict(full_text=" ".join(full["text"].split())[:400],
                       full_name=name, flipped=full["flipped"], raw_name="", raw_number="")
        if not number:
            number, total, res.ocr["raw_number"] = ocr.read_number(img, ocr.NUMBER_PASSES[:2])
        if not name:
            for im in (img, cv2.rotate(img, cv2.ROTATE_180)):
                cleaned, res.ocr["raw_name"] = ocr.read_name(im)
                name = _known_name(cleaned)
                if name:
                    img, name_sure = im, True
                    break
        res.ocr.update(name=name, number=number, set_total=total)
        if name or number:
            try:
                cands = api.search(name, number, total, max_details=12)
                if name:  # the name wins: drop number-only hits for a different Pokémon
                    from . import names
                    k = names._key(name)
                    cands = ([c for c in cands if k in names._key(c.get("name", ""))]
                             or api.search(name, None, None, max_details=12))
            except api.Offline as e:
                cands, res.note = [], f"offline: {e}"
                local = store.find_local(name, number) if name else []
                if local:
                    res.card, res.method = dict(local[0]), "ocr"
                    return res
            if cands:
                cands = rank_by_text(_pick(cands, res.ocr), full["text"], number)
                # Without a clearly read name, a number (or Dex number) alone can point
                # at a different Pokémon: only accept it if its attacks are on the card.
                if not name_sure and full["card_words"] >= 3 and not any(squash_hit(a, full["text"]) for a in cands[0].get("attacks", [])):
                    res.note = "Couldn't read the name clearly"
                    cands = []
            if cands:
                top = [c for c in cands if c["_text_score"] == cands[0]["_text_score"]]
                if len(top) > 1:
                    top = hashmatch.rank_candidates(img, top)
                    res.method = "ocr+hash"
                else:
                    res.method = "ocr"
                res.card = top[0]
                res.note = _mismatch_note(res.card, number, total)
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
