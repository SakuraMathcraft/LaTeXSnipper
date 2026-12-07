"""Recognize formulas and recover their visual structure."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from itertools import islice
from pathlib import Path
from typing import TypedDict

import numpy as np

from .adapters.formula_recognizer import (
    recognize_formula_image,
    recognize_formula_images,
)
from .equation_numbers import (
    read_equation_number,
    separate_equation_number,
    split_equation_number,
    with_equation_number,
)
from .formula_latex import (
    compose_aligned_formula,
    compose_formula_line,
)
from .formula_lines import FormulaLineGroup, split_formula_line_groups
from .formula_structure import (
    case_value_fields,
    radical_index_crop,
    restore_leading_dot,
)
from .image import content_region, normalize_formula_polarity
from .latex_quality import (
    SEVERE_LATEX_QUALITY_FLAGS,
    has_severe_latex_quality_issue,
    latex_quality_flags,
)
from .providers import ProviderInfo

FORMULA_MAX_NEW_TOKENS = 512
_LOW_SEGMENT_CONFIDENCE = 0.95
_WHOLE_LINE_CONFIDENCE_MARGIN = 0.02
_STYLED_RELATION_START = re.compile(
    r"^\s*(?:\{\s*\\cal\s+([A-Z])\s*\}|\\mathcal\s*\{\s*([A-Z])\s*\})\s*="
)


class _VariantOptions(TypedDict, total=False):
    model_variant: str


class FormulaPipeline:
    def __init__(
        self,
        model_dir: Path,
        provider_info: ProviderInfo,
        model_variant: str,
        max_new_tokens: int,
    ) -> None:
        self._model_dir = model_dir
        self._provider = provider_info
        self._model_variant = model_variant
        self._max_new_tokens = max_new_tokens

    def decode(self, rgb: np.ndarray) -> tuple[str, float]:
        options: _VariantOptions = (
            {"model_variant": self._model_variant}
            if self._model_variant != "auto"
            else {}
        )
        return recognize_formula_image(
            rgb,
            self._model_dir,
            self._provider,
            max_new_tokens=self._max_new_tokens,
            **options,
        )

    def decode_batch(self, crops: Sequence[np.ndarray]) -> list[tuple[str, float]]:
        options: _VariantOptions = (
            {"model_variant": self._model_variant}
            if self._model_variant != "auto"
            else {}
        )
        return recognize_formula_images(
            crops,
            self._model_dir,
            self._provider,
            max_new_tokens=self._max_new_tokens,
            **options,
        )

    def recognize(self, rgb: np.ndarray) -> tuple[str, float]:
        left, top, right, bottom = content_region(rgb)
        rgb = normalize_formula_polarity(rgb[top:bottom, left:right])
        if separated := separate_equation_number(rgb):
            body, label = separated
            raw_number, _ = self.decode(label)
            number = read_equation_number(
                re.sub(r"\\(?:left|right)(?![A-Za-z])", "", raw_number),
                parenthesized=False,
            )
            if number is not None:
                text, score = self._recognize_view(body)
                if text:
                    return with_equation_number(text, number), score
        text, score = self._recognize_view(rgb)
        _, number = split_equation_number(text)
        return (
            with_equation_number(text, number) if number is not None else text
        ), score

    def _recognize_view(self, rgb: np.ndarray) -> tuple[str, float]:
        line_groups = split_formula_line_groups(rgb)
        if not line_groups:
            return self._repair_structures([rgb], [self.decode(rgb)])[0]
        return self._recognize_batch([rgb], [line_groups])[0]

    def recognize_many(self, images: list[np.ndarray]) -> list[tuple[str, float]]:
        """Decode crops from all formula regions in a shared batch."""
        return self._recognize_batch(
            images, [split_formula_line_groups(image) for image in images]
        )

    def _recognize_batch(
        self,
        images: list[np.ndarray],
        line_groups: list[tuple[FormulaLineGroup, ...]],
    ) -> list[tuple[str, float]]:
        crops = [
            [segment.image for group in groups for segment in group.crops] or [image]
            for image, groups in zip(images, line_groups, strict=True)
        ]
        flat_crops = [crop for image_crops in crops for crop in image_crops]
        flat_results = iter(
            self._repair_structures(flat_crops, self.decode_batch(flat_crops))
        )
        return [
            self._finish_segmented(
                image, groups, list(islice(flat_results, len(parts)))
            )
            if groups
            else next(flat_results)
            for image, groups, parts in zip(images, line_groups, crops, strict=True)
        ]

    def _finish_segmented(
        self,
        rgb: np.ndarray,
        line_groups: Sequence[FormulaLineGroup],
        flat_results: list[tuple[str, float]],
    ) -> tuple[str, float]:
        decode_once = cache_formula_retries(self.decode)
        reads = iter(flat_results)
        grouped = [list(islice(reads, len(group.crops))) for group in line_groups]
        grouped = repair_uncertain_segmented_lines(
            rgb, line_groups, grouped, recognize_image=decode_once
        )
        text, score = _merge_formula_group_results(grouped)
        if has_severe_latex_quality_issue(text):
            fallback_text, fallback_score = decode_once(rgb)
            if prefer_formula_fallback(text, score, fallback_text, fallback_score):
                return self._repair_structures(
                    [rgb], [(fallback_text, fallback_score)]
                )[0]
        return text, score

    def _repair_structures(
        self,
        images: list[np.ndarray],
        results: list[tuple[str, float]],
    ) -> list[tuple[str, float]]:
        repaired = [
            (restore_leading_dot(image, text), score)
            for image, (text, score) in zip(images, results, strict=True)
        ]
        jobs = []
        for index, (image, (text, _)) in enumerate(zip(images, repaired, strict=True)):
            jobs.extend(
                (index, start, end, crop)
                for start, end, crop in case_value_fields(image, text)
            )
            if found := radical_index_crop(image, text):
                offset, crop = found
                jobs.append((index, offset, offset, crop))
        if not jobs:
            return repaired
        reads = self.decode_batch([crop for *_, crop in jobs])
        for (index, start, end, _), (replacement, confidence) in sorted(
            zip(jobs, reads, strict=True),
            key=lambda job: job[0][:3],
            reverse=True,
        ):
            if (
                confidence < 0.88
                or not replacement
                or has_severe_latex_quality_issue(replacement)
            ):
                continue
            if start == end:
                glyph = re.fullmatch(
                    r"(?:\^\s*\{\s*)?([A-Za-z0-9])(?:\s*\})?", replacement
                )
                if glyph is None:
                    continue
                replacement = f"[{glyph[1]}]"
            elif replacement.startswith(("^", "_")) or any(
                token in replacement for token in ("&", "\\\\")
            ):
                continue
            else:
                replacement = " " + replacement + " "
            text, score = repaired[index]
            updated = text[:start] + replacement + text[end:]
            if not has_severe_latex_quality_issue(updated):
                repaired[index] = updated, min(score, confidence)
        return repaired


def _merge_formula_group_results(
    results: list[list[tuple[str, float]]],
) -> tuple[str, float]:
    lines = [compose_formula_line([text for text, _score in line]) for line in results]
    text = compose_aligned_formula(lines)
    return text, mean_score([result for line in results for result in line])


def cache_formula_retries(
    decode: Callable[[np.ndarray], tuple[str, float]],
) -> Callable[[np.ndarray], tuple[str, float]]:
    """Reuse a decode when another fallback requests the same pixels."""
    retries: list[tuple[np.ndarray, tuple[str, float]]] = []

    def decode_once(image: np.ndarray) -> tuple[str, float]:
        for previous, result in retries:
            if previous.shape == image.shape and np.array_equal(previous, image):
                return result
        result = decode(image)
        retries.append((image, result))
        return result

    return decode_once


def repair_uncertain_segmented_lines(
    rgb: np.ndarray,
    line_groups: Sequence[FormulaLineGroup],
    grouped_results: list[list[tuple[str, float]]],
    *,
    recognize_image: Callable[[np.ndarray], tuple[str, float]],
) -> list[list[tuple[str, float]]]:
    repaired = [list(line_results) for line_results in grouped_results]
    for index, (line_group, line_results) in enumerate(
        zip(line_groups, grouped_results, strict=True)
    ):
        if len(line_group.crops) <= 1:
            if line_group.crops and line_results:
                text, score = line_results[0]
                if styled := _STYLED_RELATION_START.match(text):
                    image = line_group.crops[0].image
                    pad = max(2, round(0.05 * image.shape[0]))
                    padded = np.pad(
                        image, ((pad, pad), (pad, pad), (0, 0)), constant_values=255
                    )
                    alternate, confidence = recognize_image(padded)
                    letter = styled[1] or styled[2]
                    if confidence > score and re.match(rf"\s*{letter}\s*=", alternate):
                        repaired[index] = [
                            (f"{letter} =" + text[styled.end() :], score)
                        ]
            continue
        line_text = compose_formula_line([text for text, _score in line_results])
        has_low_confidence = any(
            score < _LOW_SEGMENT_CONFIDENCE for _text, score in line_results
        )
        if not has_low_confidence and not has_severe_latex_quality_issue(line_text):
            continue
        fallback_text, fallback_score = recognize_image(
            _crop_formula_line_group(rgb, line_group),
        )
        line_score = mean_score(line_results)
        fallback_is_cleaner = prefer_formula_fallback(
            line_text,
            line_score,
            fallback_text,
            fallback_score,
        )
        fallback_is_more_confident = (
            has_low_confidence
            and not has_severe_latex_quality_issue(fallback_text)
            and fallback_score > line_score + _WHOLE_LINE_CONFIDENCE_MARGIN
        )
        if fallback_is_cleaner or fallback_is_more_confident:
            repaired[index] = [(fallback_text, fallback_score)]
    return repaired


def _crop_formula_line_group(
    rgb: np.ndarray, line_group: FormulaLineGroup
) -> np.ndarray:
    left = min(crop.box[0] for crop in line_group.crops)
    top = min(crop.box[1] for crop in line_group.crops)
    right = max(crop.box[2] for crop in line_group.crops)
    bottom = max(crop.box[3] for crop in line_group.crops)
    return rgb[top:bottom, left:right].copy()


def mean_score(results: list[tuple[str, float]]) -> float:
    if not results:
        return 0.0
    return float(sum(score for _text, score in results) / len(results))


def prefer_formula_fallback(
    candidate_text: str,
    candidate_score: float,
    fallback_text: str,
    fallback_score: float,
) -> bool:
    candidate_flags = set(latex_quality_flags(candidate_text))
    fallback_flags = set(latex_quality_flags(fallback_text))
    candidate_severe = candidate_flags & SEVERE_LATEX_QUALITY_FLAGS
    fallback_severe = fallback_flags & SEVERE_LATEX_QUALITY_FLAGS
    if len(fallback_severe) < len(candidate_severe):
        return fallback_score >= candidate_score * 0.78
    if fallback_severe == candidate_severe:
        return fallback_score > candidate_score + 0.04
    return False
