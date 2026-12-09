from __future__ import annotations

import cv2
import numpy as np


def ink_mask(image: np.ndarray, contrast: int) -> np.ndarray:
    neighborhood = max(9, min(81, round(min(image.shape) * 0.38) | 1))
    return cv2.adaptiveThreshold(
        image, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, neighborhood, contrast,
    )


def closed_checkbox(mask: np.ndarray) -> np.ndarray | None:
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is None:
        return None
    height, width = mask.shape
    candidates = []
    for index, contour in enumerate(contours):
        # A printed outline has a light interior, represented by a child contour.
        if hierarchy[0, index, 3] < 0:
            continue
        polygon = cv2.approxPolyDP(contour, 0.035 * cv2.arcLength(contour, True), True)
        if len(polygon) != 4 or not cv2.isContourConvex(polygon):
            continue
        _, _, box_width, box_height = cv2.boundingRect(polygon)
        area = cv2.contourArea(polygon)
        if (min(box_width, box_height) < 6 or not 0.78 <= box_width / box_height <= 1.28
                or max(box_width / width, box_height / height) > 0.94 or area < 0.58 * box_width * box_height):
            continue
        points = polygon.reshape(4, 2)
        edges = np.abs(points - np.roll(points, 1, axis=0))
        if np.all(edges.min(axis=1) <= 0.30 * edges.max(axis=1)):
            candidates.append((area, points))
    return max(candidates, key=lambda candidate: candidate[0])[1] if candidates else None


def interrupted_checkbox(mask: np.ndarray, width: int, height: int) -> np.ndarray | None:
    if mask.shape[0] < height or mask.shape[1] < width:
        return None
    tolerance = max(1, round(min(width, height) * 0.08))
    ink = (mask != 0).astype(np.uint8)
    nearby_ink = cv2.dilate(ink, np.ones((2 * tolerance + 1,) * 2, np.uint8))
    outline = np.zeros((height, width), np.uint8)
    cv2.rectangle(outline, (0, 0), (width - 1, height - 1), 1, 1)
    exact = cv2.matchTemplate(ink, outline, cv2.TM_CCORR)
    nearby = cv2.matchTemplate(nearby_ink, outline, cv2.TM_CCORR)
    matches = (0.65 * exact + 0.35 * nearby) / outline.sum()
    for _ in range(12):
        _, score, _, (x, y) = cv2.minMaxLoc(matches)
        if score < 0.65:
            return None
        sides = nearby_ink[y:y + height, x:x + width]
        middle = mask[y + 2:y + height - 2, x + 2:x + width - 2]
        if (min(sides[0].mean(), sides[-1].mean(), sides[:, 0].mean(), sides[:, -1].mean()) >= 0.56
                and np.count_nonzero(middle) < 0.68 * middle.size):
            return np.int32([[x, y], [x + width - 1, y], [x + width - 1, y + height - 1], [x, y + height - 1]])
        matches[y, x] = 0
    return None


def checkbox_outlines(regions: list[np.ndarray]) -> list[np.ndarray | None]:
    masks = [ink_mask(region, 12) for region in regions]
    outlines = [closed_checkbox(mask) for mask in masks]
    sizes = [cv2.boundingRect(frame)[2:] for frame in outlines if frame is not None]
    if not sizes:
        return outlines
    width, height = np.rint(np.median(sizes, axis=0)).astype(int)
    # The contour of the white interior is narrower than the actual printed box.
    width, height = int(width + max(1, round(width * 0.08))), int(height + max(1, round(height * 0.08)))
    # Other choices supply the printed size if a pen stroke interrupts a checkbox in the reference.
    return [
        frame if frame is not None else interrupted_checkbox(mask, width, height)
        for frame, mask in zip(outlines, masks)
    ]


def checkbox_mark_mask(mask: np.ndarray, outline: np.ndarray) -> np.ndarray:
    x, y, width, height = cv2.boundingRect(outline)
    side = min(width, height)
    # Remove the frame itself and keep strokes continuing into its surrounding space.
    cv2.polylines(mask, [outline], True, 0, max(3, round(side * 0.27)))
    margin = max(3, round(side * 0.75))
    left, top = max(0, x - margin), max(0, y - margin)
    gathered = mask[top:y + height + margin, left:x + width + margin]
    _, labels, stats, _ = cv2.connectedComponentsWithStats(gathered, connectivity=8)
    reach = max(2, round(side * 0.20))
    x, y = x - left, y - top
    anchor = labels[max(0, y - reach):y + height + reach, max(0, x - reach):x + width + reach]
    # A hand-drawn circle can surround the box without touching the printed frame.
    lefts, tops, widths, heights, _ = stats.T
    surrounds = ((lefts < x) & (tops < y) & (lefts + widths > x + width) & (tops + heights > y + height))
    keep = np.union1d(np.unique(anchor), np.flatnonzero(surrounds))
    # Nearby option text has no stroke connected to the checkbox.
    return np.where((labels != 0) & np.isin(labels, keep), gathered, 0).astype(np.uint8)


def has_stroke_shape(labels: np.ndarray, component: int, bounds: np.ndarray, scale: float) -> bool:
    left, top, width, height, area = bounds
    if max(width, height) < max(6, 0.30 * scale) or min(width, height) < max(4, 0.12 * scale):
        return False
    if area < max(9, 0.22 * scale):
        return False
    pixels = (labels[top:top + height, left:left + width] == component).astype(np.uint8)
    moments = cv2.moments(pixels, binaryImage=True)
    xx, yy, xy = moments["mu20"], moments["mu02"], moments["mu11"]
    # A crease or straight print fragment has little spread across its principal axis.
    return xx * yy - xy * xy >= 0.018 * (xx + yy) ** 2
