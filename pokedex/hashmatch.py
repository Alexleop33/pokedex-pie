"""Image-hash fallback (used only when OCR can't identify the card).

Combines a 256-bit pHash and dHash; a single short hash collides too often
across ~20k cards (lesson from github.com/jslok/card-scanner).
"""
import io

import cv2
import requests
from PIL import Image

from . import config

try:
    import imagehash
except ImportError:  # app still runs, just without the fallback
    imagehash = None


def available():
    return imagehash is not None


def _pil(img_bgr):
    return Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))


def hash_image(img):
    """img: BGR ndarray or PIL image. Returns (phash_hex, dhash_hex)."""
    if not isinstance(img, Image.Image):
        img = _pil(img)
    img = img.convert("RGB").resize((config.CARD_W, config.CARD_H))
    return (str(imagehash.phash(img, hash_size=config.HASH_SIZE)),
            str(imagehash.dhash(img, hash_size=config.HASH_SIZE)))


def distance(a, b):
    """a, b: (phash_hex, dhash_hex). Sum of Hamming distances."""
    h = imagehash.hex_to_hash
    return (h(a[0]) - h(b[0])) + (h(a[1]) - h(b[1]))


def hash_url(url):
    r = requests.get(url, timeout=config.API_TIMEOUT_S)
    r.raise_for_status()
    return hash_image(Image.open(io.BytesIO(r.content)))


def best_match(store, card_bgr):
    """Return (card_id, distance) of the closest stored hash, or (None, None)."""
    if not available():
        return None, None
    target = hash_image(card_bgr)
    best = (None, None)
    for row in store.all_hashes():
        d = distance(target, (row["phash"], row["dhash"]))
        if best[1] is None or d < best[1]:
            best = (row["card_id"], d)
    if best[1] is not None and best[1] <= config.HASH_MAX_DISTANCE:
        return best
    return None, best[1]


def rank_candidates(card_bgr, candidates):
    """Order API candidates by visual similarity to the scan (tie-breaker)."""
    if not available() or len(candidates) < 2:
        return candidates
    target = hash_image(card_bgr)
    scored = []
    for c in candidates[:8]:  # cap network use
        url = c.get("images", {}).get("small")
        try:
            scored.append((distance(target, hash_url(url)), c))
        except Exception:
            scored.append((10_000, c))
    scored.sort(key=lambda t: t[0])
    return [c for _, c in scored] + candidates[8:]
