"""Local SQLite store: card catalogue cache, your collection, prices, hashes."""
import json
import sqlite3
import time

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,            -- TCGdex id, e.g. 'sv03.5-025'
    name TEXT NOT NULL,
    set_id TEXT, set_name TEXT, number TEXT, set_total TEXT,
    rarity TEXT, image_url TEXT,
    data TEXT                       -- normalised card JSON (see api.normalize)
);
CREATE TABLE IF NOT EXISTS collection (
    row_id INTEGER PRIMARY KEY,
    card_id TEXT NOT NULL REFERENCES cards(id),
    qty INTEGER NOT NULL DEFAULT 1,
    condition TEXT DEFAULT 'NM',
    notes TEXT DEFAULT '',
    scan_path TEXT,
    added_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS prices (
    card_id TEXT PRIMARY KEY REFERENCES cards(id),
    data TEXT NOT NULL,             -- {'tcgplayer': {...}, 'cardmarket': {...}}
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS hashes (
    card_id TEXT PRIMARY KEY,
    phash TEXT NOT NULL,
    dhash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cards_name ON cards(name COLLATE NOCASE);
"""


class Store:
    def __init__(self, path=config.DB_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # --- catalogue -----------------------------------------------------------
    def upsert_card(self, c):
        s = c.get("set", {})
        self.db.execute(
            "INSERT OR REPLACE INTO cards VALUES (?,?,?,?,?,?,?,?,?)",
            (c["id"], c["name"], s.get("id"), s.get("name"), c.get("number"),
             str(s.get("printedTotal", "")), c.get("rarity"),
             c.get("images", {}).get("large") or c.get("images", {}).get("small"),
             json.dumps(c)))
        self.db.commit()

    def get_card(self, card_id):
        return self.db.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()

    def search_local(self, query, limit=60):
        """Cached catalogue cards whose name contains query (offline search)."""
        return self.db.execute(
            "SELECT * FROM cards WHERE name LIKE ? ORDER BY name LIMIT ?",
            (f"%{query}%", limit)).fetchall()

    def find_local(self, name, number=None):
        q, args = "SELECT * FROM cards WHERE name=? COLLATE NOCASE", [name]
        if number:
            q += " AND number=?"
            args.append(number)
        return self.db.execute(q, args).fetchall()

    def find_custom(self, name):
        """Cards you added yourself (ids start with 'my-') with this name."""
        return self.db.execute(
            "SELECT * FROM cards WHERE id LIKE 'my-%' AND name LIKE ? COLLATE NOCASE",
            (f"%{name}%",)).fetchall()

    def all_custom(self):
        """Every card you added yourself."""
        return self.db.execute("SELECT * FROM cards WHERE id LIKE 'my-%'").fetchall()

    def add_custom(self, name, number, set_total="", set_name="", hp=None):
        """Save a card the database doesn't have (new promo, misprint...). Returns its dict."""
        import re
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "card"
        num = re.sub(r"[^A-Za-z0-9]", "", number or "") or "0"
        cid = f"my-{slug}-{num}-{int(time.time())}"
        c = {"id": cid, "name": name.strip(), "number": num,
             "set": {"id": "my", "name": set_name.strip() or "My cards",
                     "printedTotal": re.sub(r"[^A-Za-z0-9]", "", set_total or "")},
             "hp": hp, "attacks": [], "types": [], "images": {}, "prices": {}}
        self.upsert_card(c)
        return c

    # --- collection ----------------------------------------------------------
    def owned(self, card_id):
        return self.db.execute("SELECT * FROM collection WHERE card_id=?",
                               (card_id,)).fetchone()

    def add_to_collection(self, card_id, scan_path=None):
        """Add one copy. Returns True if this card is new to the collection."""
        now = time.time()
        row = self.owned(card_id)
        if row:
            self.db.execute("UPDATE collection SET qty=qty+1, updated_at=? WHERE row_id=?",
                            (now, row["row_id"]))
        else:
            self.db.execute(
                "INSERT INTO collection (card_id, scan_path, added_at, updated_at) "
                "VALUES (?,?,?,?)", (card_id, scan_path, now, now))
        self.db.commit()
        return row is None

    EDITABLE = {"qty", "condition", "notes"}

    def edit_entry(self, row_id, **fields):
        bad = set(fields) - self.EDITABLE
        if bad:
            raise ValueError(f"not editable: {bad}")
        if fields.get("qty", 1) <= 0:
            return self.delete_entry(row_id)
        sets = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE collection SET {sets}, updated_at=? WHERE row_id=?",
                        (*fields.values(), time.time(), row_id))
        self.db.commit()

    def delete_entry(self, row_id):
        self.db.execute("DELETE FROM collection WHERE row_id=?", (row_id,))
        self.db.commit()

    def list_collection(self):
        return self.db.execute(
            "SELECT col.*, c.name, c.set_name, c.number, c.set_total, c.rarity, "
            "p.data AS price_data, p.fetched_at AS price_at "
            "FROM collection col JOIN cards c ON c.id = col.card_id "
            "LEFT JOIN prices p ON p.card_id = col.card_id "
            "ORDER BY col.added_at DESC").fetchall()

    # --- prices --------------------------------------------------------------
    def save_price(self, card_id, data):
        self.db.execute("INSERT OR REPLACE INTO prices VALUES (?,?,?)",
                        (card_id, json.dumps(data), time.time()))
        self.db.commit()

    def get_price(self, card_id):
        """Returns (data, fetched_at) or (None, None)."""
        r = self.db.execute("SELECT data, fetched_at FROM prices WHERE card_id=?",
                            (card_id,)).fetchone()
        return (json.loads(r["data"]), r["fetched_at"]) if r else (None, None)

    # --- hashes --------------------------------------------------------------
    def save_hash(self, card_id, phash, dhash):
        self.db.execute("INSERT OR REPLACE INTO hashes VALUES (?,?,?)",
                        (card_id, phash, dhash))
        self.db.commit()

    def all_hashes(self):
        return self.db.execute("SELECT * FROM hashes").fetchall()
