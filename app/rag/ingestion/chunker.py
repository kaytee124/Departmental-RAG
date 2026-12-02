"""Structure-aware chunking of page-by-page Markdown.

``chunk_pages`` is a generator: it reads ``(page_number, markdown)`` pairs and
yields each chunk as soon as it is complete, so memory use does not grow with
the document. It

* follows the heading path (``# A`` then ``## B`` gives ``"A > B"``) and stores
  it in ``TextChunk.section``, also for chunks on later pages of that section;
* ends a chunk at every page boundary, so ``TextChunk.page`` is exact, and
  carries the last ``overlap`` characters into the first chunk of the next page
  so a sentence that runs over the page break can still be found;
* never cuts a Markdown table row in half: a table that fits in one chunk stays
  whole, a longer one is split between rows with its header rows repeated. With
  ``compact_tables`` the spaces and dashes that only line the columns up are
  taken out first. A converter that pads every cell to the width of its column
  (Marker does) writes tables that are largely padding, a third to a half of
  the table text in the three files this was measured on, so fewer rows fit
  into a chunk;
* gives a figure description a chunk of its own, and repeats its label on every
  part when it is too long for one. The PDF converter can have a vision model
  describe a chart or a diagram; it marks that text with a first line that
  starts ``Figure (described from the image by <model>):``. Packed behind a
  page's last paragraph, the description is a small part of what the chunk's
  vector stands for, or lies beyond what the embedding model reads at all, and
  a question about the chart then does not find it. A passage cut from the
  middle of a long description still says that it is a machine's reading of a
  picture, not the document's own words;
* keeps code fences together and does not leave a heading stranded at the end
  of a chunk, away from the text it introduces.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(\S.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_TABLE_SEPARATOR = re.compile(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?$")
_INLINE_MARKUP = re.compile(r"[*_`]+|<[^>]+>")
_WHITESPACE = re.compile(r"\s")
_PADDING = re.compile(r"[ \t]{2,}")
_DASHES = re.compile(r"-{3,}")

# The label the PDF converter puts in front of a figure description
# (tools/pdf_convert/src/pdf_convert/figures.py). The two projects share no code,
# so the wording is repeated here; a test in tests/unit pins it.
FIGURE_LABEL = re.compile(r"^Figure \(described from the image by [^)\n]+\):")
# How every such label starts, for code that only needs to know whether a passage
# holds a figure description.
FIGURE_LABEL_START = "Figure (described from the image by "
# The label line is repeated on every part of a split description if it is no
# longer than this; a longer first line is cut back to the label itself.
_FIGURE_LABEL_LINE_MAX = 200

_HEADING_KIND = "heading"
_TABLE_KIND = "table"
_CODE_KIND = "code"
_FIGURE_KIND = "figure"
_TEXT_KIND = "text"
_OVERLAP_KIND = "overlap"

SECTION_MAX_CHARS = 300
# A heading starts a new chunk only when the current one already holds at least
# this share of chunk_size; shorter sections are packed together.
_MIN_SECTION_SHARE = 0.25


@dataclass(frozen=True)
class TextChunk:
    text: str
    page: int | None = None  # page the chunk's text is on; None for unpaged documents
    section: str | None = None  # heading path, e.g. "4. Finance > 4.2 Tax rules"


@dataclass
class _Block:
    kind: str
    text: str
    page: int | None
    section: str | None


def chunk_text(text: str, *, chunk_size: int = 1000, overlap: int = 100) -> list[str]:
    """Chunk one unpaged document and return only the text of each chunk."""
    return [c.text for c in chunk_pages([(None, text)], chunk_size=chunk_size, overlap=overlap)]


def chunk_pages(
    pages: Iterable[tuple[int | None, str]],
    *,
    chunk_size: int = 1000,
    overlap: int = 100,
    compact_tables: bool = False,
) -> Iterator[TextChunk]:
    """Yield chunks for a stream of ``(page_number, markdown)`` pairs."""
    size = max(int(chunk_size), 20)
    packer = _Packer(size, max(0, min(int(overlap), size // 2)))
    heading_path: list[tuple[int, str]] = []
    section: str | None = None

    for page, text in pages:
        if not text or not text.strip():
            continue
        for kind, block in _iter_blocks(text):
            if kind == _HEADING_KIND:
                match = _HEADING.match(block)
                level = len(match.group(1)) if match else 1
                title = _clean_heading(match.group(2) if match else block)
                while heading_path and heading_path[-1][0] >= level:
                    heading_path.pop()
                heading_path.append((level, title))
                section = _section_label(heading_path)
                yield from packer.start_section()
                yield from packer.add(_Block(kind, block, page, section))
            elif kind == _TABLE_KIND:
                if compact_tables:
                    block = _compact_table(block)
                for piece in _split_table(block, size):
                    yield from packer.add(_Block(kind, piece, page, section))
            elif kind == _CODE_KIND:
                for piece in _split_lines(block, size):
                    yield from packer.add(_Block(kind, piece, page, section))
            elif kind == _FIGURE_KIND:
                for piece in _split_figure(block, size):
                    yield from packer.add_alone(_Block(kind, piece, page, section))
            else:
                for piece in _split_long(block, size):
                    yield from packer.add(_Block(kind, piece, page, section))
        yield from packer.end_page()
    yield from packer.finish()


class _Packer:
    """Packs blocks into chunks of about ``size`` characters."""

    def __init__(self, size: int, overlap: int) -> None:
        self.size = size
        self.overlap = overlap
        self.blocks: list[_Block] = []
        self.length = 0
        self.tail = ""  # end of the previous chunk, waiting to prefix the next one

    def _append(self, block: _Block) -> None:
        self.length += len(block.text) + (2 if self.blocks else 0)
        self.blocks.append(block)

    def _take_trailing_headings(self) -> list[_Block]:
        headings: list[_Block] = []
        while self.blocks and self.blocks[-1].kind == _HEADING_KIND:
            headings.insert(0, self.blocks.pop())
        return headings

    def _restart_with(self, headings: list[_Block]) -> None:
        self.blocks = []
        self.length = 0
        for heading in headings:
            self._append(heading)
        if headings:
            self.tail = ""  # a new section does not start with the old one's last words

    def _emit(self, *, carry: bool) -> Iterator[TextChunk]:
        if not self.blocks:
            return
        last = self.blocks[-1]
        self.tail = _tail(last.text, self.overlap) if carry and last.kind == _TEXT_KIND else ""
        text = "\n\n".join(block.text for block in self.blocks).strip()
        # Page: where the chunk's first real content is (not a carried heading or
        # the overlap). Section: the one most of the chunk's text belongs to, so a
        # short lead-in before a heading does not hide the heading's section.
        anchor = next(
            (b for b in self.blocks if b.kind not in (_HEADING_KIND, _OVERLAP_KIND)),
            self.blocks[-1],
        )
        weights: dict[str | None, int] = {}
        for block in self.blocks:
            if block.kind != _OVERLAP_KIND:
                weights[block.section] = weights.get(block.section, 0) + len(block.text)
        section = max(weights, key=lambda key: weights[key]) if weights else anchor.section
        self.blocks = []
        self.length = 0
        if text:
            yield TextChunk(text=text, page=anchor.page, section=section)

    def add(self, block: _Block) -> Iterator[TextChunk]:
        if self.blocks and self.length + 2 + len(block.text) > self.size:
            headings = self._take_trailing_headings()
            if self.blocks:
                yield from self._emit(carry=True)
                self._restart_with(headings)
            else:
                # Only headings so far: they stay with the block they introduce.
                self._restart_with(headings)
        if not self.blocks and self.tail and block.kind == _TEXT_KIND:
            self._append(_Block(_OVERLAP_KIND, self.tail, block.page, block.section))
        self.tail = ""
        self._append(block)

    def add_alone(self, block: _Block) -> Iterator[TextChunk]:
        """Give ``block`` a chunk of its own, with a heading that stands right above it."""
        headings = self._take_trailing_headings()
        yield from self._emit(carry=False)
        self._restart_with(headings)
        self.tail = ""
        self._append(block)
        yield from self._emit(carry=False)

    def start_section(self) -> Iterator[TextChunk]:
        """Called before a heading is added."""
        if self.length >= self.size * _MIN_SECTION_SHARE:
            headings = self._take_trailing_headings()
            yield from self._emit(carry=False)
            self._restart_with(headings)

    def end_page(self) -> Iterator[TextChunk]:
        """Close the chunk at the page break; headings at the very bottom move on."""
        headings = self._take_trailing_headings()
        yield from self._emit(carry=True)
        self._restart_with(headings)

    def finish(self) -> Iterator[TextChunk]:
        yield from self._emit(carry=False)


def _iter_blocks(text: str) -> Iterator[tuple[str, str]]:
    """Split Markdown into ``(kind, text)`` blocks: heading, table, code or text."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    paragraph: list[str] = []
    index = 0
    total = len(lines)

    def take_paragraph() -> Iterator[tuple[str, str]]:
        if paragraph:
            block = "\n".join(paragraph).strip()
            paragraph.clear()
            if block:
                yield (_FIGURE_KIND if FIGURE_LABEL.match(block) else _TEXT_KIND), block

    while index < total:
        line = lines[index].rstrip()
        stripped = line.strip()

        fence = _FENCE.match(line)
        if fence:
            yield from take_paragraph()
            marker = fence.group(1)
            block = [line]
            index += 1
            while index < total:
                block.append(lines[index].rstrip())
                closing = lines[index].strip().startswith(marker)
                index += 1
                if closing:
                    break
            yield _CODE_KIND, "\n".join(block)
            continue

        if not stripped:
            yield from take_paragraph()
            index += 1
            continue

        if _HEADING.match(line):
            yield from take_paragraph()
            yield _HEADING_KIND, stripped
            index += 1
            continue

        if _is_table_line(stripped):
            end = index
            while end < total and _is_table_line(lines[end].strip()):
                end += 1
            if end - index >= 2:
                yield from take_paragraph()
                yield _TABLE_KIND, "\n".join(row.strip() for row in lines[index:end])
                index = end
                continue

        paragraph.append(line)
        index += 1
    yield from take_paragraph()


def _is_table_line(stripped: str) -> bool:
    return stripped.startswith("|") and stripped.count("|") >= 2


def _clean_heading(title: str) -> str:
    return " ".join(_INLINE_MARKUP.sub("", title).split())[:120]


def _section_label(path: list[tuple[int, str]]) -> str | None:
    label = " > ".join(title for _, title in path if title)
    return label[:SECTION_MAX_CHARS] or None


def _tail(text: str, overlap: int) -> str:
    """The last ``overlap`` characters of ``text``, starting at a word boundary."""
    if overlap <= 0:
        return ""
    if len(text) <= overlap:
        return text.strip()
    cut = text[-overlap:]
    boundary = _WHITESPACE.search(cut)
    if boundary and boundary.end() < len(cut):
        cut = cut[boundary.end() :]
    return cut.strip()


def _split_long(text: str, size: int) -> list[str]:
    """Split prose longer than ``size`` at sentence ends, else at spaces."""
    if len(text) <= size:
        return [text]
    pieces: list[str] = []
    rest = text
    while len(rest) > size:
        window = rest[:size]
        cut = max(window.rfind(". "), window.rfind("? "), window.rfind("! "), window.rfind("\n"))
        if cut < size // 2:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = size - 1  # one unbroken run of characters: cut it where it is
        piece = rest[: cut + 1].strip()
        if piece:
            pieces.append(piece)
        rest = rest[cut + 1 :]
    if rest.strip():
        pieces.append(rest.strip())
    return pieces


def _split_lines(text: str, size: int) -> list[str]:
    """Split a code block longer than ``size`` between lines."""
    if len(text) <= size:
        return [text]
    pieces: list[str] = []
    current: list[str] = []
    length = 0
    for line in text.split("\n"):
        if current and length + 1 + len(line) > size:
            pieces.append("\n".join(current))
            current, length = [], 0
        current.append(line)
        length += len(line) + 1
    if current:
        pieces.append("\n".join(current))
    return pieces


def _split_figure(text: str, size: int) -> list[str]:
    """Keep a figure description whole when it fits; otherwise split between its lines.

    Every piece starts with the description's label line, so that each chunk says
    it is a model's reading of a figure. A line longer than a chunk is cut at
    spaces, like prose.
    """
    if len(text) <= size:
        return [text]
    first, _, rest = text.partition("\n")
    label = FIGURE_LABEL.match(first)
    head = first if len(first) <= _FIGURE_LABEL_LINE_MAX or label is None else label.group(0)
    lines = [first[len(head) :].strip()] if head != first else []
    lines += rest.split("\n") if rest else []
    room = max(20, size - len(head) - 1)
    pieces: list[str] = []
    current: list[str] = []
    length = 0
    for line in lines:
        if not line.strip():
            continue
        for part in _split_long(line, room):
            if current and length + len(part) + 1 > room:
                pieces.append("\n".join([head, *current]))
                current, length = [], 0
            current.append(part)
            length += len(part) + 1
    if current:
        pieces.append("\n".join([head, *current]))
    return pieces or [head]


def _compact_table(text: str) -> str:
    """A Markdown table without the padding that lines its columns up.

    Runs of spaces become one space and the dashes of the separator row three per
    column. A table reads the same to a Markdown renderer and to a model, in fewer
    characters.
    """
    rows: list[str] = []
    for row in text.split("\n"):
        row = _PADDING.sub(" ", row.strip())
        rows.append(_DASHES.sub("---", row) if _TABLE_SEPARATOR.match(row) else row)
    return "\n".join(rows)


def _split_table(text: str, size: int) -> list[str]:
    """Keep a table whole when it fits; otherwise split between rows.

    Every piece starts with the table's header row and separator row, so a chunk
    from the middle of a long table still says what its columns mean.
    """
    if len(text) <= size:
        return [text]
    rows = text.split("\n")
    header = rows[:2] if len(rows) >= 2 and _TABLE_SEPARATOR.match(rows[1]) else []
    body = rows[len(header) :]
    header_length = sum(len(row) + 1 for row in header)

    pieces: list[str] = []
    current: list[str] = []
    length = header_length
    for row in body:
        if current and length + len(row) + 1 > size:
            pieces.append("\n".join([*header, *current]))
            current, length = [], header_length
        current.append(row)
        length += len(row) + 1
    if current:
        pieces.append("\n".join([*header, *current]))
    return pieces
