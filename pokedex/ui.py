"""Draw screens with PIL. Plain screen = card info, touch screen = card art/list."""
import time

from PIL import Image, ImageDraw, ImageFont

BG, FG, ACCENT, DIM = (20, 20, 28), (240, 240, 240), (220, 40, 40), (140, 140, 150)


def _font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "C:/Windows/Fonts/arialbd.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _age(ts):
    if not ts:
        return "never"
    mins = int((time.time() - ts) / 60)
    if mins < 60:
        return f"{mins} min ago"
    return f"{mins // 60} h ago" if mins < 1440 else f"{mins // 1440} d ago"


def status(width, height, title, line=""):
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, width, 40], fill=ACCENT)
    d.text((10, 8), "POKÉDEX", font=_font(22), fill=FG)
    d.text((10, 70), title, font=_font(28), fill=FG)
    if line:
        d.text((10, 115), line, font=_font(18), fill=DIM)
    return img


def card_info(width, height, card, price, price_at, stale, is_new, qty):
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, width, 40], fill=ACCENT)
    d.text((10, 8), "NEW CARD!" if is_new else "IN COLLECTION", font=_font(22), fill=FG)
    s = card.get("set") or {}
    rows = [
        (card.get("name", "?"), 30, FG),
        (f"{s.get('name', card.get('set_name', ''))}", 20, DIM),
        (f"#{card.get('number', '?')}/{s.get('printedTotal', card.get('set_total', '?'))}"
         f"   {card.get('rarity') or ''}", 20, DIM),
        (f"HP {card.get('hp')}   {' / '.join(card.get('types', []))}"
         if card.get("hp") else "", 20, DIM),
        (f"${price:.2f}" if price is not None else "No price", 40, FG),
        (f"price {_age(price_at)}{' (offline)' if stale else ''}   owned x{qty}", 16, DIM),
    ]
    y = 55
    for text, size, colour in rows:
        if text:
            d.text((12, y), text, font=_font(size), fill=colour)
            y += size + 14
    return img


def card_image(width, height, scan_bgr):
    """Show the flattened scan on the portrait touch screen."""
    import cv2
    rgb = cv2.cvtColor(scan_bgr, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb)
    img.thumbnail((width, height))
    canvas = Image.new("RGB", (width, height), BG)
    canvas.paste(img, ((width - img.width) // 2, (height - img.height) // 2))
    return canvas
