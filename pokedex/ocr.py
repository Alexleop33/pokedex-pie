"""Read the card name and collector number with Tesseract (OCR-first path).

Uses the tesseract CLI directly so there is no extra Python dependency.
"""
import os
import re
import shutil
import subprocess

import cv2

from . import card as cardmod
from . import config

# "TG05/TG30", "GG12/GG70", "SV049/SV094" first, then plain "025/165".
# No word boundaries: OCR often glues junk letters on ("CETS025/165").
PREFIXED_RE = re.compile(r"(TG|GG|SV|RC)(\d{1,3})\s*/\s*(TG|GG|SV|RC)(\d{1,3})")
PLAIN_RE = re.compile(r"(\d{1,3})\s*/\s*(\d{2,3})")
# (scale, page-segmentation mode, threshold) tried in order until a number parses
NUMBER_PASSES = [(3, 6, "otsu"), (3, 11, "adaptive"), (4, 11, "otsu"), (2, 11, "adaptive")]
# Card-type prefixes Tesseract picks up before the name
NAME_PREFIXES = ("BASIC", "STAGE 1", "STAGE 2", "STAGE1", "STAGE2", "VSTAR", "VMAX")


def _find_tesseract():
    for c in ("tesseract", r"C:\Program Files\Tesseract-OCR\tesseract.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe")):
        found = shutil.which(c)
        if found:
            return found
    return None


TESSERACT = _find_tesseract()


def available():
    return TESSERACT is not None


def _prep(img_bgr, scale=2.0, mode="otsu"):
    """Upscale + binarise: Tesseract wants dark text on light, ~30px tall."""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    if mode == "adaptive":
        bw = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                   cv2.THRESH_BINARY, 31, 10)
    else:
        _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if bw.mean() < 127:  # white text on dark (e.g. some full arts): invert
        bw = 255 - bw
    return bw


def _tesseract(img_gray, psm=7, whitelist=None):
    ok, png = cv2.imencode(".png", img_gray)
    if not ok:
        return ""
    cmd = [TESSERACT, "stdin", "stdout", "--psm", str(psm), "-l", "eng"]
    if whitelist:
        cmd += ["-c", f"tessedit_char_whitelist={whitelist}"]
    try:
        r = subprocess.run(cmd, input=png.tobytes(), capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.decode("utf-8", "ignore").strip()


def clean_name(raw):
    """'Basic  Pikachu ex 120HP' -> 'Pikachu ex'."""
    text = re.sub(r"[^A-Za-z0-9'\-\. é&]", " ", raw)
    text = re.sub(r"\s+", " ", text).strip()
    # stray 1-2 letter lowercase junk before the real (capitalised) name: "a Pikachu"
    text = re.sub(r"^(?:[a-z]{1,2}\s+)+(?=[A-Z])", "", text)
    upper = text.upper()
    for p in NAME_PREFIXES:
        if upper.startswith(p + " "):
            text = text[len(p) + 1:]
            break
    text = re.sub(r"\s*\d+\s*HP.*$", "", text, flags=re.I)  # trailing HP
    text = re.sub(r"\s+\d+$", "", text)
    return text.strip(" -.")


def parse_number(raw):
    """Return (number, set_total) like ('25', '165'), stripping leading zeros."""
    text = raw.upper().replace("O", "0")
    m = PREFIXED_RE.search(text)
    if m:
        num, total = m.group(1) + m.group(2), m.group(3) + m.group(4)
    else:
        m = PLAIN_RE.search(text)
        if not m:
            return None, None
        num, total = m.groups()
    strip = lambda s: re.sub(r"^([A-Z]*)0+(\d)", r"\1\2", s)
    return strip(num), strip(total)


def read_name(card_bgr):
    raw = _tesseract(_prep(cardmod.crop(card_bgr, config.NAME_BOX)), psm=7)
    return clean_name(raw), raw


def read_number(card_bgr, passes=NUMBER_PASSES):
    """Collector number from the bottom corners: (number, set_total, raw)."""
    raw = ""
    for box in config.NUMBER_BOXES:
        crop = cardmod.crop(card_bgr, box)
        for scale, psm, mode in passes:
            raw = _tesseract(_prep(crop, scale, mode), psm=psm,
                             whitelist="0123456789/ABCDEFGHIJKLMNOPQRSTUVWXYZ")
            number, total = parse_number(raw)
            if number:
                return number, total, raw
    return None, None, raw


def read_card(card_bgr):
    """Return dict(name, number, set_total, raw_name, raw_number)."""
    name, raw_name = read_name(card_bgr)
    number, total, raw_number = read_number(card_bgr)
    return dict(name=name, number=number, set_total=total,
                raw_name=raw_name, raw_number=raw_number)


def read_anywhere(card_bgr):
    """Fallback when the fixed boxes miss: OCR the whole card, both ways up, and
    look for a Pokémon name and a collector number anywhere in the text."""
    from . import names
    best = dict(name=None, number=None, set_total=None, text="", score=0.0, flipped=False)
    for flipped in (False, True):
        img = cv2.rotate(card_bgr, cv2.ROTATE_180) if flipped else card_bgr
        for mode in ("otsu", "adaptive"):
            text = _tesseract(_prep(img, 1.0, mode), psm=11)
            name, score = names.find_in_text(text)
            number, total = parse_number(text)
            score += 0.5 if number else 0.0
            if score > best["score"]:
                best = dict(name=name, number=number, set_total=total, text=text,
                            score=score, flipped=flipped)
            if score >= 1.0:
                break
        if best["score"] >= 1.0:
            break
    return best
