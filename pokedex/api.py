"""Card lookups + prices from TCGdex (https://tcgdex.dev): free, no API key.

pokemontcg.io was returning 500/502 on 2026-12-02, so TCGdex is the source.
Every card is normalised to one shape so the rest of the app doesn't care:
  {id, name, number, set: {id, name, printedTotal}, rarity, hp, types,
   images: {small, large}, prices: {...}}
"""
import time

import requests

from . import config

_session = requests.Session()
_session.headers["User-Agent"] = "pokedex-pi/1.0"


class Offline(Exception):
    pass


def _get(path, **params):
    try:
        r = _session.get(f"{config.API_BASE}{path}", params=params,
                         timeout=config.API_TIMEOUT_S)
        r.raise_for_status()
        return r.json()
    except (requests.RequestException, ValueError) as e:
        raise Offline(str(e)) from e


def _num(s):
    """'025' -> '25', 'TG05' -> 'TG5'. Collector numbers compare without zeros."""
    s = str(s or "").upper()
    head = s.rstrip("0123456789")
    tail = s[len(head):]
    return head + (str(int(tail)) if tail else "")


def normalize(d):
    s = d.get("set") or {}
    img = d.get("image")
    return {
        "id": d["id"],
        "name": d.get("name", "?"),
        "number": _num(d.get("localId")),
        "set": {"id": s.get("id"), "name": s.get("name"),
                "printedTotal": (s.get("cardCount") or {}).get("official")},
        "rarity": d.get("rarity"),
        "hp": d.get("hp"),
        "types": d.get("types") or [],
        "attacks": [a.get("name", "") for a in d.get("attacks") or []]
                   + [a.get("name", "") for a in d.get("abilities") or []],
        "images": {"small": f"{img}/low.jpg", "large": f"{img}/high.jpg"} if img else {},
        "prices": extract_prices(d),
    }


def extract_prices(d):
    p = d.get("pricing") or {}
    return {"tcgplayer": p.get("tcgplayer") or {}, "cardmarket": p.get("cardmarket") or {}}


def headline_price(prices):
    """Best single USD market price (TCGplayer), else Cardmarket EUR trend. Or None."""
    tp = (prices or {}).get("tcgplayer") or {}
    for variant in ("holofoil", "normal", "reverse-holofoil", "1st-edition-holofoil"):
        v = (tp.get(variant) or {}).get("marketPrice")
        if v:
            return float(v)
    for v in tp.values():
        if isinstance(v, dict) and v.get("marketPrice"):
            return float(v["marketPrice"])
    cm = (prices or {}).get("cardmarket") or {}
    v = cm.get("trend") or cm.get("avg")
    return float(v) if v else None


def _is_physical(brief):
    # TCGdex also lists TCG Pocket (phone game) cards; those can't be scanned.
    return "/tcgp/" not in (brief.get("image") or "")


def card_image(c):
    """Official card art, downloaded once into data/img/. Path, or None if unavailable."""
    cache = config.DATA_DIR / "img" / f"{c['id']}.jpg"
    if cache.exists():
        return cache
    url = (c.get("images") or {}).get("small")
    if not url:
        return None
    try:
        r = _session.get(url, timeout=10)
        r.raise_for_status()
    except requests.RequestException:
        return None
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(r.content)
    return cache


def get_card(card_id):
    return normalize(_get(f"/cards/{card_id}"))


_sets_cache = None


def _sets():
    global _sets_cache
    if _sets_cache is None:
        _sets_cache = [s for s in _get("/sets") if "/tcgp/" not in (s.get("logo") or "")]
    return _sets_cache


def _by_number_and_total(number, set_total):
    """Card id is '<set>-<localId>', so try every set with that printed total."""
    total = int(_num(set_total)) if _num(set_total).isdigit() else None
    out = []
    for s in reversed(_sets()):  # newest first
        if total is None or (s.get("cardCount") or {}).get("official") != total:
            continue
        n = _num(number)
        ids = {f"{s['id']}-{n}"}
        if n.isdigit():
            ids |= {f"{s['id']}-{int(n):03d}", f"{s['id']}-{int(n):02d}"}
        for cid in ids:
            try:
                out.append(get_card(cid))
                break
            except Offline:
                continue
    return out


def _fetch_many(ids):
    """Fetch several cards at once (the Pi spends most lookup time waiting on the network)."""
    from concurrent.futures import ThreadPoolExecutor

    def one(cid):
        try:
            return get_card(cid)
        except Offline:
            return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        return [c for c in pool.map(one, ids) if c]


def _by_name(name, number, set_total, max_details):
    briefs = _get("/cards", name=f"eq:{name}") or _get("/cards", name=name) or []
    briefs = [b for b in briefs if _is_physical(b)]
    if number:
        briefs = [b for b in briefs if _num(b.get("localId")) == _num(number)] or briefs
    briefs = list(reversed(briefs))  # TCGdex lists oldest first; newest is a better guess
    cards = _fetch_many([b["id"] for b in briefs[:max_details]])
    if set_total:
        cards = [c for c in cards if str(c["set"]["printedTotal"]) == _num(set_total)] or cards
    return cards


def search(name=None, number=None, set_total=None, max_details=6):
    """Return normalised candidate cards, best first.

    Name (+number) first; if the name OCR was garbage, number/total alone
    still pins the card down to a handful of sets.
    """
    if name:
        cards = _by_name(name, number, set_total, max_details)
        if cards and (not number or any(c["number"] == _num(number) for c in cards)):
            return cards
    if number and set_total:
        cards = _by_number_and_total(number, set_total) or ([] if not name else cards)
        if name:  # a misread name still helps: rank by closeness
            from difflib import SequenceMatcher
            sim = lambda c: SequenceMatcher(None, name.lower(), c["name"].lower()).ratio()
            cards.sort(key=sim, reverse=True)
        return cards
    return cards if name else []


def prices_for(store, card_id, max_age=config.PRICE_MAX_AGE_S):
    """Return (prices, fetched_at, is_stale). Refreshes online when stale."""
    cached, at = store.get_price(card_id)
    if cached is not None and time.time() - at < max_age:
        return cached, at, False
    try:
        card = get_card(card_id)
    except Offline:
        return cached, at, True  # last known price + its timestamp
    store.upsert_card(card)
    store.save_price(card_id, card["prices"])
    return card["prices"], time.time(), False


def search_online(query, limit=60):
    """Free-text card lookup for the UI's online search.

    Returns light results [{id, name, number, set_name, image}], newest first.
    Prices come later, when a result is opened (get_card), so this is one request.
    """
    query = query.strip()
    if not query:
        return []
    briefs = [b for b in _get("/cards", name=query) if _is_physical(b)]
    try:
        set_names = {s["id"]: s.get("name") for s in _sets()}
    except Offline:
        set_names = {}
    out = []
    for b in reversed(briefs):  # TCGdex lists oldest first
        set_id = b["id"].rsplit("-", 1)[0]
        out.append({"id": b["id"], "name": b.get("name", "?"), "number": _num(b.get("localId")),
                    "set_name": set_names.get(set_id, set_id), "image": b.get("image")})
        if len(out) >= limit:
            break
    return out


def list_set(set_id):
    """All cards (normalised briefs) in a set, for the hash index."""
    s = _get(f"/sets/{set_id}")
    return [get_card(b["id"]) for b in s.get("cards", [])]
