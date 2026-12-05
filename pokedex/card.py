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


CARD_RATIO = 63 / 88  # short side / long side


def _quad_from_contour(c):
    """Best 4-corner fit of a contour, or None. Uses the convex hull so fingers
    holding the card and rounded corners don't break the outline."""
    hull = cv2.convexHull(c)
    peri = cv2.arcLength(hull, True)
    for eps in (0.02, 0.03, 0.045, 0.06):
        approx = cv2.approxPolyDP(hull, eps * peri, True)
        if len(approx) == 4 and cv2.isContourConvex(approx):
            return _order_corners(approx)
    # Fall back to the tightest rotated rectangle when the hull is nearly rectangular.
    (cx, cy), (w, h), ang = cv2.minAreaRect(hull)
    if w * h > 0 and cv2.contourArea(hull) / (w * h) > 0.85:
        return _order_corners(cv2.boxPoints(((cx, cy), (w, h), ang)))
    return None


def _card_shaped(q):
    tl, tr, br, bl = q
    a = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    b = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    if min(a, b) < 1:
        return False
    r = min(a, b) / max(a, b)
    return abs(r - CARD_RATIO) < 0.12


def _hugs_border(q, shape, frac=0.015):
    """A 'card' with 2+ corners on the frame edge is background, not a card."""
    h, w = shape[:2]
    mx, my = w * frac, h * frac
    near = sum(1 for x, y in q if x < mx or y < my or x > w - mx or y > h - my)
    return near >= 2


def _edge_maps(gray):
    """A few edge images, from strict to loose, for dim or low-contrast scenes."""
    g = cv2.GaussianBlur(gray, (5, 5), 0)
    med = float(np.median(g))
    yield cv2.dilate(cv2.Canny(g, 40, 120), None, iterations=2)
    yield cv2.dilate(cv2.Canny(g, int(max(5, 0.4 * med)), int(min(255, 1.2 * med + 20))),
                     None, iterations=2)
    th = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY, 31, 5)
    yield cv2.morphologyEx(255 - th, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))


def _box_iou(q, box):
    """Overlap of a quad's bounding box with box (x0, y0, x1, y1), 0..1."""
    x0, y0 = q.min(0)
    x1, y1 = q.max(0)
    ix = max(0.0, min(x1, box[2]) - max(x0, box[0]))
    iy = max(0.0, min(y1, box[3]) - max(y0, box[1]))
    inter = ix * iy
    union = (x1 - x0) * (y1 - y0) + (box[2] - box[0]) * (box[3] - box[1]) - inter
    return inter / union if union > 0 else 0.0


def _border_even(frame_bgr, q):
    """0..1: how even the colour is along the inside edge of the quad. A card's border
    is one colour (yellow, silver, white...); a patch of cloth or a desk edge isn't."""
    small = cv2.warpPerspective(
        frame_bgr, cv2.getPerspectiveTransform(_order_corners(q), np.float32(
            [[0, 0], [62, 0], [62, 87], [0, 87]])), (63, 88))
    ring = np.concatenate([small[1:3, 4:-4].reshape(-1, 3), small[-3:-1, 4:-4].reshape(-1, 3),
                           small[4:-4, 1:3].reshape(-1, 3), small[4:-4, -3:-1].reshape(-1, 3)])
    spread = float(ring.astype(np.float32).std(axis=0).mean())
    return max(0.0, 1.0 - spread / 60.0)


def card_candidates(frame_bgr, min_area_frac=0.08, limit=8):
    """Card-shaped quads in the frame, from strict to loose edge maps (deduplicated)."""
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    min_area = min_area_frac * gray.shape[0] * gray.shape[1]
    max_area = 0.95 * gray.shape[0] * gray.shape[1]
    found = []
    for edges in _edge_maps(gray):
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for c in sorted(contours, key=lambda c: cv2.contourArea(cv2.convexHull(c)), reverse=True)[:30]:
            area = cv2.contourArea(cv2.convexHull(c))
            if area < min_area:
                break
            if area > max_area:
                continue
            q = _quad_from_contour(c)
            if q is None or not _card_shaped(q) or _hugs_border(q, gray.shape):
                continue
            if any(float(np.abs(q - f).max()) < 0.02 * gray.shape[1] for f in found):
                continue  # same outline from another edge map
            found.append(q)
            if len(found) >= limit:
                return found
    return found


def find_card(frame_bgr, min_area_frac=0.08, prefer=None):
    """Return the 4 corner points of the most likely card, or None.

    prefer: (x0, y0, x1, y1) of the on-screen guide in frame pixels. Outlines that sit
    in the guide, are big, and have an even border win; this stops the scanner
    locking onto a box, a phone or a patterned cloth next to the card."""
    cands = card_candidates(frame_bgr, min_area_frac)
    if not cands:
        return None
    if len(cands) == 1 and prefer is None:
        return cands[0]
    h, w = frame_bgr.shape[:2]

    def score(q):
        area = cv2.contourArea(q.astype(np.float32)) / (w * h)
        s = 1.5 * area + 0.8 * _border_even(frame_bgr, q)
        if prefer is not None:
            s += 2.0 * _box_iou(q, prefer)
        return s
    return max(cands, key=score)


def sharpness(img_bgr):
    """Variance of the Laplacian: higher = sharper. Only compare within one camera."""
    g = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY) if img_bgr.ndim == 3 else img_bgr
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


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
