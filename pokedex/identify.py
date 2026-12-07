"""Card image -> card record. OCR first, image hash as fallback."""
import json
import re
import time

import cv2
from dataclasses import dataclass, field

from . import api, cardindex, config, hashmatch, ocr

CUSTOM_PREFIX = "my-"   # ids of cards you added yourself
MIN_SURE_POINTS = 7.0   # one weak check alone (say just the HP) is never "sure"


@dataclass
class Result:
    card: dict = None            # pokemontcg.io card JSON (or local row as dict)
    method: str = "none"         # 'ocr', 'ocr+hash', 'hash', 'none'
    ocr: dict = field(default_factory=dict)
    note: str = ""
    sure: bool = False           # False: show the "which card is it?" picker
    alternatives: list = field(default_factory=list)  # other likely cards
    confidence: float = 0.0
    timing: dict = field(default_factory=dict)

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


def card_from_row(row):
    """A stored catalogue row as a card dict (full JSON when we have it)."""
    if row is None:
        return None
    if row["data"]:
        return json.loads(row["data"])
    return {"id": row["id"], "name": row["name"], "number": row["number"],
            "set": {"id": row["set_id"], "name": row["set_name"],
                    "printedTotal": row["set_total"]}, "images": {}, "attacks": []}


def seen_matches(store, card_bgr, limit=6):
    """Cards scanned before whose saved fingerprint looks like this scan.
    Returns [(distance, card_dict)], closest first. Works offline."""
    if not hashmatch.available():
        return []
    rows = store.all_hashes()
    if not rows:
        return []
    targets = [hashmatch.hash_image(card_bgr),
               hashmatch.hash_image(cv2.rotate(card_bgr, cv2.ROTATE_180))]
    best = {}
    for row in rows:
        d = min(hashmatch.distance(t, (row["phash"], row["dhash"])) for t in targets)
        if d <= config.HASH_MAX_DISTANCE and d < best.get(row["card_id"], (1e9,))[0]:
            best[row["card_id"]] = (d,)
    out = []
    for cid, (d,) in sorted(best.items(), key=lambda kv: kv[1][0])[:limit]:
        c = card_from_row(store.get_card(cid))
        if c:
            out.append((d, c))
    return out


def _own_cards(store, name, number):
    """Cards you added yourself (not in the online database) that fit the read."""
    if not name:
        return []
    out = []
    for row in store.find_custom(name):
        c = card_from_row(row)
        if not number or c.get("number", "").lstrip("0") == number.lstrip("0"):
            out.append(c)
    return out


def _dedupe(cards):
    seen, out = set(), []
    for c in cards:
        if c and c["id"] not in seen:
            seen.add(c["id"])
            out.append(c)
    return out


NAME_SURE = 0.86  # name box read this close to a real card name: no fallback


def identify(store, card_bgr, index=None):
    """Card photo (already flattened) -> Result.

    0. Cards you've scanned before: a near-identical fingerprint is an instant match.
    1. Text check: read the name bar, HP, collector number (+ attack names from a
       whole-card pass) and score every card in the local index on what agrees.
    2. Picture check, only if the text left it uncertain: compare the scan's
       fingerprint with every card's, then confirm the best 3 by matching keypoints
       against their official images (needs those images: cached or online).
    3. Still unsure: res.sure is False and res.alternatives holds the next best cards,
       for the "which card is it?" picker (which also offers adding your own card).
    Without an index yet, falls back to the old online-only lookup.
    """
    res = Result()
    seen = seen_matches(store, card_bgr)
    if seen and seen[0][0] <= config.SEEN_SURE_DISTANCE:
        res.card, res.method, res.sure = seen[0][1], "seen", True
        res.note = ""
        res.alternatives = [c for _, c in seen[1:]]
        res.confidence = 1.0
        return res
    index = index if index is not None else cardindex.get()
    if index is None or ocr.field_reader() is None:
        return _identify_online(store, card_bgr, res, seen)
    own = [card_from_row(r) for r in store.all_custom()]
    idx = index.with_extra(own)

    t0 = time.perf_counter()
    fields, upright = ocr.read_fields(card_bgr)
    # Trainer/Supporter/Item/Energy cards print a label where the name bar is, so the
    # name box reads "TRAINER" (or junk from the banner). Look for the real name on
    # the other text lines at the top of the card.
    if ocr.is_label(fields["name"]) or idx.name_match(fields["name"]) < NAME_SURE:
        if ocr.is_label(fields["name"]):
            fields["name"] = ""
        fields["name_alts"] = ocr.read_name_lines(upright)
    res.ocr = dict(name=fields["name"], raw_name=fields["raw_name"], hp=fields["hp"],
                   number=fields["number"], set_total=fields["total"],
                   flipped=fields["flipped"], dex=fields["dex"],
                   full_text=" ".join(fields["text"].split())[:300],
                   name_alts=fields.get("name_alts", []))
    scores = idx.text_scores(fields)
    for d, c in seen:  # cards you scanned before that look alike
        i = idx.ids.get(c["id"])
        if i is not None:
            scores[i] += cardindex.W_PICTURE * max(0.0, (cardindex.PICTURE_FAR - d) /
                                                   (cardindex.PICTURE_FAR - cardindex.PICTURE_NEAR))
    ranked = cardindex.rank(scores)
    res.method = "text"
    res.timing = {"text": time.perf_counter() - t0}
    verified = False
    t1 = time.perf_counter()
    # Picture check every time: text alone can't tell reprints of the same card apart
    # (same name, number and attacks), and the fingerprint costs ~10 ms.
    if hashmatch.available() and idx.has_pictures():
        scores = scores + idx.picture_scores(*hashmatch.hash_image(upright))
        ranked = cardindex.rank(scores)
        res.method = "text+picture"
    if not _confident(ranked) or _reprint_tie(idx, ranked):
        ranked, verified = _verify_pictures(idx, upright, ranked)
        if verified:
            res.method += "+verified"
    res.timing["picture"] = time.perf_counter() - t1
    i, points, conf = ranked[0]
    res.confidence = conf
    if points <= 0:
        res.note = "Couldn't read this card"
        return res
    res.card = _full_card(store, idx, i)
    res.sure = verified or _confident(ranked)
    res.alternatives = [idx.card(j) if not idx.rows[j]["id"].startswith(CUSTOM_PREFIX)
                        else card_from_row(store.get_card(idx.rows[j]["id"]))
                        for j, p, _ in ranked[1:6] if p > 0]
    if not res.sure and not res.card["id"].startswith(CUSTOM_PREFIX):
        res.note = _mismatch_note(res.card, fields["number"], fields["total"])
    return res


def _reprint_tie(idx, ranked, margin=0.5):
    """The best two are the same Pokémon with nearly the same points: likely reprints,
    which only the artwork tells apart."""
    if len(ranked) < 2:
        return False
    (i, p1, _), (j, p2, _) = ranked[0], ranked[1]
    return idx.rows[i]["name"] == idx.rows[j]["name"] and p1 - p2 < margin * W_PICTURE_GAP


W_PICTURE_GAP = cardindex.W_PICTURE


def _confident(ranked):
    i, points, conf = ranked[0]
    return conf >= config.SURE_CONFIDENCE and points >= MIN_SURE_POINTS


def _verify_pictures(idx, upright, ranked, n=3):
    """Match keypoints against the official images of the best few candidates.
    The one that clearly wins (enough agreeing points, twice the runner-up) is certain."""
    from concurrent.futures import ThreadPoolExecutor
    cands = [r for r in ranked[:n] if r[1] > 0
             and not idx.rows[r[0]]["id"].startswith(CUSTOM_PREFIX)]
    if not cands:
        return ranked, False
    with ThreadPoolExecutor(max_workers=3) as pool:
        paths = list(pool.map(lambda r: api.card_image(idx.card(r[0])), cands))
    inl = []
    for r, path in zip(cands, paths):
        ref = cv2.imread(str(path)) if path else None
        inl.append(hashmatch.orb_inliers(upright, ref) if ref is not None else 0)
    order = sorted(range(len(cands)), key=lambda k: -inl[k])
    best = order[0]
    second = inl[order[1]] if len(order) > 1 else 0
    if inl[best] >= config.ORB_MIN_INLIERS and inl[best] >= 2 * max(1, second):
        win = cands[best]
        return [win] + [r for r in ranked if r is not win], True
    return ranked, False


def _full_card(store, idx, i):
    """The card from what's on the Pokédex: the saved copy (with its last prices) if you
    have it, else the index row. No network here, so the result shows at once; the
    app fetches fresh prices in the background afterwards."""
    cid = idx.rows[i]["id"]
    row = store.get_card(cid)
    if cid.startswith(CUSTOM_PREFIX):
        return card_from_row(row)
    if row and row["data"]:
        try:
            return json.loads(row["data"])
        except ValueError:
            pass
    return idx.card(i)


def _identify_online(store, card_bgr, res, seen):
    """Old path, used until the card index has been built (needs TCGdex online).

    Name + collector number are the key.

    0. Cards you've scanned before: a near-identical fingerprint is an instant,
       offline match.
    1. OCR the whole card both ways up: finds the Pokémon name anywhere (checked
       against the list of all Pokémon), the number if legible, and which way up
       the card is. Doesn't need a perfect crop.
    2. If the number is still missing, read the bottom-corner number box on the
       right-way-up card; if the name is missing, read the name box.
    3. Look the card up on TCGdex (plus cards you added yourself) by name + number;
       when several printings match, the attack names in the OCR text, then the
       image hash, pick one.

    res.sure says whether the pick is solid; when it isn't, res.alternatives holds
    the other likely cards so you can choose.
    """
    near = [c for _, c in seen]

    cands = []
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
        own = _own_cards(store, name, number)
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
                cands = [card_from_row(r) for r in (store.find_local(name, number)
                                                    if name else [])]
            # your own cards first: they're the ones the database is missing
            cands = _dedupe(own + cands)
            if cands:
                cands = rank_by_text(_pick(cands, res.ocr), full["text"], number)
                for c in own:  # an exact hit on a card you added beats a near miss online
                    c["_text_score"] += 5
                cands.sort(key=lambda c: -c["_text_score"])
                # Without a clearly read name, a number (or Dex number) alone can point
                # at a different Pokémon: only accept it if its attacks are on the card.
                if not name_sure and full["card_words"] >= 3 and not any(
                        squash_hit(a, full["text"]) for a in cands[0].get("attacks", [])):
                    res.note = "Couldn't read the name clearly"
                    res.alternatives = _dedupe(near + cands)[:6]
                    cands = []
            if cands:
                top = [c for c in cands if c["_text_score"] == cands[0]["_text_score"]]
                if len(top) > 1:
                    top = hashmatch.rank_candidates(img, top)
                    res.method = "ocr+hash"
                else:
                    res.method = "ocr"
                res.card = top[0]
                res.note = _mismatch_note(res.card, number, total) \
                    if not res.card["id"].startswith(CUSTOM_PREFIX) else ""
                exact = bool(number) and res.card.get("number", "").lstrip("0") == \
                    number.lstrip("0")
                res.sure = name_sure and exact and len(top) == 1 and not res.note
                res.alternatives = [c for c in _dedupe(top + cands + near)
                                    if c["id"] != res.card["id"]][:5]
                return res

    # Fallback: the closest card seen before, if it's at all close
    if near:
        res.card, res.method, res.sure = near[0], "hash", False
        res.alternatives = _dedupe(near[1:] + res.alternatives)[:5]
        res.note = res.note or "Looks like a card you've scanned before"
        return res
    if not res.note:
        res.note = "card not recognised"
    return res
