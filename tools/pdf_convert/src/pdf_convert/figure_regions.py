"""Find the parts of a page that are drawn rather than written.

A chart or a diagram is made of things text is not made of: straight lines much
longer than a letter, and filled shapes much thicker than a pen stroke. This
module looks for those in a rendering of the page and returns the boxes that
hold them. It works the same on a digital page and on a scan, because it only
looks at pixels, and it needs no model.

What it finds are candidates, not figures. A ruled table, a boxed note and a
stamp are drawn as well; whoever uses the regions (``figure_pass``) asks a
vision model what each one shows. A table whose grid is plain to see is marked
``ruled_table``, so that a caller who already has the table as text can skip
the question.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np


@dataclass(frozen=True)
class RegionConfig:
    dpi: int = 100  # resolution the page is looked at
    # Darker or lighter than the paper by this much is ink. On a faint scan the
    # threshold drops to half the spread between paper and darkest ink, but not
    # below ``min_ink_delta``, which keeps uneven light from counting as ink.
    ink_delta: int = 60
    min_ink_delta: int = 35
    line_fraction: float = 0.06  # a straight run this long is a drawn line (share of width)
    blob_fraction: float = 0.012  # a filled square this wide is a shape (share of width)
    skew_rows: int = 2  # a line may wander this many pixels and still be one line
    cell: int = 12  # the page is divided into squares of this many pixels to group ink
    min_height: float = 0.045  # a region is at least this tall, wide and large
    min_width: float = 0.12  # (shares of the page's height, width and area)
    min_area: float = 0.015
    band_above: float = 0.05  # what is shown to the model above and below a region:
    band_below: float = 0.06  # its title and its caption (shares of the page height)

    def to_json(self) -> dict[str, Any]:
        return {
            "dpi": self.dpi,
            "line_fraction": self.line_fraction,
            "blob_fraction": self.blob_fraction,
            "min_height": self.min_height,
            "min_width": self.min_width,
            "min_area": self.min_area,
        }


@dataclass(frozen=True)
class Region:
    """A box in points from the top left corner of the page."""

    left: float
    top: float
    right: float
    bottom: float
    ruled_table: bool = False  # nothing but rules across its whole width and height

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top

    def share_inside(self, left: float, top: float, right: float, bottom: float) -> float:
        """How much of the box ``(left, top, right, bottom)`` lies inside this region."""
        area = max(0.0, right - left) * max(0.0, bottom - top)
        if area <= 0:
            return 0.0
        across = min(self.right, right) - max(self.left, left)
        down = min(self.bottom, bottom) - max(self.top, top)
        return max(0.0, across) * max(0.0, down) / area


def ink_mask(gray: np.ndarray, config: RegionConfig) -> np.ndarray:
    """True where the page shows something other than paper."""
    sample = gray[::3, ::3].astype(np.int16)
    paper = float(np.median(sample))
    spread = float(np.abs(sample - paper).max()) if sample.size else 0.0
    delta = min(float(config.ink_delta), max(float(config.min_ink_delta), spread * 0.5))
    return np.abs(gray.astype(np.int16) - paper) > delta


def _covered_by_full_windows(mask: np.ndarray, length: int) -> np.ndarray:
    """Along each row: the pixels that belong to a run of at least ``length`` True values."""
    height, width = mask.shape
    if length > width:
        return np.zeros_like(mask)
    counts = np.cumsum(mask, axis=1, dtype=np.int32)
    padded = np.concatenate([np.zeros((height, 1), dtype=np.int32), counts], axis=1)
    full = (padded[:, length:] - padded[:, :-length]) == length  # window starting at column j
    starts = np.zeros((height, width + 1), dtype=np.int32)
    starts[:, 1 : full.shape[1] + 1] = full
    reach = np.cumsum(starts, axis=1)
    lower = np.concatenate([np.zeros((height, length), dtype=np.int32), reach], axis=1)[:, :-length]
    return (reach - lower)[:, 1:] > 0


def _thickened(mask: np.ndarray, rows: int) -> np.ndarray:
    """``mask`` with each True pixel spread ``rows`` pixels up and down."""
    out = mask.copy()
    for shift in range(1, rows + 1):
        out[shift:] |= mask[:-shift]
        out[:-shift] |= mask[shift:]
    return out


def _solid(mask: np.ndarray, size: int) -> np.ndarray:
    """The pixels that belong to a fully inked square of ``size`` by ``size``."""
    height, width = mask.shape
    if size > height or size > width:
        return np.zeros_like(mask)
    rows = _covered_by_full_windows(mask, size)  # part of a horizontal run of `size`
    # ... and that run repeats over `size` rows: a vertical run in the run mask.
    return _covered_by_full_windows(rows.T, size).T & rows


def drawn_mask(ink: np.ndarray, config: RegionConfig) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Horizontal lines, vertical lines and filled shapes, as three masks."""
    width = ink.shape[1]
    length = max(24, int(config.line_fraction * width))
    size = max(8, int(config.blob_fraction * width))
    across = _covered_by_full_windows(_thickened(ink, config.skew_rows), length) & _thickened(
        ink, config.skew_rows
    )
    down_source = _thickened(ink.T, config.skew_rows)
    down = (_covered_by_full_windows(down_source, length) & down_source).T
    return across, down, _solid(ink, size)


def _groups(cells: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Bounding boxes (row0, col0, row1, col1, exclusive) of touching True cells."""
    seen = np.zeros_like(cells)
    boxes: list[tuple[int, int, int, int]] = []
    rows, cols = cells.shape
    for row, col in zip(*np.nonzero(cells), strict=True):
        if seen[row, col]:
            continue
        stack = [(int(row), int(col))]
        seen[row, col] = True
        top, left, bottom, right = int(row), int(col), int(row), int(col)
        while stack:
            r, c = stack.pop()
            top, left, bottom, right = min(top, r), min(left, c), max(bottom, r), max(right, c)
            for nr in (r - 1, r, r + 1):
                for nc in (c - 1, c, c + 1):
                    if 0 <= nr < rows and 0 <= nc < cols and cells[nr, nc] and not seen[nr, nc]:
                        seen[nr, nc] = True
                        stack.append((nr, nc))
        boxes.append((top, left, bottom + 1, right + 1))
    return boxes


def _runs(flags: np.ndarray) -> int:
    """How many separate stretches of True ``flags`` has."""
    if not flags.any():
        return 0
    edges = np.diff(flags.astype(np.int8))
    return int((edges == 1).sum()) + int(flags[0])


def _is_ruled_table(
    ink: np.ndarray, across: np.ndarray, down: np.ndarray, solid: np.ndarray
) -> bool:
    """Only rules that cross the whole box: at least three across and two down."""
    height, width = across.shape
    if height < 4 or width < 4:
        return False
    full_rows = across.sum(axis=1) >= 0.85 * width
    full_cols = down.sum(axis=0) >= 0.80 * height
    # A filled bar that crosses the box is a shaded header row, not a shape. Its
    # ink crosses the box even where white lettering breaks up the filled part.
    bars = ink.sum(axis=1) >= 0.85 * width
    shapes = int(solid[~bars].sum())
    return _runs(full_rows) >= 3 and _runs(full_cols) >= 2 and shapes <= 0.004 * height * width


def find_regions(
    gray: np.ndarray, page_width: float, page_height: float, config: RegionConfig | None = None
) -> list[Region]:
    """The drawn parts of a page, top to bottom, in points.

    ``gray`` is the page rendered in grey levels (0 black, 255 white) at any
    resolution; the boxes come back in points whatever that resolution was.
    Regions that would be shown to the model in overlapping strips are joined.
    """
    config = config or RegionConfig()
    if gray.ndim != 2 or gray.size == 0:
        return []
    height, width = gray.shape
    ink = ink_mask(gray, config)
    across, down, solid = drawn_mask(ink, config)
    drawn = across | down | solid
    if not drawn.any():
        return []

    cell = config.cell
    rows, cols = height // cell, width // cell
    if rows == 0 or cols == 0:
        return []
    cells = drawn[: rows * cell, : cols * cell].reshape(rows, cell, cols, cell).any(axis=(1, 3))
    # Join parts that are one cell apart: the bars of a chart, the boxes of a diagram.
    grown = cells.copy()
    grown[1:] |= cells[:-1]
    grown[:-1] |= cells[1:]
    grown[:, 1:] |= cells[:, :-1]
    grown[:, :-1] |= cells[:, 1:]

    to_x, to_y = page_width / width, page_height / height
    found: list[Region] = []
    for top, left, bottom, right in _groups(grown):
        # Shrink the grown box back to the cells that hold ink.
        inner = cells[top:bottom, left:right]
        inked_rows, inked_cols = np.nonzero(inner.any(axis=1))[0], np.nonzero(inner.any(axis=0))[0]
        if not len(inked_rows) or not len(inked_cols):
            continue
        y0, y1 = (top + inked_rows[0]) * cell, (top + inked_rows[-1] + 1) * cell
        x0, x1 = (left + inked_cols[0]) * cell, (left + inked_cols[-1] + 1) * cell
        box_width, box_height = (x1 - x0) * to_x, (y1 - y0) * to_y
        if (
            box_height < config.min_height * page_height
            or box_width < config.min_width * page_width
            or box_width * box_height < config.min_area * page_width * page_height
        ):
            continue
        found.append(
            Region(
                left=round(x0 * to_x, 1),
                top=round(y0 * to_y, 1),
                right=round(x1 * to_x, 1),
                bottom=round(y1 * to_y, 1),
                ruled_table=_is_ruled_table(
                    ink[y0:y1, x0:x1],
                    across[y0:y1, x0:x1],
                    down[y0:y1, x0:x1],
                    solid[y0:y1, x0:x1],
                ),
            )
        )
    return merge_regions(found, page_height, config)


def merge_regions(regions: list[Region], page_height: float, config: RegionConfig) -> list[Region]:
    """Join regions whose strips (the region plus what is shown around it) overlap."""
    reach = (config.band_above + config.band_below) * page_height
    merged: list[Region] = []
    for region in sorted(regions, key=lambda r: (r.top, r.left)):
        last = merged[-1] if merged else None
        if last is not None and region.top - last.bottom <= reach:
            merged[-1] = replace(
                last,
                left=min(last.left, region.left),
                right=max(last.right, region.right),
                bottom=max(last.bottom, region.bottom),
                ruled_table=last.ruled_table and region.ruled_table,
            )
        else:
            merged.append(region)
    return merged


def band(region: Region, page_height: float, config: RegionConfig) -> tuple[float, float]:
    """Top and bottom (points) of the strip of the page shown to the model for ``region``."""
    top = max(0.0, region.top - config.band_above * page_height)
    bottom = min(page_height, region.bottom + config.band_below * page_height)
    return top, bottom
