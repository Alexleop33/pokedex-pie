"""Every Pokémon species name, for spotting the name anywhere in OCR text.

Fetched once from PokéAPI (public, no key) and cached in the data folder, so it
works offline after the first successful scan.
"""
import json
import re
from difflib import SequenceMatcher

import requests

from . import config

CACHE = config.DATA_DIR / "pokemon_names.json"
URL = "https://pokeapi.co/api/v2/pokemon-species?limit=2000"
_names = None

# PokéAPI slugs that print differently on cards
_FIX = {"mr-mime": "Mr. Mime", "mime-jr": "Mime Jr.", "mr-rime": "Mr. Rime",
        "type-null": "Type: Null", "ho-oh": "Ho-Oh", "porygon-z": "Porygon-Z",
        "jangmo-o": "Jangmo-o", "hakamo-o": "Hakamo-o", "kommo-o": "Kommo-o",
        "farfetchd": "Farfetch'd", "sirfetchd": "Sirfetch'd", "nidoran-f": "Nidoran",
        "nidoran-m": "Nidoran", "flabebe": "Flabébé"}


def all_names():
    global _names
    if _names is None:
        try:
            _names = json.loads(CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            try:
                r = requests.get(URL, timeout=config.API_TIMEOUT_S)
                r.raise_for_status()
                slugs = [x["name"] for x in r.json()["results"]]
                _names = sorted({_FIX.get(n, n.replace("-", " ").title()) for n in slugs})
                CACHE.parent.mkdir(parents=True, exist_ok=True)
                CACHE.write_text(json.dumps(_names), encoding="utf-8")
            except Exception:
                _names = []
    return _names


def _key(s):
    return re.sub(r"[^a-z]", "", s.lower())


def find_in_text(text, names=None):
    """Best (name, score) for a Pokémon name found among the OCR'd words, or (None, 0)."""
    names = all_names() if names is None else names
    if not names:
        return None, 0.0
    index = {}
    for n in names:
        index.setdefault(_key(n), n)
    words = [w for w in re.findall(r"[A-Za-zéÉ'.:\-]+", text)]
    best, best_score = None, 0.0
    for i in range(len(words)):
        for span in (1, 2):
            chunk = _key("".join(words[i:i + span]))
            if len(chunk) < 4:
                continue
            if chunk in index:
                score = 1.0 + 0.01 * len(chunk)   # exact; longer names beat short ones
            else:
                # fuzzy: only compare against names of a similar length (fast enough)
                score, hit = 0.0, None
                for k, n in index.items():
                    if abs(len(k) - len(chunk)) <= 2 and k[0] == chunk[0]:
                        r = SequenceMatcher(None, chunk, k).ratio()
                        if r > score:
                            score, hit = r, n
                if score < 0.84:
                    continue
                chunk = _key(hit)
            if score > best_score:
                best, best_score = index[chunk], score
    return best, best_score
