"""Find the card in a camera frame and flatten it to a fixed-size image."""
import cv2
import numpy as np

from . import config


def _order_corners(pts):
    """Return corners as top-left, top-right, bottom-right, bottom-left."""
    pts = pts.reshape(4, 2).astype("float32")
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array([pts[s.argmin()], pts[d.argmin()], pts[s.argmax()], pts[d.argmax()]],
                    dtype="float32")


def find_card(frame_bgr, min_area_frac=0.08):
    """Return the 4 corner points of the largest card-like quad, or None."""
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(gray, 40, 120)
    edges = cv2.dilate(edges, None, iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    min_area = min_area_frac * frame_bgr.shape[0] * frame_bgr.shape[1]
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
        if cv2.contourArea(c) < min_area:
            break
        approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(approx) == 4:
            return _order_corners(approx)
    return None


def warp_card(frame_bgr, corners):
    """Perspective-correct the card to CARD_W x CARD_H, portrait."""
    tl, tr, br, bl = corners
    w = np.linalg.norm(tr - tl)
    h = np.linalg.norm(bl - tl)
    if w > h:  # card is lying sideways: rotate corner order so it ends up portrait
        corners = np.array([bl, tl, tr, br], dtype="float32")
    dst = np.array([[0, 0], [config.CARD_W - 1, 0],
                    [config.CARD_W - 1, config.CARD_H - 1], [0, config.CARD_H - 1]],
                   dtype="float32")
    m = cv2.getPerspectiveTransform(corners, dst)
    return cv2.warpPerspective(frame_bgr, m, (config.CARD_W, config.CARD_H))


def crop(card_bgr, box):
    x0, y0, x1, y1 = box
    h, w = card_bgr.shape[:2]
    return card_bgr[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]


def extract(frame_bgr):
    """Frame -> flattened card image, or None if no card is visible."""
    corners = find_card(frame_bgr)
    return None if corners is None else warp_card(frame_bgr, corners)
