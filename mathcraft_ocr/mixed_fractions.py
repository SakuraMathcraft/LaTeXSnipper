"""Read fractions whose operands are Chinese labels or expressions of labels."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TypeAlias
from unicodedata import normalize

import numpy as np

from .formula_latex import formula_text
from .formula_structure import fraction_operand_crops
from .image import rgb_to_bgr
from .ink import ink_mask

_Field: TypeAlias = int | tuple["_Field", "_Field"]
_LABEL = r"[\u3400-\u9fff]{2,32}"
_ARITHMETIC = re.compile(rf"{_LABEL}(?:[+−\-×÷]{_LABEL}){{0,3}}")
_OPERATORS = {"−": "-", "×": r"\times", "÷": r"\div"}
_SCALE = re.compile(r"×([0-9]+(?:\.[0-9]+)?)(%)?")


def recognize_text_fraction(
    rgb: np.ndarray, read_lines: Callable[[list[np.ndarray]], list[tuple[str, float]]]
) -> tuple[str, float] | None:
    pair = fraction_operand_crops(rgb)
    if not pair:
        return None
    above, below = pair
    left, _, right, _ = above.box
    jobs: list[np.ndarray] = []

    def collect(image: np.ndarray) -> int | None:
        tight = _ink_crop(image)
        if tight is None:
            return None
        jobs.append(rgb_to_bgr(tight))
        return len(jobs) - 1

    def visit(image: np.ndarray, depth: int) -> _Field | None:
        if depth > 0 and (children := fraction_operand_crops(image)):
            num, den = children
            x1, _, x2, _ = num.box
            if x1 <= 0.08 * image.shape[1] and x2 >= 0.92 * image.shape[1]:
                top, bottom = visit(num.image, depth - 1), visit(den.image, depth - 1)
                return (top, bottom) if top is not None and bottom is not None else None
        return collect(image)

    prefix, suffix = collect(rgb[:, :left]), collect(rgb[:, right:])
    if prefix is None and suffix is None:
        return None
    numerator, denominator = visit(above.image, 2), visit(below.image, 2)
    if numerator is None or denominator is None:
        return None
    reads = read_lines(jobs)
    if not all(score >= 0.85 for _, score in reads):
        return None
    values = ["".join(normalize("NFKC", value).split()) for value, _ in reads]
    opening = values[prefix] if prefix is not None else ""
    closing = values[suffix] if suffix is not None else ""
    before = _side_expression(opening, first=True)
    after = _side_expression(closing, first=False)
    if before is None or after is None or "=" not in before + after:
        return None
    fraction = _render_field((numerator, denominator), values)
    if fraction is None:
        return None
    return " ".join(part for part in (before, fraction, after) if part), min(
        score for _, score in reads
    )


def _ink_crop(image: np.ndarray) -> np.ndarray | None:
    if not image.size:
        return None
    ys, xs = np.nonzero(ink_mask(image))
    if not ys.size:
        return None
    top, bottom = max(0, int(ys.min()) - 2), int(ys.max()) + 3
    left, right = max(0, int(xs.min()) - 2), int(xs.max()) + 3
    return image[top:bottom, left:right]


def _side_expression(value: str, *, first: bool) -> str | None:
    if not value:
        return ""
    if first and value.endswith("=") and re.fullmatch(_LABEL, value[:-1]):
        return formula_text(value[:-1]) + " ="
    if not first and value.startswith("=") and re.fullmatch(_LABEL, value[1:]):
        return "= " + formula_text(value[1:])
    if not first and (scale := _SCALE.fullmatch(value)):
        return r"\times " + scale[1] + (r"\%" if scale[2] else "")
    return None


def _render_field(field: _Field, values: list[str]) -> str | None:
    if isinstance(field, tuple):
        top = _render_field(field[0], values)
        bottom = _render_field(field[1], values)
        return rf"\frac{{{top}}}{{{bottom}}}" if top and bottom else None
    value = values[field]
    if not _ARITHMETIC.fullmatch(value):
        return None
    return " ".join(
        _OPERATORS.get(part, part) if i % 2 else formula_text(part)
        for i, part in enumerate(re.split(r"([+−\-×÷])", value))
    )
