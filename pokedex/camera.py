"""Camera backends: Pi Camera Module 3, a PC webcam, or a still image file.

open_camera() returns None when nothing is available, so the UI can say
"camera not connected" instead of crashing (the CM3 hasn't arrived yet).
"""
import cv2
import numpy as np

from . import config


class ColorFix:
    """Software white balance: removes the green (or any) colour cast from frames.

    Uses "grey world": a typical scene averages out to grey, so each channel is
    scaled until the three channel means match. The gains are measured on a
    thumbnail and smoothed over frames, so it is cheap and doesn't flicker.
    Applied with per-channel lookup tables, which is fast on the Pi Zero.
    """
    def __init__(self, strength=None, smooth=0.25):
        self.strength = config.COLOR_FIX_STRENGTH if strength is None else strength
        self.smooth = smooth
        self.gains = None  # B, G, R multipliers

    def measure(self, frame_bgr):
        small = frame_bgr[::8, ::8].reshape(-1, 3).astype(np.float32)
        # ignore blown highlights and near-black pixels: they carry no colour info
        lum = small.mean(axis=1)
        keep = small[(lum > 20) & (lum < 235)]
        if len(keep) < 50:
            return None
        means = keep.mean(axis=0)
        target = means.mean()
        g = target / np.maximum(means, 1.0)
        g = 1.0 + (g - 1.0) * self.strength          # partial correction keeps real colours
        return np.clip(g, 0.6, 1.8)

    def __call__(self, frame_bgr, update=True):
        if frame_bgr is None or self.strength <= 0:
            return frame_bgr
        if update or self.gains is None:
            g = self.measure(frame_bgr)
            if g is not None:
                self.gains = g if self.gains is None else                     self.gains + (g - self.gains) * self.smooth
        if self.gains is None:
            return frame_bgr
        x = np.arange(256, dtype=np.float32)
        out = np.empty_like(frame_bgr)
        for c in range(3):
            lut = np.clip(x * self.gains[c], 0, 255).astype(np.uint8)
            out[..., c] = cv2.LUT(frame_bgr[..., c], lut)
        return out


def correct_colors(frame_bgr, fixer=None):
    """Return a colour-corrected copy of a BGR frame (one-off, no smoothing)."""
    return (fixer or ColorFix(smooth=1.0))(frame_bgr)


class CameraStalled(RuntimeError):
    """The camera stopped delivering frames."""


def preload():
    """Import the (slow to load) camera libraries ahead of time, e.g. during the intro,
    so the scan screen opens quickly."""
    try:
        import picamera2  # noqa: F401
        import libcamera  # noqa: F401
    except Exception:
        pass


class PiCamera:
    """Small, fast stream for the live preview; full-res still only on CAPTURE."""
    PREVIEW_SIZE = (800, 450)   # 16:9 like the sensor, about the screen's size

    def __init__(self):
        from picamera2 import Picamera2
        from libcamera import controls, Transform
        self.controls = controls
        # The camera sits upside down in the case: flip both ways = rotate 180 degrees.
        flip = Transform(hflip=1, vflip=1) if config.CAMERA_ROTATE_180 else Transform()
        self.cam = Picamera2()
        # picamera2 "RGB888" is BGR byte order, which is what OpenCV wants
        # Cap exposure at 1/40 s so a hand-held card doesn't smear; gain makes up the light.
        fast = {"FrameDurationLimits": (10000, 25000)}
        # The preview only needs ~25 fps (the UI draws ~12). Pinning the sensor there
        # instead of letting it free-run cuts CPU/ISP load and current draw, which
        # matters on a Pi Zero sharing its supply with the screen.
        calm = {"FrameDurationLimits": (config.PREVIEW_FRAME_US, config.PREVIEW_FRAME_US)}
        self.preview_cfg = self.cam.create_preview_configuration(
            main={"size": self.PREVIEW_SIZE, "format": "RGB888"}, buffer_count=2, controls=calm,
            transform=flip)
        self.still_cfg = self.cam.create_still_configuration(
            main={"size": config.CAPTURE_SIZE, "format": "RGB888"}, buffer_count=1,
            controls=fast, transform=flip)
        self.cam.configure(self.preview_cfg)
        self.cam.start()
        self._continuous_af()
        self._auto_white_balance()
        self.color_fix = ColorFix()

    def _auto_white_balance(self):
        """Make sure the camera's own auto white balance is on before we touch up."""
        try:
            self.cam.set_controls({"AwbEnable": True,
                                   "AwbMode": self.controls.AwbModeEnum.Auto})
        except Exception:
            pass

    def _continuous_af(self):
        try:  # CM3 has autofocus; cards are close, so keep refocusing
            self.cam.set_controls({"AfMode": self.controls.AfModeEnum.Continuous})
        except Exception:
            pass

    def preview(self, timeout=2.0):
        """Latest preview frame. Raises CameraStalled if the camera stops sending
        frames (loose ribbon, brownout) instead of freezing the whole UI."""
        job = self.cam.capture_array("main", wait=False)
        try:
            img = self.cam.wait(job, timeout=timeout)
        except Exception as e:
            raise CameraStalled(str(e) or "no frame from the camera") from e
        return self.color_fix(img)

    def frame(self):
        """Focus once, then grab a full-resolution still for OCR."""
        try:
            self.cam.autofocus_cycle()
        except Exception:
            pass
        img = self.cam.switch_mode_and_capture_array(self.still_cfg, "main")
        self._continuous_af()  # the switch back to preview resets the AF mode
        self._auto_white_balance()
        return self.color_fix(img, update=False)  # same gains as the preview you saw

    def close(self):
        self.cam.stop()
        self.cam.close()


class Webcam:
    def __init__(self, index=0):
        self.cap = cv2.VideoCapture(index, cv2.CAP_DSHOW) if hasattr(cv2, "CAP_DSHOW") \
            else cv2.VideoCapture(index)
        if not self.cap.isOpened():
            raise RuntimeError("no webcam")
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        ok, _ = self.cap.read()
        if not ok:
            self.cap.release()
            raise RuntimeError("webcam gave no frame")

    def frame(self):
        ok, img = self.cap.read()
        return img if ok else None

    preview = frame

    def close(self):
        self.cap.release()


class FileCamera:
    """Returns the same image every time. For testing the pipeline off-device."""
    def __init__(self, path):
        self.img = cv2.imread(str(path))
        if self.img is None:
            raise FileNotFoundError(path)

    def frame(self):
        return self.img.copy()

    preview = frame

    def close(self):
        pass


def open_camera(test_image=None, allow_webcam=True):
    """Best available camera, or None."""
    if test_image:
        return FileCamera(test_image)
    try:
        return PiCamera()
    except Exception as e:
        print(f"[camera] Pi camera unavailable: {e}")
    if allow_webcam:
        try:
            return Webcam()
        except Exception as e:
            print(f"[camera] webcam unavailable: {e}")
    return None
