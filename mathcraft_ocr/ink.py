"""Foreground masks and projection bands used by formula geometry."""

from __future__ import annotations

import cv2
import numpy as np


def ink_mask(rgb: np.ndarray) -> np.ndarray:
    if not rgb.size:
        return np.zeros(rgb.shape[:2], dtype=bool)
    gray = (
        0.299 * rgb[:, :, 0].astype(np.float32)
        + 0.587 * rgb[:, :, 1].astype(np.float32)
        + 0.114 * rgb[:, :, 2].astype(np.float32)
    )
    samples = gray[::3, ::3]
    background = float(np.percentile(gray, 95))
    if np.percentile(samples, 45) < background - 22:
        # Use neighboring background rather than following or removing pixels
        # connected to a dark corner. That region can contain real glyphs.
        local = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, background_kernel(gray))
        mask = local - gray > np.maximum(10, local * (28 / 255))
    else:
        mask = gray < min(245.0, max(80.0, background - 28.0))
    height, width = mask.shape
    corner_size = max(4, min(height, width) // 30)
    corners = (
        mask[:corner_size, :corner_size],
        mask[:corner_size, -corner_size:],
        mask[-corner_size:, :corner_size],
        mask[-corner_size:, -corner_size:],
    )
    if sum(float(corner.mean()) >= 0.25 for corner in corners) >= 3:
        mask = _exclude_perimeter_components(mask)
    border = max(1, min(height, width) // 80)
    if border:
        mask[:border, :] = False
        mask[-border:, :] = False
        mask[:, :border] = False
        mask[:, -border:] = False
    return mask


def _exclude_perimeter_components(mask: np.ndarray) -> np.ndarray:
    height, width = mask.shape
    # Rotation fill can form a slanted wedge that reaches below a thin border.
    edge_y, edge_x = max(1, height // 5), max(1, width // 5)
    _, labels = cv2.connectedComponents(mask.astype(np.uint8))
    edge_labels = np.unique(
        np.concatenate((labels[0], labels[-1], labels[:, 0], labels[:, -1]))
    )
    interior_labels = np.unique(labels[edge_y:-edge_y, edge_x:-edge_x])
    outside = np.setdiff1d(edge_labels, interior_labels)
    return mask & ~np.isin(labels, outside)


def background_kernel(gray: np.ndarray) -> np.ndarray:
    side = max(9, min(33, min(gray.shape) // 5 | 1))
    return cv2.getStructuringElement(cv2.MORPH_RECT, (side, side))


def row_bands(row_has_ink: np.ndarray) -> list[tuple[int, int]]:
    bands: list[tuple[int, int]] = []
    start: int | None = None
    for index, has_ink in enumerate(row_has_ink.tolist()):
        if has_ink and start is None:
            start = index
        elif not has_ink and start is not None:
            bands.append((start, index - 1))
            start = None
    if start is not None:
        bands.append((start, len(row_has_ink) - 1))
    return bands


def merge_close_bands(
    bands: list[tuple[int, int]],
    *,
    max_gap: int,
) -> list[tuple[int, int]]:
    if not bands:
        return []
    merged = [bands[0]]
    for top, bottom in bands[1:]:
        prev_top, prev_bottom = merged[-1]
        if top - prev_bottom - 1 <= max_gap:
            merged[-1] = (prev_top, bottom)
        else:
            merged.append((top, bottom))
    return merged
