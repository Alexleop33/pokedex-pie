"""Pokédex main entry.

  python -m pokedex.app scan                 # live loop on the Pi
  python -m pokedex.app scan --image c.jpg   # one-shot test with a photo
  python -m pokedex.app list
  python -m pokedex.app edit ROW --qty 2 --condition LP --notes "binder p3"
  python -m pokedex.app delete ROW
  python -m pokedex.app index-set sv03.5     # pre-hash a set for the fallback
  python -m pokedex.app build-index [--images]   # local index of every card (scanner)
  python -m pokedex.app ocr-check            # which OCR engine runs + its memory use
"""
import argparse
import time

import cv2

from . import api, camera, card as cardmod, config, display, hashmatch, identify, speech, ui
from .store import Store

STABLE_FRAMES = 3          # card must be seen this many frames in a row
RESCAN_COOLDOWN_S = 4      # ignore the same card for this long


def handle_card(store, screens, card_bgr):
    plain, touch = screens
    plain.show(ui.status(plain.width, plain.height, "Reading card..."))
    touch.show(ui.card_image(touch.width, touch.height, card_bgr))

    res = identify.identify(store, card_bgr)
    if not res.ok:
        plain.show(ui.status(plain.width, plain.height, "Not recognised",
                             res.note or f"OCR: {res.ocr.get('raw_name', '')!r}"))
        speech.say("Card not recognised")
        return None

    c = res.card
    if "prices" in c:           # fresh from the API (not an offline local row)
        store.upsert_card(c)
        store.save_price(c["id"], c["prices"])
    config.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    scan_path = config.IMAGE_DIR / f"{c['id']}_{int(time.time())}.jpg"
    cv2.imwrite(str(scan_path), card_bgr)

    is_new = store.add_to_collection(c["id"], str(scan_path))
    if hashmatch.available():   # so the fallback recognises this card next time
        store.save_hash(c["id"], *hashmatch.hash_image(card_bgr))

    prices, at, stale = api.prices_for(store, c["id"])
    price = api.headline_price(prices)
    qty = store.owned(c["id"])["qty"]
    plain.show(ui.card_info(plain.width, plain.height, c, price, at, stale, is_new, qty))
    speech.announce_card(c, price, is_new)
    print(f"[{res.method}] {c['name']} {c.get('id')} ${price} new={is_new} {res.note}")
    return c["id"]


def cmd_scan(args):
    store = Store()
    screens = (display.open_display("plain", config.PLAIN, invert=args.invert),
               display.open_display("touch", config.TOUCH, invert=args.invert))
    cam = camera.open_camera(args.image)
    if cam is None:
        print("No camera available. Try --image card.jpg, or the UI: python -m pokedex.gui")
        return
    plain = screens[0]
    plain.show(ui.status(plain.width, plain.height, "Show me a card!"))

    if args.image:
        card_bgr = cardmod.extract(cam.frame())
        if card_bgr is None:
            print("No card found in image")
            return
        handle_card(store, screens, card_bgr)
        speech.say("", block=True)
        return

    seen = 0
    try:
        while True:
            frame = cam.frame()
            corners = cardmod.find_card(frame)
            seen = seen + 1 if corners is not None else 0
            if seen >= STABLE_FRAMES:
                seen = 0
                card_bgr = cardmod.warp_card(frame, corners)
                handle_card(store, screens, card_bgr)
                time.sleep(RESCAN_COOLDOWN_S)  # time to swap cards
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    finally:
        cam.close()


def cmd_list(_):
    import json
    for r in Store().list_collection():
        price = api.headline_price(json.loads(r["price_data"])) if r["price_data"] else None
        ps = f"${price:.2f}" if price is not None else "-"
        print(f"{r['row_id']:>4}  {r['name']:<24} {r['set_name'] or '':<22} "
              f"#{r['number']:<5} x{r['qty']:<2} {r['condition']:<3} {ps:>8}  {r['notes']}")


def cmd_edit(args):
    fields = {k: v for k, v in (("qty", args.qty), ("condition", args.condition),
                                ("notes", args.notes)) if v is not None}
    Store().edit_entry(args.row, **fields)


def cmd_delete(args):
    Store().delete_entry(args.row)


def cmd_index_set(args):
    """Download and hash every card image in a set, for the hash fallback."""
    store = Store()
    for c in api.list_set(args.set_id):
        store.upsert_card(c)
        try:
            store.save_hash(c["id"], *hashmatch.hash_url(c["images"]["small"]))
            print("hashed", c["id"], c["name"])
        except Exception as e:
            print("skip", c["id"], e)


def cmd_build_index(args):
    from . import cardindex
    cardindex.build(images=args.images, workers=args.workers)


def cmd_ocr_check(_):
    """Load the field reader, read a dummy card a few times, report memory (Pi check)."""
    import numpy as np
    from . import ocr

    def rss():
        try:
            for line in open("/proc/self/status"):
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
        except OSError:
            return None
    before = rss()
    t = time.time()
    r = ocr.field_reader()
    print(f"engine: {r.name if r else 'none'}  load {time.time() - t:.1f}s")
    card = np.full((config.CARD_H, config.CARD_W, 3), 230, np.uint8)
    cv2.putText(card, "Wooloo", (40, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (0, 0, 0), 3)
    cv2.putText(card, "60 HP", (420, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2)
    cv2.putText(card, "015/015", (30, 850), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
    for _ in range(3):
        t = time.time()
        f, _img = ocr.read_fields(card, r, full_text=False)
    print(f"read: name={f['name']!r} hp={f['hp']} number={f['number']}/{f['total']}"
          f"  {time.time() - t:.2f}s per card")
    if before is not None:
        print(f"memory: {before} MB before, {rss()} MB after (Pi Zero 2 W has ~420 MB free)")


def main():
    p = argparse.ArgumentParser(prog="pokedex")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan"); s.add_argument("--image"); s.add_argument("--invert", action="store_true")
    s.set_defaults(fn=cmd_scan)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    e = sub.add_parser("edit"); e.add_argument("row", type=int)
    e.add_argument("--qty", type=int); e.add_argument("--condition"); e.add_argument("--notes")
    e.set_defaults(fn=cmd_edit)
    d = sub.add_parser("delete"); d.add_argument("row", type=int); d.set_defaults(fn=cmd_delete)
    i = sub.add_parser("index-set"); i.add_argument("set_id"); i.set_defaults(fn=cmd_index_set)
    b = sub.add_parser("build-index"); b.add_argument("--images", action="store_true")
    b.add_argument("--workers", type=int, default=8); b.set_defaults(fn=cmd_build_index)
    sub.add_parser("ocr-check").set_defaults(fn=cmd_ocr_check)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
