"""USB HID touchscreen (QDtech MPI5001) -> pygame mouse events, via python-evdev.

Used on the Pi, where SDL runs on KMS/DRM without a desktop. On a PC the mouse
already produces the same events, so this module is not needed there.
"""
import threading

import pygame

TOUCH_NAMES = ("MPI5001", "Touchscreen", "touch")


def find_device():
    try:
        import evdev
    except ImportError:
        return None
    for path in evdev.list_devices():
        dev = evdev.InputDevice(path)
        if any(n.lower() in dev.name.lower() for n in TOUCH_NAMES):
            return dev
    return None


class TouchReader(threading.Thread):
    """Posts MOUSEBUTTONDOWN / MOUSEMOTION / MOUSEBUTTONUP scaled to the window."""

    def __init__(self, dev, width, height):
        super().__init__(daemon=True)
        from evdev import ecodes
        self.e = ecodes
        self.dev, self.w, self.h = dev, width, height
        absinfo = dict(dev.capabilities(absinfo=True).get(ecodes.EV_ABS, []))
        self.max_x = (absinfo.get(ecodes.ABS_X) or absinfo.get(ecodes.ABS_MT_POSITION_X)).max
        self.max_y = (absinfo.get(ecodes.ABS_Y) or absinfo.get(ecodes.ABS_MT_POSITION_Y)).max
        self.x = self.y = 0
        self.down = False

    def _pos(self):
        return (int(self.x * self.w / max(self.max_x, 1)),
                int(self.y * self.h / max(self.max_y, 1)))

    def run(self):
        e = self.e
        pending_down = pending_up = moved = False
        for ev in self.dev.read_loop():
            if ev.type == e.EV_ABS:
                if ev.code in (e.ABS_X, e.ABS_MT_POSITION_X):
                    self.x, moved = ev.value, True
                elif ev.code in (e.ABS_Y, e.ABS_MT_POSITION_Y):
                    self.y, moved = ev.value, True
            elif ev.type == e.EV_KEY and ev.code == e.BTN_TOUCH:
                pending_down, pending_up = ev.value == 1, ev.value == 0
            elif ev.type == e.EV_SYN:  # end of one report: emit what changed
                pos = self._pos()
                if pending_down and not self.down:
                    self.down = True
                    pygame.event.post(pygame.event.Event(
                        pygame.MOUSEBUTTONDOWN, pos=pos, button=1, touch=True))
                elif moved and self.down:
                    pygame.event.post(pygame.event.Event(
                        pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(1, 0, 0), touch=True))
                if pending_up and self.down:
                    self.down = False
                    pygame.event.post(pygame.event.Event(
                        pygame.MOUSEBUTTONUP, pos=pos, button=1, touch=True))
                pending_down = pending_up = moved = False


def start(width, height):
    dev = find_device()
    if dev is None:
        print("[touch] no touchscreen found")
        return None
    print(f"[touch] using {dev.path} {dev.name}")
    t = TouchReader(dev, width, height)
    t.start()
    return t
