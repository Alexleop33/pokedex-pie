"""Camera Module 3 via picamera2, with a file-based stand-in for testing on a PC."""
import cv2

from . import config


class PiCamera:
    def __init__(self):
        from picamera2 import Picamera2
        from libcamera import controls
        self.cam = Picamera2()
        cfg = self.cam.create_still_configuration(
            main={"size": config.CAPTURE_SIZE, "format": "RGB888"})
        self.cam.configure(cfg)
        self.cam.start()
        try:  # CM3 has autofocus; cards are close, so run continuous AF
            self.cam.set_controls({"AfMode": controls.AfModeEnum.Continuous})
        except Exception:
            pass

    def frame(self):
        # picamera2 "RGB888" is actually BGR byte order, which is what OpenCV wants
        return self.cam.capture_array("main")

    def close(self):
        self.cam.stop()


class FileCamera:
    """Returns the same image every time. For testing the pipeline off-device."""
    def __init__(self, path):
        self.img = cv2.imread(str(path))
        if self.img is None:
            raise FileNotFoundError(path)

    def frame(self):
        return self.img.copy()

    def close(self):
        pass


def open_camera(test_image=None):
    if test_image:
        return FileCamera(test_image)
    try:
        return PiCamera()
    except Exception as e:
        raise RuntimeError(f"camera not available: {e}") from e
