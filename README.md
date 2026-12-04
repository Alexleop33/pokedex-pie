# PokÃ©dex

A handheld, 3D-printed PokÃ©dex. It runs on a Raspberry Pi Zero 2 W, scans
PokÃ©mon TCG cards with Camera Module 3, shows the card info on two ST7796
screens, announces new cards through a speaker, and keeps your collection on
the device. It runs standalone, with no PC needed.

## How a scan works

1. **Find the card.** OpenCV finds the card outline and flattens it to 630Ã—880 (`pokedex/card.py`).
2. **Read the text with OCR.** Tesseract reads the name strip and the collector number, such as `025/165` (`pokedex/ocr.py`).
3. **Look it up.** The app searches [TCGdex](https://tcgdex.dev), which is free and needs no API key, by name, then by number and set size. When there are several candidates, it ranks them by name similarity and image hash (`pokedex/api.py`, `pokedex/identify.py`).
4. **Fall back to image hashes.** If OCR fails, the app compares 256-bit pHash and dHash values against cards it has seen or indexed before (`pokedex/hashmatch.py`).
5. **Save and announce.** The card goes into SQLite with prices from TCGplayer (USD) and Cardmarket (EUR), cached with a timestamp. The speaker reads the card out through espeak-ng.

## Pi setup (one time)

```bash
git clone https://github.com/Alexleop33/pokedex-pie.git ~/Pokedex
sudo bash ~/Pokedex/pi/setup_pi.sh   # turns on SPI/I2C/I2S, installs packages
sudo reboot
```

## Use

```bash
cd ~/Pokedex && source .venv/bin/activate
python -m pokedex.app scan                    # live scanning
python -m pokedex.app scan --image card.jpg   # test with a photo
python -m pokedex.app list                    # your collection
python -m pokedex.app edit 3 --qty 2 --condition LP --notes "binder p3"
python -m pokedex.app delete 3
python -m pokedex.app index-set sv03.5        # pre-hash a set for the fallback
python3 pi/main.py                            # hardware health check
```

When a screen is missing, the app writes `data/screen_plain.png` and
`data/screen_touch.png` instead, so you can develop before the hardware arrives.

## Pin map (BCM)

| Part | Pins |
|---|---|
| Plain screen (480Ã—320) | CS CE0/GPIO8, DC 25, RST 24, BL 12 |
| Touch screen (320Ã—480) | CS CE1/GPIO7, DC 23, RST 27, BL 13 |
| FT6336U touch | IÂ²C SDA 2 / SCL 3, INT 17, RST 4 |
| MCP23017 buttons/LEDs | IÂ²C 0x20, INTA 22 |
| MAX98357A amp | BCLK 18, LRC 19, DIN 21 |

## Tests

```bash
pip install opencv-python-headless numpy pillow requests imagehash pytest
python -m pytest tests
```
