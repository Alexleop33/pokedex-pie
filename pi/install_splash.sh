#!/bin/sh
# Replace the Raspberry Pi boot splash with pi/splash (custom Plymouth theme).
# Usage: sudo sh pi/install_splash.sh     (re-run after changing pi/splash/splash.png)
set -e
cd "$(dirname "$0")"
T=/usr/share/plymouth/themes/pokedex
mkdir -p "$T"
cp splash/pokedex.plymouth splash/pokedex.script splash/splash.png splash/dot.png "$T/"
# keep one backup of the original boot files
[ -f /boot/firmware/cmdline.txt.orig ] || cp /boot/firmware/cmdline.txt /boot/firmware/cmdline.txt.orig
[ -f /boot/firmware/config.txt.orig ] || cp /boot/firmware/config.txt /boot/firmware/config.txt.orig
# hide the rainbow square and the boot messages / Raspberry logos / blinking cursor
grep -q '^disable_splash=1' /boot/firmware/config.txt || echo 'disable_splash=1' >> /boot/firmware/config.txt
for opt in quiet splash logo.nologo vt.global_cursor_default=0 loglevel=3; do
  grep -qw "$opt" /boot/firmware/cmdline.txt || sed -i "1s/\$/ $opt/" /boot/firmware/cmdline.txt
done
plymouth-set-default-theme -R pokedex   # rebuilds the initramfs (a few minutes on a Zero)
echo "Splash installed. Reboot to see it."
