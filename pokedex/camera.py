"""Camera backends: Pi Camera Module 3, a PC webcam, or a still image file.

open_camera() returns None when nothing is available, so the UI can say
"camera not connected" instead of crashing (the CM3 hasn't arrived yet).
"""
import cv2

from . import config


class PiCamera:
    """Small, fast stream for the live preview; full-res still only on CAPTURE."""
    PREVIEW_SIZE = (800, 450)   # 16:9 like the sensor, about the screen's size

    def __init__(self):
        from picamera2 import Picamera2
        from libcamera import controls
        self.controls = controls
        self.cam = Picamera2()
        # picamera2 "RGB888" is BGR byte order, which is what OpenCV wants
        # Cap exposure at 1/40 s so a hand-held card doesn't smear; gain makes up the light.
        fast = {"FrameDurationLimits": (10000, 25000)}
        self.preview_cfg = self.cam.create_preview_configuration(
            main={"size": self.PREVIEW_SIZE, "format": "RGB888"}, buffer_count=3, controls=fast)
        self.still_cfg = self.cam.create_still_configuration(
            main={"size": config.CAPTURE_SIZE, "format": "RGB888"}, buffer_count=1,
            controls=fast)
        self.cam.configure(self.preview_cfg)
        self.cam.start()
        self._continuous_af()

    def _continuous_af(self):
        try:  # CM3 has autofocus; cards are close, so keep refocusing
            self.cam.set_controls({"AfMode": self.controls.AfModeEnum.Continuous})
        except Exception:
            pass

    def preview(self):
        return self.cam.capture_array("main")

    def frame(self):
        """Focus once, then grab a full-resolution still for OCR."""
        try:
            self.cam.autofocus_cycle()
        except Exception:
            pass
        img = self.cam.switch_mode_and_capture_array(self.still_cfg, "main")
        self._continuous_af()  # the switch back to preview resets the AF mode
        return img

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
