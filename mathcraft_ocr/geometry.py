"""Pixel-space boxes and image masking shared by detection and layout."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .results import Box4P


@dataclass(frozen=True)
class TextSegment:
    box: Box4P


def box_to_xyxy(box: Box4P) -> tuple[float, float, float, float]:
    xs = [point[0] for point in box]
    ys = [point[1] for point in box]
    return min(xs), min(ys), max(xs), max(ys)


def xyxy_to_box(x1: float, y1: float, x2: float, y2: float) -> Box4P:
    return ((x1, y1), (x2, y1), (x2, y2), (x1, y2))


def offset_box(box: Box4P, x: int, y: int) -> Box4P:
    first, second, third, fourth = box
    return (
        (first[0] + x, first[1] + y),
        (second[0] + x, second[1] + y),
        (third[0] + x, third[1] + y),
        (fourth[0] + x, fourth[1] + y),
    )


def points_to_box(points) -> Box4P:
    array = np.asarray(points, dtype=np.float32)
    x1 = float(np.min(array[:, 0]))
    y1 = float(np.min(array[:, 1]))
    x2 = float(np.max(array[:, 0]))
    y2 = float(np.max(array[:, 1]))
    return xyxy_to_box(x1, y1, x2, y2)


def box_to_points(box: Box4P) -> np.ndarray:
    return np.asarray(box, dtype=np.float32)


def box_area(box: Box4P) -> float:
    x1, y1, x2, y2 = box_to_xyxy(box)
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def intersection_area(first: Box4P, second: Box4P) -> float:
    ax1, ay1, ax2, ay2 = box_to_xyxy(first)
    bx1, by1, bx2, by2 = box_to_xyxy(second)
    width = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    height = max(0.0, min(ay2, by2) - max(ay1, by1))
    return width * height


def overlap_ratio(first: Box4P, second: Box4P, *, denominator: str = "first") -> float:
    denom_box = first if denominator == "first" else second
    area = box_area(denom_box)
    if area <= 0:
        return 0.0
    return intersection_area(first, second) / area


def y_overlap_ratio(first: Box4P, second: Box4P) -> float:
    _ax1, ay1, _ax2, ay2 = box_to_xyxy(first)
    _bx1, by1, _bx2, by2 = box_to_xyxy(second)
    overlap = max(0.0, min(ay2, by2) - max(ay1, by1))
    height = max(1.0, min(ay2 - ay1, by2 - by1))
    return overlap / height


def mask_boxes(
    image_rgb: np.ndarray,
    boxes: tuple[Box4P, ...] | list[Box4P],
    *,
    margin: int = 1,
) -> np.ndarray:
    masked = image_rgb.copy()
    height, width = masked.shape[:2]
    for box in boxes:
        x1, y1, x2, y2 = box_to_xyxy(box)
        left = max(0, int(x1) - margin)
        top = max(0, int(y1) - margin)
        right = min(width, int(x2) + margin)
        bottom = min(height, int(y2) + margin)
        if right > left and bottom > top:
            masked[top:bottom, left:right, :] = 255
    return masked


def is_informative_ocr_box(
    image: np.ndarray,
    box: Box4P,
    *,
    min_width: float = 6.0,
    min_height: float = 6.0,
    min_area: float = 48.0,
    blank_mean_threshold: float = 249.0,
    blank_std_threshold: float = 4.0,
) -> bool:
    x1, y1, x2, y2 = box_to_xyxy(box)
    width = x2 - x1
    height = y2 - y1
    if width < min_width or height < min_height or width * height < min_area:
        return False
    img_h, img_w = image.shape[:2]
    left = max(0, int(np.floor(x1)))
    top = max(0, int(np.floor(y1)))
    right = min(img_w, int(np.ceil(x2)))
    bottom = min(img_h, int(np.ceil(y2)))
    if right <= left or bottom <= top:
        return False
    crop = image[top:bottom, left:right]
    if crop.size == 0:
        return False
    if (
        float(np.mean(crop)) >= blank_mean_threshold
        and float(np.std(crop)) <= blank_std_threshold
    ):
        return False
    return True


def split_text_box_around_formulas(
    text_box: Box4P,
    formula_boxes: tuple[Box4P, ...] | list[Box4P],
    *,
    overlap_threshold: float = 0.1,
    min_width: float = 8.0,
) -> tuple[TextSegment, ...]:
    text_x1, text_y1, text_x2, text_y2 = box_to_xyxy(text_box)
    intervals = [(text_x1, text_x2)]
    relevant_formulas = sorted(
        (
            formula_box
            for formula_box in formula_boxes
            if overlap_ratio(text_box, formula_box) >= overlap_threshold
            or y_overlap_ratio(text_box, formula_box) >= 0.6
        ),
        key=lambda box: box_to_xyxy(box)[0],
    )
    for formula_box in relevant_formulas:
        fx1, _fy1, fx2, _fy2 = box_to_xyxy(formula_box)
        next_intervals: list[tuple[float, float]] = []
        for start, end in intervals:
            if fx2 <= start or fx1 >= end:
                next_intervals.append((start, end))
                continue
            left_end = max(start, min(end, fx1))
            right_start = min(end, max(start, fx2))
            if left_end - start >= min_width:
                next_intervals.append((start, left_end))
            if end - right_start >= min_width:
                next_intervals.append((right_start, end))
        intervals = next_intervals
        if not intervals:
            break
    return tuple(
        TextSegment(box=xyxy_to_box(start, text_y1, end, text_y2))
        for start, end in intervals
        if end - start >= min_width
    )


def union_box(boxes: list[Box4P]) -> Box4P:
    x1 = min(box_to_xyxy(box)[0] for box in boxes)
    y1 = min(box_to_xyxy(box)[1] for box in boxes)
    x2 = max(box_to_xyxy(box)[2] for box in boxes)
    y2 = max(box_to_xyxy(box)[3] for box in boxes)
    return xyxy_to_box(x1, y1, x2, y2)


def full_image_box(image: np.ndarray) -> Box4P:
    height, width = image.shape[:2]
    return (
        (0.0, 0.0),
        (float(width), 0.0),
        (float(width), float(height)),
        (0.0, float(height)),
    )


def formula_mask_margin(width: int, height: int) -> int:
    return max(2, round(max(width, height) / 640))


def crop_ocr_box(
    image: np.ndarray, box: Box4P, *, turn_tall: bool = True
) -> np.ndarray:
    """Rectify a detected quadrilateral and optionally turn a vertical text crop."""
    (left, top), (right, _), _, (_, bottom) = box
    image_height, image_width = image.shape[:2]
    if (
        0 <= left < right <= image_width
        and 0 <= top < bottom <= image_height
        and box == xyxy_to_box(left, top, right, bottom)
        and all(coord == int(coord) for coord in (left, top, right, bottom))
    ):
        x1, y1, x2, y2 = map(int, (left, top, right, bottom))
        crop = image[y1:y2, x1:x2]
        if turn_tall and (y2 - y1) / (x2 - x1) >= 1.5:
            crop = np.rot90(crop)
        return crop.copy()

    points = box_to_points(box)
    width = int(
        max(
            np.linalg.norm(points[0] - points[1]), np.linalg.norm(points[2] - points[3])
        )
    )
    height = int(
        max(
            np.linalg.norm(points[0] - points[3]), np.linalg.norm(points[1] - points[2])
        )
    )
    if width < 1 or height < 1:
        raise ValueError(f"degenerate OCR box: {width} × {height}")
    target = np.array(
        ((0, 0), (width, 0), (width, height), (0, height)), dtype=np.float32
    )
    transform = cv2.getPerspectiveTransform(points, target)
    crop = cv2.warpPerspective(
        image,
        transform,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return np.ascontiguousarray(
        np.rot90(crop) if turn_tall and height / width >= 1.5 else crop
    )
