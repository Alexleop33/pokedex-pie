#!/bin/sh
# Replace the Raspberry Pi boot splash with pi/splash (custom Plymouth theme).
# Usage: sudo sh pi/install_splash.sh     (re-run after changing pi/splash/splash.png)
set -e
cd "$(dirname "$0")"
T=/usr/share/plymouth/themes/pokedex
mkdir -p "$T"
rm -f "$T"/*.png; cp splash/pokedex.plymouth splash/pokedex.script splash/*.png "$T/"
# keep one backup of the original boot files
[ -f /boot/firmware/cmdline.txt.orig ] || cp /boot/firmware/cmdline.txt /boot/firmware/cmdline.txt.orig
[ -f /boot/firmware/config.txt.orig ] || cp /boot/firmware/config.txt /boot/firmware/config.txt.orig
# hide the rainbow square and the boot messages / Raspberry logos / blinking cursor
grep -q '^disable_splash=1' /boot/firmware/config.txt || echo 'disable_splash=1' >> /boot/firmware/config.txt
for opt in quiet splash logo.nologo vt.global_cursor_default=0 loglevel=3; do
  grep -qw "$opt" /boot/firmware/cmdline.txt || sed -i "1s/\$/ $opt/" /boot/firmware/cmdline.txt
done
plymouth-set-default-theme pokedex
# Rebuild the boot image for every installed kernel (the Zero 2 W boots the v8 one).
# Takes a few minutes on a Zero.
update-initramfs -u -k all
echo "Splash installed. Reboot to see it."
