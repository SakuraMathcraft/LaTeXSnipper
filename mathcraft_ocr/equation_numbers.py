"""Identify and attach the numbers printed beside display formulas."""

from __future__ import annotations

import re
from dataclasses import replace
from unicodedata import normalize

import numpy as np

from .geometry import box_to_xyxy
from .ink import ink_mask, row_bands
from .results import MathCraftBlock

_NUMBER = re.compile(r"[0-9]{1,4}(?:[.-][0-9]{1,4}){0,3}[a-zA-Z]?")
_EXPLICIT_NUMBER = re.compile(
    r"\\(?:tag\s*\*?\s*\{\s*([^{}]+?)\s*\}|eqno\s*(\([^()]+\)))\s*$"
)


def read_equation_number(text: str, *, parenthesized: bool) -> str | None:
    value = "".join(normalize("NFKC", text).split())
    if value.startswith("(") and value.endswith(")"):
        value = value[1:-1]
    elif parenthesized:
        return None
    return value if _NUMBER.fullmatch(value) else None


def split_equation_number(text: str) -> tuple[str, str | None]:
    if match := _EXPLICIT_NUMBER.search(text):
        value = read_equation_number(match[1] or match[2], parenthesized=False)
        if value is not None:
            return text[: match.start()].rstrip(), value
    return text, None


def with_equation_number(text: str, number: str) -> str:
    body, _ = split_equation_number(text)
    return f"{body.rstrip()}\n\\tag{{{number}}}"


def separate_equation_number(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """Find a small parenthesized group across a blank lane on the right."""
    height, width = rgb.shape[:2]
    if height < 12 or width < 64:
        return None
    mask = ink_mask(rgb)
    columns = row_bands(np.asarray(mask.any(axis=0)))
    for (_, last_body), (left, _) in reversed(
        list(zip(columns, columns[1:], strict=False))
    ):
        if left < width * 0.62:
            break
        gap = left - last_body - 1
        if gap < 10:
            continue
        group = mask[:, left : columns[-1][1] + 1]
        rows = np.flatnonzero(group.any(axis=1))
        top, bottom = int(rows[0]), int(rows[-1]) + 1
        label = group[top:bottom]
        size, span = label.shape
        if not (max(8, width * 0.008) <= size and 1.0 <= span / size <= 5.2):
            continue
        if gap < size * 1.55 or not _has_brackets(label):
            continue
        body_rows = np.flatnonzero(mask[:, :left].any(axis=1))
        center = (top + bottom) / 2
        if body_rows[0] <= center <= body_rows[-1]:
            return (
                rgb[:, : last_body + 1 + min(6, gap // 2)],
                rgb[max(0, top - 3) : bottom + 3, left - 3 : columns[-1][1] + 4],
            )
    return None


def _has_brackets(label: np.ndarray) -> bool:
    height = label.shape[0]
    end = max(3, height // 3)
    for edge in (label[:, :end], label[:, -end:][:, ::-1]):
        rows = np.flatnonzero(edge.any(axis=1))
        if rows.size < height * 0.7:
            return False
        x = edge[rows].argmax(axis=1)
        band = max(1, len(x) // 5)
        if min(np.median(x[:band]), np.median(x[-band:])) - np.min(x) < 1:
            return False
    return True


def bind_equation_numbers(
    formulas: list[MathCraftBlock], texts: list[MathCraftBlock]
) -> tuple[list[MathCraftBlock], list[MathCraftBlock]]:
    """Bind unambiguous right-hand labels, keeping the display's body bounds."""
    if not formulas or not texts:
        return formulas, texts
    displays = [
        (index, box_to_xyxy(block.box))
        for index, block in enumerate(formulas)
        if block.kind in {"isolated", "display_formula"} or block.is_display is True
    ]
    if not displays:
        return formulas, texts
    formulas = list(formulas)
    prose = []
    text_boxes = [box_to_xyxy(block.box) for block in texts]
    formula_boxes = [box_to_xyxy(block.box) for block in formulas]
    assigned = set()
    for tag_index, (block, (left, top, _, bottom)) in enumerate(
        zip(texts, text_boxes, strict=True)
    ):
        number = read_equation_number(block.text, parenthesized=True)
        if number is None or block.heading_level is not None or block.role == "author":
            prose.append(block)
            continue
        height = bottom - top
        center = (top + bottom) / 2
        candidates = [
            (index, right, abs(center - (y1 + y2) / 2))
            for index, (_, y1, right, y2) in displays
            if left - right >= max(2.0, height * 0.2)
            and y1 - height * 0.15 <= center <= y2 + height * 0.15
            and not any(
                other != tag_index
                and min(x2, left) - max(x1, right) > height * 0.15
                and ty1 <= center <= ty2
                for other, (x1, ty1, x2, ty2) in enumerate(text_boxes)
            )
            and not any(
                other != index and right <= x1 < left and y1 <= center <= y2
                for other, (x1, y1, _, y2) in enumerate(formula_boxes)
            )
        ]
        if not candidates:
            prose.append(block)
            continue
        index, _, _ = min(candidates, key=lambda item: (item[2], -item[1]))
        formula = formulas[index]
        _, existing = split_equation_number(formula.text)
        if index in assigned or (existing is not None and existing != number):
            prose.append(block)
            continue
        formulas[index] = replace(
            formula, text=with_equation_number(formula.text, number)
        )
        assigned.add(index)
    return formulas, prose
