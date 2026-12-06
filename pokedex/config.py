"""All tunables and the pin map in one place (BCM numbering)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("POKEDEX_DATA", ROOT / "data"))
DB_PATH = DATA_DIR / "pokedex.sqlite3"
IMAGE_DIR = DATA_DIR / "scans"

# --- Card data + prices: TCGdex (free, no key) ----------------------------------
API_BASE = "https://api.tcgdex.net/v2/en"
API_TIMEOUT_S = 15
PRICE_MAX_AGE_S = 24 * 3600  # re-fetch prices older than this when online

# --- Camera / card geometry ---------------------------------------------------
CAPTURE_SIZE = (2304, 1296)   # Camera Module 3 binned mode, fast + sharp enough
CAMERA_ROTATE_180 = False      # True if the camera is mounted upside down (preview looked flipped with True on the test rig)
PREVIEW_FRAME_US = 40000       # camera sensor at 25 fps (lower = more power)
PREVIEW_FPS = 20               # screen redraws per second while scanning (was 12)
COLOR_FIX_STRENGTH = 0.8     # 0 = off, 1 = full grey-world white balance
AUTO_CAPTURE = True           # snap automatically once a card is held steady
AUTO_STEADY_FRAMES = 3        # tracker detections in a row with the card still (~4/s on a Pi)
AUTO_MOVE_PX = 12             # max corner movement (screen px) to count as still
CARD_W, CARD_H = 630, 880     # warped card size (63 x 88 mm ratio)

# Regions as fractions of the warped card: (x0, y0, x1, y1)
NAME_BOX = (0.06, 0.035, 0.72, 0.105)      # name, top left (skips HP on right)
NUMBER_BOXES = [
    (0.02, 0.925, 0.45, 0.985),            # Scarlet & Violet era: bottom left
    (0.55, 0.925, 0.98, 0.985),            # older sets: bottom right
]

# Fixed regions read on every card after the warp (multi-check scanner)
FIELD_BOXES = {
    "name": (0.04, 0.03, 0.75, 0.11),      # name bar (HP cut off on the right)
    "hp": (0.60, 0.03, 0.97, 0.11),        # "120 HP" + type symbol
    "numL": (0.02, 0.925, 0.45, 0.985),    # collector number, Scarlet & Violet and later
    "numR": (0.55, 0.925, 0.98, 0.985),    # collector number, older sets
}
# Bottom strip searched with the text-line detector when the number boxes miss.
NUMBER_STRIP = (0.0, 0.88, 1.0, 1.0)

# Corner model (DocCornerNet LEAN, MIT, from the scanic project): finds cards whose
# outline is broken up by glare. Kept only when it disagrees with the contour outline
# by more than CORNER_AGREE x the card diagonal.
CORNER_MODEL = True
CORNER_MODEL_PATH = Path(__file__).resolve().parent / "models" / "doccornernet_lean.ort"
CORNER_AGREE = 0.05
# DRAFT (off): when a scan is unsure, also try the outline the finder passed over.
TRY_ALL_OUTLINES = False

# --- Multi-check scanner ------------------------------------------------------
# Local index of every card (name, number, set total, HP, attacks, image hashes).
# Build it on the PC with:  python -m pokedex.app build-index   (see README)
INDEX_PATH = DATA_DIR / "card_index.json.gz"
OCR_ENGINE = "auto"       # "auto" = PaddleOCR (ONNX) if installed, else Tesseract
OCR_THREADS = 3           # onnxruntime threads: 3 of the Pi Zero 2 W's 4 cores (Tesseract runs on the 4th)
SURE_CONFIDENCE = 0.8     # accept without asking at or above this
ORB_MIN_INLIERS = 15      # picture check: matching points needed to call it certain
AUTO_SHARP_FRAC = 0.85    # auto-capture waits for a frame this close to the sharpest seen

# --- Hash fallback ------------------------------------------------------------
HASH_SIZE = 16          # 16x16 = 256-bit pHash and dHash (8x8 collides at ~20k cards)
HASH_MAX_DISTANCE = 90  # combined pHash+dHash bits; above this = "no match"
SEEN_SURE_DISTANCE = 40  # a card you scanned before this close: match instantly

# --- Pins (see project memory / README) ----------------------------------------
PLAIN = dict(spi_device=0, dc=25, rst=24, bl=12, width=480, height=320)
TOUCH = dict(spi_device=1, dc=23, rst=27, bl=13, width=320, height=480)
TOUCH_I2C_ADDR = 0x38
TOUCH_INT, TOUCH_RST = 17, 4
MCP23017_ADDR = 0x20
MCP_INTA = 22
SPI_HZ = 32_000_000

# --- Speech -------------------------------------------------------------------
TTS_CMD = ["espeak-ng", "-v", "en-us", "-s", "150"]
