#!/usr/bin/env bash
# One-time Pi setup for the Pokedex. Run on the Pi with:
#   sudo bash ~/Pokedex/pi/setup_pi.sh
# Safe to run more than once.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

USER_HOME=$(getent passwd "${SUDO_USER:-alex}" | cut -d: -f6)
REPO="$USER_HOME/Pokedex"
CFG=/boot/firmware/config.txt

echo "== 1/3 Hardware interfaces (config.txt) =="
cp -n "$CFG" "$CFG.pre-pokedex.bak" || true   # keep the original once

add_line() {  # append under [all] if not already present
  grep -qxF "$1" "$CFG" || echo "$1" >> "$CFG"
}
# The file ends in an [all] section, so appended lines apply to every Pi model.
grep -q '^\[all\]' "$CFG" || echo '[all]' >> "$CFG"
add_line 'dtparam=spi=on'        # both ST7796 screens (SPI0 CE0 + CE1)
add_line 'dtparam=i2c_arm=on'    # FT6336U touch controller
add_line 'dtparam=i2s=on'        # digital audio bus for the amp
add_line 'dtoverlay=max98357a'   # MAX98357A speaker amp (BCLK 18, LRC 19, DIN 21)

echo "== 2/3 System packages =="
apt-get update
apt-get install -y \
  tesseract-ocr \
  python3-opencv python3-numpy python3-pil python3-requests \
  python3-spidev python3-smbus2 python3-gpiozero python3-lgpio \
  python3-scipy python3-pywt \
  python3-venv espeak-ng alsa-utils

echo "== 3/3 Python venv (uses system packages + imagehash) =="
sudo -u "${SUDO_USER:-alex}" python3 -m venv --system-site-packages "$REPO/.venv"
sudo -u "${SUDO_USER:-alex}" "$REPO/.venv/bin/pip" install --quiet imagehash rapidfuzz onnxruntime
# PaddleOCR's text recogniser model for the scanner (only the model file is used)
sudo -u "${SUDO_USER:-alex}" "$REPO/.venv/bin/pip" install --quiet --no-deps rapidocr_onnxruntime==1.2.3

usermod -aG spi,i2c,gpio,audio,video "${SUDO_USER:-alex}"

echo
echo "Done. Reboot to turn on SPI, I2C and the speaker:  sudo reboot"
