"""Card image -> card record. OCR first, image hash as fallback."""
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


def identify(store, card_bgr):
    res = Result()
    if ocr.available():
        res.ocr = ocr.read_card(card_bgr)
        name, number = res.ocr["name"], res.ocr["number"]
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

    # Fallback: compare against hashes of cards seen/indexed before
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
