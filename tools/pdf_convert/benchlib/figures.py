"""Charts and diagrams drawn as vector graphics, with what they show as ground truth.

Each ``draw_*`` function draws one figure inside a rectangle of a page and returns
the facts a reader can take from it:

``{"type": "value", "label": "Mobile", "value": "4,210"}``
    a data label printed next to a bar, a point or a pie slice
``{"type": "edge", "from": "A", "to": "B", "condition": "Yes", "directed": True}``
    an arrow of a flowchart, or a reporting line of an organisation chart

Every string drawn is kept in ``Canvas.printed``, so the numbers a description may
quote are known as well. All text is real text: on a page left as vector graphics
it is in the PDF's text layer, and the generator can turn the same drawing into a
picture (no text layer) or put it on a scanned page.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import pymupdf

INK = (0.12, 0.12, 0.12)
GRID = (0.80, 0.80, 0.80)
BOX_FILL = (0.90, 0.93, 0.97)
DECISION_FILL = (0.99, 0.93, 0.80)
END_FILL = (0.88, 0.95, 0.88)
PALETTE = [
    (0.16, 0.38, 0.62),
    (0.85, 0.47, 0.13),
    (0.30, 0.60, 0.35),
    (0.62, 0.25, 0.30),
    (0.45, 0.40, 0.65),
    (0.40, 0.40, 0.40),
    (0.75, 0.65, 0.20),
]


class Canvas:
    """Shapes and text of one figure. Shapes are drawn first, the text on top."""

    def __init__(self, page: pymupdf.Page, fonts: Any) -> None:
        self.page = page
        self.fonts = fonts
        self.shape = page.new_shape()
        self.writer = pymupdf.TextWriter(page.rect)
        self.printed: list[str] = []

    def text(
        self,
        x: float,
        y: float,
        text: str,
        *,
        font: str = "helv",
        size: float = 8.0,
        align: str = "l",
    ) -> None:
        """One line of text; ``y`` is the baseline, ``align`` is l, c or r."""
        width = self.fonts.width(text, font, size)
        if align == "c":
            x -= width / 2
        elif align == "r":
            x -= width
        self.writer.append((x, y), text, font=self.fonts.fonts[font], fontsize=size)
        self.printed.append(text)

    def label(
        self,
        cx: float,
        cy: float,
        text: str,
        *,
        width: float,
        font: str = "helv",
        size: float = 7.5,
    ) -> int:
        """Wrapped text centred on ``(cx, cy)``; returns the number of lines."""
        lines = self.fonts.wrap(text, font, size, width)
        leading = size * 1.22
        top = cy - (len(lines) - 1) * leading / 2 + size * 0.36
        for index, line in enumerate(lines):
            line_width = self.fonts.width(line, font, size)
            self.writer.append(
                (cx - line_width / 2, top + index * leading),
                line,
                font=self.fonts.fonts[font],
                fontsize=size,
            )
        self.printed.append(text)
        return len(lines)

    def line(self, points: list[tuple[float, float]], *, width: float = 0.8, color=INK) -> None:
        self.shape.draw_polyline(points)
        self.shape.finish(color=color, width=width, closePath=False)

    def arrow(self, points: list[tuple[float, float]], *, head: float = 5.5) -> None:
        """A polyline with an arrow head at its last point."""
        self.line(points)
        (x0, y0), (x1, y1) = points[-2], points[-1]
        angle = math.atan2(y1 - y0, x1 - x0)
        left = (x1 - head * math.cos(angle - 0.42), y1 - head * math.sin(angle - 0.42))
        right = (x1 - head * math.cos(angle + 0.42), y1 - head * math.sin(angle + 0.42))
        self.shape.draw_polyline([left, (x1, y1), right])
        self.shape.finish(color=INK, fill=INK, width=0.4, closePath=True)

    def box(self, rect: pymupdf.Rect, *, fill=BOX_FILL, rounded: bool = False) -> None:
        if rounded:
            self.shape.draw_rect(rect, radius=0.45)
        else:
            self.shape.draw_rect(rect)
        self.shape.finish(color=INK, fill=fill, width=0.8)

    def diamond(self, cx: float, cy: float, width: float, height: float) -> None:
        self.shape.draw_polyline(
            [
                (cx, cy - height / 2),
                (cx + width / 2, cy),
                (cx, cy + height / 2),
                (cx - width / 2, cy),
            ]
        )
        self.shape.finish(color=INK, fill=DECISION_FILL, width=0.8, closePath=True)

    def commit(self) -> None:
        self.shape.commit()
        self.writer.write_text(self.page, color=INK)


# --------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------


@dataclass
class ChartSpec:
    kind: str  # "bar", "line" or "pie"
    title: str
    labels: list[str]
    values: list[str]  # as printed next to the bar, point or slice
    numbers: list[float]  # the same values, for the geometry
    unit: str | None = None  # printed under the title, e.g. "GHS thousand"


def nice_ceiling(value: float) -> float:
    """The next round axis maximum at or above ``value``: 1, 2, 4, 5 or 8 times 10^k."""
    if value <= 0:
        return 1.0
    exponent = math.floor(math.log10(value))
    for mantissa in (1.0, 2.0, 4.0, 5.0, 8.0, 10.0):
        ceiling = mantissa * 10**exponent
        if ceiling >= value:
            return ceiling
    return 10.0 ** (exponent + 1)


def tick_text(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    return f"{value:,.1f}" if abs(value * 10 - round(value * 10)) < 1e-9 else f"{value:,.2f}"


def _axes(canvas: Canvas, rect: pymupdf.Rect, spec: ChartSpec) -> tuple[pymupdf.Rect, float]:
    """Title, unit, horizontal grid with tick labels and the two axes."""
    canvas.text((rect.x0 + rect.x1) / 2, rect.y0 + 12, spec.title, font="hebo", size=9.5, align="c")
    if spec.unit:
        canvas.text(rect.x0 + 4, rect.y0 + 27, spec.unit, size=7.5)
    plot = pymupdf.Rect(rect.x0 + 50, rect.y0 + 38, rect.x1 - 10, rect.y1 - 30)
    top = nice_ceiling(max(spec.numbers) * 1.08)
    for step in range(5):
        value = top * step / 4
        y = plot.y1 - plot.height * step / 4
        if step:
            canvas.line([(plot.x0, y), (plot.x1, y)], width=0.4, color=GRID)
        canvas.text(plot.x0 - 5, y + 2.6, tick_text(value), size=7.0, align="r")
    canvas.line([(plot.x0, plot.y0), (plot.x0, plot.y1), (plot.x1, plot.y1)], width=0.9)
    return plot, top


def draw_bar_chart(canvas: Canvas, rect: pymupdf.Rect, spec: ChartSpec) -> list[dict]:
    plot, top = _axes(canvas, rect, spec)
    slot = plot.width / len(spec.labels)
    bar = slot * 0.56
    for index, (label, value, number) in enumerate(
        zip(spec.labels, spec.values, spec.numbers, strict=True)
    ):
        x0 = plot.x0 + index * slot + (slot - bar) / 2
        height = plot.height * number / top
        canvas.shape.draw_rect(pymupdf.Rect(x0, plot.y1 - height, x0 + bar, plot.y1))
        canvas.shape.finish(color=INK, fill=PALETTE[0], width=0.4)
        centre = x0 + bar / 2
        canvas.text(centre, plot.y1 - height - 3.5, value, size=7.5, align="c")
        canvas.label(centre, plot.y1 + 12, label, width=slot - 4, size=7.5)
    return [
        {"type": "value", "label": label, "value": value}
        for label, value in zip(spec.labels, spec.values, strict=True)
    ]


def draw_line_chart(canvas: Canvas, rect: pymupdf.Rect, spec: ChartSpec) -> list[dict]:
    plot, top = _axes(canvas, rect, spec)
    slot = plot.width / len(spec.labels)
    points = [
        (plot.x0 + (index + 0.5) * slot, plot.y1 - plot.height * number / top)
        for index, number in enumerate(spec.numbers)
    ]
    canvas.line(points, width=1.4, color=PALETTE[0])
    for index, ((x, y), label, value) in enumerate(
        zip(points, spec.labels, spec.values, strict=True)
    ):
        canvas.shape.draw_circle((x, y), 2.4)
        canvas.shape.finish(color=PALETTE[0], fill=(1, 1, 1), width=1.0)
        # Keep the value clear of the line: y grows downwards, so a neighbour with a
        # smaller y is higher up and the line climbs towards it.
        climbs_left = index > 0 and points[index - 1][1] < y
        climbs_right = index + 1 < len(points) and points[index + 1][1] < y
        if climbs_left and climbs_right and plot.y1 - y >= 14:
            canvas.text(x, y + 12, value, size=7.5, align="c")  # a dip: underneath
        elif climbs_right:
            canvas.text(x - 5, y - 4.5, value, size=7.5, align="r")
        elif climbs_left:
            canvas.text(x + 5, y - 4.5, value, size=7.5, align="l")
        else:
            canvas.text(x, y - 6.5, value, size=7.5, align="c")  # a peak
        canvas.label(x, plot.y1 + 12, label, width=slot - 4, size=7.5)
    return [
        {"type": "value", "label": label, "value": value}
        for label, value in zip(spec.labels, spec.values, strict=True)
    ]


def draw_pie_chart(canvas: Canvas, rect: pymupdf.Rect, spec: ChartSpec) -> list[dict]:
    """Slices clockwise from twelve o'clock; label and share in a legend on the right."""
    canvas.text((rect.x0 + rect.x1) / 2, rect.y0 + 12, spec.title, font="hebo", size=9.5, align="c")
    if spec.unit:
        canvas.text(rect.x0 + 4, rect.y0 + 27, spec.unit, size=7.5)
    radius = min(rect.height - 50, rect.width * 0.44) / 2
    centre = pymupdf.Point(rect.x0 + rect.width * 0.30, rect.y0 + 34 + radius)
    total = sum(spec.numbers)
    point = pymupdf.Point(centre.x, centre.y - radius)
    for index, number in enumerate(spec.numbers):
        # A negative angle turns clockwise on the page (y grows downwards).
        point = canvas.shape.draw_sector(centre, point, -360.0 * number / total, fullSector=True)
        canvas.shape.finish(color=(1, 1, 1), fill=PALETTE[index % len(PALETTE)], width=0.8)
    legend_x = rect.x0 + rect.width * 0.60
    legend_y = centre.y - (len(spec.labels) - 1) * 9
    for index, (label, value) in enumerate(zip(spec.labels, spec.values, strict=True)):
        y = legend_y + index * 18
        canvas.shape.draw_rect(pymupdf.Rect(legend_x, y - 7, legend_x + 9, y + 2))
        canvas.shape.finish(color=INK, fill=PALETTE[index % len(PALETTE)], width=0.4)
        canvas.text(legend_x + 15, y, f"{label}: {value}", size=8.0)
    return [
        {"type": "value", "label": label, "value": value}
        for label, value in zip(spec.labels, spec.values, strict=True)
    ]


CHART_DRAWERS = {"bar": draw_bar_chart, "line": draw_line_chart, "pie": draw_pie_chart}


# --------------------------------------------------------------------------
# Flowchart
# --------------------------------------------------------------------------


@dataclass
class FlowNode:
    key: str
    label: str
    shape: str  # "start", "step", "decision" or "end"
    column: int  # 0 is the main path, 1 the side path
    row: int


@dataclass
class FlowSpec:
    title: str
    nodes: list[FlowNode]
    edges: list[tuple[str, str, str | None]] = field(default_factory=list)  # from, to, condition

    def node(self, key: str) -> FlowNode:
        return next(node for node in self.nodes if node.key == key)


ROW_PITCH = 50.0
MAIN_WIDTH, SIDE_WIDTH = 176.0, 150.0
STEP_HEIGHT, DECISION_HEIGHT = 27.0, 40.0


def flowchart_height(spec: FlowSpec) -> float:
    return 34 + (max(node.row for node in spec.nodes) + 1) * ROW_PITCH


def draw_flowchart(canvas: Canvas, rect: pymupdf.Rect, spec: FlowSpec) -> list[dict]:
    canvas.text((rect.x0 + rect.x1) / 2, rect.y0 + 12, spec.title, font="hebo", size=9.5, align="c")
    columns = (rect.x0 + rect.width * 0.34, rect.x0 + rect.width * 0.79)

    def centre(node: FlowNode) -> tuple[float, float]:
        return columns[node.column], rect.y0 + 34 + node.row * ROW_PITCH + ROW_PITCH / 2 - 6

    def half(node: FlowNode) -> tuple[float, float]:
        width = MAIN_WIDTH if node.column == 0 else SIDE_WIDTH
        height = DECISION_HEIGHT if node.shape == "decision" else STEP_HEIGHT
        return width / 2, height / 2

    for node in spec.nodes:
        cx, cy = centre(node)
        half_width, half_height = half(node)
        if node.shape == "decision":
            canvas.diamond(cx, cy, half_width * 2, half_height * 2)
            canvas.label(cx, cy, node.label, width=half_width * 1.25, size=7.2)
        else:
            canvas.box(
                pymupdf.Rect(cx - half_width, cy - half_height, cx + half_width, cy + half_height),
                fill=END_FILL if node.shape in ("start", "end") else BOX_FILL,
                rounded=node.shape in ("start", "end"),
            )
            canvas.label(cx, cy, node.label, width=half_width * 2 - 10, size=7.5)

    for start_key, end_key, condition in spec.edges:
        start, end = spec.node(start_key), spec.node(end_key)
        (sx, sy), (ex, ey) = centre(start), centre(end)
        (shw, shh), (ehw, ehh) = half(start), half(end)
        if start.column == end.column:
            # Down the same column.
            canvas.arrow([(sx, sy + shh), (ex, ey - ehh)])
            if condition:
                canvas.text(sx + 5, sy + shh + 8.5, condition, font="hebo", size=7.2)
        elif start.column == 0:
            # Out of the main path to the side, on the same row.
            canvas.arrow([(sx + shw, sy), (ex - ehw, ey)])
            if condition:
                canvas.text(sx + shw + 5, sy - 3.5, condition, font="hebo", size=7.2)
        else:
            # From the side path back into the main path: down, then left.
            canvas.arrow([(sx, sy + shh), (sx, ey), (ex + ehw, ey)])
            if condition:
                canvas.text(sx + 5, sy + shh + 8.5, condition, font="hebo", size=7.2)
    return [
        {
            "type": "edge",
            "from": spec.node(start).label,
            "to": spec.node(end).label,
            "condition": condition,
            "directed": True,
        }
        for start, end, condition in spec.edges
    ]


# --------------------------------------------------------------------------
# Organisation chart
# --------------------------------------------------------------------------


@dataclass
class OrgNode:
    role: str
    name: str
    children: list[OrgNode] = field(default_factory=list)


@dataclass
class OrgSpec:
    title: str
    root: OrgNode


ORG_BOX_HEIGHT = 30.0


def org_chart_height(spec: OrgSpec) -> float:
    deepest = max((len(head.children) for head in spec.root.children), default=0)
    return 34 + ORG_BOX_HEIGHT + 26 + ORG_BOX_HEIGHT + deepest * (ORG_BOX_HEIGHT + 10) + 8


def draw_org_chart(canvas: Canvas, rect: pymupdf.Rect, spec: OrgSpec) -> list[dict]:
    """The root on top, its direct reports in a row, their teams stacked below each."""
    canvas.text((rect.x0 + rect.x1) / 2, rect.y0 + 12, spec.title, font="hebo", size=9.5, align="c")

    def person(cx: float, top: float, width: float, node: OrgNode, fill) -> pymupdf.Rect:
        box = pymupdf.Rect(cx - width / 2, top, cx + width / 2, top + ORG_BOX_HEIGHT)
        canvas.box(box, fill=fill)
        canvas.label(cx, top + 10, node.role, width=width - 8, font="hebo", size=7.2)
        canvas.text(cx, top + ORG_BOX_HEIGHT - 5, node.name, size=7.0, align="c")
        return box

    heads = spec.root.children
    slot = rect.width / len(heads)
    root_top = rect.y0 + 28
    root_box = person((rect.x0 + rect.x1) / 2, root_top, 150, spec.root, END_FILL)
    head_top = root_box.y1 + 26
    bar_y = root_box.y1 + 13
    centres = [rect.x0 + (index + 0.5) * slot for index in range(len(heads))]
    canvas.line([((rect.x0 + rect.x1) / 2, root_box.y1), ((rect.x0 + rect.x1) / 2, bar_y)])
    canvas.line([(centres[0], bar_y), (centres[-1], bar_y)])
    facts: list[dict] = []

    def edge(parent: OrgNode, child: OrgNode) -> None:
        facts.append(
            {
                "type": "edge",
                "from": parent.role,
                "to": child.role,
                "condition": None,
                "directed": False,
            }
        )

    def holder(node: OrgNode) -> None:
        facts.append({"type": "value", "label": node.role, "value": node.name})

    holder(spec.root)
    for cx, head in zip(centres, heads, strict=True):
        canvas.line([(cx, bar_y), (cx, head_top)])
        head_width = min(134.0, slot - 14)
        head_box = person(cx, head_top, head_width, head, BOX_FILL)
        edge(spec.root, head)
        holder(head)
        spine_x = head_box.x0 + 9
        leaf_width = head_width - 16
        leaf_centre = spine_x + 9 + leaf_width / 2
        last_y = head_box.y1
        for index, leaf in enumerate(head.children):
            top = head_box.y1 + 10 + index * (ORG_BOX_HEIGHT + 10)
            box = person(leaf_centre, top, leaf_width, leaf, (1, 1, 1))
            last_y = (box.y0 + box.y1) / 2
            canvas.line([(spine_x, last_y), (box.x0, last_y)])
            edge(head, leaf)
            holder(leaf)
        if head.children:
            canvas.line([(spine_x, head_box.y1), (spine_x, last_y)])
    return facts
