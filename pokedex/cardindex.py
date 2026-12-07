"""Local index of every card, and the multi-check scorer that uses it.

Every check that reads something off the scan (name, HP, collector number, set total,
attack names, Pokédex number, picture) adds points to every card that agrees with it.
Nothing is ruled out by a single bad read: a field that couldn't be read adds nothing.
The points become a confidence with a softmax over the best few cards.

The index is built once (on the PC, it takes a while) from TCGdex:
    python -m pokedex.app build-index            # text only (~20k requests)
    python -m pokedex.app build-index --images   # + picture fingerprints (slow)
and lives in data/card_index.json.gz (a few MB). Copy it to the Pi's data folder.
"""
import gzip
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

import numpy as np

from . import config

try:
    from rapidfuzz import fuzz, process
except ImportError:  # works without it, just slower
    fuzz = process = None

# Points each agreeing check adds (log-evidence). Tuned on simulated scans; see PR notes.
W_NAME, W_NUM, W_TOTAL, W_HP, W_ATTACK, W_DEX = 6.0, 3.0, 2.0, 2.0, 2.0, 2.0
ALT_NAME_WEIGHT = 0.97  # a name found off the name bar counts a little less
W_PICTURE = 4.0          # a near-identical picture fingerprint
PICTURE_NEAR, PICTURE_FAR = 100, 200   # pHash+dHash bit distance: full points .. none

FIELDS = ("id", "name", "number", "total", "hp", "attacks", "dex", "set_name", "image",
          "phash", "dhash")
_KEY = lambda t: re.sub(r"[^a-z]", "", (t or "").lower())  # noqa: E731
_num = lambda s: re.sub(r"^([A-Z]*)0+(\d)", r"\1\2", str(s or "").upper())  # noqa: E731
_POP = np.array([bin(i).count("1") for i in range(256)], np.uint16)


class CardIndex:
    def __init__(self, rows):
        """rows: list of dicts with the FIELDS keys (missing ones are fine)."""
        self.rows = rows
        self.ids = {r["id"]: i for i, r in enumerate(rows)}
        self.names = sorted({r["name"] for r in rows})
        self.by_name = {}
        for i, r in enumerate(rows):
            self.by_name.setdefault(r["name"], []).append(i)
        self.num = np.array([_num(r.get("number")) for r in rows])
        self.total = np.array([_num(r.get("total")) for r in rows])
        self.hp = np.array([str(r.get("hp") or "") for r in rows])
        self.dex = np.array([int(r.get("dex") or 0) for r in rows])
        self.attacks = [[_KEY(a) for a in r.get("attacks") or [] if len(_KEY(a)) >= 4]
                        for r in rows]
        # attack name -> rows that have it: one substring test per distinct attack
        # instead of one per card (~10x fewer, and no Python loop over 20k cards)
        by_attack = {}
        for i, atk in enumerate(self.attacks):
            for a in atk:
                by_attack.setdefault(a, []).append(i)
        self.attack_rows = {a: np.array(ix, np.int64) for a, ix in by_attack.items()}
        self.long_names = [n for n in self.names if len(n) >= 4]
        self._hashes = None
        self._extra = (None, None)

    # --- loading -----------------------------------------------------------------
    @classmethod
    def load(cls, path=None):
        path = path or config.INDEX_PATH
        with gzip.open(path, "rt", encoding="utf-8") as f:
            data = json.load(f)
        rows = [dict(zip(data["fields"], r)) for r in data["cards"]]
        idx = cls(rows)
        idx.built = data.get("built")
        return idx

    def with_extra(self, cards):
        """A copy that also knows these cards (your own added cards)."""
        if not cards:
            return self
        extra = [card_to_row(c) for c in cards if c["id"] not in self.ids]
        if not extra:
            return self
        key = tuple(sorted(r["id"] for r in extra))
        if self._extra[0] != key:  # rebuilding 20k rows every scan cost ~1 s on the Pi
            self._extra = (key, CardIndex(self.rows + extra))
        return self._extra[1]

    def card(self, i):
        """Index row -> the app's normal card dict (no prices; fetch those online)."""
        r = self.rows[i]
        return {"id": r["id"], "name": r["name"], "number": r.get("number") or "",
                "set": {"id": r["id"].rsplit("-", 1)[0], "name": r.get("set_name"),
                        "printedTotal": r.get("total")},
                "hp": r.get("hp"), "attacks": r.get("attacks") or [], "types": [],
                "images": ({"small": f"{r['image']}/low.jpg", "large": f"{r['image']}/high.jpg"}
                           if r.get("image") else {})}

    # --- text checks -------------------------------------------------------------
    def _name_sims(self, name):
        sims = {}
        if name and len(_KEY(name)) >= 3:
            if process:
                for nm, sc, _ in process.extract(name, self.names, scorer=fuzz.WRatio, limit=40):
                    sims[nm] = sc / 100
            else:
                k = name.lower()
                for nm in self.names:
                    if abs(len(nm) - len(k)) <= 4:
                        sims[nm] = SequenceMatcher(None, k, nm.lower()).ratio()
        return sims

    def name_match(self, name):
        """How well the read name matches the closest card name (0..1)."""
        return max(self._name_sims(name).values(), default=0.0)

    def _name_scores(self, name, text, alts=()):
        sims = self._name_sims(name)
        for alt in alts:  # other lines from the top of the card (Trainer/Energy names)
            for nm, sc in self._name_sims(alt).items():
                sims[nm] = max(sims.get(nm, 0), ALT_NAME_WEIGHT * sc)
        if text and process:  # names elsewhere on the card count for less
            for nm, sc, _ in process.extract(text[:600], self.long_names,
                                             scorer=fuzz.partial_ratio, limit=40,
                                             score_cutoff=90):
                if sc >= 90:
                    sims[nm] = max(sims.get(nm, 0), 0.85 * sc / 100)
        return sims

    def text_scores(self, f):
        """Points per card from the text fields (dict from ocr.read_fields)."""
        s = np.zeros(len(self.rows), np.float32)
        for nm, sc in self._name_scores(f.get("name"), f.get("text"), f.get("name_alts") or ()).items():
            pts = W_NAME * max(0.0, (sc - 0.6) / 0.4)
            if pts:
                s[self.by_name[nm]] += pts
        if f.get("number"):
            s[self.num == _num(f["number"])] += W_NUM
        if f.get("total"):
            s[self.total == _num(f["total"])] += W_TOTAL
        if f.get("hp"):
            s[self.hp == str(f["hp"])] += W_HP
        if f.get("dex"):
            s[self.dex == int(f["dex"])] += W_DEX
        blob = _KEY(f.get("text"))
        if blob:
            for a, ix in self.attack_rows.items():
                if a in blob:
                    np.add.at(s, ix, W_ATTACK)
        return s

    # --- picture check -----------------------------------------------------------
    def _hash_matrix(self):
        """Packed pHash+dHash bits for every card that has them (N x 64 bytes)."""
        if self._hashes is None:
            ok = [i for i, r in enumerate(self.rows) if r.get("phash") and r.get("dhash")]
            m = np.zeros((len(ok), 64), np.uint8)
            for j, i in enumerate(ok):
                m[j] = np.frombuffer(bytes.fromhex(self.rows[i]["phash"] + self.rows[i]["dhash"]),
                                     np.uint8)
            self._hashes = (np.array(ok, np.int64), m)
        return self._hashes

    def has_pictures(self):
        return len(self._hash_matrix()[0]) > 0

    def picture_distances(self, phash_hex, dhash_hex):
        """(card indices, bit distances) for every card with a fingerprint."""
        ids, m = self._hash_matrix()
        q = np.frombuffer(bytes.fromhex(phash_hex + dhash_hex), np.uint8)
        return ids, _POP[np.bitwise_xor(m, q)].sum(axis=1).astype(np.int64)

    def picture_scores(self, phash_hex, dhash_hex):
        s = np.zeros(len(self.rows), np.float32)
        ids, d = self.picture_distances(phash_hex, dhash_hex)
        if len(ids):
            s[ids] = W_PICTURE * np.clip((PICTURE_FAR - d) / (PICTURE_FAR - PICTURE_NEAR), 0, 1)
        return s


def rank(scores, top=6):
    """Best `top` cards as [(index, points, confidence)], confidence by softmax."""
    order = np.argsort(-scores)[:top]
    best = float(scores[order[0]]) if len(order) else 0.0
    if best <= 0:
        return [(int(i), 0.0, 0.0) for i in order]
    e = np.exp(scores[order] - best)
    # the long tail of other cards also gets a little probability
    p = e / (e.sum() + max(0, len(scores) - top) * np.exp(-best))
    return [(int(i), float(scores[i]), float(pi)) for i, pi in zip(order, p)]


def card_to_row(c):
    s = c.get("set") or {}
    return {"id": c["id"], "name": c.get("name", "?"), "number": c.get("number"),
            "total": s.get("printedTotal"), "hp": c.get("hp"),
            "attacks": c.get("attacks") or [], "dex": None, "set_name": s.get("name"),
            "image": None, "phash": None, "dhash": None}


_index, _index_mtime = None, None


def get():
    """The index from disk (reloaded if the file changed), or None if not built yet."""
    global _index, _index_mtime
    try:
        mtime = config.INDEX_PATH.stat().st_mtime
    except OSError:
        return None
    if _index is None or mtime != _index_mtime:
        _index, _index_mtime = CardIndex.load(), mtime
    return _index


# --- building -----------------------------------------------------------------------
def build(path=None, images=False, workers=8, log=print):
    """Download every physical card from TCGdex into a local index.

    Resumable: each finished set is cached in data/index_cache/, so a rerun only
    fetches what's missing (and new sets)."""
    from . import api, hashmatch
    path = path or config.INDEX_PATH
    cache = config.DATA_DIR / "index_cache"
    cache.mkdir(parents=True, exist_ok=True)
    sets = api._sets()
    log(f"{len(sets)} sets")
    all_rows = []

    def detail(brief):
        try:
            d = api._get(f"/cards/{brief['id']}")
        except api.Offline:
            d = {}
        atk = [a.get("name", "") for a in d.get("attacks") or []] + \
              [a.get("name", "") for a in d.get("abilities") or []]
        dex = (d.get("dexId") or [None])[0]
        row = {"id": brief["id"], "name": brief.get("name", "?"),
               "number": api._num(brief.get("localId")), "hp": d.get("hp"),
               "attacks": atk, "dex": dex, "image": brief.get("image"),
               "phash": None, "dhash": None}
        if images and brief.get("image"):
            try:
                row["phash"], row["dhash"] = hashmatch.hash_url(brief["image"] + "/low.jpg")
            except Exception:
                pass
        return row

    for n, s in enumerate(sets, 1):
        f = cache / f"{s['id']}{'.img' if images else ''}.json"
        if f.exists():
            rows = json.loads(f.read_text(encoding="utf-8"))
        else:
            full = api._get(f"/sets/{s['id']}")
            briefs = [b for b in full.get("cards") or [] if "/tcgp/" not in (b.get("image") or "")]
            with ThreadPoolExecutor(max_workers=workers) as pool:
                rows = list(pool.map(detail, briefs))
            total = (full.get("cardCount") or {}).get("official")
            for r in rows:
                r["total"], r["set_name"] = total, full.get("name")
            f.write_text(json.dumps(rows), encoding="utf-8")
        all_rows += rows
        log(f"[{n}/{len(sets)}] {s['id']}: {len(rows)} cards")
    data = {"version": 1, "built": time.time(), "fields": list(FIELDS),
            "cards": [[r.get(k) for k in FIELDS] for r in all_rows]}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    tmp.replace(path)
    log(f"wrote {path} ({len(all_rows)} cards, {path.stat().st_size // 1024} KB)")
    return path
