"""Figure descriptions in page text: how they are marked, and what can be checked.

A chart or a diagram has no text a search can find, so the converter can have a
vision model describe it and put the description into the page. That text is a
machine reading of a picture, not the document's own words, and a model can
misread a number. Every description therefore starts with a fixed label::

    Figure (described from the image by qwen2.5vl:7b): bar chart
    Title: Chargebacks received by site, Q2 2024
    Bokafu: 420
    Mesola: 388

The block is one paragraph: the label line, then the lines of the description
with no blank line between them. The backend's chunker keeps such a block
together where it can and repeats the label line when it has to split it, so a
retrieved passage always shows where its text came from.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

FIGURE_LABEL = "Figure (described from the image by {model}):"
_LABEL = re.compile(r"(?m)^Figure \(described from the image by ([^)\n]+)\):[ \t]*")
# 4,210.5 (thousands separators), or 4210.5; a comma that does not group three digits ends it.
_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_LIST_MARKER = re.compile(r"(?m)^[ \t]*(?:\d{1,2}[.)]|[-*\u2022])[ \t]+")


def label_description(model: str, description: str) -> str:
    """The page text for one described figure: the label, then the description's lines."""
    lines = [line.strip() for line in description.replace("\r", "\n").split("\n")]
    lines = [line for line in lines if line]
    return FIGURE_LABEL.format(model=model) + " " + "\n".join(lines)


def description_blocks(markdown: str) -> list[str]:
    """The text of every labelled figure description on a page, without the label."""
    blocks: list[str] = []
    for match in _LABEL.finditer(markdown or ""):
        end = markdown.find("\n\n", match.end())
        blocks.append(markdown[match.end() : end if end != -1 else len(markdown)].strip())
    return blocks


def without_labels(markdown: str) -> str:
    """The page text with the labels of its figure descriptions taken out.

    The label names a model, and a model's name can hold digits ("qwen2.5vl:7b").
    """
    return _LABEL.sub("", markdown or "")


def normalise_number(text: str) -> str | None:
    """``"4,210"`` -> ``"4210"``, ``"12.50"`` -> ``"12.5"``; ``None`` if it is not a number."""
    try:
        value = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None
    return format(value.normalize(), "f")


def numbers_in(text: str) -> list[str]:
    """Every number written in ``text``, normalised, in order. List markers are not numbers."""
    cleaned = _LIST_MARKER.sub("", text or "")
    found = (normalise_number(match.group(0)) for match in _NUMBER.finditer(cleaned))
    return [number for number in found if number is not None]


def unsupported_numbers(description: str, source_text: str) -> list[str]:
    """Numbers a description states that ``source_text`` does not contain.

    ``source_text`` is whatever is known to be printed in the figure: the text the
    PDF holds inside it, or the ground truth of a generated figure. A number that is
    not there was either misread or made up; a count the model worked out itself
    ("5 bars") lands here too, because it is not what the figure says.
    """
    known = set(numbers_in(source_text))
    return [number for number in numbers_in(description) if number not in known]
