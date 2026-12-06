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
        # Cheap bounding-box filter first: busy scenes give thousands of tiny contours.
        big = [c for c in contours if (lambda r: r[2] * r[3])(cv2.boundingRect(c)) >= min_area]
        hulls = sorted(((cv2.contourArea(cv2.convexHull(c)), c) for c in big),
                       key=lambda t: t[0], reverse=True)[:30]
        for area, c in hulls:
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


def _plausible(q, shape, min_area_frac):
    """A snapped outline must still look like a card that fits in the frame: near-parallel
    lines can intersect far away, and a self-crossing quad warps into garbage."""
    h, w = shape[:2]
    q = _order_corners(q)
    if not cv2.isContourConvex(q.reshape(-1, 1, 2)):
        return False
    if (q[:, 0] < -0.02 * w).any() or (q[:, 0] > 1.02 * w).any() \
            or (q[:, 1] < -0.02 * h).any() or (q[:, 1] > 1.02 * h).any():
        return False
    if cv2.contourArea(q) < min_area_frac * w * h:
        return False
    return _card_shaped(q) and not _hugs_border(q, shape)


def _pick_outline(frame_bgr, cands, prefer):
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


def card_outlines(frame_bgr, min_area_frac=0.08, prefer=None):
    """Every distinct outline worth trying, best first: the one find_card picks, then the
    one it passed over (contour vs corner model). For a second try when a scan is unsure."""
    first = find_card(frame_bgr, min_area_frac, prefer)
    others = [_pick_outline(frame_bgr, card_candidates(frame_bgr, min_area_frac), prefer)]
    if config.CORNER_MODEL:
        rough = corners_model(frame_bgr, prefer)
        if rough is not None:
            q = snap_to_edges(frame_bgr, rough)
            if q is not None and _plausible(q, frame_bgr.shape, min_area_frac):
                others.append(_order_corners(q))
    out = [first] if first is not None else []
    for q in others:
        if q is None:
            continue
        diag = float(np.hypot(*np.ptp(q, 0)))
        if all(float(np.abs(_order_corners(q) - _order_corners(o)).sum(1).max()) > 0.02 * diag
               for o in out):
            out.append(q)
    return out


def find_card(frame_bgr, min_area_frac=0.08, prefer=None, use_model=True):
    """Return the 4 corner points of the most likely card, or None.

    prefer: (x0, y0, x1, y1) of the on-screen guide in frame pixels. Outlines that sit
    in the guide, are big, and have an even border win; this stops the scanner
    locking onto a box, a phone or a patterned cloth next to the card.

    Glare on holo, metallic and sleeved cards breaks the outline into pieces, so the
    contour search alone often misses the card or picks a wrong box. A small corner
    model (DocCornerNet) gives a rough outline that doesn't need a closed contour; each
    side is then snapped to the strongest straight edge near it, ignoring glare gaps.
    The contour outline is kept when the two agree, since it is the more precise."""
    outline = _pick_outline(frame_bgr, card_candidates(frame_bgr, min_area_frac), prefer)
    if not (config.CORNER_MODEL and use_model):
        return outline
    starts = [corners_model(frame_bgr, prefer)]
    if prefer is not None and starts[0] is None:  # model unsure: start from the guide box
        x0, y0, x1, y1 = prefer
        starts.append(np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]))
    best, best_support = None, 0.0
    for rough in starts:
        if rough is None:
            continue
        q, support = snap_to_edges(frame_bgr, rough, with_support=True)
        if q is not None and _plausible(q, frame_bgr.shape, min_area_frac) and support > best_support:
            best, best_support = q, support
    if best is None:
        return outline
    best = _order_corners(best)
    if outline is None:
        return best
    diag = float(np.hypot(*np.ptp(best, 0)))
    agree = float(np.abs(_order_corners(outline) - _order_corners(best)).sum(1).max())
    if agree < config.CORNER_AGREE * diag:
        return outline  # same card; the contour corners are the more precise
    # They disagree: keep whichever has straight edges along more of its sides.
    _, outline_support = snap_to_edges(frame_bgr, _order_corners(outline), band_frac=0.01,
                                       passes=1, with_support=True)
    return outline if outline_support >= best_support else best


# --- Corner model + edge snapping --------------------------------------------------
_corner_sess = False  # False = not loaded yet, None = unavailable
_corner_lock = __import__("threading").Lock()  # preview thread and scan job both load it
_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)


def _corner_session():
    global _corner_sess
    with _corner_lock:
        return _load_corner_session()


def _load_corner_session():
    global _corner_sess
    if _corner_sess is False:
        try:
            import onnxruntime as ort
            opt = ort.SessionOptions()
            opt.enable_cpu_mem_arena = False
            opt.intra_op_num_threads = config.OCR_THREADS
            opt.log_severity_level = 3
            _corner_sess = ort.InferenceSession(str(config.CORNER_MODEL_PATH), sess_options=opt,
                                                providers=["CPUExecutionProvider"])
        except Exception as e:
            print(f"[card] corner model unavailable ({e})")
            _corner_sess = None
    return _corner_sess


def corners_model(frame_bgr, prefer=None, min_score=0.5):
    """Rough card corners (TL, TR, BR, BL) from the corner model, or None.
    Looks at the guide area plus a margin (the whole frame without a guide)."""
    sess = _corner_session()
    if sess is None:
        return None
    h, w = frame_bgr.shape[:2]
    if prefer is not None:
        x0, y0, x1, y1 = prefer
        pw, ph = 0.25 * (x1 - x0), 0.25 * (y1 - y0)
        X0, Y0 = int(max(0, x0 - pw)), int(max(0, y0 - ph))
        X1, Y1 = int(min(w, x1 + pw)), int(min(h, y1 + ph))
    else:
        X0, Y0, X1, Y1 = 0, 0, w, h
    roi = frame_bgr[Y0:Y1, X0:X1]
    x = cv2.resize(roi, (224, 224), interpolation=cv2.INTER_AREA)[:, :, ::-1].astype(np.float32)
    x = ((x / 255.0 - _MEAN) / _STD)[None]
    coords, logit = sess.run(None, {sess.get_inputs()[0].name: x})
    if 1 / (1 + np.exp(-float(logit[0, 0]))) < min_score:
        return None
    return (coords[0].reshape(4, 2) * [X1 - X0, Y1 - Y0] + [X0, Y0]).astype(np.float32)


def _edge_strength(img_bgr):
    """Colour gradient magnitude (max over channels): glare washes out brightness, but a
    coloured border still differs from the table in at least one channel."""
    b = cv2.GaussianBlur(img_bgr, (5, 5), 0).astype(np.float32)
    gx = cv2.Sobel(b, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(b, cv2.CV_32F, 0, 1, ksize=3)
    return np.sqrt(gx * gx + gy * gy).max(axis=2)


def _ransac_line(pts, rng, iters=60, tol=1.5):
    n = len(pts)
    if n < 6:
        return None
    best = None
    for _ in range(iters):
        i, j = rng.choice(n, 2, replace=False)
        d = pts[j] - pts[i]
        length = float(np.hypot(*d))
        if length < 1e-3:
            continue
        inl = np.abs((pts - pts[i]) @ (np.array([-d[1], d[0]]) / length)) < tol
        if best is None or inl.sum() > best.sum():
            best = inl
    if best is None or best.sum() < max(6, 0.35 * n):
        return None
    vx, vy, x0, y0 = cv2.fitLine(pts[best].astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
    return np.array([x0, y0]), np.array([vx, vy]), int(best.sum())


def _intersect(l1, l2):
    (p, d, _), (q, e, _) = l1, l2
    a = np.array([d, -e]).T
    if abs(np.linalg.det(a)) < 1e-6:
        return None
    return p + np.linalg.solve(a, q - p)[0] * d


def snap_to_edges(frame_bgr, quad, scale=0.5, band_frac=0.05, samples=48, passes=2,
                  with_support=False):
    """Move each side of a rough quad (TL, TR, BR, BL) onto the strongest straight edge
    near it: sample gradient profiles across the side, take each peak, fit a line with
    RANSAC (glare gaps and highlight blobs become outliers), intersect the lines."""
    rng = np.random.default_rng(0)
    # Only the area around the quad matters: cut it out before resizing and filtering
    # (about 3x less work than the whole frame on the Pi).
    quad = np.float32(quad)
    h, w = frame_bgr.shape[:2]
    pad = 2 * band_frac * float(np.hypot(*np.ptp(quad, 0))) + 8
    x0, y0 = (int(max(0, v)) for v in quad.min(0) - pad)
    x1, y1 = int(min(w, quad[:, 0].max() + pad)), int(min(h, quad[:, 1].max() + pad))
    if x1 - x0 < 16 or y1 - y0 < 16:
        return (None, 0.0) if with_support else None
    off = np.float32([x0, y0])
    img = cv2.resize(frame_bgr[y0:y1, x0:x1], None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    g = _edge_strength(img)
    q = (quad - off) * scale
    band = band_frac * float(np.hypot(*np.ptp(q, 0)))
    for _ in range(passes):
        c = q.mean(0)
        lines = []
        for k in range(4):
            a, b = q[k], q[(k + 1) % 4]
            d = (b - a) / max(float(np.hypot(*(b - a))), 1e-6)
            n = np.array([-d[1], d[0]])
            if (c - a) @ n > 0:
                n = -n  # point outwards
            ts = np.linspace(0.08, 0.92, samples)
            ss = np.linspace(-band, band, int(2 * band) + 1)
            pts = a + ts[:, None, None] * (b - a) + ss[None, :, None] * n
            vals = cv2.remap(g, pts[..., 0].astype(np.float32), pts[..., 1].astype(np.float32),
                             cv2.INTER_LINEAR, borderValue=0)
            # Outermost strong edge, not just the strongest: a card's inner frame (the
            # line between border and art box) is often sharper than its outer edge.
            top = vals.max(1, keepdims=True)
            strong = vals >= 0.7 * top
            idx = vals.shape[1] - 1 - np.argmax(strong[:, ::-1], axis=1)
            peak = vals[np.arange(samples), idx]
            keep = peak > max(8.0, 0.25 * float(np.median(peak)))
            lines.append(_ransac_line(pts[np.arange(samples), idx][keep], rng))
        corners = []
        for k in range(4):  # corner k sits between side k-1 and side k
            if lines[k - 1] is None or lines[k] is None:
                return (None, 0.0) if with_support else None
            p = _intersect(lines[k - 1], lines[k])
            if p is None:
                return (None, 0.0) if with_support else None
            corners.append(p)
        support = min(ln[2] for ln in lines) / samples  # weakest side's share of edge hits
        q = np.float32(corners)
        band = max(4.0, band / 3)
    q = q / scale + off
    return (q, support) if with_support else q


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
