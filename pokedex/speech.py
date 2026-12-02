"""Announce through the MAX98357A (shows up as an ALSA card after setup_pi.sh)."""
import shutil
import subprocess
import threading

from . import config


def say(text, block=False):
    """Speak text with espeak-ng. Silently does nothing if it isn't installed."""
    if not shutil.which(config.TTS_CMD[0]):
        print(f"[speech] {text}")
        return
    def run():
        try:
            subprocess.run(config.TTS_CMD + [text], timeout=30,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass
    t = threading.Thread(target=run, daemon=True)
    t.start()
    if block:
        t.join()


def announce_card(card, price, is_new):
    name = card.get("name", "Unknown card")
    set_name = card.get("set", {}).get("name") or card.get("set_name") or ""
    parts = [f"New card! {name}" if is_new else name]
    if set_name:
        parts.append(f"from {set_name}")
    if price is not None:
        parts.append(f"worth about {price:.2f} dollars")
    say(". ".join(parts))
