"""OpenCV layout measurements and QR decoding. Coordinates are in image pixels."""
import cv2
import numpy as np

VISUAL_LABELS = {
    "False Urgency": {"Limited Time Message", "Countdown Timer", "Countdown on Ad"},
    "Visual Interference": {"False Hierarchy"},
    "Misdirection": {"Attention Distraction"},
    "Privacy Zuckering": {"Privacy Zuckering"},
    "Obstruction": {"Hard to Close"},
}


def screen_vector(rgb):
    """Fixed-length HOG, color and edge features for whole-screen classification."""
    h, w = rgb.shape[:2]
    factor = min(128 / w, 128 / h)
    small = cv2.resize(rgb, (max(1, round(w * factor)), max(1, round(h * factor))),
                       interpolation=cv2.INTER_AREA)
    canvas = np.full((128, 128, 3), 240, dtype=np.uint8)
    sh, sw = small.shape[:2]
    y, x = (128-sh)//2, (128-sw)//2
    canvas[y:y+sh, x:x+sw] = small
    gray = cv2.cvtColor(canvas, cv2.COLOR_RGB2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    magnitude, angle = cv2.cartToPolar(gx, gy, angleInDegrees=True)
    bins = (angle % 180 / 20).astype(np.int32).clip(0, 8)
    cells = np.zeros((8, 8, 9), dtype=np.float32)
    for cy in range(8):
        for cx in range(8):
            sl = np.s_[cy*16:(cy+1)*16, cx*16:(cx+1)*16]
            cells[cy, cx] = np.bincount(bins[sl].ravel(), weights=magnitude[sl].ravel(), minlength=9)
    blocks = []
    for cy in range(7):
        for cx in range(7):
            block = cells[cy:cy+2, cx:cx+2].ravel()
            blocks.append(block / np.sqrt(np.dot(block, block) + 1e-6))
    hog = np.concatenate(blocks)
    hsv = cv2.cvtColor(canvas, cv2.COLOR_RGB2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [12, 4], [0, 180, 0, 256]).ravel()
    hist = hist / max(1, hist.sum())
    edges = cv2.Canny(gray, 60, 150)
    grid = cv2.resize(edges, (8, 8), interpolation=cv2.INTER_AREA).ravel() / 255
    return np.concatenate([hog, hist, grid, [w / max(w, h), h / max(w, h)]]).astype(np.float32)


def prepare_image(rgb):
    h, w = rgb.shape[:2]
    scale = min(1.0, 2400 / max(h, w))
    if scale < 1:
        rgb = cv2.resize(rgb, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    return rgb


def ocr_image(rgb):
    """Enhance low-contrast text for OCR without changing evidence coordinates."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if float(np.percentile(gray, 95) - np.percentile(gray, 5)) < 100:
        gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    return gray


def qr_values(rgb):
    """Decode QR codes after bounded grayscale, orientation and scale retries."""
    detector = cv2.QRCodeDetector()
    height, width = rgb.shape[:2]
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    variants = [(bgr, 0, 1), (gray, 0, 1)]
    for turns, rotation in ((1, cv2.ROTATE_90_CLOCKWISE),
                            (2, cv2.ROTATE_180),
                            (3, cv2.ROTATE_90_COUNTERCLOCKWISE)):
        variants.append((cv2.rotate(gray, rotation), turns, 1))
    if max(height, width) <= 1600 and min(height, width) <= 900:
        variants.append((cv2.resize(bgr, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST), 0, 2))

    values, seen = [], set()

    def add(decoded, polygon, turns, scale):
        if not decoded or decoded in seen or polygon is None:
            return
        restored = []
        for px, py in np.asarray(polygon, dtype=np.float32).reshape(-1, 2):
            x, y = float(px) / scale, float(py) / scale
            if turns == 1:
                x, y = y, height - 1 - x
            elif turns == 2:
                x, y = width - 1 - x, height - 1 - y
            elif turns == 3:
                x, y = width - 1 - y, x
            restored.append([x, y])
        x, y, w, h = cv2.boundingRect(np.asarray(restored, dtype=np.float32))
        values.append({"text": decoded[:2048], "box": [x, y, w, h]})
        seen.add(decoded)

    for image, turns, scale in variants:
        try:
            ok, decoded, points, _ = detector.detectAndDecodeMulti(image)
            if ok and points is not None:
                for text, polygon in zip(decoded, points):
                    add(text, polygon, turns, scale)
        except cv2.error:
            pass
        if values:
            break
        try:
            text, points, _ = detector.detectAndDecode(image)
            if points is not None:
                add(text, points[0], turns, scale)
        except cv2.error:
            pass
        if values:
            break
    return values

def ocr_lines(tsv):
    import csv
    import io
    lines = {}
    fields = ["level", "page_num", "block_num", "par_num", "line_num", "word_num",
              "left", "top", "width", "height", "conf", "text"]
    for row in csv.DictReader(io.StringIO(tsv or ""), fieldnames=fields,
                              delimiter="\t", quoting=csv.QUOTE_NONE):
        try:
            if row["level"] != "5" or float(row["conf"]) < 35 or not row["text"].strip():
                continue
            key = tuple(row[k] for k in ("block_num", "par_num", "line_num"))
            lines.setdefault(key, []).append((row["text"].strip(), int(row["left"]),
                int(row["top"]), int(row["width"]), int(row["height"]), float(row["conf"])))
        except (KeyError, ValueError):
            continue
    result = []
    for words in lines.values():
        # Tesseract can merge separate buttons into one line. Split large gaps
        # so each control keeps its own evidence box.
        chunks = [[]]
        for word in sorted(words, key=lambda v: v[1]):
            previous = chunks[-1][-1] if chunks[-1] else None
            if previous and word[1] - (previous[1] + previous[3]) > max(45, 3 * max(word[4], previous[4])):
                chunks.append([])
            chunks[-1].append(word)
        for chunk in chunks:
            x, y = min(v[1] for v in chunk), min(v[2] for v in chunk)
            right = max(v[1] + v[3] for v in chunk)
            bottom = max(v[2] + v[4] for v in chunk)
            result.append({"text": " ".join(v[0] for v in chunk),
                           "box": [x, y, right - x, bottom - y],
                           "ocr_confidence": round(sum(v[5] for v in chunk) / len(chunk), 1)})
    return result


def visual_features(rgb, box):
    """Measure local contrast and surrounding rectangular regions near an OCR line."""
    x, y, w, h = box
    height, width = rgb.shape[:2]
    x0, y0 = max(0, x - h), max(0, y - h)
    x1, y1 = min(width, x + w + h), min(height, y + 2 * h)
    crop = rgb[y0:y1, x0:x1]
    if not crop.size:
        return {"contrast": 0, "relative_area": 0, "rectangular": False}
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    contrast = float(np.percentile(gray, 90) - np.percentile(gray, 10)) / 255
    edges = cv2.Canny(gray, 60, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    areas = []
    for contour in contours:
        cx, cy, cw, ch = cv2.boundingRect(contour)
        # Only boxes containing the OCR line and larger than its text region.
        if cw >= w and ch >= h and cx <= x - x0 and cy <= y - y0:
            if cx + cw >= x - x0 + w and cy + ch >= y - y0 + h:
                areas.append(cw * ch)
    area = max(areas, default=w * h)
    return {"contrast": round(contrast, 3), "relative_area": round(area / (width * height), 6),
            "rectangular": bool(areas)}


def choice_regions(rgb, boxes):
    """Find rectangular surrounds containing the supplied text boxes."""
    height, width = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 60, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    rectangles = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w >= 25 and h >= 14 and w * h <= width * height * .45:
            if cv2.contourArea(contour) >= .72 * w * h:
                rectangles.append((x, y, w, h))
    result = []
    for x, y, w, h in boxes:
        enclosing = [(a, b, c, d) for a, b, c, d in rectangles
                     if a <= x + 2 and b <= y + 2 and a + c >= x + w - 2
                     and b + d >= y + h - 2 and c * d >= w * h * 1.15]
        result.append(min(enclosing, key=lambda r: r[2] * r[3]) if enclosing else None)
    return result
