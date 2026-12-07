"""Read the card name and collector number with Tesseract (OCR-first path).

Uses the tesseract CLI directly so there is no extra Python dependency.
"""
import os
import re
import shutil
import subprocess

import cv2
import numpy as np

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


FULL_TEXT_TOP = 0.45  # the whole-card pass skips the art: attacks, Dex line and number


def _start_full_text(card_bgr):
    """Start the whole-card Tesseract pass in the background; returns the process."""
    if not available():
        return None
    img = _prep(card_bgr, 1.0, "otsu")
    img = img[int(FULL_TEXT_TOP * img.shape[0]):]  # same reads, ~1/2 the pixels
    ok, png = cv2.imencode(".png", img)
    if not ok:
        return None
    env = dict(os.environ, OMP_THREAD_LIMIT="1")  # OpenMP spin-waits hurt on small cores
    try:
        p = subprocess.Popen([TESSERACT, "stdin", "stdout", "--psm", "11", "-l", "eng"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, env=env)
    except OSError:
        return None
    import threading
    def feed():
        try:
            p.stdin.write(png.tobytes())
            p.stdin.close()
        except OSError:
            pass
    threading.Thread(target=feed, daemon=True).start()
    return p


def _finish(p, timeout=10):
    if p is None:
        return ""
    try:
        out, _ = p.communicate(timeout=timeout)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        p.kill()
        return ""
    return out.decode("utf-8", "ignore").strip()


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


# Words printed on almost every card. Counting them tells which way up the card is.
CARD_WORDS = {"basic", "stage", "weakness", "resistance", "retreat", "pokemon", "pokémon",
              "evolves", "from", "your", "opponent", "opponents", "the", "this", "you", "may",
              "damage", "attack", "card", "cards", "play", "energy", "coin", "flip", "heads",
              "tails", "illus", "nintendo", "creatures", "game", "freak", "bench", "active",
              "turn", "discard", "hand", "deck", "each", "during", "next", "does", "more",
              "trainer", "item", "supporter", "ability", "rule", "ex", "it", "its", "and", "of"}


def _card_word_score(text):
    words = re.findall(r"[a-zé']+", text.lower())
    return sum(1 for w in words if w in CARD_WORDS)


def read_anywhere(card_bgr):
    """Fallback when the fixed boxes miss: OCR the whole card, work out which way
    up it is from ordinary card words, then look for a Pokémon name and a
    collector number anywhere in the text."""
    from . import names
    reads = []
    for flipped in (False, True):
        img = cv2.rotate(card_bgr, cv2.ROTATE_180) if flipped else card_bgr
        text = _tesseract(_prep(img, 1.0, "otsu"), psm=11)
        reads.append((_card_word_score(text), flipped, img, text))
    reads.sort(key=lambda r: -r[0])
    words, flipped, img, text = reads[0]
    name, score = names.find_in_text(text)
    number, total = parse_number(text)
    if not name:  # second chance on the right-way-up card with another threshold
        text2 = _tesseract(_prep(img, 1.0, "adaptive"), psm=11)
        name, score = names.find_in_text(text2)
        number, total = (number, total) if number else parse_number(text2)
        text = text + "\n" + text2
    source = "text" if name else None
    if not name:  # foil names can be unreadable; the Dex number under the art often isn't
        name = names.by_dex_number(text)
        source = "dex" if name else None
    return dict(name=name, number=number, set_total=total, text=text, score=score,
                flipped=flipped, card_words=words, name_source=source)


# --- Fixed-region reads for the multi-check scanner --------------------------------
class TesseractReader:
    """Reads the fixed card regions with the Tesseract CLI."""
    name = "tesseract"

    def read(self, crops):
        out = []
        for key, im in crops:
            if key == "name":
                out.append(_tesseract(_prep(im, 2.0), psm=7))
            elif key == "hp":
                out.append(_tesseract(_prep(im, 2.0), psm=7, whitelist="0123456789HP"))
            else:
                out.append(_tesseract(_prep(im, 3.0), psm=7,
                                      whitelist="0123456789/ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        return out


def _model_path(kind):
    """Path of a PaddleOCR model ('rec' or 'det') shipped in the rapidocr_onnxruntime package.

    Located with find_spec, not imported: the package's __init__ pulls in PyYAML and the
    rest of its pipeline, none of which we use."""
    import glob
    import importlib.util
    spec = importlib.util.find_spec("rapidocr_onnxruntime")
    if spec is None or not spec.origin:
        raise RuntimeError("rapidocr_onnxruntime not installed")
    models = os.path.join(os.path.dirname(spec.origin), "models")
    paths = sorted(glob.glob(os.path.join(models, f"*_{kind}_*.onnx")))
    if not paths:
        raise RuntimeError(f"no PaddleOCR {kind} model found")
    return paths[-1]


def _ort_session(path):
    import onnxruntime as ort
    opt = ort.SessionOptions()
    opt.enable_cpu_mem_arena = False
    opt.intra_op_num_threads = config.OCR_THREADS
    opt.log_severity_level = 3
    return ort.InferenceSession(path, sess_options=opt, providers=["CPUExecutionProvider"])


class TextLineFinder:
    """PaddleOCR's text detector (DB model, ~2.4 MB): finds text lines in a small strip.

    Used on the bottom of the card, where the collector number moves around between eras
    and a fixed box often cuts it. Same idea as Live Text: find the lines, then read each."""
    MEAN = np.array([0.485, 0.456, 0.406], "float32")
    STD = np.array([0.229, 0.224, 0.225], "float32")

    def __init__(self):
        self.sess = _ort_session(_model_path("det"))
        self.input = self.sess.get_inputs()[0].name

    def lines(self, img, max_side=640, thresh=0.3):
        """Crops of each text line in img, left to right."""
        h, w = img.shape[:2]
        k = min(1.0, max_side / max(h, w))
        nh, nw = max(32, int(round(h * k / 32)) * 32), max(32, int(round(w * k / 32)) * 32)
        x = cv2.resize(img, (nw, nh)).astype("float32")[:, :, ::-1] / 255.0
        x = ((x - self.MEAN) / self.STD).transpose(2, 0, 1)[None]
        prob = self.sess.run(None, {self.input: x})[0][0, 0]
        mask = cv2.dilate((prob > thresh).astype("uint8"), np.ones((3, 3), "uint8"))
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        sx, sy = w / nw, h / nh
        out = []
        for c in cnts:
            bx, by, bw, bh = cv2.boundingRect(c)
            if bw * bh < 12 or bh < 3:
                continue
            pad = 0.6 * bh  # DB maps shrink the text; grow the box back out
            x0, y0 = int(max(0, (bx - pad) * sx)), int(max(0, (by - pad) * sy))
            x1, y1 = int(min(w, (bx + bw + pad) * sx)), int(min(h, (by + bh + pad) * sy))
            if x1 - x0 > 4 and y1 - y0 > 4:
                out.append((x0, img[y0:y1, x0:x1]))
        return [im for _, im in sorted(out, key=lambda t: t[0])]


class PaddleReader:
    """PaddleOCR's text-line recogniser (PP-OCR rec model) on onnxruntime.

    Only the recogniser runs (no text detector): we already know where each field is,
    and the detector alone needs several hundred MB. ~95 MB resident, measured.
    The model file comes from the rapidocr_onnxruntime package; nothing else from it
    is used, so its version doesn't matter.
    """
    name = "paddle"
    HEIGHT = 48

    def __init__(self):
        self.sess = _ort_session(_model_path("rec"))
        meta = self.sess.get_modelmeta().custom_metadata_map
        self.chars = ["<blank>"] + meta["character"].splitlines() + [" "]
        self.input = self.sess.get_inputs()[0].name

    def _norm(self, im, width):
        h, w = im.shape[:2]
        nw = min(width, max(8, int(round(w * self.HEIGHT / max(h, 1)))))
        x = cv2.resize(im, (nw, self.HEIGHT)).astype("float32") / 127.5 - 1.0
        out = np.zeros((self.HEIGHT, width, 3), "float32")
        out[:, :nw] = x
        return out.transpose(2, 0, 1)

    def read(self, crops):
        ims = [im if im.ndim == 3 else cv2.cvtColor(im, cv2.COLOR_GRAY2BGR) for _, im in crops]
        if not ims:
            return []
        width = max(min(int(np.ceil(im.shape[1] * self.HEIGHT / max(im.shape[0], 1))), 640)
                    for im in ims)
        batch = np.stack([self._norm(im, width) for im in ims])
        probs = self.sess.run(None, {self.input: batch})[0]
        out = []
        for seq in probs.argmax(axis=2):
            text, prev = [], 0
            for i in seq:
                if i != prev and i != 0 and i < len(self.chars):
                    text.append(self.chars[i])
                prev = i
            out.append("".join(text))
        return out


_reader = None
_finder = False  # False = not tried yet, None = unavailable


def line_finder():
    """The text-line detector, created once (None if the model isn't installed)."""
    global _finder
    if _finder is False:
        try:
            _finder = TextLineFinder()
        except Exception as e:
            print(f"[ocr] text-line detector unavailable ({e})")
            _finder = None
    return _finder


def field_reader():
    """The best available reader (config.OCR_ENGINE), created once."""
    global _reader
    if _reader is None:
        if config.OCR_ENGINE in ("auto", "paddle"):
            try:
                _reader = PaddleReader()
            except Exception as e:  # not installed / no model: Tesseract it is
                if config.OCR_ENGINE == "paddle":
                    raise
                print(f"[ocr] PaddleOCR unavailable ({e}); using Tesseract")
        if _reader is None and available():
            _reader = TesseractReader()
    return _reader


def _crops(card_bgr):
    return [(k, cardmod.crop(card_bgr, b)) for k, b in config.FIELD_BOXES.items()]


_KEY = lambda t: re.sub(r"[^a-z]", "", (t or "").lower())  # noqa: E731


GOOD_READ = 7  # a 4+ letter name plus an HP value: clearly the right way up


def _read_quality(texts):
    return len(_KEY(texts["name"])) + 3 * bool(re.search(r"\d{2,3}", texts["hp"]))


def _number_from_lines(card_bgr, reader):
    """Find the text lines along the bottom of the card and read the collector number."""
    finder = line_finder()
    if finder is None:
        return None, None
    lines = finder.lines(cardmod.crop(card_bgr, config.NUMBER_STRIP))
    if not lines:
        return None, None
    texts = reader.read([("line", im) for im in lines[:8]])
    for t in texts + [" ".join(texts)]:
        number, total = parse_number(t)
        if number:
            return number, total
    return None, None


# Printed labels that sit where a Pokémon's name would be on Trainer and Energy cards.
LABEL_WORDS = ("TRAINER", "SUPPORTER", "ITEM", "STADIUM", "TOOL", "POKEMON TOOL", "ENERGY",
               "BASIC ENERGY", "SPECIAL ENERGY", "TECHNICAL MACHINE", "ACE SPEC")
NAME_STRIP = (0.0, 0.0, 1.0, 0.3)  # top of the card: banner, label and name rows
_NOT_NAME = re.compile(r"evolves|evolution|put .* on|\bfrom\b|\bHP\b", re.I)


def is_label(text):
    """True for 'Trainer', 'SUPPORTER', 'Pokemon Tool'... (a type label, not a name)."""
    k = re.sub(r"[^A-Z ]", "", text.upper().replace("É", "E")).strip()
    return k in LABEL_WORDS


def read_name_lines(card_bgr, reader=None, max_lines=6):
    """Fallback name candidates: every text line in the top strip of the card.

    Trainer, Supporter, Item and Energy cards print a type label where a Pokémon's
    name goes, and the name sits on its own row under it (WOTC: under the TRAINER
    banner; modern: under 'Trainer ... Supporter'). The fixed name box then reads
    the label. Finding the lines instead works for every layout."""
    reader = reader or field_reader()
    finder = line_finder()
    if finder is None or not isinstance(reader, PaddleReader):
        return []
    lines = finder.lines(cardmod.crop(card_bgr, NAME_STRIP))
    if not lines:
        return []
    out = []
    for t in reader.read([("line", im) for im in lines[:max_lines]]):
        if _NOT_NAME.search(t):
            continue
        name = re.sub(r"\s*Stadium Card\s*$", "", clean_name(t), flags=re.I)
        if len(_KEY(name)) >= 3 and not is_label(name) and name not in out:
            out.append(name)
    return out


def read_fields(card_bgr, reader=None, full_text=True):
    """Read the fixed regions, trying both ways up and keeping the better read.

    Returns (fields, upright_card) where fields has name, hp, number, total, dex, text.
    `text` is a whole-card Tesseract pass (attack names, Dex number); skip it with
    full_text=False to save ~1 s on the Pi."""
    reader = reader or field_reader()
    if reader is None:
        return None, card_bgr
    # The whole-card pass is the slowest step (~half the scan). Tesseract is its own
    # process, so start it now on the upright card and let it run on another core
    # while the fixed regions are read; only redo it if the card turns out upside down.
    pending = _start_full_text(card_bgr) if full_text else None
    best = None
    for flipped in (False, True):  # upright first; only flip when that read looks weak
        img = cv2.rotate(card_bgr, cv2.ROTATE_180) if flipped else card_bgr
        texts = dict(zip(config.FIELD_BOXES, reader.read(_crops(img))))
        quality = _read_quality(texts)
        if best is None or quality > best[0]:
            best = (quality, flipped, img, texts)
        if quality >= GOOD_READ:
            break
    _, flipped, img, t = best
    hp = re.findall(r"(\d{2,3})", t["hp"].replace("O", "0"))
    number, total = parse_number(t["numL"] + " " + t["numR"])
    if not number and isinstance(reader, PaddleReader):
        number, total = _number_from_lines(img, reader)
    text = ""
    if full_text and available():
        if flipped:
            if pending is not None:
                pending.kill()
            pending = _start_full_text(img)
        text = _finish(pending)
        if not number:
            number, total = parse_number(text)
    dex = None
    m = re.search(r"N[O0o]\s*[.,:]?\s*([0-9OoIl]{3,4})", text)
    if m:
        dex = int(m.group(1).translate(str.maketrans("OoIl", "0011")))
    name = re.sub(r"\s*\d+\s*(HP)?\s*$", "", clean_name(t["name"])).strip()
    return dict(name=name, raw_name=t["name"], hp=hp[-1] if hp else None, number=number,
                total=total, dex=dex, text=text, flipped=flipped, raw=t), img
