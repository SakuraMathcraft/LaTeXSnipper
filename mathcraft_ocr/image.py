from __future__ import annotations

from pathlib import Path
from typing import TypeAlias

import cv2
import numpy as np
from PIL import Image

from .image_color import to_ocr_rgb
from .ink import background_kernel

ImageInput: TypeAlias = str | Path | Image.Image | np.ndarray


def normalize_formula_polarity(
    rgb: np.ndarray, *, uniform_only: bool = False
) -> np.ndarray:
    """Invert light ink on a mostly uniform dark background without changing geometry."""
    if rgb.size == 0:
        return rgb
    if rgb.dtype == np.uint8:
        # A strict majority above the threshold in every channel proves the
        # median RGB mean is also above it, without computing the full mean.
        bright = cv2.inRange(rgb, (100, 100, 100), (255, 255, 255))
        if cv2.countNonZero(bright) * 2 > bright.size:
            return rgb
    gray = rgb.astype(np.float32).mean(axis=2)
    background = float(np.median(gray))
    if background >= 100:
        return rgb
    background_fraction = float(np.mean(np.abs(gray - background) <= 20))
    foreground_fraction = float(np.mean(gray >= background + 60))
    if background_fraction >= 0.65 and 0.003 <= foreground_fraction <= 0.30:
        return 255 - rgb
    if not uniform_only and background_fraction < 0.65:
        gray8 = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        kernel = background_kernel(gray8)
        dark_strokes = cv2.morphologyEx(gray8, cv2.MORPH_BLACKHAT, kernel)
        light_strokes = cv2.morphologyEx(gray8, cv2.MORPH_TOPHAT, kernel)
        dark = cv2.countNonZero(cv2.inRange(dark_strokes, 37, 255))
        light = cv2.countNonZero(cv2.inRange(light_strokes, 37, 255))
        # Opposite-polarity background lobes spread beyond the actual strokes.
        if 0.003 * gray8.size <= light <= 0.20 * gray8.size and dark >= 1.8 * light:
            return 255 - rgb
    return rgb


def content_region(rgb: np.ndarray) -> tuple[int, int, int, int]:
    """Locate an inset rectangular canvas bounded by a uniform screenshot frame."""
    height, width = rgb.shape[:2]
    whole = 0, 0, width, height
    if min(height, width) < 32:
        return whole
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    edges = np.concatenate((gray[0], gray[-1], gray[:, 0], gray[:, -1]))
    outer = float(np.median(edges))
    if np.mean(np.abs(edges.astype(np.float32) - outer) <= 8) < 0.98:
        return whole
    if outer > 70 and outer < 185:
        return whole
    center = gray[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4]
    inner = float(np.median(center))
    if abs(inner - outer) < 84:
        return whole
    midpoint = round((inner + outer) / 2)
    mask = (
        cv2.inRange(gray, midpoint, 255)
        if inner > outer
        else cv2.inRange(gray, 0, midpoint)
    )
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        return whole
    x, y, w, h, area = map(int, max(stats[1:], key=lambda row: row[4]))
    right, bottom = x + w, y + h
    if (
        min(x, y, width - right, height - bottom) < 4
        or not 0.24 <= w * h / (width * height) <= 0.88
        or w < width * 0.52
        or h < height * 0.31
        or area < 0.76 * w * h
    ):
        return whole
    # Exclude the one-pixel transition immediately outside the canvas edge.
    outside = np.concatenate(
        (
            gray[: y - 1].ravel(),
            gray[bottom + 1 :].ravel(),
            gray[y - 1 : bottom + 1, : x - 1].ravel(),
            gray[y - 1 : bottom + 1, right + 1 :].ravel(),
        )
    )
    if np.mean(np.abs(outside.astype(np.float32) - outer) <= 10) < 0.98:
        return whole
    inset = min(3, max(1, min(h, w) // 28))
    # Confirm each seam also borders the canvas along nearly all of its length.
    canvas = mask[y + inset : bottom - inset, x + inset : right - inset]
    if not 0.004 <= 1 - np.mean(canvas > 0) <= 0.26:
        return whole
    if (
        min(
            np.mean(canvas[0] > 0),
            np.mean(canvas[-1] > 0),
            np.mean(canvas[:, 0] > 0),
            np.mean(canvas[:, -1] > 0),
        )
        < 0.88
    ):
        return whole
    return x + inset, y + inset, right - inset, bottom - inset


def prepare_formula_image(image: Image.Image | np.ndarray) -> Image.Image:
    """Normalize formula polarity while preserving the model's input geometry."""
    rgb = normalize_formula_polarity(load_image_rgb(image))
    return Image.fromarray(rgb)


def load_image_rgb(image: ImageInput) -> np.ndarray:
    if isinstance(image, (str, Path)):
        with Image.open(image) as handle:
            return np.array(to_ocr_rgb(handle))
    if isinstance(image, Image.Image):
        return np.array(to_ocr_rgb(image))
    if not isinstance(image, np.ndarray):
        raise TypeError(f"unsupported image input: {type(image)!r}")
    if image.ndim == 2:
        return np.stack([image, image, image], axis=-1).astype(np.uint8, copy=False)
    if image.ndim == 3 and image.shape[2] == 1:
        return np.repeat(image, 3, axis=2).astype(np.uint8, copy=False)
    if image.ndim == 3 and image.shape[2] == 3:
        return image.astype(np.uint8, copy=False)
    raise ValueError(f"unsupported image shape: {image.shape!r}")


def rgb_to_bgr(image: np.ndarray) -> np.ndarray:
    return image[:, :, ::-1].copy()
