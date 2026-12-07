"""Segment formula images into rows and wide-line crops."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from .image import normalize_formula_polarity
from .ink import ink_mask, merge_close_bands, row_bands


@dataclass(frozen=True)
class FormulaLineCrop:
    image: np.ndarray
    box: tuple[int, int, int, int]


@dataclass(frozen=True)
class FormulaLineGroup:
    crops: tuple[FormulaLineCrop, ...]


_WIDE_LINE_ASPECT_RATIO = 7.0


def formula_boxes_ink_coverage(
    image_rgb: np.ndarray,
    boxes: Sequence[tuple[tuple[float, float], ...]],
) -> float:
    return box_ink_coverage(ink_mask(_as_rgb_array(image_rgb)), boxes)


def box_ink_coverage(
    mask: np.ndarray, boxes: Sequence[Sequence[Sequence[float]]]
) -> float:
    ink_count = int(mask.sum())
    if ink_count == 0 or not boxes:
        return 0.0
    height, width = mask.shape
    covered = np.zeros_like(mask, dtype=bool)
    for box in boxes:
        xs = [point[0] for point in box]
        ys = [point[1] for point in box]
        left = max(0, int(np.floor(min(xs))))
        top = max(0, int(np.floor(min(ys))))
        right = min(width, int(np.ceil(max(xs))))
        bottom = min(height, int(np.ceil(max(ys))))
        if right > left and bottom > top:
            covered[top:bottom, left:right] = True
    return float(np.count_nonzero(mask & covered) / ink_count)


def split_formula_line_crops(image_rgb: np.ndarray) -> tuple[FormulaLineCrop, ...]:
    rgb = _as_rgb_array(image_rgb)
    return split_formula_rows(rgb)


def split_formula_note_rows(
    rgb: np.ndarray, gaps: list[tuple[int, int]]
) -> tuple[FormulaLineCrop, ...]:
    mask = ink_mask(rgb)
    density = mask.sum(axis=1)
    cuts = [0]
    for top, bottom in gaps:
        top, bottom = max(cuts[-1] + 8, top), min(rgb.shape[0] - 8, bottom)
        if top > bottom:
            return ()
        cut = top + int(np.argmin(density[top : bottom + 1]))
        if density[cut] > 2:
            return ()
        cuts.append(cut)
    cuts.append(rgb.shape[0])
    rows = [
        _crop_line(rgb, mask, top, bottom - 1, top, bottom)
        for top, bottom in zip(cuts, cuts[1:], strict=False)
    ]
    return tuple(row for row in rows if row is not None)


def split_formula_line_groups(image_rgb: np.ndarray) -> tuple[FormulaLineGroup, ...]:
    rgb = _as_rgb_array(image_rgb)
    return group_formula_rows(rgb, split_formula_rows(rgb))


def group_formula_rows(
    rgb: np.ndarray,
    rows: Sequence[FormulaLineCrop],
    *,
    minimum_aspect: float = _WIDE_LINE_ASPECT_RATIO,
    make_mask: Callable[[np.ndarray], np.ndarray] = ink_mask,
) -> tuple[FormulaLineGroup, ...]:
    """Cut long rows at whitespace and keep their formula grouping."""

    def segments(row: FormulaLineCrop) -> tuple[FormulaLineCrop, ...]:
        height, width = row.image.shape[:2]
        if width < minimum_aspect * height:
            return (row,)
        return _split_wide_line_segments(row, make_mask=make_mask)

    if rows:
        return tuple(FormulaLineGroup(segments(row)) for row in rows)
    height, width = rgb.shape[:2]
    groups = segments(FormulaLineCrop(rgb, (0, 0, width, height)))
    return (FormulaLineGroup(groups),) if len(groups) > 1 else ()


def split_formula_rows(
    rgb: np.ndarray, *, min_height: int = 72
) -> tuple[FormulaLineCrop, ...]:
    height, width = rgb.shape[:2]
    if height < min_height or width < 24:
        return ()

    mask = ink_mask(rgb)
    row_counts = mask.sum(axis=1)
    row_threshold = max(3, int(round(width * 0.006)))
    row_has_ink = row_counts >= row_threshold
    bands = row_bands(row_has_ink)
    bands = merge_close_bands(
        bands, max_gap=max(3, min(14, int(round(height * 0.018))))
    )
    bands = [
        (top, bottom)
        for top, bottom in bands
        if _band_looks_like_formula_row(mask, top, bottom, image_width=width)
    ]
    bands = _filter_annotation_bands(mask, bands, image_width=width)
    bands = _keep_fraction_bands_together(mask, bands)
    if _looks_like_compact_fraction_split(
        mask, bands, image_width=width, image_height=height
    ):
        return ()
    if len(bands) < 2:
        return ()
    if _has_spanning_left_delimiter(mask, bands):
        return ()

    cuts: list[int | None] = [None]
    for (_, bottom), (top, _) in zip(bands, bands[1:], strict=False):
        empty_rows = np.flatnonzero(row_counts[bottom + 1 : top] == 0) + bottom + 1
        midpoint = (bottom + top + 1) // 2
        # Preserve isolated strokes between the bands when no blank row exists.
        cuts.append(
            int(empty_rows[np.argmin(abs(empty_rows - midpoint))])
            if empty_rows.size
            else None
        )
    cuts.append(None)
    crops = (
        _crop_line(rgb, mask, top, bottom, min_y, max_y)
        for (top, bottom), min_y, max_y in zip(bands, cuts, cuts[1:], strict=False)
    )
    return tuple(crop for crop in crops if crop is not None)


def _has_spanning_left_delimiter(
    mask: np.ndarray, bands: list[tuple[int, int]]
) -> bool:
    first_top, first_bottom = bands[0]
    last_top, last_bottom = bands[-1]
    span = last_bottom - first_top + 1
    left = int(np.flatnonzero(mask.any(axis=0))[0])
    edge = mask[:, left : left + max(8, round(span * 0.35))]
    _, _, stats, _ = cv2.connectedComponentsWithStats(edge.astype(np.uint8))
    return any(
        x <= max(2, span * 0.05)
        and height >= span * 0.65
        and 2 <= width <= height * 0.3
        and x + width < edge.shape[1]
        and y <= (first_top + first_bottom) / 2
        and y + height >= (last_top + last_bottom) / 2
        for x, y, width, height, _ in stats[1:]
    )


def _as_rgb_array(image_rgb: np.ndarray) -> np.ndarray:
    """Normalize polarity before cropping changes foreground density."""
    array = np.asarray(image_rgb)
    if array.ndim == 2:
        array = np.stack([array, array, array], axis=-1)
    elif array.ndim == 3 and array.shape[2] >= 3:
        array = array[:, :, :3]
    else:
        raise ValueError(f"unsupported formula image shape: {array.shape}")
    return normalize_formula_polarity(array.astype(np.uint8, copy=False))


def _band_looks_like_formula_row(
    mask: np.ndarray,
    top: int,
    bottom: int,
    *,
    image_width: int,
) -> bool:
    band = mask[top : bottom + 1, :]
    ink = int(band.sum())
    height = bottom - top + 1
    if height < 5 or ink < max(12, int(round(image_width * 0.02))):
        return False

    active_columns = int(np.count_nonzero(band.any(axis=0)))
    if active_columns < max(12, int(round(image_width * 0.015))):
        return False

    points = np.argwhere(band)
    if points.size == 0:
        return False
    x_span = int(points[:, 1].max() - points[:, 1].min() + 1)
    return x_span >= 24


def _filter_annotation_bands(
    mask: np.ndarray,
    bands: list[tuple[int, int]],
    *,
    image_width: int,
) -> list[tuple[int, int]]:
    if len(bands) < 2:
        return bands
    stats = []
    for top, bottom in bands:
        points = np.argwhere(mask[top : bottom + 1, :])
        if points.size == 0:
            continue
        stats.append(
            (
                _band_active_columns(mask, top, bottom),
                int(points[:, 1].min()),
                bottom - top + 1,
                top,
                bottom,
            )
        )
    if len(stats) < 2:
        return [(top, bottom) for _active, _left, _height, top, bottom in stats]

    max_active = max(active for active, _left, _height, _top, _bottom in stats)
    min_active = max(int(round(image_width * 0.13)), int(round(max_active * 0.35)))
    strong = [stat for stat in stats if stat[0] >= min_active]
    if not strong:
        return []

    strong_heights = sorted(height for _active, _left, height, _top, _bottom in strong)
    median_height = strong_heights[len(strong_heights) // 2]
    aligned_tolerance = max(10, int(round(image_width * 0.03)))
    minimum_context_height = max(5, int(round(median_height * 0.40)))
    strong_lefts = [left for _active, left, _height, _top, _bottom in strong]

    kept: list[tuple[int, int]] = []
    for active, left, height, top, bottom in stats:
        if active >= min_active:
            kept.append((top, bottom))
            continue
        left_aligned = any(
            abs(left - strong_left) <= aligned_tolerance for strong_left in strong_lefts
        )
        if left_aligned and (
            height >= minimum_context_height
            or _starts_with_equals(mask[top : bottom + 1])
        ):
            kept.append((top, bottom))
    return kept


def _starts_with_equals(row: np.ndarray) -> bool:
    columns = row_bands(np.asarray(row.any(axis=0)))
    if len(columns) < 2:
        return False
    left, right = columns[0]
    width = right - left + 1
    if width < 5 or width > row.shape[0] * 1.5:
        return False
    strokes = row[:, left : right + 1].sum(axis=1)
    bands = row_bands(np.asarray(strokes >= width * 0.65))
    if len(bands) != 2:
        return False
    (first_top, first_bottom), (second_top, second_bottom) = bands
    gap = second_top - first_bottom - 1
    return (
        first_bottom - first_top + 1 <= width * 0.25
        and second_bottom - second_top + 1 <= width * 0.25
        and second_bottom - first_top + 1 <= width * 0.8
        and not np.any(strokes[first_bottom + 1 : second_top])
        and gap >= 1
    )


def _keep_fraction_bands_together(
    mask: np.ndarray, bands: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    if len(bands) < 2:
        return bands
    minimum_span = max(24, round(mask.shape[1] * 0.30))
    joined = [bands[0]]
    for (upper_top, upper_bottom), (lower_top, lower_bottom) in zip(
        bands, bands[1:], strict=False
    ):
        # A baseline can sit alongside the bar, making the lower projection
        # band start above the bar even when the numerator is in another band.
        reach = max(2, round((lower_bottom - lower_top + 1) * 0.27))
        gap = lower_top - upper_bottom
        if gap > max(8, reach):
            bridge = _nested_fraction_crosses_gap(
                mask, (upper_top, upper_bottom), (lower_top, lower_bottom)
            )
        else:
            bridge = False
            for row, left, right in _thin_horizontal_spans(
                mask,
                max(upper_top + 3, upper_bottom - 2),
                min(lower_top + reach, lower_bottom - 2) + 1,
                minimum_span,
            ):
                span = right - left + 1
                minimum_columns = max(5, round(span * 0.09))
                upper = mask[upper_top : row - 2, left : right + 1]
                lower = mask[row + 3 : lower_bottom + 1, left : right + 1]
                if all(
                    np.count_nonzero(side.any(axis=0)) >= minimum_columns
                    and np.count_nonzero(side.any(axis=1)) >= 4
                    for side in (upper, lower)
                ):
                    bridge = True
                    break
        if bridge:
            joined[-1] = joined[-1][0], lower_bottom
        else:
            joined.append((lower_top, lower_bottom))
    return joined


def _thin_horizontal_spans(
    mask: np.ndarray, start: int, stop: int, minimum_span: int
) -> Iterator[tuple[int, int, int]]:
    for row in range(max(3, start), min(stop, mask.shape[0] - 3)):
        for left, right in row_bands(mask[row]):
            span = right - left + 1
            if span >= minimum_span:
                adjacent = mask[row - 3 : row + 4, left : right + 1].sum(axis=1)
                if np.count_nonzero(adjacent >= span * 0.75) <= 3:
                    yield row, left, right


def _nested_fraction_crosses_gap(
    mask: np.ndarray, upper: tuple[int, int], lower: tuple[int, int]
) -> bool:
    upper_top, upper_bottom = upper
    lower_top, lower_bottom = lower
    lower_height = lower_bottom - lower_top + 1
    if lower_top - upper_bottom > lower_height * 0.65:
        return False

    minimum_span = max(24, round(mask.shape[1] * 0.15))
    upper_bars = tuple(
        _thin_horizontal_spans(
            mask,
            max(upper_top, upper_bottom - lower_height // 2),
            upper_bottom + 1,
            minimum_span,
        )
    )
    if not upper_bars:
        return False
    lower_bars = _thin_horizontal_spans(
        mask, lower_top, lower_top + lower_height // 2, minimum_span
    )
    for row, left, right in lower_bars:
        span = right - left + 1
        denominator = mask[row + 3 : lower_bottom + 1, left : right + 1]
        if np.count_nonzero(denominator.any(axis=1)) < 4:
            continue
        for parent_row, parent_left, parent_right in upper_bars:
            if left - parent_left < span * 0.25 or abs(right - parent_right) > max(
                3, round(span * 0.07)
            ):
                continue
            numerator = mask[parent_row + 3 : row - 2, left : right + 1]
            if np.count_nonzero(numerator.any(axis=1)) >= 4:
                return True
    return False


def _looks_like_compact_fraction_split(
    mask: np.ndarray,
    bands: list[tuple[int, int]],
    *,
    image_width: int,
    image_height: int,
) -> bool:
    if len(bands) != 2:
        return False
    if image_height < 70 or image_width / max(1, image_height) > 2.65:
        return False

    first = _band_bounds(mask, *bands[0])
    second = _band_bounds(mask, *bands[1])
    if first is None or second is None:
        return False

    first_left, _first_top, first_right, first_bottom = first
    second_left, second_top, second_right, _second_bottom = second
    vertical_gap = second_top - first_bottom - 1
    if vertical_gap < 0 or vertical_gap > max(12, int(round(image_height * 0.09))):
        return False

    first_width = first_right - first_left + 1
    second_width = second_right - second_left + 1
    first_inset = min(first_left, image_width - first_right - 1)
    second_inset = min(second_left, image_width - second_right - 1)
    first_is_centered_fragment = (
        first_width <= image_width * 0.86 and first_inset >= image_width * 0.06
    )
    second_is_wider = (
        second_width >= first_width * 1.15 and second_inset <= image_width * 0.08
    )
    centers_are_close = (
        abs((first_left + first_right) - (second_left + second_right))
        <= image_width * 0.12
    )
    widths_are_comparable = (
        second_width >= first_width * 0.90
        and second_inset >= image_width * 0.04
        and centers_are_close
    )
    return first_is_centered_fragment and (second_is_wider or widths_are_comparable)


def _band_bounds(
    mask: np.ndarray, top: int, bottom: int
) -> tuple[int, int, int, int] | None:
    points = np.argwhere(mask[top : bottom + 1, :])
    if points.size == 0:
        return None
    y1 = int(points[:, 0].min()) + top
    y2 = int(points[:, 0].max()) + top
    x1 = int(points[:, 1].min())
    x2 = int(points[:, 1].max())
    return x1, y1, x2, y2


def _band_active_columns(mask: np.ndarray, top: int, bottom: int) -> int:
    return int(np.count_nonzero(mask[top : bottom + 1, :].any(axis=0)))


def _crop_line(
    rgb: np.ndarray,
    mask: np.ndarray,
    top: int,
    bottom: int,
    min_y: int | None,
    max_y: int | None,
) -> FormulaLineCrop | None:
    height, width = rgb.shape[:2]
    band_mask = mask[top : bottom + 1, :]
    points = np.argwhere(band_mask)
    if points.size == 0:
        return None

    x1 = int(points[:, 1].min())
    x2 = int(points[:, 1].max())
    y_pad = max(5, int(round((bottom - top + 1) * 0.22)))
    x_pad = max(8, int(round(width * 0.015)))
    crop_top = max(0 if min_y is None else min_y, top - y_pad)
    crop_bottom = min(height if max_y is None else max_y, bottom + y_pad + 1)
    crop_left = max(0, x1 - x_pad)
    crop_right = min(width, x2 + x_pad + 1)
    if crop_bottom - crop_top < 8 or crop_right - crop_left < 12:
        return None
    return FormulaLineCrop(
        image=rgb[crop_top:crop_bottom, crop_left:crop_right].copy(),
        box=(crop_left, crop_top, crop_right, crop_bottom),
    )


def _split_wide_line_segments(
    line: FormulaLineCrop, *, make_mask: Callable[[np.ndarray], np.ndarray] = ink_mask
) -> tuple[FormulaLineCrop, ...]:
    height, width = line.image.shape[:2]
    if width < 220 or width / max(1, height) < _WIDE_LINE_ASPECT_RATIO:
        return (line,)

    mask = make_mask(line.image)
    if _has_large_vertical_delimiter(mask):
        return (line,)

    # A cut must cross actual whitespace, including at superscript height.
    column_has_ink = np.asarray(mask.any(axis=0))
    ink_bands = row_bands(column_has_ink)
    if len(ink_bands) < 2:
        return (line,)

    ink_rows = np.flatnonzero(mask.any(axis=1))
    ink_height = int(ink_rows[-1] - ink_rows[0] + 1)
    # Glyph-relative spacing stays useful when a formula becomes very long.
    min_gap = max(6, int(round(ink_height * 0.45)))
    min_segment_width = max(48, ink_height * 4)
    min_remainder_width = max(48, ink_height * 3)
    split_points: list[int] = []
    for (_left_a, right_a), (left_b, _right_b) in zip(
        ink_bands, ink_bands[1:], strict=False
    ):
        gap = left_b - right_a - 1
        if gap < min_gap:
            continue
        split_at = right_a + 1 + gap // 2
        if (
            split_at - ink_bands[0][0] < min_segment_width
            or ink_bands[-1][1] - split_at < min_remainder_width
        ):
            continue
        if split_points and split_at - split_points[-1] < min_segment_width:
            continue
        split_points.append(split_at)

    if not split_points:
        return (line,)

    segments: list[FormulaLineCrop] = []
    left = 0
    base_left, base_top, _base_right, _base_bottom = line.box
    for right in [*split_points, width]:
        segment = _crop_segment(
            line.image[:, left:right], left, base_left, base_top, make_mask
        )
        if segment is not None:
            segments.append(segment)
        left = right
    return tuple(segments) if len(segments) > 1 else (line,)


def _has_large_vertical_delimiter(mask: np.ndarray) -> bool:
    height, width = mask.shape
    if height < 48 or width < 80:
        return False
    content = np.argwhere(mask)
    if content.size == 0:
        return False
    content_height = int(content[:, 0].max() - content[:, 0].min() + 1)
    if content_height < height * 0.42:
        return False
    window = max(6, int(round(width * 0.035)))
    column_counts = mask.sum(axis=0)
    tall_threshold = max(12, int(round(content_height * 0.42)))
    left_has_tall = bool(np.any(column_counts[:window] >= tall_threshold))
    right_has_tall = bool(np.any(column_counts[-window:] >= tall_threshold))
    interior = column_counts[window:-window] if width > window * 2 else column_counts
    interior_tall_count = int(np.count_nonzero(interior >= tall_threshold))
    return left_has_tall or right_has_tall or interior_tall_count >= 2


def _crop_segment(
    segment_rgb: np.ndarray,
    offset_x: int,
    base_left: int,
    base_top: int,
    make_mask: Callable[[np.ndarray], np.ndarray],
) -> FormulaLineCrop | None:
    mask = make_mask(segment_rgb)
    points = np.argwhere(mask)
    if points.size == 0:
        return None
    height, width = segment_rgb.shape[:2]
    y1 = max(0, int(points[:, 0].min()) - 4)
    y2 = min(height, int(points[:, 0].max()) + 5)
    x1 = max(0, int(points[:, 1].min()) - 6)
    x2 = min(width, int(points[:, 1].max()) + 7)
    if y2 - y1 < 8 or x2 - x1 < 16:
        return None
    return FormulaLineCrop(
        image=segment_rgb[y1:y2, x1:x2].copy(),
        box=(
            base_left + offset_x + x1,
            base_top + y1,
            base_left + offset_x + x2,
            base_top + y2,
        ),
    )
