"""ST7796 SPI screens (plain on CE0, touch on CE1) with a no-hardware fallback.

Both screens share SPI0; spidev picks the chip select per device.
If the screen, spidev or gpiozero is missing, NullDisplay saves frames to
data/screen_<name>.png instead, so the rest of the app keeps running.
"""
import time

import numpy as np
from PIL import Image

from . import config

# MADCTL values: MX=0x40, MY=0x80, MV=0x20, BGR=0x08. Flip these if the image
# shows up mirrored/rotated on the real panel.
MADCTL_LANDSCAPE = 0x28   # 480x320
MADCTL_PORTRAIT = 0x48    # 320x480

INIT = [  # (cmd, data, delay_ms) - standard ST7796S bring-up
    (0x01, b"", 120),                 # software reset
    (0x11, b"", 120),                 # sleep out
    (0xF0, b"\xC3", 0),               # enable extension command set 1
    (0xF0, b"\x96", 0),               # enable extension command set 2
    (0x3A, b"\x55", 0),               # 16 bit/pixel RGB565
    (0xB4, b"\x01", 0),               # 1-dot inversion
    (0xB7, b"\xC6", 0),
    (0xE8, b"\x40\x8A\x00\x00\x29\x19\xA5\x33", 0),
    (0xC1, b"\x06", 0),
    (0xC2, b"\xA7", 0),
    (0xC5, b"\x18", 0),
    (0xE0, b"\xF0\x09\x0B\x06\x04\x15\x2F\x54\x42\x3C\x17\x14\x18\x1B", 0),
    (0xE1, b"\xE0\x09\x0B\x06\x04\x03\x2B\x43\x42\x3B\x16\x14\x17\x1B", 0),
    (0xF0, b"\x3C", 0),               # disable extension command sets
    (0xF0, b"\x69", 0),
    (0x29, b"", 20),                  # display on
]


def to_rgb565(img):
    a = np.asarray(img.convert("RGB"), dtype=np.uint16)
    v = ((a[..., 0] & 0xF8) << 8) | ((a[..., 1] & 0xFC) << 3) | (a[..., 2] >> 3)
    return v.astype(">u2").tobytes()  # big-endian, as the panel expects


class ST7796:
    def __init__(self, name, spi_device, dc, rst, bl, width, height, invert=False):
        import spidev
        from gpiozero import DigitalOutputDevice, PWMOutputDevice
        self.name, self.width, self.height = name, width, height
        self.spi = spidev.SpiDev()
        self.spi.open(0, spi_device)
        self.spi.max_speed_hz = config.SPI_HZ
        self.spi.mode = 0
        self.dc = DigitalOutputDevice(dc)
        self.rst = DigitalOutputDevice(rst, initial_value=True)
        self.bl = PWMOutputDevice(bl, initial_value=1.0, frequency=1000)
        self._reset()
        for cmd, data, delay in INIT:
            self._cmd(cmd, data)
            if delay:
                time.sleep(delay / 1000)
        self._cmd(0x36, bytes([MADCTL_LANDSCAPE if width > height else MADCTL_PORTRAIT]))
        self._cmd(0x21 if invert else 0x20)  # IPS panels usually need invert=True

    def _reset(self):
        self.rst.off(); time.sleep(0.02)
        self.rst.on(); time.sleep(0.15)

    def _cmd(self, cmd, data=b""):
        self.dc.off()
        self.spi.writebytes([cmd])
        if data:
            self.dc.on()
            self.spi.writebytes2(data)

    def show(self, img):
        if img.size != (self.width, self.height):
            img = img.resize((self.width, self.height))
        w, h = self.width - 1, self.height - 1
        self._cmd(0x2A, bytes([0, 0, w >> 8, w & 0xFF]))
        self._cmd(0x2B, bytes([0, 0, h >> 8, h & 0xFF]))
        self._cmd(0x2C, to_rgb565(img))

    def backlight(self, level):
        self.bl.value = max(0.0, min(1.0, level))


class NullDisplay:
    def __init__(self, name, width, height, **_):
        self.name, self.width, self.height = name, width, height

    def show(self, img):
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        img.save(config.DATA_DIR / f"screen_{self.name}.png")

    def backlight(self, level):
        pass


def open_display(name, pins, invert=False):
    try:
        return ST7796(name, invert=invert, **pins)
    except Exception as e:
        print(f"[display] {name} screen unavailable ({e}); writing PNGs instead")
        return NullDisplay(name, pins["width"], pins["height"])
