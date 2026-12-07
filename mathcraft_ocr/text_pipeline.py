"""Recognize text and decode positioned text fragments."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .adapters.text_detector import detect_text_boxes
from .adapters.text_recognizer import (
    PositionedText,
    recognize_positioned_text,
    recognize_pp_text_lines,
)
from .geometry import (
    box_to_xyxy,
    crop_ocr_box,
    formula_mask_margin,
    is_informative_ocr_box,
    mask_boxes,
    points_to_box,
    split_text_box_around_formulas,
    xyxy_to_box,
)
from .image import rgb_to_bgr
from .ink import ink_mask, row_bands
from .layout import annotate_blocks, merge_blocks_text
from .providers import ProviderInfo
from .results import (
    Box4P,
    MathCraftBlock,
    MixedRecognitionResult,
    OCRRegion,
)


class TextPipeline:
    def __init__(
        self,
        detector_dir: Path,
        recognizer_dir: Path,
        provider_info: ProviderInfo,
        batch_size: int,
    ) -> None:
        self._detector_dir = detector_dir
        self._recognizer_dir = recognizer_dir
        self._provider = provider_info
        self._batch_size = batch_size

    def read_lines(
        self, crops: list[np.ndarray], *, batch_size: int | None = None
    ) -> list[tuple[str, float]]:
        return recognize_pp_text_lines(
            crops,
            self._recognizer_dir,
            self._provider,
            rec_batch_num=batch_size or self._batch_size,
        )

    def read_positioned(
        self, crops: list[np.ndarray], *, characters: bool = False
    ) -> list[PositionedText]:
        return recognize_positioned_text(
            crops,
            self._recognizer_dir,
            self._provider,
            rec_batch_num=self._batch_size,
            characters=characters,
        )

    def recognize(
        self,
        rgb: np.ndarray,
        *,
        min_text_score: float = 0.45,
    ) -> MixedRecognitionResult:
        bgr = rgb_to_bgr(rgb)
        blocks = self._recognize_boxes(bgr, self._detect_boxes(bgr), min_text_score)
        height, width = rgb.shape[:2]
        ordered_blocks = annotate_blocks(blocks, image_size=(int(width), int(height)))
        return MixedRecognitionResult(
            text=merge_blocks_text(ordered_blocks),
            regions=tuple(
                OCRRegion(block.box, block.text, block.score) for block in blocks
            ),
            blocks=ordered_blocks,
            provider=self._provider.active_provider,
        )

    def read_around_formulas(
        self,
        rgb: np.ndarray,
        formulas: tuple[Box4P, ...],
        min_text_score: float,
    ) -> list[MathCraftBlock]:
        height, width = rgb.shape[:2]
        bgr = rgb_to_bgr(rgb)
        masked = (
            mask_boxes(bgr, formulas, margin=formula_mask_margin(width, height))
            if formulas
            else bgr
        )
        detected = self._detect_boxes(bgr)
        boxes = [
            segment.box
            for box in (*detected, *_undetected_text_rows(masked, detected))
            for segment in split_text_box_around_formulas(box, formulas)
            if is_informative_ocr_box(masked, segment.box)
        ]
        return self._recognize_boxes(masked, boxes, min_text_score)

    def _detect_boxes(self, bgr: np.ndarray) -> list[Box4P]:
        points, _ = detect_text_boxes(bgr, self._detector_dir, self._provider)
        boxes = (points_to_box(polygon) for polygon in points)
        return [box for box in boxes if is_informative_ocr_box(bgr, box)]

    def _recognize_boxes(
        self, bgr: np.ndarray, boxes: list[Box4P], min_score: float
    ) -> list[MathCraftBlock]:
        if not boxes:
            return []
        crops = [crop_ocr_box(bgr, box) for box in boxes]
        return [
            MathCraftBlock("text", box, clean, score, "text_rec")
            for box, (text, score) in zip(boxes, self.read_lines(crops), strict=True)
            if (clean := text.strip()) and score >= min_score
        ]


def _undetected_text_rows(
    masked_bgr: np.ndarray, text_boxes: list[Box4P]
) -> list[Box4P]:
    """Find ink in a one-line gap between neighboring wide text detections."""
    width = masked_bgr.shape[1]
    lines = sorted(
        (y1, y2, x1, x2)
        for x1, y1, x2, y2 in map(box_to_xyxy, text_boxes)
        if y2 > y1 and x2 - x1 >= 4 * (y2 - y1)
    )
    rows = []
    for (a, b, x1, x2), (c, d, next_x1, next_x2) in zip(lines, lines[1:], strict=False):
        line_height = min(b - a, d - c)
        left = max(0, int(min(x1, next_x1)))
        right = min(width, int(max(x2, next_x2)) + 1)
        top, bottom = int(np.ceil(b)), int(np.floor(c))
        if (
            not 0.55 * line_height <= bottom - top <= 1.35 * line_height
            or min(x2, next_x2) - max(x1, next_x1) < 3 * line_height
        ):
            continue
        strip = masked_bgr[top:bottom, left:right, ::-1]
        ink = ink_mask(strip)
        active = np.count_nonzero(ink, axis=1) >= max(4, line_height / 3)
        bands = row_bands(active)
        if not bands:
            continue
        first, last = bands[0][0], bands[-1][1] + 1
        if not 0.4 * line_height <= last - first <= 1.15 * line_height:
            continue
        used = np.flatnonzero(ink[first:last].any(axis=0))
        if used.size < 2 * line_height:
            continue
        rows.append(
            xyxy_to_box(
                left + max(0, int(used[0]) - 2),
                top,
                left + min(right - left, int(used[-1]) + 3),
                bottom,
            )
        )
    return rows
