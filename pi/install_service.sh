#!/usr/bin/env bash
# Make the Pi boot straight into the Pokedex UI instead of the desktop.
#   sudo bash ~/Pokedex/pi/install_service.sh
# Undo (get the desktop back):
#   sudo systemctl disable --now pokedex && sudo systemctl set-default graphical.target && sudo reboot
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 1; }

HERE=$(cd "$(dirname "$0")" && pwd)
apt-get install -y python3-pygame python3-evdev >/dev/null

install -m 644 "$HERE/pokedex.service" /etc/systemd/system/pokedex.service
systemctl daemon-reload
systemctl enable pokedex.service

# No desktop: frees ~100 MB of RAM and lets the UI own the HDMI screen
systemctl set-default multi-user.target
systemctl disable lightdm.service 2>/dev/null || true

echo "Installed. Reboot to start the Pokedex UI:  sudo reboot"
echo "Logs: journalctl -u pokedex -f"
