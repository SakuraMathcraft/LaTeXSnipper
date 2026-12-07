"""Match formula structures to regions in their source images."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import cv2
import numpy as np

from .formula_latex import (
    case_value_ranges,
    contains_han,
    formula_text,
    unindexed_radical_offset,
)
from .formula_lines import FormulaLineCrop, split_formula_rows
from .ink import ink_mask, row_bands

if TYPE_CHECKING:
    from .adapters.text_recognizer import PositionedText


@dataclass(frozen=True)
class CaseRow:
    value: np.ndarray
    condition: np.ndarray


_CONDITIONAL_WORDS = {"if", "when", "for", "otherwise", "else"}


def pad_formula_fragment(rgb: np.ndarray) -> np.ndarray:
    height = rgb.shape[0]
    horizontal = max(1, round(height * 0.4))
    vertical = max(1, round(height * 0.25))
    return cv2.copyMakeBorder(
        rgb, vertical, vertical, horizontal, horizontal, cv2.BORDER_REPLICATE
    )


def fraction_operand_crops(rgb: np.ndarray) -> tuple[FormulaLineCrop, ...]:
    """Find the two operands of one horizontal fraction bar in an OCR crop."""
    mask = ink_mask(rgb)
    height, width = mask.shape
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    for x, y, span, thickness, area in sorted(stats[1:].tolist(), key=lambda c: -c[2]):
        if span < 12 or span < 8 * thickness or area < span * thickness * 0.7:
            continue
        top = max(0, y - round(span * 0.85))
        bottom = min(height, y + thickness + round(span * 0.85))
        above = mask[top:y, x : x + span]
        below = mask[y + thickness : bottom, x : x + span]
        if any(
            np.count_nonzero(operand.any(axis=0)) < span * 0.22
            or np.count_nonzero(operand.any(axis=1)) < 6
            for operand in (above, below)
        ):
            continue
        return (
            FormulaLineCrop(rgb[top:y, x : x + span], (x, top, x + span, y)),
            FormulaLineCrop(
                rgb[y + thickness : bottom, x : x + span],
                (x, y + thickness, x + span, bottom),
            ),
        )
    return ()


def radical_index_crop(rgb: np.ndarray, text: str) -> tuple[int, np.ndarray] | None:
    end = unindexed_radical_offset(text)
    if end is None:
        return None
    mask = ink_mask(rgb)
    _, components, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    glyphs = stats[1:].tolist()
    matches = []
    for root, (left, top, width, height, _) in enumerate(glyphs, 1):
        if height < 15 or not 0.8 <= width / height <= 3:
            continue
        strokes = components[top : top + height, left : left + width] == root
        bar = np.flatnonzero(strokes[0] | strokes[1])
        foot = np.flatnonzero(strokes[-2] | strokes[-1])
        if (
            bar.size < 0.30 * width
            or not foot.size
            or bar[-1] != width - 1
            or bar[0] - foot[-1] < 0.17 * height
            or foot[-1] > width * 0.48
        ):
            continue
        for index, (x, y, w, h, area) in enumerate(glyphs, 1):
            if (
                index != root
                and left - 0.15 * height <= x < left + width * 0.35
                and x + w <= left + bar[0] - 1
                and top <= y <= top + height * 0.20
                and height * 0.27 <= h <= height * 0.60
                and height * 0.15 <= w <= height * 0.44
                and area >= 8
            ):
                pixels = components[y : y + h, x : x + w] == index
                glyph = np.full((h + 2, w + 2, 3), 255, dtype=np.uint8)
                glyph[1:-1, 1:-1][pixels] = rgb[y : y + h, x : x + w][pixels]
                matches.append(glyph)
    return (end, matches[0]) if len(matches) == 1 else None


def restore_leading_dot(rgb: np.ndarray, text: str) -> str:
    base = re.match(r"([A-Z])\s*[_^]", text)
    height = rgb.shape[0]
    if base is None or not 14 <= height <= 72:
        return text
    mask = ink_mask(rgb)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    parts = sorted(stats[1:].tolist())
    stem = next(
        (
            (x, y, w, h)
            for x, y, w, h, _ in parts
            if x <= height * 0.2 and h >= height * 0.44 and w >= height * 0.25
        ),
        None,
    )
    if stem is None:
        return text
    x, y, w, h = stem
    dots = [
        x1
        for x1, y1, w1, h1, area in parts
        if 2 <= w1 <= h * 0.25
        and 2 <= h1 <= h * 0.27
        and area >= 0.60 * w1 * h1
        and x + 0.19 * w <= x1 + w1 / 2 <= x + 0.67 * w
        and 0 <= y - (y1 + h1) <= 0.35 * h
    ]
    return rf"\dot{{{base[1]}}}{text[base.end(1) :]}" if len(dots) == 1 else text


def case_value_fields(
    rgb: np.ndarray, text: str
) -> tuple[tuple[int, int, np.ndarray], ...]:
    ranges = case_value_ranges(text)
    if not ranges:
        return ()
    rows = case_rows(rgb)
    if len(rows) != len(ranges):
        return ()
    return tuple(
        (field[0], field[1], row.value)
        for field, row in zip(ranges, rows, strict=True)
        if field is not None
    )


@dataclass(frozen=True)
class EquationRelation:
    left: int
    right: int
    script: FormulaLineCrop | None


def equation_relation_crops(
    rgb: np.ndarray, markers: tuple[str | None, ...]
) -> tuple[EquationRelation, ...]:
    """Match main-line equals signs and their neighboring script fragments."""
    mask = ink_mask(rgb)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    components = sorted(row for row in stats[1:].tolist() if row[4] >= 3)
    relations = _equals_components(components)
    if len(relations) != len(markers):
        bands = {
            tuple(candidate for candidate in relations if abs(candidate[1] - y) <= 2)
            for _, y, _ in relations
        }
        matches = [band for band in bands if len(band) == len(markers)]
        if len(matches) != 1:
            return ()
        relations = list(matches[0])
    crops = []
    previous = 0
    for (x, y, width), marker in zip(relations, markers, strict=True):
        tail = []
        edge = x
        neighborhood = max(previous, x - 3.2 * width)
        for cx, cy, cw, ch, _ in reversed(components) if marker else ():
            if not max(previous, x - 6.0 * width) <= cx < x or cx + cw > x:
                continue
            if ch < width * 0.25:
                continue
            if marker == "_":
                in_band = y <= cy <= y + width and cy + ch >= y + width * 0.60
            else:
                in_band = y - 1.5 * width <= cy and y - 0.75 * width <= cy + ch <= y
            if in_band:
                if cx < neighborhood and (not tail or edge - (cx + cw) > width * 0.45):
                    break
                tail.append((cx, cy, cw, ch))
                edge = cx
        previous = x + width
        script = _crop_glyph_group(rgb, tail, right_limit=x) if tail else None
        crops.append(EquationRelation(x, previous, script))
    return tuple(crops)


def atomic_script_crop(rgb: np.ndarray, marker: str) -> FormulaLineCrop | None:
    mask = ink_mask(rgb)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    glyphs = sorted(
        (x, y, w, h) for x, y, w, h, area in stats[1:].tolist() if area >= 3
    )
    if len(glyphs) < 2:
        return None
    x, y, width, height = glyphs[0]
    if height < 6 or glyphs[1][0] - x > width + height * 0.45:
        return None
    scripts = glyphs[1:]
    if marker == "_":
        is_shifted = all(cy >= y + height * 0.25 for _, cy, _, _ in scripts) and any(
            cy + ch > y + height for _, cy, _, ch in scripts
        )
    else:
        is_shifted = all(
            cy + ch <= y + height * 0.75 for _, cy, _, ch in scripts
        ) and any(cy < y for _, cy, _, _ in scripts)
    return (
        _crop_glyph_group(rgb, scripts, right_limit=rgb.shape[1])
        if is_shifted
        else None
    )


def _crop_glyph_group(
    rgb: np.ndarray, glyphs: list[tuple[int, int, int, int]], *, right_limit: int
) -> FormulaLineCrop:
    left = min(x for x, _, _, _ in glyphs)
    right = min(right_limit, max(x + w for x, _, w, _ in glyphs) + 1)
    top = max(0, min(y for _, y, _, _ in glyphs) - 1)
    bottom = min(rgb.shape[0], max(y + h for _, y, _, h in glyphs) + 1)
    return FormulaLineCrop(rgb[top:bottom, left:right], (left, top, right, bottom))


def _equals_components(components: list[list[int]]) -> list[tuple[int, int, int]]:
    relations = []
    for x, y, width, height, area in components:
        if width < 5 or width < 4 * height or area < width * height * 0.65:
            continue
        if any(
            abs(x - ox) <= 2
            and abs(width - ow) <= max(2, width * 0.12)
            and height <= oy - y <= width * 0.55
            and ow >= 4 * oh
            for ox, oy, ow, oh, _ in components
        ):
            relations.append((x, y, width))
    return relations


def case_rows(rgb: np.ndarray) -> tuple[CaseRow, ...]:
    mask = ink_mask(rgb)
    height, width = mask.shape
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    if len(stats) < 2:
        return ()
    brace_x, brace_top, brace_width, brace_height, _ = map(
        int, max(stats[1:], key=lambda component: component[3])
    )
    brace_right = brace_x + brace_width
    if brace_height < height * 0.65 or brace_width > brace_height * 0.25:
        return ()
    brace_band = mask[brace_top : brace_top + brace_height]
    gaps = row_bands(np.asarray(~brace_band.any(axis=0)))
    cut = next(
        (
            (left + right + 1) // 2
            for left, right in gaps
            if left > brace_right
            and right < width - 1
            and right - left + 1 >= max(12, brace_width)
        ),
        None,
    )
    if cut is None:
        return ()
    rows = split_formula_rows(rgb[:, brace_right:], min_height=24)
    return tuple(
        CaseRow(
            value=rgb[top:bottom, brace_right:cut],
            condition=rgb[top:bottom, cut:],
        )
        for _, top, _, bottom in (row.box for row in rows)
    )


def condition_parts(
    rgb: np.ndarray, words: PositionedText, min_text_score: float
) -> tuple[str, np.ndarray | None, str] | None:
    if not words:
        return None
    prose = [
        _is_condition_prose(word.text) or not word.text.strip(",.;:，。；：")
        for word in words
    ]
    if any(
        _is_condition_prose(word.text) and word.score < min_text_score for word in words
    ):
        return None
    if all(prose):
        return formula_text(" ".join(word.text for word in words)), None, ""
    math = [index for index, is_prose in enumerate(prose) if not is_prose]
    first, last = math[0], math[-1]
    if any(prose[first : last + 1]):
        return None
    if not any(prose):
        return "", rgb, ""
    density = ink_mask(rgb).sum(axis=0)
    left = (
        _condition_word_cut(density, words[first - 1].end, words[first].start)
        if first
        else 0
    )
    right = (
        _condition_word_cut(density, words[last].end, words[last + 1].start)
        if last + 1 < len(words)
        else rgb.shape[1]
    )
    if left is None or right is None or right - left < 8:
        return None
    prefix = formula_text(" ".join(word.text for word in words[:first]))
    suffix = formula_text(" ".join(word.text for word in words[last + 1 :]))
    return prefix, rgb[:, left:right], suffix


def has_condition_prose(words: PositionedText) -> bool:
    return any(_is_condition_prose(word.text) for word in words)


def has_recognized_condition_prose(condition: str) -> bool:
    for match in re.finditer(
        r"\\(?:text|mathrm|textrm|mbox)\s*\{([^{}]+)\}", condition
    ):
        word = "".join(match[1].split()).strip("~")
        if _is_condition_prose(word):
            return True
    return False


def _is_condition_prose(word: str) -> bool:
    return contains_han(word) or word.casefold().strip(",.;") in _CONDITIONAL_WORDS


def _between_words(gaps: np.ndarray, first: float, second: float) -> int | None:
    candidates = gaps[(gaps > first) & (gaps < second)]
    if candidates.size == 0:
        return None
    midpoint = (first + second) / 2
    return int(candidates[np.argmin(abs(candidates - midpoint))])


def _condition_word_cut(density: np.ndarray, first: float, second: float) -> int | None:
    for max_ink in (0, 1, 2):
        cut = _between_words(np.flatnonzero(density <= max_ink), first, second)
        if cut is not None:
            return cut
    return None


def formula_prose_cuts(
    rgb: np.ndarray, words: PositionedText, min_score: float
) -> tuple[tuple[int, int], ...]:
    """Split inline math at confident prose tokens and leave those pixels for OCR."""
    prose = [contains_han(word.text) for word in words]
    if (
        not any(prose)
        or all(prose)
        or any(
            is_prose and word.score < min_score
            for is_prose, word in zip(prose, words, strict=True)
        )
    ):
        return ()
    gaps = np.flatnonzero(~ink_mask(rgb).any(axis=0))
    cuts = [0]
    runs = [prose[0]]
    for index in range(1, len(words)):
        if prose[index] == prose[index - 1]:
            continue
        cut = _between_words(gaps, words[index - 1].end, words[index].start)
        if cut is None:
            return ()
        cuts.append(cut)
        runs.append(prose[index])
    cuts.append(rgb.shape[1])
    return tuple(
        (left, right)
        for (left, right), is_prose in zip(
            zip(cuts, cuts[1:], strict=False), runs, strict=True
        )
        if not is_prose and right - left >= 8
    )
