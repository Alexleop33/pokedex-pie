"""Every Pokémon species name, for spotting the name anywhere in OCR text.

Fetched once from PokéAPI (public, no key) and cached in the data folder, so it
works offline after the first successful scan.
"""
import json
import re
from difflib import SequenceMatcher

import requests

from . import config

CACHE = config.DATA_DIR / "pokemon_species.json"   # in National Dex order
URL = "https://pokeapi.co/api/v2/pokemon-species?limit=2000"
_names = None

# PokéAPI slugs that print differently on cards
_FIX = {"mr-mime": "Mr. Mime", "mime-jr": "Mime Jr.", "mr-rime": "Mr. Rime",
        "type-null": "Type: Null", "ho-oh": "Ho-Oh", "porygon-z": "Porygon-Z",
        "jangmo-o": "Jangmo-o", "hakamo-o": "Hakamo-o", "kommo-o": "Kommo-o",
        "farfetchd": "Farfetch'd", "sirfetchd": "Sirfetch'd", "nidoran-f": "Nidoran",
        "nidoran-m": "Nidoran", "flabebe": "Flabébé"}


def species():
    """All species names in National Dex order (index 0 = No. 0001)."""
    global _names
    if _names is None:
        try:
            _names = json.loads(CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            try:
                r = requests.get(URL, timeout=config.API_TIMEOUT_S)
                r.raise_for_status()
                rows = r.json()["results"]
                num = lambda x: int(x["url"].rstrip("/").rsplit("/", 1)[1])
                rows.sort(key=num)
                _names = [_FIX.get(x["name"], x["name"].replace("-", " ").title()) for x in rows]
                CACHE.parent.mkdir(parents=True, exist_ok=True)
                CACHE.write_text(json.dumps(_names), encoding="utf-8")
            except Exception:
                return []  # try again next time rather than caching the failure
    return _names


def all_names():
    return species()


def by_dex_number(text):
    """'NO. 0831 Sheep Pokémon' under the art -> 'Wooloo'. None if not found."""
    sp = species()
    for m in re.finditer(r"N[O0o]\s*[.,:]?\s*([0-9OoIl]{3,4})", text):
        digits = m.group(1).translate(str.maketrans("OoIl", "0011"))
        n = int(digits)
        if 1 <= n <= len(sp):
            return sp[n - 1]
    return None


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
