"""Full-screen Pokédex UI (800x480 landscape), pygame.

  python -m pokedex.gui            # PC: window, mouse = touch, webcam or image file
  python -m pokedex.gui --fullscreen

On the Pi it runs from systemd on KMS/DRM (no desktop) and reads the USB
touchscreen through evdev (see pokedex/touch.py and pi/pokedex.service).

Screens: home, scan, card, collection (with search), search (online lookup).
"""
import argparse
import json
import os
import queue
import signal
import threading
import time
from pathlib import Path

IS_PI = Path("/proc/device-tree/model").exists() and \
    "raspberry" in Path("/proc/device-tree/model").read_text(errors="ignore").lower()
if IS_PI:  # no desktop on the Pi: draw straight to the HDMI screen
    os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import cv2  # noqa: E402
import pygame  # noqa: E402

from . import api, camera, card as cardmod, config, hashmatch, identify, speech, splash  # noqa: E402
from .store import Store  # noqa: E402

W, H = 800, 480

# --- Look: classic red handheld, glossy blue lens, off-white bezel ----------------
RED = (220, 10, 45)
RED_DARK = (150, 0, 24)
RED_EDGE = (105, 0, 16)
RED_HI = (244, 72, 88)
BEZEL = (224, 224, 220)
BEZEL_SHADE = (176, 176, 172)
SCREEN = (20, 34, 40)
SCREEN_GRID = (26, 44, 50)
SCREEN_LINE = (44, 74, 82)
TEXT = (228, 244, 238)
TEXT_DIM = (136, 172, 168)
LENS = (40, 150, 240)
LENS_DARK = (12, 70, 160)
BLUE = (59, 155, 240)
BLUE_DARK = (22, 86, 168)
GREEN = (77, 190, 96)
GREEN_DARK = (30, 110, 50)
YELLOW = (250, 204, 64)
YELLOW_DARK = (172, 128, 10)
ORANGE = (240, 90, 40)
ORANGE_DARK = (150, 40, 10)
BLACK = (22, 22, 26)
WHITE = (250, 250, 250)
KEY = (236, 236, 232)
KEY_DARK = (160, 160, 156)

# The 3D-printed case is the "Pokédex"; the screen is just the screen.
BG = (12, 20, 25)
BAR_BG = (7, 12, 16)
BAR_W = 176                                     # button bar down the right edge
BAR = pygame.Rect(W - BAR_W, 0, BAR_W, H)
SIDE_X, SIDE_W = BAR.x + 14, BAR_W - 28
VIEW = pygame.Rect(12, 12, BAR.x - 24, H - 84)  # content; BACK lives below it, bottom left
BACK_POS = (12, H - 60)
FULL_VIEW = pygame.Rect(12, 12, W - 24, H - 84)  # screens without the side bar
KB_RECT = pygame.Rect(0, H - 232, W, 232)       # on-screen keyboard
KB_VIEW = pygame.Rect(12, 12, W - 24, KB_RECT.y - 24)
BINDER_COLS, BINDER_ROWS = 4, 2
SEARCH_SMALL = pygame.Rect(W - 212, H - 56, 200, 44)     # binder search pill, bottom right
SEARCH_TOP = pygame.Rect(W // 2 - 240, 10, 480, 44)      # where it glides to when tapped
SEARCH_ANIM_S = 0.25

_fonts = {}


def font(size):
    if size not in _fonts:
        for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                     "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"):
            if os.path.exists(path):
                _fonts[size] = pygame.font.Font(path, size)
                break
        else:
            _fonts[size] = pygame.font.Font(None, size + 6)
    return _fonts[size]


def text(surf, s, pos, size=20, color=TEXT, anchor="topleft", max_w=None):
    f = font(size)
    s = str(s)
    if max_w and f.size(s)[0] > max_w:
        while s and f.size(s + "…")[0] > max_w:
            s = s[:-1]
        s += "…"
    img = f.render(s, True, color)
    r = img.get_rect(**{anchor: pos})
    surf.blit(img, r)
    return r


def draw_heart(surf, center, width, color, thickness=3):
    """Outlined heart drawn as a shape (no emoji, so any font works)."""
    import math
    cx, cy = center
    k = width / 32.0
    pts = []
    for i in range(64):
        t = 2 * math.pi * i / 64
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * k, cy - y * k))
    pygame.draw.polygon(surf, color, pts, thickness)


_balls = {}


def ball(d):
    """Our own capsule-ball icon (red top, white bottom, black band, centre button),
    drawn once at 3x and smoothed down, then cached by size. No sourced art."""
    if d not in _balls:
        k = 3
        D = d * k
        big = pygame.Surface((D, D), pygame.SRCALPHA)
        c, r = (D // 2, D // 2), D // 2 - k
        pygame.draw.circle(big, BLACK, c, r)
        pygame.draw.circle(big, WHITE, c, r - 3 * k)
        pygame.draw.circle(big, RED, c, r - 3 * k, draw_top_left=True, draw_top_right=True)
        pygame.draw.circle(big, RED_HI, (c[0] - r // 3, c[1] - r // 2), r // 6)  # shine
        band = max(3 * k, D // 14)
        pygame.draw.rect(big, BLACK, (0, c[1] - band // 2, D, band))
        pygame.draw.circle(big, BLACK, c, D // 6)
        pygame.draw.circle(big, WHITE, c, D // 6 - 3 * k)
        pygame.draw.circle(big, KEY_DARK, c, D // 6 - 3 * k, 2 * k)
        _balls[d] = pygame.transform.smoothscale(big, (d, d))
    return _balls[d]


def money(v):
    return "—" if v is None else f"${v:,.2f}"


def ago(ts):
    if not ts:
        return "never"
    m = int((time.time() - ts) / 60)
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m} min ago"
    return f"{m // 60} h ago" if m < 1440 else f"{m // 1440} d ago"


def bevel(surf, rect, color, dark, pressed=False, radius=16, fg=WHITE, label=None, size=24):
    """Chunky handheld-style button: dark base, raised face, black outline."""
    face = rect.move(0, 5 if pressed else 0)
    pygame.draw.rect(surf, BLACK, rect.move(0, 7), border_radius=radius)
    pygame.draw.rect(surf, dark, rect.move(0, 5), border_radius=radius)
    pygame.draw.rect(surf, color, face, border_radius=radius)
    if radius < rect.h // 2:  # top shine on rounded-rect buttons only
        hi = face.inflate(-14, 0)
        hi.height, hi.y = 4, face.y + 5
        pygame.draw.rect(surf, tuple(min(255, c + 40) for c in color), hi, border_radius=2)
    else:
        pygame.draw.circle(surf, tuple(min(255, c + 50) for c in color),
                           (face.x + rect.w // 3, face.y + rect.h // 3), rect.h // 8)
    pygame.draw.rect(surf, BLACK, face, 3, border_radius=radius)
    if label:
        while size > 12 and font(size).size(label)[0] > rect.w - 20:
            size -= 2  # fonts differ between Windows and the Pi: shrink to fit
        text(surf, label, face.center, size, fg, "center")


class Button:
    def __init__(self, label, action, color=BLUE, dark=BLUE_DARK, h=70, fg=WHITE,
                 w=SIDE_W, radius=16, size=24):
        self.label, self.action, self.color, self.dark, self.h, self.fg = \
            label, action, color, dark, h, fg
        self.rect = pygame.Rect(0, 0, w, h)
        self.radius, self.size = radius, size
        self.pressed = False
        self.placed = False   # True when buttons() set its position itself

    def draw(self, surf):
        bevel(surf, self.rect, self.color, self.dark, self.pressed, self.radius, self.fg,
              self.label, self.size)


class Keyboard:
    """On-screen keyboard. Also takes typing from a real keyboard (PC dev)."""
    ABC = ["QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"]
    SYM = ["1234567890", "-'.&/#:", "!?,()+"]
    KW, KH, GAP = 70, 46, 8

    def __init__(self, title, value, on_change=None, on_done=None, max_len=60):
        self.title, self.value, self.max_len = title, value, max_len
        self.on_change, self.on_done = on_change, on_done
        self.symbols = False
        self.pressed = None
        self.layout()

    def layout(self):
        kw, kh, gap = self.KW, self.KH, self.GAP
        self.keys = []
        top = KB_RECT.y + 12
        for r, row in enumerate(self.SYM if self.symbols else self.ABC):
            extra = int(kw * 1.6) + gap if r == 2 else 0
            x = (W - (len(row) * (kw + gap) - gap + extra)) // 2
            for ch in row:
                self.keys.append((pygame.Rect(x, top + r * (kh + gap), kw, kh), ch))
                x += kw + gap
            if r == 2:
                self.keys.append((pygame.Rect(x, top + r * (kh + gap), int(kw * 1.6), kh), "DEL"))
        bottom = [("ABC" if self.symbols else "123", 110), ("SPACE", 320),
                  ("CLEAR", 120), ("DONE", 160)]
        x = (W - (sum(w for _, w in bottom) + gap * (len(bottom) - 1))) // 2
        for label, w in bottom:
            self.keys.append((pygame.Rect(x, top + 3 * (kh + gap), w, kh), label))
            x += w + gap

    def key_at(self, pos):
        for rect, label in self.keys:
            if rect.inflate(self.GAP, self.GAP).collidepoint(pos):
                return label
        return None

    def _set(self, value):
        self.value = value[:self.max_len]
        if self.on_change:
            self.on_change(self.value)

    def type(self, chars):
        v = self.value
        for ch in chars:
            # capitalise the first letter only, like a phone keyboard
            v += ch.upper() if not v else ch.lower()
        self._set(v)

    def press(self, label):
        if label == "DEL":
            self._set(self.value[:-1])
        elif label == "SPACE":
            if self.value and not self.value.endswith(" "):
                self._set(self.value + " ")
        elif label == "CLEAR":
            self._set("")
        elif label in ("123", "ABC"):
            self.symbols = not self.symbols
            self.layout()
        elif label == "DONE":
            if self.on_done:
                self.on_done(self.value.strip())
        else:
            self.type(label)

    def draw(self, surf):
        pygame.draw.rect(surf, BAR_BG, KB_RECT)
        pygame.draw.line(surf, SCREEN_LINE, (0, KB_RECT.y), (W, KB_RECT.y), 2)
        styles = {"DONE": (GREEN, GREEN_DARK, WHITE), "CLEAR": (ORANGE, ORANGE_DARK, WHITE),
                  "123": (YELLOW, YELLOW_DARK, BLACK), "ABC": (YELLOW, YELLOW_DARK, BLACK),
                  "DEL": (BLUE, BLUE_DARK, WHITE)}
        for rect, label in self.keys:
            color, dark, fg = styles.get(label, (KEY, KEY_DARK, BLACK))
            bevel(surf, rect, color, dark, self.pressed == label, radius=10, fg=fg,
                  label="" if label == "SPACE" else label, size=22)


class App:
    def __init__(self, fullscreen=False, image=None):
        pygame.init()
        flags = pygame.FULLSCREEN if (fullscreen or IS_PI) else 0
        self.surf = pygame.display.set_mode((W, H), flags)
        pygame.display.set_caption("Pokédex")
        if IS_PI:
            pygame.mouse.set_visible(False)
            from . import touch
            self.touch = touch.start(W, H)
        self.clock = pygame.time.Clock()
        self.store = Store()
        self.results = queue.Queue()
        self.busy = None              # status text while a worker runs
        self.state = "boot"           # opening animation first, then home
        self.boot_t0 = time.time()
        self.page = 0                 # binder page
        self.thumbs = {}              # card id -> pygame surface for the binder
        self.thumb_fetching = set()
        self.search_anim = None       # (start time, going_up) while the search bar moves
        self.search_mode = "mine"     # Search page: "mine" (my cards) or "all" (online)
        self.back_to = "home"         # where BACK goes from the card screen
        self.cam = None
        self.cam_tried = False
        self.test_image = image
        self.preview = None           # pygame surface
        self.card = None              # normalised card dict being shown
        self.card_img = None          # pygame surface
        self.card_new = False
        self.card_qty = 0
        self.card_notes = ""
        self.message = ""
        self.scroll = 0
        self.drag_from = None
        self.confirm_delete = False
        self.stats_cache = None
        self.rows_cache = None
        self.last_scan = None
        self.kb = None                # Keyboard while one is open
        self.pick = None              # picker: dict(res, card_bgr, options, thumbs, scan)
        self.add_form = {}            # "add my own card" fields
        self.query = ""               # collection filter
        self.net_query = ""           # online search text
        self.net_results = []
        self.net_note = ""
        self.list_hits = []
        self.field_hits = {}
        self.auto = config.AUTO_CAPTURE  # auto-capture when a card is held still
        self.reset_auto()

    def reset_auto(self):
        self.quad = None              # detected card outline, screen coords
        self.steady = 0               # detections in a row with the card still
        self.armed = True             # fires once, re-arms after the card leaves
        self.missing = 0
        self.frame_no = 0
        self.best_sharp = 0.0         # sharpest preview while the card is held still
        self.tracker = getattr(self, "tracker", None)    # card-finding thread (one per app)
        self.track_frame = self.track_out = None
        self.track_lock = getattr(self, "track_lock", threading.Lock())

    # --- workers ---------------------------------------------------------------
    def run_job(self, status, fn, *args):
        if self.busy:
            return
        self.busy = status
        self.busy_t0 = time.time()

        def wrap():
            try:
                self.results.put(("ok", fn(*args)))
            except Exception as e:  # show it on screen rather than crash the device
                self.results.put(("err", f"{type(e).__name__}: {e}"))
        threading.Thread(target=wrap, daemon=True).start()

    @staticmethod
    def guide_rect():
        """The card-shaped guide on the scan screen (screen coordinates)."""
        gh = H - 60
        r = pygame.Rect(0, 0, int(gh * 63 / 88), gh)
        r.center = (W // 2, H // 2)
        return r

    @classmethod
    def guide_crop(cls, frame):
        """Cut out whatever is inside the on-screen guide from a full camera frame.
        The preview fills the screen the same way, so the mapping is a scale + offset."""
        h, w = frame.shape[:2]
        scale = max(W / w, H / h)
        ox, oy = (w * scale - W) / 2, (h * scale - H) / 2
        g = cls.guide_rect()
        x0, y0 = int((g.left + ox) / scale), int((g.top + oy) / scale)
        x1, y1 = int((g.right + ox) / scale), int((g.bottom + oy) / scale)
        return cv2.resize(frame[max(0, y0):y1, max(0, x0):x1], (config.CARD_W, config.CARD_H))

    @classmethod
    def guide_box(cls, shape):
        """The on-screen guide in frame pixels: (x0, y0, x1, y1)."""
        h, w = shape[:2]
        scale = max(W / w, H / h)
        ox, oy = (w * scale - W) / 2, (h * scale - H) / 2
        g = cls.guide_rect()
        return ((g.left + ox) / scale, (g.top + oy) / scale,
                (g.right + ox) / scale, (g.bottom + oy) / scale)

    def scan_crops(self, frame):
        """Card crops to try, best guess first: the card outline that best fits the
        on-screen guide, then whatever is inside the guide."""
        h, w = frame.shape[:2]
        if 0.6 < w / h < 0.8 and cardmod.find_card(frame, use_model=False) is None:
            yield cv2.resize(frame, (config.CARD_W, config.CARD_H)), "photo"  # a straight card photo
            return
        box = self.guide_box(frame.shape)
        q = cardmod.find_card(frame, prefer=box)
        if q is not None:
            yield cardmod.warp_card(frame, q), "outline"
        if config.TRY_ALL_OUTLINES:  # draft; job_scan only gets here if still unsure
            for k, q2 in enumerate(cardmod.card_outlines(frame, prefer=box)):
                if q is None or k > 0:
                    yield cardmod.warp_card(frame, q2), f"outline{k + 1}"
        yield self.guide_crop(frame), "guide"

    def job_scan(self, frame):
        store = Store()  # sqlite connections are per thread
        # identify() reads the card both ways up itself, so no separate flip retry
        best = None
        self.busy = "Scanning card…"
        for card_bgr, how in self.scan_crops(frame):
            self.busy = "Searching the Pokédex…"
            res = identify.identify(store, card_bgr)
            print(f"[scan] crop={how} method={res.method} sure={res.sure} "
                  f"conf={res.confidence:.2f} card={(res.card or {}).get('id')} "
                  f"ocr={res.ocr.get('name')!r}/{res.ocr.get('hp')}/{res.ocr.get('number')} "
                  f"t={ {k: round(v, 2) for k, v in res.timing.items()} }")
            if best is None or (res.ok, res.sure, res.confidence) > \
                    (best[0].ok, best[0].sure, best[0].confidence):
                best = (res, card_bgr, how)
            if res.sure:
                break
        res, card_bgr, how = best
        if not res.ok:
            self.save_debug(frame, card_bgr, how, res)
            name = res.ocr.get("raw_name", "").strip()
            return ("pick", res, card_bgr, [],
                    "Couldn't read the card" + (f" (saw '{name}')" if name else "") +
                    ". Scan again, or add it yourself.")
        if not res.sure:  # let you choose: best guesses, or add your own card
            self.save_debug(frame, card_bgr, how, res, prefix="unsure")
            options = [res.card] + [c for c in res.alternatives if c["id"] != res.card["id"]]
            options = options[:4]
            self.busy = "Comparing matches…"
            # fetch the art now so the picker shows pictures (in parallel: 4 downloads)
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=4) as pool:
                imgs = list(pool.map(lambda c: api.card_image(c) if c.get("images") else None,
                                     options))
            for c, img in zip(options, imgs):
                c["_img"] = img
            return ("pick", res, card_bgr, options, "Which card is it?")
        self.save_debug(frame, card_bgr, how, res, prefix="last")
        return self.finish_scan(store, res.card, card_bgr, res.note)

    def finish_scan(self, store, c, card_bgr, note=""):
        """Save the identified card to the collection and show it."""
        self.busy = "Registering card…"
        if "prices" in c and c["prices"]:
            store.upsert_card(c)
            store.save_price(c["id"], c["prices"])
        elif store.get_card(c["id"]) is None:
            store.upsert_card(c)
        config.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        scan_path = config.IMAGE_DIR / f"{c['id']}_{int(time.time())}.jpg"
        cv2.imwrite(str(scan_path), card_bgr)
        is_new = store.add_to_collection(c["id"], str(scan_path))
        if hashmatch.available():  # next time this card is recognised instantly
            store.save_hash(c["id"], *hashmatch.hash_image(card_bgr))
        speech.announce_card(c, api.headline_price(c.get("prices")), is_new)
        c = dict(c, _note=note or "")
        if not c["id"].startswith(identify.CUSTOM_PREFIX):
            self.refresh_card_later(c["id"], scan_path)
        cached = config.DATA_DIR / "img" / f"{c['id']}.jpg"  # official art, if downloaded
        return ("card", c, is_new, cached if cached.exists() else scan_path)

    def refresh_card_later(self, card_id, scan_path=None):
        """Fetch full details, prices and the official art in the background, and
        update the card screen if it's still showing that card. Keeps the network
        (0.3-2 s, up to 15 s on bad Wi-Fi) out of the scan."""
        def work():
            store = Store()
            try:
                c = api.get_card(card_id)
            except api.Offline:
                return
            except Exception as e:  # never break the scan screen over a price
                print(f"[refresh] {card_id}: {e}")
                return
            store.upsert_card(c)
            store.save_price(card_id, c.get("prices") or {})
            self.results.put(("refresh", (card_id, c, self._card_image_path(c, scan_path))))
        threading.Thread(target=work, daemon=True).start()

    def job_pick(self, c, card_bgr):
        """You picked a card in the picker: save it (details and prices follow)."""
        store = Store()
        return self.finish_scan(store, {k: v for k, v in c.items() if k != "_img"}, card_bgr)

    def job_add_own(self, form, card_bgr):
        store = Store()
        c = store.add_custom(form["name"], form["number"], form["total"], form["set"])
        return self.finish_scan(store, c, card_bgr)

    @staticmethod
    def save_debug(frame, card_bgr, how, res, prefix="fail"):
        """Keep the last failed (and last successful) scan for inspection (data/debug/)."""
        try:
            d = config.DATA_DIR / "debug"
            d.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(d / f"{prefix}_frame.jpg"), frame)
            cv2.imwrite(str(d / f"{prefix}_card.jpg"), card_bgr)
            card = (res.card or {}).get("id")
            (d / f"{prefix}_info.txt").write_text(f"card={card} method={res.method}\ncrop={how}\nocr={res.ocr}\nnote={res.note}\n")
        except Exception:
            pass

    def _card_image_path(self, c, fallback=None):
        """Official card art (cached on disk), else our own scan."""
        return api.card_image(c) or fallback

    def job_open_card(self, card_id):
        """Open any card: from the local cache, else fetched from TCGdex."""
        store = Store()
        row, owned = store.get_card(card_id), store.owned(card_id)
        if row and row["data"]:
            c = json.loads(row["data"])
        else:
            try:
                c = api.get_card(card_id)
            except api.Offline:
                return ("fail", "Offline: can't load that card right now")
            store.upsert_card(c)
            store.save_price(card_id, c["prices"])
        prices, at, stale = api.prices_for(store, card_id)  # refreshes if old
        c["prices"] = prices or {}
        c["_price_at"], c["_stale"] = at, stale
        return ("card", c, False, self._card_image_path(c, owned["scan_path"] if owned else None))

    def job_net_search(self, q):
        try:
            return ("net", api.search_online(q), "")
        except api.Offline:
            local = [{"id": r["id"], "name": r["name"], "number": r["number"],
                      "set_name": r["set_name"]} for r in Store().search_local(q)]
            return ("net", local, "Offline: showing cards saved on this Pokédex")

    def poll_results(self):
        try:
            kind, payload = self.results.get_nowait()
        except queue.Empty:
            return
        if kind == "refresh":  # background price/details update, not a finished job
            card_id, c, img_path = payload
            if self.state == "card" and self.card and self.card.get("id") == card_id:
                self.card = dict(c, _price_at=time.time())
                self.load_card_image(img_path)
            self.stats_cache = self.rows_cache = None
            return
        self.busy = None
        self._frozen = None
        self.stats_cache = self.rows_cache = None
        if kind == "err":
            self.message = payload
            return
        if payload[0] == "fail":
            self.message = payload[1]
            return
        if payload[0] == "pick":
            _, res, card_bgr, options, msg = payload
            self.open_picker(res, card_bgr, options, msg)
            return
        if payload[0] == "net":
            _, self.net_results, self.net_note = payload
            self.scroll = 0
            if not self.net_results and not self.net_note:
                self.net_note = f"No cards called “{self.net_query}”"
            return
        _, self.card, self.card_new, img_path = payload
        self.card.setdefault("_price_at", time.time())
        self.load_card_image(img_path)
        if self.card_new or self.state == "scan":
            self.last_scan = self.card.get("name")
        self.back_to = self.state if self.state in ("collection", "search", "binder") \
            else "home"
        self.confirm_delete = False
        self.goto("card")
        self.message = self.card.pop("_note", "") or ""
        self.invalidate()

    def load_card_image(self, img_path):
        self.card_img = None
        if img_path:
            try:
                img = pygame.image.load(str(img_path)).convert()
                scale = min(196 / img.get_width(), (VIEW.h - 20) / img.get_height())
                self.card_img = pygame.transform.smoothscale(
                    img, (int(img.get_width() * scale), int(img.get_height() * scale)))
            except pygame.error:
                pass

    # --- navigation ------------------------------------------------------------
    def goto(self, state):
        if self.state == "scan" and state != "scan" and self.cam:
            self.cam.close()
            self.cam, self.cam_tried, self.preview = None, False, None
        if state == "scan":
            self.reset_auto()
        self.kb = None
        self.state, self.message = state, self.message if state == "card" else ""
        if state in ("collection", "search"):
            self.scroll = 0

    def back_button(self, target, pos=BACK_POS, w=130):
        b = Button("BACK", lambda: self.goto(target), ORANGE, ORANGE_DARK, 48, w=w,
                   radius=24, size=20)
        b.rect.topleft = pos
        b.placed = True
        return b

    def buttons(self):
        if self.kb or self.state == "boot":
            return []  # the keyboard takes over the bottom of the screen
        B = Button
        if self.state == "binder":
            back = self.back_button("home", (W - 142, 10))
            lst = B("LIST", lambda: self.goto("collection"), BLUE, BLUE_DARK, 44, w=100,
                    radius=22, size=18)
            lst.rect.topleft = (12, H - 56)
            lst.placed = True
            prev = B("<", lambda: self.turn_page(-1), KEY, KEY_DARK, 48, BLACK, w=64,
                     radius=24, size=26)
            nxt = B(">", lambda: self.turn_page(+1), KEY, KEY_DARK, 48, BLACK, w=64,
                    radius=24, size=26)
            prev.rect.bottomright = (W // 2 - 70, H - 8)
            nxt.rect.bottomleft = (W // 2 + 70, H - 8)
            for b in (prev, nxt):
                b.placed = True
            return [back, prev, nxt, lst]
        if self.state == "home":
            bs = [B("SCAN", lambda: self.goto("scan"), GREEN, GREEN_DARK),
                  B("SEARCH", self.open_search),
                  B("COLLECTION", self.open_binder, YELLOW, YELLOW_DARK, fg=BLACK)]
            if not IS_PI:
                bs.append(B("QUIT", self.quit, ORANGE, ORANGE_DARK))
        elif self.state == "scan" and self.cam:
            # live feed fills the screen; controls float on top of it
            shutter = B("SCAN", self.capture, RED, RED_DARK, 96, w=96, radius=48, size=22)
            shutter.rect.center = (W - 70, H // 2)
            back = self.back_button("home", (14, H - 62), 120)
            auto = (B("AUTO ON", self.toggle_auto, GREEN, GREEN_DARK, 48, w=150, radius=24,
                      size=18) if self.auto else
                    B("AUTO OFF", self.toggle_auto, KEY, KEY_DARK, 48, BLACK, w=150, radius=24,
                      size=18))
            auto.rect.topleft = (14, 14)
            bs = [shutter, back, auto]
            if self.message:  # last scan failed: offer typing the name instead
                typ = B("TYPE NAME", self.type_name, BLUE, BLUE_DARK, 48, w=150, radius=24,
                        size=18)
                typ.rect.topright = (W - 76, 14)
                bs.append(typ)
            if not IS_PI:
                load = B("LOAD IMAGE", self.load_image, YELLOW, YELLOW_DARK, 48, BLACK,
                         w=160, radius=24, size=18)
                load.rect.topleft = (174, 14)
                bs.append(load)
            for b in bs:
                b.placed = True
        elif self.state == "scan":
            bs = [B("CAPTURE", self.capture, GREEN, GREEN_DARK)]
            if not IS_PI:
                bs.append(B("LOAD IMAGE", self.load_image, YELLOW, YELLOW_DARK, fg=BLACK))
            bs.append(self.back_button("home"))
        elif self.state == "card":
            if self.card_qty:
                bs = [B("+1", lambda: self.change_qty(+1), GREEN, GREEN_DARK, 58),
                      B("−1", lambda: self.change_qty(-1), YELLOW, YELLOW_DARK, 58, BLACK),
                      B("NOTE", self.edit_note, BLUE, BLUE_DARK, 58),
                      B("SURE?" if self.confirm_delete else "DELETE", self.delete_card,
                        ORANGE, ORANGE_DARK, 58)]
            else:
                bs = [B("ADD", lambda: self.change_qty(+1), GREEN, GREEN_DARK, 58)]
            bs.append(self.back_button(self.back_to))
        elif self.state == "pick":
            bs = [B("ADD MY OWN", self.open_add_form, YELLOW, YELLOW_DARK, 64, BLACK, size=20),
                  B("SCAN AGAIN", lambda: self.goto("scan"), GREEN, GREEN_DARK, 64, size=20),
                  B("TYPE NAME", self.type_name, BLUE, BLUE_DARK, 64, size=20),
                  self.back_button("home")]
        elif self.state == "addcard":
            bs = [B("SAVE", self.save_add_form, GREEN, GREEN_DARK),
                  self.back_button("pick")]
        elif self.state == "search":
            bs = [B("TYPE", lambda: self.open_kb("collection" if self.search_mode == "mine"
                                                 else "net")),
                  self.back_button("home")]
        else:  # collection list: no side bar, buttons along the bottom
            back = self.back_button("binder")
            binder = B("BINDER", self.open_binder, YELLOW, YELLOW_DARK, 48, BLACK, w=130,
                       radius=24, size=20)
            binder.rect.topleft = (BACK_POS[0] + 130 + 12, BACK_POS[1])
            scan = B("SCAN", lambda: self.goto("scan"), GREEN, GREEN_DARK, 48, w=130,
                     radius=24, size=20)
            scan.rect.topright = (W - 12, BACK_POS[1])
            for b in (binder, scan):
                b.placed = True
            return [back, binder, scan]
        gap = 12 if len(bs) > 4 else 16
        y = 16
        for b in bs:
            if not b.placed:
                b.rect.topleft = (SIDE_X, y)
                y += b.h + gap
        return bs

    # --- keyboard ----------------------------------------------------------------
    def open_kb(self, purpose):
        self.message = ""
        if purpose == "collection":
            def change(v):
                self.query, self.scroll = v, 0
            self.kb = Keyboard("Search your collection", self.query, change,
                               lambda v: self.close_kb())
        elif purpose == "net":
            def done(v):
                self.net_query = v
                self.close_kb()
                if v:
                    self.run_job("Searching…", self.job_net_search, v)
            self.kb = Keyboard("Search all cards", self.net_query,
                               lambda v: setattr(self, "net_query", v), done)
        elif purpose.startswith("add:"):
            key = purpose[4:]
            titles = {"name": "Card name (e.g. Wooloo)", "number": "Collector number (e.g. 015)",
                      "total": "Set total, after the / (e.g. 015)",
                      "set": "Set name (optional, e.g. McDonald's 2026)"}

            def change(v):
                self.add_form[key] = v

            self.kb = Keyboard(titles[key], self.add_form.get(key, ""), change,
                               lambda v: self.close_kb(), max_len=40)
        elif purpose == "note":
            def done(v):
                row = self.store.owned(self.card["id"])
                if row:
                    self.store.edit_entry(row["row_id"], notes=v)
                self.close_kb()
                self.invalidate()
            self.kb = Keyboard(f"Notes: {self.card.get('name', '')}", self.card_notes,
                               None, done, max_len=80)

    def close_kb(self):
        self.kb = None

    # --- actions ---------------------------------------------------------------
    def quit(self):
        raise SystemExit

    def capture(self):
        if not self.cam:
            self.message = "No camera connected"
            return
        self.message = ""
        cam = self.cam

        def grab_and_scan():
            frame = cam.frame()
            if frame is None:
                return ("fail", "Camera gave no picture")
            return self.job_scan(frame)
        self.run_job("Focusing…", grab_and_scan)

    def open_search(self):
        self.search_mode = "mine"
        self.goto("search")

    def open_binder(self):
        self.page = 0
        self.goto("binder")

    # --- binder search bar: a pill bottom-right that glides to the top middle ----------
    def search_rect(self):
        up = bool(self.kb) or bool(self.query)
        if self.search_anim:
            t0, going_up = self.search_anim
            k = (time.time() - t0) / SEARCH_ANIM_S
            if k >= 1:
                self.search_anim = None
                if going_up and not self.kb:
                    self.open_binder_kb()
            else:
                k = 1 - (1 - k) ** 3  # ease out
                a, b = (SEARCH_SMALL, SEARCH_TOP) if going_up else (SEARCH_TOP, SEARCH_SMALL)
                lerp = lambda u, v: round(u + (v - u) * k)
                return pygame.Rect(lerp(a.x, b.x), lerp(a.y, b.y), lerp(a.w, b.w),
                                   lerp(a.h, b.h))
            up = bool(self.kb) or bool(self.query)
        return SEARCH_TOP if up else SEARCH_SMALL

    def start_binder_search(self):
        if not self.search_anim:
            self.search_anim = (time.time(), True)

    def open_binder_kb(self):
        def change(v):
            self.query, self.page = v, 0

        def done(v):
            self.close_kb()
            if not v:  # nothing typed: the bar slides back to its corner
                self.search_anim = (time.time(), False)
        self.kb = Keyboard("Search your binder", self.query, change, done)

    def binder_rows(self):
        return self.filtered_rows()  # the binder honours the collection search

    def binder_pages(self):
        per = BINDER_COLS * BINDER_ROWS
        return max(1, (len(self.binder_rows()) + per - 1) // per)

    def turn_page(self, d):
        self.page = max(0, min(self.binder_pages() - 1, self.page + d))

    def thumb(self, row):
        """Card art for a binder pocket: cached official image, else our own scan."""
        cid = row["card_id"]
        if cid in self.thumbs:
            return self.thumbs[cid]
        path = config.DATA_DIR / "img" / f"{cid}.jpg"
        if not path.exists():
            path = Path(row["scan_path"]) if row["scan_path"] else None
            if cid not in self.thumb_fetching:  # fetch the official art in the background
                self.thumb_fetching.add(cid)
                threading.Thread(target=self._fetch_thumb, args=(cid,), daemon=True).start()
        if not path or not path.exists():
            return None
        try:
            img = pygame.image.load(str(path)).convert()
        except pygame.error:
            return None
        self.thumbs[cid] = img
        return img

    def _fetch_thumb(self, cid):
        try:
            row = Store().get_card(cid)
            c = json.loads(row["data"]) if row and row["data"] else api.get_card(cid)
            if self._card_image_path(c):
                self.thumbs.pop(cid, None)  # reload the official art next frame
        except Exception:
            pass

    def type_name(self):
        self.message = ""
        self.goto("search")
        self.open_kb("net")

    # --- picker + add my own card ----------------------------------------------------
    def open_picker(self, res, card_bgr, options, msg):
        thumbs = []
        for c in options:
            img = None
            if c.get("_img"):
                try:
                    img = pygame.image.load(str(c["_img"])).convert()
                except pygame.error:
                    img = None
            thumbs.append(img)
        rgb = cv2.cvtColor(cv2.resize(card_bgr, (126, 176)), cv2.COLOR_BGR2RGB)
        scan = pygame.image.frombuffer(rgb.tobytes(), (126, 176), "RGB").copy()
        self.pick = dict(res=res, card_bgr=card_bgr, options=options, thumbs=thumbs,
                         scan=scan, msg=msg)
        o = res.ocr or {}
        self.add_form = {"name": o.get("name") or "", "number": o.get("number") or "",
                         "total": o.get("set_total") or "", "set": ""}
        self.goto("pick")

    def choose(self, i):
        c = self.pick["options"][i]
        self.run_job("Saving…", self.job_pick, c, self.pick["card_bgr"])

    def open_add_form(self):
        self.goto("addcard")

    def save_add_form(self):
        f = {k: (v or "").strip() for k, v in self.add_form.items()}
        if not f.get("name") or not f.get("number"):
            self.message = "Name and number are needed"
            return
        self.run_job("Saving…", self.job_add_own, f, self.pick["card_bgr"])

    def toggle_auto(self):
        self.auto = not self.auto
        self.reset_auto()

    TRACK_SCALE = 0.75  # preview size the tracker looks at (0.5 missed ~1/3 more cards)

    def track_card(self, frame):
        """Hand the newest preview frame to the tracker thread (dropping it if the tracker
        is still busy), and apply whatever outline it found last. Card finding no longer
        holds up the preview, so the screen keeps its frame rate on the Pi."""
        if self.tracker is None:
            self.track_in = threading.Event()
            self.track_lock = threading.Lock()
            self.tracker = threading.Thread(target=self._track_worker, daemon=True)
            self.tracker.start()
        with self.track_lock:
            if self.track_frame is None:
                self.track_frame = frame.copy()
                self.track_in.set()
            out, self.track_out = self.track_out, None
        if out is not None:
            self._apply_track(*out)

    def _track_worker(self):
        while True:
            self.track_in.wait()
            self.track_in.clear()
            with self.track_lock:
                frame = self.track_frame
            if frame is None:
                continue
            k = self.TRACK_SCALE
            small = cv2.resize(frame, (int(W * k), int(H * k)), interpolation=cv2.INTER_AREA)
            g = self.guide_rect()
            box = (g.left * k, g.top * k, g.right * k, g.bottom * k)
            try:
                c = cardmod.find_card(small, min_area_frac=0.12, prefer=box)
            except Exception as e:  # never let the tracker die silently
                print(f"[track] {e}")
                c = None
            sharp = 0.0
            if c is not None:
                x0, y0 = c.min(0).astype(int).clip(0)
                x1, y1 = c.max(0).astype(int)
                if x1 > x0 + 8 and y1 > y0 + 8:
                    sharp = cardmod.sharpness(small[y0:y1, x0:x1])
            with self.track_lock:
                self.track_out = (None if c is None else c / k, sharp)
                self.track_frame = None

    def _apply_track(self, quad, sharp):
        """Auto-capture once the card has been still and sharp for a few detections."""
        if quad is None:
            self.quad, self.steady = None, 0
            self.missing += 1
            if self.missing >= 2:    # card gone for a moment: ready for the next one
                self.armed = True
            return
        self.missing = 0
        if self.quad is not None and float(abs(quad - self.quad).max()) < config.AUTO_MOVE_PX:
            self.steady += 1
        else:
            self.steady, self.best_sharp = 0, 0.0
        self.quad = quad
        # Wait for focus: only fire on a frame nearly as sharp as the sharpest seen
        # while the card has been held still.
        self.best_sharp = max(self.best_sharp, sharp)
        sharp_enough = sharp >= config.AUTO_SHARP_FRAC * self.best_sharp
        if self.auto and self.armed and self.steady >= config.AUTO_STEADY_FRAMES \
                and sharp_enough and not self.busy:
            self.armed, self.steady = False, 0
            self.capture()

    def load_image(self):
        try:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk()
            root.withdraw()
            path = filedialog.askopenfilename(
                title="Pick a card photo",
                filetypes=[("Images", "*.jpg *.jpeg *.png *.webp"), ("All", "*.*")])
            root.destroy()
        except Exception as e:
            self.message = f"File picker failed: {e}"
            return
        if path:
            img = cv2.imread(path)
            if img is None:
                self.message = "Couldn't open that image"
            else:
                self.run_job("Reading card…", self.job_scan, img)

    def change_qty(self, delta):
        row = self.store.owned(self.card["id"])
        if row is None:
            if delta > 0:
                self.store.add_to_collection(self.card["id"])
                speech.say(f"{self.card.get('name', 'Card')} added")
        else:
            self.store.edit_entry(row["row_id"], qty=row["qty"] + delta)
        self.invalidate()

    def edit_note(self):
        self.open_kb("note")

    def delete_card(self):
        if not self.confirm_delete:
            self.confirm_delete = True
            return
        row = self.store.owned(self.card["id"])
        if row:
            self.store.delete_entry(row["row_id"])
        self.confirm_delete = False
        self.invalidate()

    def invalidate(self):
        self.stats_cache = self.rows_cache = None
        row = self.store.owned(self.card["id"]) if self.card else None
        self.card_qty = row["qty"] if row else 0
        self.card_notes = (row["notes"] or "") if row else ""

    def collection_rows(self):
        if self.rows_cache is None:
            self.rows_cache = [
                (r, api.headline_price(json.loads(r["price_data"])) if r["price_data"] else None)
                for r in self.store.list_collection()]
        return self.rows_cache

    def filtered_rows(self):
        q = self.query.strip().lower()
        rows = self.collection_rows()
        if not q:
            return rows
        return [(r, p) for r, p in rows
                if q in (r["name"] or "").lower() or q in (r["set_name"] or "").lower()
                or q == (r["number"] or "").lower() or q in (r["notes"] or "").lower()]

    def stats(self):
        if self.stats_cache is None:
            rows = self.collection_rows()
            self.stats_cache = (sum(r["qty"] for r, _ in rows), len(rows),
                                sum((p or 0) * r["qty"] for r, p in rows))
        return self.stats_cache

    # --- camera ------------------------------------------------------------------
    def update_preview(self):
        if not self.cam_tried:
            self.cam_tried = True
            self.cam = camera.open_camera(self.test_image, allow_webcam=not IS_PI)
        if not self.cam or self.busy:
            return
        try:
            frame = self.cam.preview()
        except camera.CameraStalled:
            self.cam.close() if hasattr(self.cam, "close") else None
            self.cam, self.preview = None, None
            self.message = "Camera stopped responding. Check its ribbon cable, then reopen SCAN."
            return
        if frame is None:
            return
        h, w = frame.shape[:2]
        scale = max(W / w, H / h)  # cover the screen, crop the overflow
        frame = cv2.resize(frame, (max(W, round(w * scale)), max(H, round(h * scale))),
                           interpolation=cv2.INTER_LINEAR)
        y0, x0 = (frame.shape[0] - H) // 2, (frame.shape[1] - W) // 2
        frame = frame[y0:y0 + H, x0:x0 + W]
        self.track_card(frame)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        self.preview = pygame.image.frombuffer(rgb.tobytes(), (W, H), "RGB")

    # --- drawing ---------------------------------------------------------------
    def view(self):
        if self.kb:
            return KB_VIEW
        return FULL_VIEW if self.state == "collection" else VIEW

    def draw_background(self):
        """Plain full-screen layout: content on the left, button bar on the right."""
        s = self.surf
        s.fill(BG)
        if self.kb:
            self.draw_screen(KB_VIEW)
            return
        if self.state == "collection":  # list view has its buttons along the bottom
            self.draw_screen(FULL_VIEW)
            return
        pygame.draw.rect(s, BAR_BG, BAR)
        pygame.draw.line(s, SCREEN_LINE, (BAR.x, 0), (BAR.x, H), 2)
        self.draw_screen(VIEW)

    def draw_screen(self, v):
        s = self.surf
        pygame.draw.rect(s, SCREEN, v, border_radius=12)
        pygame.draw.rect(s, SCREEN_LINE, v, 1, border_radius=12)

    def draw_boot(self):
        """Opening animation (~5.5 s): Wooper hops onto the birthday letters in a mossy glade."""
        if getattr(self, "intro", None) is None:
            self.intro = splash.BirthdayIntro((W, H), font(46), draw_heart)
        t = time.time() - self.boot_t0
        self.intro.draw(self.surf, t)
        if t > splash.DURATION:
            self.state = "home"
            self.intro = None  # free the glade surfaces

    def draw_field(self, rect, value, placeholder, key, active=False):
        """Search box. Tapping it opens the keyboard; the X clears it."""
        s = self.surf
        pygame.draw.rect(s, WHITE, rect, border_radius=rect.h // 2)
        pygame.draw.rect(s, BLUE if active else BLACK, rect, 3, border_radius=rect.h // 2)
        mx, my = rect.x + 22, rect.centery - 2
        pygame.draw.circle(s, BLACK, (mx, my), 8, 3)          # magnifier
        pygame.draw.line(s, BLACK, (mx + 6, my + 6), (mx + 12, my + 12), 4)
        tx = rect.x + 42
        caret = active and (pygame.time.get_ticks() // 500) % 2
        if value:
            r = text(s, value, (tx, rect.centery), 20, BLACK, "midleft", rect.w - 90)
            if caret:
                pygame.draw.line(s, BLACK, (r.right + 2, rect.y + 9), (r.right + 2, rect.bottom - 9), 2)
            cx = rect.right - 22
            pygame.draw.circle(s, KEY_DARK, (cx, rect.centery), 12)
            pygame.draw.line(s, WHITE, (cx - 5, rect.centery - 5), (cx + 5, rect.centery + 5), 3)
            pygame.draw.line(s, WHITE, (cx - 5, rect.centery + 5), (cx + 5, rect.centery - 5), 3)
            self.field_hits[key + ":clear"] = pygame.Rect(cx - 18, rect.y, 36, rect.h)
        else:
            text(s, placeholder, (tx, rect.centery), 18, KEY_DARK, "midleft", rect.w - 60)
            if caret:
                pygame.draw.line(s, BLACK, (tx, rect.y + 9), (tx, rect.bottom - 9), 2)
        self.field_hits[key] = rect

    def draw_list(self, v, rows, empty):
        """rows: (title, subtitle, right_a, colour_a, right_b, colour_b, hit_key)."""
        s = self.surf
        self.list_hits = []
        if not rows:
            text(s, empty, v.center, 20, TEXT_DIM, "center", v.w - 30)
            return
        row_h = 50 if self.kb else 56
        self.scroll = max(0, min(self.scroll, max(0, len(rows) * row_h - v.h)))
        s.set_clip(v)
        for i, (title, sub, ra, ca, rb, cb, key) in enumerate(rows):
            y = v.y + i * row_h - self.scroll
            if y + row_h < v.y or y > v.bottom:
                continue
            rect = pygame.Rect(v.x, y, v.w, row_h)
            self.list_hits.append((rect, key))
            pygame.draw.line(s, SCREEN_LINE, (v.x + 10, rect.bottom - 1),
                             (v.right - 10, rect.bottom - 1))
            right_w = 220 if v.w > 600 else 150
            text(s, title, (v.x + 14, y + 5), 19, TEXT, max_w=v.w - right_w - 20)
            text(s, sub, (v.x + 14, y + 29), 14, TEXT_DIM, max_w=v.w - right_w - 20)
            if ra:
                text(s, ra, (v.right - 100, y + row_h // 2), 19, ca, "midright")
            if rb:
                text(s, rb, (v.right - 12, y + row_h // 2), 19, cb, "midright")
        s.set_clip(None)
        if len(rows) * row_h > v.h:  # scroll indicator
            track = v.inflate(0, -12)
            bar_h = max(24, track.h * v.h // (len(rows) * row_h))
            bar_y = track.y + (track.h - bar_h) * self.scroll // max(1, len(rows) * row_h - v.h)
            pygame.draw.rect(s, SCREEN_LINE, (v.right - 6, bar_y, 3, bar_h), border_radius=2)

    def draw_binder(self):
        """Full-screen binder: pockets of card art, swipe or < > to turn pages."""
        s = self.surf
        s.fill(BG)
        rows = self.binder_rows()
        pages = self.binder_pages()
        self.page = min(self.page, pages - 1)
        per = BINDER_COLS * BINDER_ROWS
        if not self.kb:
            text(s, "Binder", (16, 14), 24, TEXT)
            total, unique, value = self.stats()
            sub = f"{len(rows)} found" if self.query else f"{unique} cards  ·  {money(value)}"
            text(s, sub, (16, 44), 15, TEXT_DIM)
        top, bottom = 72, H - 64
        if self.kb:  # one row of matches between the search bar and the keyboard
            top, bottom = SEARCH_TOP.bottom + 10, KB_RECT.y - 8
            per = BINDER_COLS
        gap = 12
        nrows = 1 if self.kb else BINDER_ROWS
        ph = (bottom - top - gap * (nrows - 1)) // nrows
        pw = int(ph * 63 / 88)
        x0 = (W - (pw * BINDER_COLS + gap * (BINDER_COLS - 1))) // 2
        self.list_hits = []
        for i in range(per):
            col, row_i = i % BINDER_COLS, i // BINDER_COLS
            rect = pygame.Rect(x0 + col * (pw + gap), top + row_i * (ph + gap), pw, ph)
            pygame.draw.rect(s, SCREEN, rect, border_radius=8)       # the plastic pocket
            pygame.draw.rect(s, SCREEN_LINE, rect, 2, border_radius=8)
            idx = (0 if self.kb else self.page * per) + i
            if idx >= len(rows):
                continue
            r, price = rows[idx]
            img = self.thumb(r)
            inner = rect.inflate(-8, -8)
            if img:
                key = (r["card_id"], inner.size)
                cache = getattr(self, "_scaled", {})
                if key not in cache:
                    cache[key] = pygame.transform.smoothscale(img, inner.size)
                    self._scaled = cache
                s.blit(cache[key], inner)
            else:
                text(s, r["name"], (inner.centerx, inner.centery - 10), 15, TEXT, "center",
                     inner.w - 8)
                text(s, f"#{r['number']}", (inner.centerx, inner.centery + 12), 13, TEXT_DIM,
                     "center")
            if r["qty"] > 1:
                badge = pygame.Rect(0, 0, 34, 22)
                badge.topright = (inner.right - 2, inner.y + 2)
                pygame.draw.rect(s, BLACK, badge, border_radius=11)
                text(s, f"x{r['qty']}", badge.center, 14, GREEN, "center")
            pygame.draw.line(s, (60, 90, 100), (rect.x + 10, rect.y + 5),
                             (rect.right - 10, rect.y + 5), 1)  # sleeve opening
            self.list_hits.append((rect, ("own", r["card_id"])))
        if not rows:
            text(s, "No cards yet. Scan one!" if not self.query else
                 f"No matches for “{self.query}”", (W // 2, H // 2), 22, TEXT_DIM, "center")
        if not self.kb:
            text(s, f"Page {self.page + 1} of {pages}", (W // 2, H - 32), 16, TEXT_DIM,
                 "center")
        self.draw_field(self.search_rect(), self.query,
                        "Search" if not (self.kb or self.query or self.search_anim)
                        else "Search name, set, number or note", "binder", bool(self.kb))

    def draw_home(self):
        s, v = self.surf, VIEW
        total, unique, value = self.stats()
        text(s, "Show me a card!", (v.centerx, v.y + 36), 34, TEXT, "midtop")
        text(s, "SCAN a card, SEARCH any card online,", (v.centerx, v.y + 94), 18,
             TEXT_DIM, "midtop")
        text(s, "or browse your COLLECTION.", (v.centerx, v.y + 118), 18, TEXT_DIM, "midtop")
        pygame.draw.line(s, SCREEN_LINE, (v.x + 30, v.y + 162), (v.right - 30, v.y + 162), 2)
        for i, (label, val) in enumerate([("CARDS", str(total)), ("UNIQUE", str(unique)),
                                          ("VALUE", money(value))]):
            cx = v.x + v.w * (i * 2 + 1) // 6
            text(s, val, (cx, v.y + 182), 30, YELLOW, "midtop")
            text(s, label, (cx, v.y + 222), 15, TEXT_DIM, "midtop")
        if self.last_scan:
            text(s, f"Last scan: {self.last_scan}", (v.centerx, v.bottom - 36), 17, TEXT_DIM,
                 "midtop", v.w - 40)

    def full_scan(self):
        return self.state == "scan" and self.cam is not None and not self.kb

    def draw_scan_full(self):
        """Live camera feed edge to edge, with a card guide and floating controls."""
        s = self.surf
        if self.busy and self.preview:
            self.draw_scanning()
            return
        if self.preview:
            s.blit(self.preview, (0, 0))
        else:
            s.fill(BLACK)
            text(s, "Starting camera…", (W // 2, H // 2), 24, TEXT, "center")
        guide = self.guide_rect()  # card-shaped guide (63:88) to line the card up with
        if getattr(self, "_shade", None) is None:  # built once: alpha fills are slow on the Pi
            self._shade = pygame.Surface((W, H), pygame.SRCALPHA)
            self._shade.fill((0, 0, 0, 110))
            pygame.draw.rect(self._shade, (0, 0, 0, 0), guide, border_radius=14)
        s.blit(self._shade, (0, 0))
        pygame.draw.rect(s, WHITE, guide, 3, border_radius=14)
        for cx, cy, dx, dy in ((guide.left, guide.top, 1, 1), (guide.right, guide.top, -1, 1),
                               (guide.left, guide.bottom, 1, -1),
                               (guide.right, guide.bottom, -1, -1)):
            pygame.draw.line(s, YELLOW, (cx, cy), (cx + 34 * dx, cy), 6)
            pygame.draw.line(s, YELLOW, (cx, cy), (cx, cy + 34 * dy), 6)
        if self.quad is not None:   # outline the card the camera can see
            pts = [tuple(map(int, p)) for p in self.quad]
            ready = self.steady >= config.AUTO_STEADY_FRAMES // 2
            pygame.draw.lines(s, GREEN if ready else YELLOW, True, pts, 4)
        if self.busy:
            msg = "Got it! Reading card…"
        elif self.quad is None:
            msg = "Fit the card in the frame"
        elif not self.auto:
            msg = "Card found. Tap SCAN"
        elif not self.armed:
            msg = "Move the card away for the next one"
        else:
            msg = "Hold still…"
        hint = pygame.Rect(0, 0, 340, 34)
        hint.midbottom = (W // 2, H - 4)
        pygame.draw.rect(s, BLACK, hint, border_radius=17)
        text(s, msg, hint.center, 16, TEXT, "center")

    def draw_scanning(self):
        """While a scanned card is processed: the photo freezes under a dark lens,
        a scan beam sweeps the card, and a capsule ball wobbles like it's catching it.
        The still parts are composed once per scan, so each frame is a few cheap blits
        and the CPU stays on OCR."""
        import math
        s, g = self.surf, self.guide_rect()
        if getattr(self, "_frozen", None) is None:
            f = self.preview.copy()
            shade = pygame.Surface((W, H), pygame.SRCALPHA)
            shade.fill((0, 0, 0, 150))
            pygame.draw.rect(shade, (0, 0, 0, 40), g, border_radius=14)
            for y in range(g.top + 2, g.bottom - 2, 4):   # faint scanlines over the card
                pygame.draw.line(shade, (0, 0, 0, 70), (g.left + 3, y), (g.right - 4, y))
            f.blit(shade, (0, 0))
            pygame.draw.rect(f, RED, g, 3, border_radius=14)
            self._frozen = f
            if getattr(self, "_beam", None) is None:
                beam = pygame.Surface((g.w - 8, 44), pygame.SRCALPHA)
                for y in range(44):    # soft glow fading away from a bright core line
                    a = int(120 * (1 - abs(y - 22) / 22) ** 2)
                    pygame.draw.line(beam, (*LENS, a), (0, y), (beam.get_width(), y))
                pygame.draw.line(beam, (200, 240, 255), (0, 22), (beam.get_width(), 22), 2)
                self._beam = beam
        s.blit(self._frozen, (0, 0))
        t = time.time() - getattr(self, "busy_t0", time.time())

        # scan beam, top to bottom and back, 1.2 s a pass
        k = (t / 1.2) % 2
        k = k if k < 1 else 2 - k
        k = k * k * (3 - 2 * k)
        s.blit(self._beam, (g.left + 4, g.top + 4 + int(k * (g.h - 52))))

        # corner brackets pulse red/white
        n = 30 + int(8 * (0.5 + 0.5 * math.sin(t * 6)))
        col = WHITE if int(t * 4) % 2 else RED_HI
        for cx, cy, dx, dy in ((g.left, g.top, 1, 1), (g.right, g.top, -1, 1),
                               (g.left, g.bottom, 1, -1), (g.right, g.bottom, -1, -1)):
            pygame.draw.line(s, col, (cx, cy), (cx + n * dx, cy), 6)
            pygame.draw.line(s, col, (cx, cy), (cx, cy + n * dy), 6)

        # capsule ball: one big roll in the middle (three shakes), then it shrinks into
        # the top-right corner and keeps rolling there, out of the way of the card
        ROLL, MOVE = 0.9, 0.35
        big, small = 112, 48
        corner = (g.right - 36, g.top + 36)
        if getattr(self, "_ball_shadow", None) is None:
            self._ball_shadow = pygame.Surface((84, 16), pygame.SRCALPHA)
            pygame.draw.ellipse(self._ball_shadow, (0, 0, 0, 120), self._ball_shadow.get_rect())

        def wobble(c):   # three shakes that die down, then still
            return 22 * math.sin(c / ROLL * 3 * 2 * math.pi) * (1 - c / ROLL) if c < ROLL else 0

        if t < ROLL:                                    # first roll, full size, centre
            ang, d, cx, cy = wobble(t), big, g.centerx, g.centery - 20
            s.blit(self._ball_shadow, (cx - 42, cy + 28))
        elif t < ROLL + MOVE:                           # glide + shrink to the corner
            k = (t - ROLL) / MOVE
            k = k * k * (3 - 2 * k)
            ang, d = 0, round(big + (small - big) * k)
            cx = g.centerx + (corner[0] - g.centerx) * k
            cy = (g.centery - 20) + (corner[1] - g.centery + 20) * k
        else:                                           # small, rolling on a 1.5 s cycle
            c = (t - ROLL - MOVE) % 1.5
            ang, d, (cx, cy) = wobble(c), small, corner
            if c >= ROLL:   # button glows red while it waits
                glow = math.sin((c - ROLL) / 0.6 * math.pi)
                ang = None
        R = d / 2                                       # rocks on its bottom, not its middle
        a = math.radians(ang or 0)
        bx, by = cx - R * math.sin(a), cy + R - R * math.cos(a)
        base = ball(d) if d in (big, small) else pygame.transform.smoothscale(ball(big), (d, d))
        img = pygame.transform.rotozoom(base, ang, 1) if ang else base
        s.blit(img, img.get_rect(center=(round(bx), round(by))))
        if ang is None:
            pygame.draw.circle(s, (255, int(250 - 160 * glow), int(250 - 160 * glow)),
                               (round(bx), round(by)), max(3, d * 9 // 112))

        # status: types itself out, Pokédex style
        stage = self.busy.rstrip("…")
        if stage != getattr(self, "_stage", None):
            self._stage, self._stage_t0 = stage, time.time()
        shown = stage[:int((time.time() - self._stage_t0) * 40)]
        dots = "." * (1 + int(t * 2.5) % 3) if len(shown) == len(stage) else ""
        pill = pygame.Rect(0, 0, 360, 40)
        pill.midbottom = (W // 2, H - 6)
        pygame.draw.rect(s, BLACK, pill, border_radius=20)
        pygame.draw.rect(s, RED, pill, 3, border_radius=20)
        r = text(s, shown + dots, (pill.x + 52, pill.centery), 18, TEXT, "midleft", pill.w - 70)
        s.blit(ball(26), (pill.x + 16, pill.centery - 13))
        if len(shown) < len(stage):   # typing cursor
            pygame.draw.rect(s, TEXT, (r.right + 3, pill.centery - 9, 8, 18))

    def draw_busy_box(self, center):
        """Small busy box for other screens: a spinning ball beside the status."""
        s = self.surf
        box = pygame.Rect(0, 0, 380, 84)
        box.center = center
        pygame.draw.rect(s, BLACK, box, border_radius=12)
        pygame.draw.rect(s, RED, box, 3, border_radius=12)
        t = time.time() - getattr(self, "busy_t0", time.time())
        img = pygame.transform.rotozoom(ball(44), -(t * 360) % 360, 1)
        s.blit(img, img.get_rect(center=(box.x + 46, box.centery)))
        dots = "." * (1 + int(t * 2.5) % 3)
        text(s, self.busy.rstrip("…") + dots, (box.x + 84, box.centery), 24, TEXT, "midleft",
             box.w - 100)

    def draw_scan(self):
        s, v = self.surf, VIEW
        if self.cam_tried and not self.cam:
            text(s, "Camera not connected", (v.centerx, v.centery - 30), 28, TEXT, "center")
            hint = "Plug in the Camera Module 3" if IS_PI else "Use LOAD IMAGE to test with a photo"
            text(s, hint, (v.centerx, v.centery + 14), 18, TEXT_DIM, "center")

    def draw_card(self):
        s, v, c = self.surf, VIEW, self.card
        x = v.x + 10
        if self.card_img:
            s.blit(self.card_img, (x, v.y + 10))
            x += self.card_img.get_width() + 16
        tx, mw = x, v.right - x - 12
        y = v.y + 10
        if self.card_new:
            text(s, "NEW CARD!", (tx, y), 18, YELLOW)
            y += 26
        y = text(s, c.get("name", "?"), (tx, y), 28, TEXT, max_w=mw).bottom + 6
        st = c.get("set") or {}
        y = text(s, st.get("name") or c.get("set_name") or "", (tx, y), 18, TEXT_DIM,
                 max_w=mw).bottom + 4
        y = text(s, f"#{c.get('number', '?')}/{st.get('printedTotal') or '?'}", (tx, y), 18,
                 TEXT_DIM).bottom + 4
        if c.get("rarity"):
            y = text(s, c["rarity"], (tx, y), 18, TEXT_DIM, max_w=mw).bottom + 4
        if c.get("hp"):
            y = text(s, f"HP {c['hp']}  {' / '.join(c.get('types') or [])}", (tx, y), 18,
                     TEXT_DIM, max_w=mw).bottom + 4
        price = api.headline_price(c.get("prices"))
        y = text(s, money(price), (tx, y + 8), 38, YELLOW).bottom + 2
        stale = " (offline)" if c.get("_stale") else ""
        text(s, f"price {ago(c.get('_price_at'))}{stale}", (tx, y), 14, TEXT_DIM)
        if self.card_notes:
            text(s, f"“{self.card_notes}”", (tx, v.bottom - 58), 15, TEXT, max_w=mw)
        owned = f"Owned: x{self.card_qty}" if self.card_qty else "Not in your collection"
        text(s, owned, (tx, v.bottom - 32), 20, GREEN if self.card_qty else TEXT_DIM)

    def draw_collection(self, v=None):
        v = v or self.view()
        field = pygame.Rect(v.x + 8, v.y + 8, v.w - 16, 40)
        self.draw_field(field, self.query, "Search name, set, number or note",
                        "collection", bool(self.kb))
        rows = self.filtered_rows()
        lst = pygame.Rect(v.x, field.bottom + 6, v.w, v.bottom - field.bottom - 8)
        if not self.collection_rows():
            empty = "No cards yet. Scan one!"
        else:
            empty = f"No matches for “{self.query}”"
        if self.query and rows and not self.kb:
            n = sum(r["qty"] for r, _ in rows)
            text(self.surf, f"{len(rows)} found, {n} cards", (v.right - 14, v.bottom - 2),
                 13, TEXT_DIM, "bottomright")
        self.draw_list(lst, [
            (r["name"], f"{r['set_name'] or ''}  #{r['number']}", f"x{r['qty']}", GREEN,
             money(p), YELLOW, ("own", r["card_id"])) for r, p in rows], empty)

    def draw_search_page(self):
        """Search: a My cards / All cards toggle on top of the right list."""
        s, v = self.surf, self.view()
        seg = pygame.Rect(v.x + 8, v.y + 8, min(360, v.w - 16), 40)
        halves = [("mine", "My cards"), ("all", "All cards")]
        pygame.draw.rect(s, BAR_BG, seg, border_radius=20)
        for i, (mode, label) in enumerate(halves):
            r = pygame.Rect(seg.x + i * seg.w // 2, seg.y, seg.w // 2, seg.h)
            on = self.search_mode == mode
            if on:
                pygame.draw.rect(s, BLUE, r.inflate(-6, -6), border_radius=17)
            text(s, label, r.center, 17, WHITE if on else TEXT_DIM, "center")
            self.field_hits["mode:" + mode] = r
        pygame.draw.rect(s, SCREEN_LINE, seg, 2, border_radius=20)
        rest = pygame.Rect(v.x, seg.bottom + 2, v.w, v.bottom - seg.bottom - 2)
        if self.search_mode == "mine":
            self.draw_collection(rest)
        else:
            self.draw_search(rest)

    def draw_search(self, v=None):
        v = v or self.view()
        field = pygame.Rect(v.x + 8, v.y + 8, v.w - 16, 40)
        self.draw_field(field, self.net_query, "Search every Pokémon card online",
                        "net", bool(self.kb))
        lst = pygame.Rect(v.x, field.bottom + 6, v.w, v.bottom - field.bottom - 8)
        if self.net_note:
            text(self.surf, self.net_note, (v.centerx, v.bottom - 4), 13, YELLOW, "midbottom")
            lst.height -= 18
        if self.kb and not self.net_results:
            text(self.surf, "Type a name, then tap DONE", lst.center, 18, TEXT_DIM, "center")
            return
        empty = "Tap the box or TYPE to search" if not self.net_query else ""
        self.draw_list(lst, [
            (c["name"], f"{c['set_name'] or ''}  #{c['number']}", None, None,
             "owned" if self.store.owned(c["id"]) else "", GREEN, ("net", c["id"]))
            for c in self.net_results], empty)

    def draw_pick(self):
        """Which card is it? Your scan on the left, the best guesses as tappable cards."""
        s, v, pk = self.surf, VIEW, self.pick
        self.list_hits = []
        text(s, pk["msg"], (v.x + 14, v.y + 10), 22, TEXT, max_w=v.w - 28)
        top = v.y + 48
        s.blit(pk["scan"], (v.x + 12, top))
        text(s, "Your scan", (v.x + 12 + 63, top + 182), 14, TEXT_DIM, "midtop")
        opts = pk["options"]
        if not opts:
            text(s, "No close matches.", (v.x + 160, top + 60), 20, TEXT_DIM)
            text(s, "Tap ADD MY OWN to save it yourself.", (v.x + 160, top + 90), 18, TEXT_DIM)
            return
        x0, gap = v.x + 160, 10
        tw = (v.right - 10 - x0 - gap * 3) // 4
        th = int(tw * 88 / 63)
        for i, c in enumerate(opts):
            r = pygame.Rect(x0 + i * (tw + gap), top, tw, th)
            img = pk["thumbs"][i]
            if img:
                key = ("pick", c["id"], r.size)
                cache = getattr(self, "_scaled", {})
                if key not in cache:
                    cache[key] = pygame.transform.smoothscale(img, r.size)
                    self._scaled = cache
                s.blit(cache[key], r)
            else:
                pygame.draw.rect(s, SCREEN_GRID, r, border_radius=8)
                text(s, c.get("name", "?"), r.center, 15, TEXT, "center", r.w - 8)
            pygame.draw.rect(s, YELLOW if i == 0 else SCREEN_LINE, r, 3, border_radius=8)
            st = c.get("set") or {}
            text(s, c.get("name", "?"), (r.centerx, r.bottom + 6), 15, TEXT, "midtop", tw + gap)
            num = f"#{c.get('number', '?')}/{st.get('printedTotal') or '?'}"
            text(s, num, (r.centerx, r.bottom + 26), 13, TEXT_DIM, "midtop", tw + gap)
            text(s, st.get("name") or "", (r.centerx, r.bottom + 44), 12, TEXT_DIM, "midtop",
                 tw + gap)
            self.list_hits.append((r.inflate(0, 60).move(0, 30), ("pick", i)))
        text(s, "Tap the right card, or ADD MY OWN if it isn't here.",
             (v.centerx, v.bottom - 22), 15, TEXT_DIM, "center", v.w - 20)

    ADD_FIELDS = [("name", "Name"), ("number", "Number"), ("total", "Set total"),
                  ("set", "Set name")]

    def draw_addcard(self):
        """Add my own card: fields filled in from what the scan read; tap one to edit."""
        s, v = self.surf, VIEW
        text(s, "Add my own card", (v.x + 14, v.y + 10), 24, TEXT)
        text(s, "For cards the database doesn't have yet.", (v.x + 14, v.y + 42), 15,
             TEXT_DIM)
        if self.pick:
            s.blit(self.pick["scan"], (v.right - 140, v.y + 70))
        y = v.y + 76
        for key, label in self.ADD_FIELDS:
            text(s, label, (v.x + 14, y + 22), 17, TEXT_DIM, "midleft")
            box = pygame.Rect(v.x + 120, y, v.w - 290, 44)
            pygame.draw.rect(s, WHITE, box, border_radius=10)
            pygame.draw.rect(s, BLUE, box, 2, border_radius=10)
            val = self.add_form.get(key, "")
            hint = "optional" if key == "set" else "tap to type"
            text(s, val or hint, (box.x + 12, box.centery), 19, BLACK if val else KEY_DARK,
                 "midleft", box.w - 20)
            self.field_hits["add:" + key] = box
            y += 56
        text(s, "Number and total: as printed, e.g. 015 / 015", (v.x + 14, v.bottom - 22), 14,
             TEXT_DIM, "midleft")

    def draw_note_editor(self):
        s, v = self.surf, KB_VIEW
        text(s, self.kb.title, (v.x + 12, v.y + 10), 18, TEXT_DIM, max_w=v.w - 24)
        box = pygame.Rect(v.x + 10, v.y + 44, v.w - 20, 60)
        pygame.draw.rect(s, WHITE, box, border_radius=10)
        pygame.draw.rect(s, BLUE, box, 3, border_radius=10)
        val = self.kb.value or ""
        hint = "Type here" if self.state == "addcard" else "Condition, binder page, trade notes…"
        r = text(s, val or hint, (box.x + 14, box.centery),
                 20, BLACK if val else KEY_DARK, "midleft", box.w - 30)
        if (pygame.time.get_ticks() // 500) % 2:
            x = r.right + 2 if val else box.x + 14
            pygame.draw.line(s, BLACK, (x, box.y + 14), (x, box.bottom - 14), 2)

    def draw_overlay_full(self):
        if self.busy:
            self.draw_busy_box((W // 2, H // 2))

    def draw_overlay(self):
        s, v = self.surf, (pygame.Rect(0, 0, W, H) if self.full_scan() else self.view())
        if self.busy and self.full_scan() and self.preview:
            pass  # draw_scanning() already shows the status
        elif self.busy:
            self.draw_busy_box(v.center)
        elif self.message:
            box = pygame.Rect(v.x + 16, v.bottom - 60, v.w - 32, 46)
            pygame.draw.rect(s, BLACK, box, border_radius=10)
            pygame.draw.rect(s, ORANGE, box, 2, border_radius=10)
            text(s, self.message, box.center, 16, TEXT, "center", box.w - 20)

    def draw(self, buttons):
        self.render(buttons)
        pygame.display.flip()

    def prewarm(self):
        """Draw every screen once off-screen (fonts, art) so the first visit is quick."""
        self.warmed = True
        keep = self.state
        try:
            for st in ("home", "search", "binder", "collection"):
                self.state = st
                self.render(self.buttons())
        except Exception as e:  # never let warming up break the intro
            print("prewarm:", e)
        finally:
            self.state = keep

    def render(self, buttons):
        self.field_hits = {}
        if self.state == "boot":
            if not getattr(self, "warmed", False):
                self.prewarm()
            self.field_hits = {}
            self.draw_boot()
            return
        if self.state == "binder":
            self.draw_binder()
            if self.kb:
                self.kb.draw(self.surf)
            else:
                self.draw_overlay_full()
                for b in buttons:
                    b.draw(self.surf)
            return
        if self.full_scan():
            self.draw_scan_full()
            self.draw_overlay()
            for b in buttons:
                b.draw(self.surf)
            return
        self.draw_background()
        if self.kb:
            if self.state in ("card", "addcard"):
                self.draw_note_editor()
            elif self.state == "search":
                self.draw_search_page()
            else:
                self.draw_collection()
            self.kb.draw(self.surf)
        else:
            {"home": self.draw_home, "scan": self.draw_scan, "card": self.draw_card,
             "collection": self.draw_collection, "search": self.draw_search_page,
             "pick": self.draw_pick, "addcard": self.draw_addcard}[self.state]()
        self.draw_overlay()
        for b in buttons:
            b.draw(self.surf)

    # --- input -------------------------------------------------------------------
    def handle(self, ev, buttons):
        if ev.type == pygame.QUIT:
            self.quit()
        # PC keyboard: types into the on-screen keyboard, or starts a search
        if ev.type == pygame.KEYDOWN and not IS_PI:
            if self.kb:
                if ev.key == pygame.K_BACKSPACE:
                    self.kb.press("DEL")
                elif ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    self.kb.press("DONE")
                elif ev.key == pygame.K_ESCAPE:
                    self.close_kb()
                return
            if ev.key == pygame.K_ESCAPE:
                self.quit()
        if ev.type == pygame.TEXTINPUT and not IS_PI:
            if not self.kb and self.state in ("collection", "search"):
                self.open_kb("collection" if self.state == "collection" else "net")
            if self.kb:
                self.kb.type(ev.text)
            return
        # On the Pi, only trust our evdev touch events (SDL may also send its own)
        if IS_PI and ev.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP,
                                 pygame.MOUSEMOTION) and not getattr(ev, "touch", False):
            return
        scrollable = self.state in ("collection", "search")
        if ev.type == pygame.MOUSEWHEEL and scrollable:
            self.scroll -= ev.y * 40
        if self.state == "boot":
            if ev.type == pygame.MOUSEBUTTONUP:
                self.state, self.intro = "home", None  # tap to skip the intro
            return
        if ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and self.state == "binder" \
                and self.drag_from:
            dx = ev.pos[0] - self.drag_from[0][0]
            if abs(dx) > 60:  # swipe = turn the page
                self.drag_from = None
                self.turn_page(-1 if dx > 0 else +1)
                for b in buttons:
                    b.pressed = False
                return
        if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            if self.kb and KB_RECT.collidepoint(ev.pos):
                self.kb.pressed = self.kb.key_at(ev.pos)
                return
            self.drag_from = (ev.pos, self.scroll, False)
            for b in buttons:
                b.pressed = b.rect.collidepoint(ev.pos)
        elif ev.type == pygame.MOUSEMOTION and self.drag_from and scrollable:
            (x0, y0), s0, _ = self.drag_from
            dy = ev.pos[1] - y0
            if abs(dy) > 8:
                self.drag_from = ((x0, y0), s0, True)
                self.scroll = s0 - dy
        elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
            self.on_tap(ev.pos, buttons)

    def on_tap(self, pos, buttons):
        dragged = self.drag_from[2] if self.drag_from else False
        self.drag_from = None
        if self.kb:
            pressed, self.kb.pressed = self.kb.pressed, None
            if KB_RECT.collidepoint(pos):
                if pressed and pressed == self.kb.key_at(pos):
                    self.kb.press(pressed)
                return
        for b in buttons:
            hit = b.pressed and b.rect.collidepoint(pos)
            b.pressed = False
            if hit and not self.busy:
                if b.label not in ("DELETE", "SURE?"):
                    self.confirm_delete = False
                b.action()
                return
        if self.busy or dragged:
            return
        for key, rect in self.field_hits.items():
            if rect.collidepoint(pos):
                if key.startswith("mode:"):
                    mode = key.split(":", 1)[1]
                    if mode != self.search_mode:
                        self.search_mode, self.scroll = mode, 0
                        if self.kb:  # keep typing, now into the other list
                            typed = self.kb.value
                            self.close_kb()
                            if mode == "mine":
                                self.query = typed
                            else:
                                self.net_query = typed
                            self.open_kb("collection" if mode == "mine" else "net")
                elif key == "binder" and not self.kb:
                    self.start_binder_search()
                elif key.endswith(":clear"):
                    if key.startswith(("collection", "binder")):
                        self.query = ""
                        if key.startswith("binder") and not self.kb:
                            self.search_anim = (time.time(), False)
                    else:
                        self.net_query, self.net_results, self.net_note = "", [], ""
                    if self.kb:
                        self.kb.value = ""
                elif not self.kb and key != "binder":
                    self.open_kb(key)
                return
        for rect, (kind, card_id) in self.list_hits:
            if rect.collidepoint(pos) and (self.state == "binder"
                                           or self.view().collidepoint(pos)):
                if kind == "pick":
                    self.choose(card_id)
                    return
                self.close_kb()
                self.run_job("Loading…", self.job_open_card, card_id)
                return
        if self.message and self.view().collidepoint(pos):
            self.message = ""

    # --- main loop -------------------------------------------------------------
    def run(self):
        buttons = self.buttons()
        state_key = None
        last_draw = 0.0
        # `systemctl kill -s USR1 pokedex` saves the screen to data/screenshot.png
        self.want_shot = False
        if hasattr(signal, "SIGUSR1"):
            signal.signal(signal.SIGUSR1, lambda *_: setattr(self, "want_shot", True))
        try:
            def screen_key():
                return (self.state, self.confirm_delete, bool(self.kb), bool(self.card_qty),
                        self.cam is not None, self.auto, bool(self.message), self.search_mode)

            while True:
                events = pygame.event.get()
                for ev in events:
                    self.handle(ev, buttons)
                    if screen_key() != state_key:  # a tap switched screens
                        buttons, state_key = self.buttons(), screen_key()
                had_result = not self.results.empty()
                self.poll_results()
                if self.state == "scan":
                    self.update_preview()
                # Rebuild the buttons for whatever screen we are on now, so the frame
                # drawn right after a tap already shows the new screen's buttons.
                if screen_key() != state_key:
                    buttons, state_key = self.buttons(), screen_key()
                    had_result = True
                # Redraw only when something can have changed (keeps the Pi Zero cool);
                # twice a second keeps the text caret blinking.
                now = time.time()
                if events or had_result or self.busy or self.search_anim \
                        or self.state in ("scan", "boot") \
                        or self.want_shot or now - last_draw > (0.5 if self.kb else 1.0):
                    self.draw(buttons)
                    last_draw = now
                    if self.want_shot:
                        self.want_shot = False
                        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
                        pygame.image.save(self.surf, str(config.DATA_DIR / "screenshot.png"))
                self.clock.tick(config.PREVIEW_FPS if self.state == "scan" else 30)
                if self.state == "binder" and self.thumb_fetching and \
                        any(cid not in self.thumbs for cid in self.thumb_fetching):
                    last_draw = 0.0  # redraw soon so freshly downloaded art shows up
        except SystemExit:
            pass
        finally:
            if self.cam:
                self.cam.close()
            pygame.quit()


def main():
    p = argparse.ArgumentParser(prog="pokedex-gui")
    p.add_argument("--fullscreen", action="store_true")
    p.add_argument("--image", help="use this photo as the camera (testing)")
    a = p.parse_args()
    App(fullscreen=a.fullscreen, image=a.image).run()


if __name__ == "__main__":
    main()
