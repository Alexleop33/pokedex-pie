"""Time screen switches and draws off-screen (no display needed).

    SDL_VIDEODRIVER=dummy python tools/profile_switch.py
"""
import os
import sys
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pokedex import gui  # noqa: E402

gui.IS_PI = False  # don't grab the real touchscreen
app = gui.App()
app.state = "home"


def timed(label, fn):
    t = time.perf_counter()
    fn()
    return label, (time.perf_counter() - t) * 1000


for target in ["search", "home", "binder", "home", "collection", "search", "home"]:
    rows = []
    if target == "binder":
        rows.append(timed("goto", app.open_binder))
    elif target == "search":
        rows.append(timed("goto", app.open_search))
    else:
        rows.append(timed("goto", lambda: app.goto(target)))
    bs = []
    rows.append(timed("buttons()", lambda: bs.extend(app.buttons())))
    for i in range(3):
        rows.append(timed(f"draw#{i + 1}", lambda: app.draw(bs)))
    print(f"{target:11s}", "  ".join(f"{k} {v:6.1f}ms" for k, v in rows))
