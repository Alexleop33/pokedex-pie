# Pokédex

A handheld, 3D-printed Pokédex. It runs on a Raspberry Pi Zero 2 W, scans
Pokémon TCG cards with Camera Module 3, and shows them on a 5" 800×480 HDMI
touchscreen. It announces new cards through a speaker and keeps your
collection on the device. It runs standalone, with no PC needed.

## How a scan works

1. **Find the card.** OpenCV finds the card outline and flattens it to 630×880 (`pokedex/card.py`).
2. **Read the text with OCR.** Tesseract reads the name strip and the collector number, such as `025/165` (`pokedex/ocr.py`).
3. **Look it up.** The app searches [TCGdex](https://tcgdex.dev), which is free and needs no API key, by name, then by number and set size. When there are several candidates, it ranks them by name similarity and image hash (`pokedex/api.py`, `pokedex/identify.py`).
4. **Fall back to image hashes.** If OCR fails, the app compares 256-bit pHash and dHash values against cards it has seen or indexed before (`pokedex/hashmatch.py`).
5. **Save and announce.** The card goes into SQLite with prices from TCGplayer (USD) and Cardmarket (EUR), cached with a timestamp. The speaker reads the card out through espeak-ng.

## The UI (`pokedex/gui.py`)

The UI is a full-screen pygame app at 800×480 with four screens:

- **Home** shows how many cards you have and what they're worth.
- **Scan** shows the camera preview. Tap CAPTURE to scan a card.
- **Card** shows the card art, set, number and price. Use +1 and −1 to change how many you own, or DELETE to remove it.
- **Collection** is a list of your cards. Drag to scroll, and tap a card to open it.

On the Pi it runs from systemd straight onto the HDMI screen (KMS/DRM, no
desktop). Touch input comes from the USB touchscreen through evdev
(`pokedex/touch.py`).

## Develop on the PC (Windows)

```powershell
cd Pokedex
python -m venv .venv
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pokedex.gui
```

- The UI opens in an 800×480 window, the same size as the Pi's screen. The mouse acts as your finger.
- Scanning uses a webcam if you have one. Otherwise, **LOAD IMAGE** scans a card photo from disk.
- For OCR, install Tesseract with `winget install UB-Mannheim.TesseractOCR`. The app finds it on its own.
- In VS Code, press **F5** and pick "Pokédex UI" to run it. Use **Terminal → Run Task → Deploy to Pi** to send your committed work to the Pi.
- To deploy from PowerShell instead, run `.\scripts\deploy.ps1`. It pushes to GitHub, pulls on the Pi, and restarts the UI.

## Pi setup (one time)

```bash
git clone https://github.com/Alexleop33/pokedex-pie.git ~/Pokedex
sudo bash ~/Pokedex/pi/setup_pi.sh        # packages + Python venv
sudo bash ~/Pokedex/pi/install_service.sh # boot straight into the UI
sudo reboot
```

- To see the logs, run `journalctl -u pokedex -f`.
- To get the desktop back, run `sudo systemctl disable --now pokedex && sudo systemctl set-default graphical.target && sudo reboot`.

## Command line

```bash
cd ~/Pokedex && source .venv/bin/activate
python -m pokedex.app scan --image card.jpg   # one scan from a photo
python -m pokedex.app list                    # your collection
python -m pokedex.app edit 3 --qty 2 --condition LP --notes "binder p3"
python -m pokedex.app delete 3
python -m pokedex.app index-set sv03.5        # pre-hash a set for the fallback
python3 pi/main.py                            # hardware health check
```

## Tests

```bash
python -m pytest tests
```
