"""Full-screen Pokédex UI (800x480), pygame.

  python -m pokedex.gui            # PC: window, mouse = touch, webcam or image file
  python -m pokedex.gui --fullscreen

On the Pi it runs from systemd on KMS/DRM (no desktop) and reads the USB
touchscreen through evdev (see pokedex/touch.py and pi/pokedex.service).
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
import requests  # noqa: E402

from . import api, camera, card as cardmod, config, hashmatch, identify, speech  # noqa: E402
from .store import Store  # noqa: E402

W, H = 800, 480

# --- Look --------------------------------------------------------------------
RED = (206, 22, 36)
RED_DARK = (140, 8, 20)
RED_LIGHT = (236, 70, 70)
BEZEL = (226, 226, 222)
SCREEN = (16, 30, 38)
SCREEN_LINE = (40, 70, 80)
TEXT = (226, 244, 236)
TEXT_DIM = (130, 170, 165)
BLUE = (40, 160, 255)
BLUE_DARK = (10, 70, 150)
YELLOW = (255, 206, 30)
GREEN = (70, 210, 100)
BLACK = (20, 20, 24)
WHITE = (250, 250, 250)

PANEL = pygame.Rect(18, 84, 560, 380)       # grey bezel
VIEW = PANEL.inflate(-28, -36).move(0, 4)    # dark screen inside the bezel
SIDE_X, SIDE_W = 596, 186                    # right-hand button column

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
    if max_w and f.size(s)[0] > max_w:
        while s and f.size(s + "…")[0] > max_w:
            s = s[:-1]
        s += "…"
    img = f.render(s, True, color)
    r = img.get_rect(**{anchor: pos})
    surf.blit(img, r)
    return r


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


class Button:
    def __init__(self, label, action, color=BLUE, dark=BLUE_DARK, h=74):
        self.label, self.action, self.color, self.dark, self.h = label, action, color, dark, h
        self.rect = pygame.Rect(0, 0, SIDE_W, h)
        self.pressed = False

    def draw(self, surf):
        r = self.rect.move(0, 5 if self.pressed else 0)
        pygame.draw.rect(surf, BLACK, self.rect.move(0, 7), border_radius=16)   # shadow
        pygame.draw.rect(surf, self.dark, self.rect.move(0, 5), border_radius=16)
        pygame.draw.rect(surf, self.color, r, border_radius=16)
        pygame.draw.rect(surf, BLACK, r, 3, border_radius=16)
        size = 24
        while size > 14 and font(size).size(self.label)[0] > self.rect.w - 24:
            size -= 2  # fonts differ between Windows and the Pi: shrink to fit
        text(surf, self.label, r.center, size, WHITE, "center")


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
        self.state = "home"
        self.cam = None
        self.cam_tried = False
        self.test_image = image
        self.preview = None           # pygame surface
        self.card = None              # normalised card dict being shown
        self.card_img = None          # pygame surface
        self.card_new = False
        self.message = ""
        self.scroll = 0
        self.drag_from = None
        self.confirm_delete = False
        self.blink = 0
        self.stats_cache = None
        self.rows_cache = None
        self.card_qty = 0
        self.last_scan = None

    # --- workers ---------------------------------------------------------------
    def run_job(self, status, fn, *args):
        if self.busy:
            return
        self.busy = status

        def wrap():
            try:
                self.results.put(("ok", fn(*args)))
            except Exception as e:  # show it on screen rather than crash the device
                self.results.put(("err", f"{type(e).__name__}: {e}"))
        threading.Thread(target=wrap, daemon=True).start()

    def job_scan(self, frame):
        card_bgr = cardmod.extract(frame)
        if card_bgr is None:  # already a straight card photo (e.g. a test image)
            h, w = frame.shape[:2]
            if 0.6 < w / h < 0.8:
                card_bgr = cv2.resize(frame, (config.CARD_W, config.CARD_H))
            else:
                return ("fail", "No card found. Fill the frame with the card.")
        store = Store()  # sqlite connections are per thread
        res = identify.identify(store, card_bgr)
        if not res.ok:
            name = res.ocr.get("raw_name", "").strip()
            return ("fail", res.note or "Card not recognised" + (f" (read '{name}')" if name else ""))
        c = res.card
        if "prices" in c:
            store.upsert_card(c)
            store.save_price(c["id"], c["prices"])
        config.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        scan_path = config.IMAGE_DIR / f"{c['id']}_{int(time.time())}.jpg"
        cv2.imwrite(str(scan_path), card_bgr)
        is_new = store.add_to_collection(c["id"], str(scan_path))
        if hashmatch.available():
            store.save_hash(c["id"], *hashmatch.hash_image(card_bgr))
        speech.announce_card(c, api.headline_price(c.get("prices")), is_new)
        return ("card", c, is_new, self._card_image_path(c, scan_path))

    def _card_image_path(self, c, fallback=None):
        """Official card art (cached on disk), else our own scan."""
        cache = config.DATA_DIR / "img" / f"{c['id']}.jpg"
        if cache.exists():
            return cache
        url = (c.get("images") or {}).get("small")
        if url:
            try:
                r = requests.get(url, timeout=10)
                r.raise_for_status()
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_bytes(r.content)
                return cache
            except requests.RequestException:
                pass
        return fallback

    def job_open_card(self, card_id):
        store = Store()
        row, owned = store.get_card(card_id), store.owned(card_id)
        c = json.loads(row["data"]) if row and row["data"] else {"id": card_id, "name": card_id}
        prices, at, stale = api.prices_for(store, card_id)  # refreshes if old
        c["prices"] = prices or {}
        c["_price_at"], c["_stale"] = at, stale
        return ("card", c, False, self._card_image_path(c, owned["scan_path"] if owned else None))

    def poll_results(self):
        try:
            kind, payload = self.results.get_nowait()
        except queue.Empty:
            return
        self.busy = None
        self.stats_cache = self.rows_cache = None
        if kind == "err":
            self.message = payload
            return
        if payload[0] == "fail":
            self.message = payload[1]
            speech.say("Card not recognised")
            return
        _, self.card, self.card_new, img_path = payload
        self.card.setdefault("_price_at", time.time())
        self.card_img = None
        if img_path:
            try:
                img = pygame.image.load(str(img_path)).convert()
                scale = min(196 / img.get_width(), (VIEW.h - 24) / img.get_height())
                self.card_img = pygame.transform.smoothscale(
                    img, (int(img.get_width() * scale), int(img.get_height() * scale)))
            except pygame.error:
                pass
        self.last_scan = self.card.get("name")
        self.card_qty = self.owned_qty()
        self.confirm_delete = False
        self.goto("card")

    # --- navigation ------------------------------------------------------------
    def goto(self, state):
        if self.state == "scan" and state != "scan" and self.cam:
            self.cam.close()
            self.cam, self.cam_tried, self.preview = None, False, None
        self.state, self.message = state, self.message if state == "card" else ""
        if state == "collection":
            self.scroll = 0

    def buttons(self):
        B = Button
        if self.state == "home":
            bs = [B("SCAN", lambda: self.goto("scan")),
                  B("COLLECTION", lambda: self.goto("collection"), YELLOW, (170, 130, 0))]
            if not IS_PI:
                bs.append(B("QUIT", self.quit, RED_LIGHT, RED_DARK))
        elif self.state == "scan":
            bs = [B("CAPTURE", self.capture, GREEN, (20, 120, 50))]
            if not IS_PI:
                bs.append(B("LOAD IMAGE", self.load_image, YELLOW, (170, 130, 0)))
            bs.append(B("BACK", lambda: self.goto("home"), RED_LIGHT, RED_DARK))
        elif self.state == "card":
            bs = [B("+1", lambda: self.change_qty(+1), GREEN, (20, 120, 50), 62),
                  B("−1", lambda: self.change_qty(-1), YELLOW, (170, 130, 0), 62),
                  B("SURE?" if self.confirm_delete else "DELETE", self.delete_card,
                    RED_LIGHT, RED_DARK, 62),
                  B("BACK", lambda: self.goto("home"), BLUE, BLUE_DARK, 62)]
        else:  # collection
            bs = [B("SCAN", lambda: self.goto("scan")),
                  B("BACK", lambda: self.goto("home"), RED_LIGHT, RED_DARK)]
        y = 96
        for b in bs:
            b.rect.topleft = (SIDE_X, y)
            y += b.h + 18
        return bs

    # --- actions ---------------------------------------------------------------
    def quit(self):
        raise SystemExit

    def capture(self):
        if not self.cam:
            self.message = "No camera connected"
            return
        frame = self.cam.frame()
        if frame is not None:
            self.message = ""
            self.run_job("Reading card…", self.job_scan, frame)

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
        else:
            self.store.edit_entry(row["row_id"], qty=row["qty"] + delta)
        self.invalidate()
        if delta < 0 and not self.card_qty:
            self.goto("collection")

    def delete_card(self):
        if not self.confirm_delete:
            self.confirm_delete = True
            return
        row = self.store.owned(self.card["id"])
        if row:
            self.store.delete_entry(row["row_id"])
        self.invalidate()
        self.goto("collection")

    def owned_qty(self):
        row = self.store.owned(self.card["id"]) if self.card else None
        return row["qty"] if row else 0

    def invalidate(self):
        self.stats_cache = self.rows_cache = None
        self.card_qty = self.owned_qty()

    def collection_rows(self):
        if self.rows_cache is None:
            self.rows_cache = [
                (r, api.headline_price(json.loads(r["price_data"])) if r["price_data"] else None)
                for r in self.store.list_collection()]
        return self.rows_cache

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
        frame = self.cam.preview()
        if frame is None:
            return
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        scale = min(VIEW.w / w, VIEW.h / h)
        rgb = cv2.resize(rgb, (int(w * scale), int(h * scale)))
        self.preview = pygame.image.frombuffer(rgb.tobytes(), rgb.shape[1::-1], "RGB")

    # --- drawing ---------------------------------------------------------------
    def draw_shell(self):
        s = self.surf
        s.fill(RED)
        # top band with the classic notch
        pygame.draw.polygon(s, RED_DARK, [(0, 70), (300, 70), (340, 52), (W, 52), (W, 58),
                                          (343, 58), (303, 76), (0, 76)])
        # big blue lens
        pygame.draw.circle(s, WHITE, (52, 38), 32)
        pygame.draw.circle(s, BLACK, (52, 38), 32, 3)
        glow = BLUE if (self.busy and (pygame.time.get_ticks() // 250) % 2) else (20, 120, 230)
        pygame.draw.circle(s, glow, (52, 38), 24)
        pygame.draw.circle(s, (170, 220, 255), (44, 30), 7)
        # three status lights
        for i, c in enumerate([(240, 40, 40), YELLOW, GREEN]):
            pygame.draw.circle(s, c, (108 + i * 26, 20), 9)
            pygame.draw.circle(s, BLACK, (108 + i * 26, 20), 9, 2)
        text(s, "POKÉDEX", (W - 20, 10), 30, WHITE, "topright")
        # screen bezel
        pygame.draw.rect(s, BEZEL, PANEL, border_radius=14)
        pygame.draw.rect(s, BLACK, PANEL, 3, border_radius=14)
        pygame.draw.circle(s, (240, 40, 40), (PANEL.x + 16, PANEL.y + 11), 4)
        pygame.draw.circle(s, (240, 40, 40), (PANEL.x + 30, PANEL.y + 11), 4)
        pygame.draw.rect(s, SCREEN, VIEW, border_radius=6)
        pygame.draw.rect(s, BLACK, VIEW, 2, border_radius=6)

    def draw_home(self):
        s, v = self.surf, VIEW
        total, unique, value = self.stats()
        text(s, "Show me a card!", (v.centerx, v.y + 40), 34, TEXT, "midtop")
        text(s, "Tap SCAN, hold the card under the camera,", (v.centerx, v.y + 100), 18,
             TEXT_DIM, "midtop")
        text(s, "then tap CAPTURE.", (v.centerx, v.y + 124), 18, TEXT_DIM, "midtop")
        pygame.draw.line(s, SCREEN_LINE, (v.x + 30, v.y + 170), (v.right - 30, v.y + 170), 2)
        for i, (label, val) in enumerate([("CARDS", str(total)), ("UNIQUE", str(unique)),
                                          ("VALUE", money(value))]):
            cx = v.x + v.w * (i * 2 + 1) // 6
            text(s, val, (cx, v.y + 190), 30, YELLOW, "midtop")
            text(s, label, (cx, v.y + 230), 16, TEXT_DIM, "midtop")
        if self.last_scan:
            text(s, f"Last scan: {self.last_scan}", (v.centerx, v.bottom - 40), 18, TEXT_DIM,
                 "midtop", v.w - 40)

    def draw_scan(self):
        s, v = self.surf, VIEW
        if self.preview:
            s.blit(self.preview, self.preview.get_rect(center=v.center))
            # card-shaped guide (63:88) to line the card up with
            gh = v.h - 40
            guide = pygame.Rect(0, 0, int(gh * 63 / 88), gh)
            guide.center = v.center
            pygame.draw.rect(s, YELLOW, guide, 2, border_radius=8)
        elif self.cam_tried and not self.cam:
            text(s, "Camera not connected", (v.centerx, v.centery - 30), 28, TEXT, "center")
            hint = "Plug in the Camera Module 3" if IS_PI else "Use LOAD IMAGE to test with a photo"
            text(s, hint, (v.centerx, v.centery + 14), 18, TEXT_DIM, "center")

    def draw_card(self):
        s, v, c = self.surf, VIEW, self.card
        x = v.x + 12
        if self.card_img:
            s.blit(self.card_img, (x, v.y + 12))
            x += self.card_img.get_width() + 16
        tx, mw = x, v.right - x - 12
        y = v.y + 12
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
        y = text(s, money(price), (tx, y + 10), 40, YELLOW).bottom + 2
        stale = " (offline)" if c.get("_stale") else ""
        y = text(s, f"price {ago(c.get('_price_at'))}{stale}", (tx, y), 14, TEXT_DIM).bottom
        text(s, f"Owned: x{self.card_qty}", (tx, v.bottom - 34), 22, GREEN)

    def draw_collection(self):
        s, v = self.surf, VIEW
        rows = self.collection_rows()
        if not rows:
            text(s, "No cards yet", v.center, 26, TEXT_DIM, "center")
            return
        row_h = 58
        max_scroll = max(0, len(rows) * row_h - v.h)
        self.scroll = max(0, min(self.scroll, max_scroll))
        s.set_clip(v)
        self.row_hits = []
        for i, (r, price) in enumerate(rows):
            y = v.y + i * row_h - self.scroll
            if y + row_h < v.y or y > v.bottom:
                continue
            rect = pygame.Rect(v.x, y, v.w, row_h)
            self.row_hits.append((rect, r["card_id"]))
            pygame.draw.line(s, SCREEN_LINE, (v.x + 10, rect.bottom - 1),
                             (v.right - 10, rect.bottom - 1))
            text(s, r["name"], (v.x + 14, y + 6), 20, TEXT, max_w=300)
            text(s, f"{r['set_name'] or ''}  #{r['number']}", (v.x + 14, y + 32), 14,
                 TEXT_DIM, max_w=300)
            text(s, f"x{r['qty']}", (v.right - 130, y + 16), 20, GREEN, "topright")
            text(s, money(price), (v.right - 14, y + 16), 20, YELLOW, "topright")
        s.set_clip(None)

    def draw_overlay(self):
        s, v = self.surf, VIEW
        if self.busy:
            box = pygame.Rect(0, 0, 360, 90)
            box.center = v.center
            pygame.draw.rect(s, BLACK, box, border_radius=12)
            pygame.draw.rect(s, BLUE, box, 3, border_radius=12)
            dots = "." * (1 + (pygame.time.get_ticks() // 400) % 3)
            text(s, self.busy.rstrip("…") + dots, box.center, 24, TEXT, "center")
        elif self.message:
            box = pygame.Rect(v.x + 16, v.bottom - 64, v.w - 32, 48)
            pygame.draw.rect(s, BLACK, box, border_radius=10)
            pygame.draw.rect(s, RED_LIGHT, box, 2, border_radius=10)
            text(s, self.message, box.center, 16, TEXT, "center", box.w - 20)

    def draw(self, buttons):
        self.draw_shell()
        {"home": self.draw_home, "scan": self.draw_scan, "card": self.draw_card,
         "collection": self.draw_collection}[self.state]()
        self.draw_overlay()
        for b in buttons:
            b.draw(self.surf)
        pygame.display.flip()

    # --- main loop -------------------------------------------------------------
    def handle(self, ev, buttons):
        if ev.type == pygame.QUIT:
            self.quit()
        if ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE and not IS_PI:
            self.quit()
        # On the Pi, only trust our evdev touch events (SDL may also send its own)
        if IS_PI and ev.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP,
                                 pygame.MOUSEMOTION) and not getattr(ev, "touch", False):
            return
        if ev.type == pygame.MOUSEWHEEL and self.state == "collection":
            self.scroll -= ev.y * 40
        if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            self.drag_from = (ev.pos, self.scroll, False)
            for b in buttons:
                b.pressed = b.rect.collidepoint(ev.pos)
        elif ev.type == pygame.MOUSEMOTION and self.drag_from and self.state == "collection":
            (x0, y0), s0, _ = self.drag_from
            dy = ev.pos[1] - y0
            if abs(dy) > 8:
                self.drag_from = ((x0, y0), s0, True)
                self.scroll = s0 - dy
        elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
            dragged = self.drag_from[2] if self.drag_from else False
            self.drag_from = None
            for b in buttons:
                hit = b.pressed and b.rect.collidepoint(ev.pos)
                b.pressed = False
                if hit and not self.busy:
                    if b.label not in ("DELETE", "SURE?"):
                        self.confirm_delete = False
                    b.action()
                    return
            if self.state == "collection" and not dragged and not self.busy:
                for rect, card_id in getattr(self, "row_hits", []):
                    if rect.collidepoint(ev.pos) and VIEW.collidepoint(ev.pos):
                        self.run_job("Loading…", self.job_open_card, card_id)
                        break
            elif self.message and VIEW.collidepoint(ev.pos):
                self.message = ""

    def run(self):
        buttons = self.buttons()
        state_key = None
        last_draw = 0.0
        # `kill -USR1 <pid>` saves what's on screen to data/screenshot.png (remote debugging)
        self.want_shot = False
        if hasattr(signal, "SIGUSR1"):
            signal.signal(signal.SIGUSR1, lambda *_: setattr(self, "want_shot", True))
        try:
            while True:
                key = (self.state, self.confirm_delete)
                if key != state_key:  # rebuild the button column when the screen changes
                    buttons, state_key = self.buttons(), key
                events = pygame.event.get()
                for ev in events:
                    self.handle(ev, buttons)
                had_result = not self.results.empty()
                self.poll_results()
                if self.state == "scan":
                    self.update_preview()
                # Redraw only when something can have changed: keeps the Pi Zero cool
                now = time.time()
                if events or had_result or self.busy or self.state == "scan" \
                        or self.want_shot or now - last_draw > 1.0:
                    self.draw(buttons)
                    last_draw = now
                    if self.want_shot:
                        self.want_shot = False
                        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
                        pygame.image.save(self.surf, str(config.DATA_DIR / "screenshot.png"))
                self.clock.tick(12 if self.state == "scan" else 30)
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
