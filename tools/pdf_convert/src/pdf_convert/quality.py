"""Quality gate: decide whether a page's Markdown can be trusted.

A page trips the gate when it has visible ink but the engine returned fewer than
``min_chars`` characters, or when the text is mostly garbled. Tripped pages are
escalated to the VLM engine when one is configured. Both checks are cheap
heuristics: they catch the common failures (image-only scans, broken font
encodings) and are not a substitute for an OCR confidence score.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from typing import Any

GATE_NO_TEXT = "no_text"
GATE_LOW_TEXT = "low_text"
GATE_GARBLED = "garbled"

_IMAGE_LINK = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_HTML_TAG = re.compile(r"<[^>]{1,200}>")
_CID_TOKEN = re.compile(r"\(cid:\d+\)")
_MARKUP_CHARS = re.compile(r"[|#*_`>~\-=:+\\]")
# Dot leaders in a table of contents, rules, underscores in forms: a run of one
# punctuation character says nothing about whether the text is readable.
_PUNCT_RUN = re.compile(r"([^\w\s\ufffd\ue000-\uf8ff])(?:\s?\1){2,}")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_VOWELS = frozenset("aeiouyAEIOUY")


@dataclass(frozen=True)
class GateConfig:
    min_chars: int = 30  # fewer visible characters than this on an inked page is suspicious
    garbled_threshold: float = 0.5  # share of unreadable characters/words that means "garbled"
    ink_scale: float = 0.5  # render scale for the ink check (0.5 = 36 dpi)
    ink_level_delta: int = 60  # grey levels away from the page background that count as ink
    ink_fraction: float = 0.0015  # share of ink pixels above which the page has content
    # Top and bottom share of the page left out of the ink check, so a page that
    # carries only a running header and footer counts as blank.
    ink_margin: float = 0.08

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def visible_text(markdown: str) -> str:
    """Markdown with image links, HTML tags and whitespace removed."""
    text = _IMAGE_LINK.sub("", markdown)
    text = _HTML_TAG.sub("", text)
    return "".join(text.split())


def visible_chars(markdown: str) -> int:
    return len(visible_text(markdown))


def garbled_score(markdown: str) -> float:
    """0.0 for clean text, 1.0 for text that is entirely unreadable.

    Two signals, the worse one wins:

    * characters that never belong in extracted text: U+FFFD, private-use and
      unassigned code points, control characters, ``(cid:N)`` placeholders;
    * for Latin-script text, the share of words that cannot be words
      (no vowel, or longer than 30 letters). Other scripts skip this signal.
    """
    text = _PUNCT_RUN.sub(" ", _CID_TOKEN.sub("\ufffd", markdown))
    compact = visible_text(text)
    if not compact:
        return 0.0

    bad = 0
    for char in compact:
        if char == "\ufffd":
            bad += 1
            continue
        category = unicodedata.category(char)
        if category in ("Co", "Cn", "Cs", "Cc"):
            bad += 1
    bad_share = bad / len(compact)

    # Symbol soup: after removing Markdown punctuation almost nothing is a
    # letter or a digit.
    body = _MARKUP_CHARS.sub("", compact)
    alnum_share = sum(1 for char in body if char.isalnum()) / len(body) if body else 1.0
    symbol_share = 1.0 - alnum_share if len(body) >= 20 else 0.0

    words = _WORD.findall(text)
    latin = [w for w in words if w.isascii() and len(w) >= 3]
    word_share = 0.0
    if len(latin) >= 8 and len(latin) >= 0.5 * len(words):
        implausible = sum(1 for w in latin if len(w) > 30 or not (_VOWELS & set(w)))
        word_share = implausible / len(latin)

    return max(bad_share, word_share, symbol_share if symbol_share > 0.7 else 0.0)


def assess(markdown: str, config: GateConfig) -> str | None:
    """Return why the text is suspicious, or ``None`` when it passes."""
    count = visible_chars(markdown)
    if count == 0:
        return GATE_NO_TEXT
    if garbled_score(markdown) >= config.garbled_threshold:
        return GATE_GARBLED
    if count < config.min_chars:
        return GATE_LOW_TEXT
    return None


def ink_fraction(grey_pixels: Any, config: GateConfig) -> float:
    """Share of body pixels that differ clearly from the page background.

    ``grey_pixels`` is a 2-D (or H x W x 1) uint8 array. The background is the
    median grey level, so dark pages with light text are handled too. The top
    and bottom ``ink_margin`` of the page are ignored.
    """
    import numpy as np

    pixels = np.asarray(grey_pixels)
    if pixels.ndim == 3:
        pixels = pixels[..., 0]
    margin = int(pixels.shape[0] * config.ink_margin)
    if margin and pixels.shape[0] > 2 * margin:
        pixels = pixels[margin : pixels.shape[0] - margin]
    if pixels.size == 0:
        return 0.0
    background = int(np.median(pixels))
    delta = np.abs(pixels.astype(np.int16) - background)
    return float((delta > config.ink_level_delta).mean())
