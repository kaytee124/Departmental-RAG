"""Score converted pages against the generated ground truth.

Definitions (all on normalised text: NFKC, lower case, letters and digits only,
thousands separators removed, the running header and footer taken out):

word recall      share of the true words of a page found in the output (bag of
                 words, so reading order does not matter)
CER              edit distance between the true text and the output, divided by
                 the length of the true text, capped at 1 (reading order matters)
cell text        share of true table cells whose text appears in the output
cell structure   share of true table cells that come back as a cell of a
                 Markdown or HTML table (the row and column structure survived)
cell header      share of chosen table cells (``cell_facts``) that a reader of
                 the output can attach to the first cell of their row and to
                 their own header, so that the reader knows what the value is.
                 The header is a column header, or the heading of a block of
                 labelled rows. A table row written as one row per printed line
                 counts: the reader pieces it together
cell whole row   share of those cells that come back in one output table row
                 together with the first cell of their row: nothing to piece
                 together
cell value       share of those cells whose text is in the output at all,
                 wherever it is: what is left when the table structure is lost
answer found     the planted answer value appears in the output
facts found      share of a page's facts whose evidence is all in the output: the
                 answer and what it belongs to, e.g. a reference and its amount
figure facts     share of what a chart or diagram shows that the output states:
                 a data label within 12 words of its value, or the two ends of
                 an arrow on one line, at most 4 words apart and in its direction
                 (8 words, either way round, for a link without direction such
                 as a reporting line: "Lead: J. Smith, reports to Head")
numbers not in   numbers in a figure description that are not printed in the
the figure       figure: misread or made up, or a count the model added
arrows not in    arrows a figure description states that the figure does not
the figure       have: between two boxes no arrow joins, the wrong way round, or
                 with a label (Yes, No) that no arrow between those boxes carries
numbers not on   numbers anywhere in the output that the page does not show: a
the page         figure cut short ("65" for 652), a misread digit, an invented
                 value. Only for generated policy pages, where all of the page
                 is known

A page that is failed, empty or missing scores recall 0 and CER 1: lost pages
count against the engine.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from statistics import mean
from typing import Any

from rapidfuzz.distance import Levenshtein

from pdf_convert.figures import description_blocks, numbers_in, without_labels

_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_TAG = re.compile(r"<[^>]{0,200}>")
_DIGIT_SEPARATOR = re.compile(r"(?<=\d),(?=\d)")
_TOKEN = re.compile(r"[a-z0-9]+")
_HTML_CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.I | re.S)
_HTML_TABLE = re.compile(r"<table\b.*?</table>", re.I | re.S)
_HTML_ROW = re.compile(r"<tr\b.*?</tr>", re.I | re.S)
_HTML_SPAN_CELL = re.compile(r"<t[dh]\b([^>]*)>(.*?)</t[dh]>", re.I | re.S)
_SPAN = re.compile(r"(col|row)span\s*=\s*[\"']?(\d+)", re.I)
_SEPARATOR_ROW = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")

_ARROW = re.compile(r"\s*(?:-+>|=+>|→)\s*")
_TRAILING_BRACKET = re.compile(r"\(([^()]{1,40})\)\s*$")
_LINE_LEAD = re.compile(
    r"^\s*(?:[-*\u2022]\s+|\d{1,2}[.)]\s+)?(?:(?:description|flow|path|arrows?)\s*:\s*)?", re.I
)

VALUE_WINDOW = 12  # words between a data label and its value
EDGE_GAP = 4  # words between the two ends of an arrow: "A -> B", "A leads to B"
LINK_GAP = 8  # ... and of a link without direction: "A: J. Smith, reports to B"


def tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text or "")
    text = _IMAGE.sub(" ", text)
    text = _TAG.sub(" ", text)
    text = _DIGIT_SEPARATOR.sub("", text)
    return _TOKEN.findall(text.lower())


def remove_sequence(items: list[str], sequence: Sequence[str]) -> list[str]:
    """Drop the first occurrence of ``sequence`` from ``items``."""
    size = len(sequence)
    if not size:
        return items
    first = sequence[0]
    for start in range(len(items) - size + 1):
        if items[start] == first and items[start : start + size] == list(sequence):
            return items[:start] + items[start + size :]
    return items


def word_recall(truth: Sequence[str], output: Sequence[str]) -> float:
    if not truth:
        return 1.0
    have = Counter(output)
    found = sum(min(n, have[word]) for word, n in Counter(truth).items())
    return found / len(truth)


def character_error_rate(truth: Sequence[str], output: Sequence[str]) -> float:
    reference = " ".join(truth)
    if not reference:
        return 0.0 if not output else 1.0
    distance = Levenshtein.distance(reference, " ".join(output))
    return min(1.0, distance / len(reference))


def contains(haystack: str, needle: str) -> bool:
    return bool(needle) and f" {needle} " in haystack


def output_cells(markdown: str) -> Counter[str]:
    """Normalised cell texts of every Markdown pipe table and HTML table."""
    cells: Counter[str] = Counter()
    for line in (markdown or "").splitlines():
        if "|" not in line or _SEPARATOR_ROW.match(line):
            continue
        for cell in line.strip().strip("|").split("|"):
            text = " ".join(tokens(cell))
            if text:
                cells[text] += 1
    for match in _HTML_CELL.finditer(markdown or ""):
        text = " ".join(tokens(match.group(1)))
        if text:
            cells[text] += 1
    return cells


def normal(text: str) -> str:
    """``text`` as its tokens joined by single spaces: what all comparisons are made on."""
    return " ".join(tokens(text))


def has_all(joined: str, evidence: Iterable[str]) -> bool:
    """Every string of ``evidence`` is in ``joined`` (tokens, with a space at each end)."""
    return all(contains(joined, normal(item)) for item in evidence)


def positions(sequence: Sequence[str], words: Sequence[str]) -> list[int]:
    """The start of every occurrence of ``words`` in ``sequence``."""
    size = len(words)
    if not size:
        return []
    first = words[0]
    return [
        start
        for start in range(len(sequence) - size + 1)
        if sequence[start] == first and list(sequence[start : start + size]) == list(words)
    ]


def value_fact_found(output: Sequence[str], label: str, value: str) -> bool:
    """The value is in the output with its label at most ``VALUE_WINDOW`` words away."""
    label_words, value_words = tokens(label), tokens(value)
    for at in positions(output, value_words):
        for label_at in positions(output, label_words):
            gap = (
                at - (label_at + len(label_words))
                if at >= label_at
                else label_at - (at + len(value_words))
            )
            if gap <= VALUE_WINDOW:
                return True
    return False


def edge_fact_found(lines: Sequence[Sequence[str]], fact: dict[str, Any]) -> bool:
    """Both ends of an arrow on one line, close together, and its condition next to them.

    A directed arrow has to name its start first: "A -> B (Yes)", "A, if yes, B".
    A reporting line may be written either way round.
    """
    start, end = tokens(fact["from"]), tokens(fact["to"])
    condition = tokens(fact.get("condition") or "")
    directed = fact.get("directed", True)
    reach = (EDGE_GAP if directed else LINK_GAP) + len(condition)
    for line in lines:
        for start_at in positions(line, start):
            for end_at in positions(line, end):
                if end_at >= start_at:
                    gap = end_at - (start_at + len(start))
                elif directed:
                    continue
                else:
                    gap = start_at - (end_at + len(end))
                if gap < 0 or gap > reach:
                    continue
                first = min(start_at, end_at)
                last = max(start_at + len(start), end_at + len(end))
                near = line[max(0, first - 3) : last + 3 + len(condition)]
                if condition and not positions(near, condition):
                    continue
                return True
    return False


def figure_fact_found(
    output: Sequence[str], lines: Sequence[Sequence[str]], fact: dict[str, Any]
) -> bool:
    if fact["type"] == "edge":
        return edge_fact_found(lines, fact)
    return value_fact_found(output, fact["label"], fact["value"])


def stated_edges(description: str, conditions: Collection[str]) -> list[tuple[str, str, str]]:
    """Every arrow a description states, as (from, to, condition), all normalised.

    ``A -> B -> C`` states two arrows. A bracket at the end of a box, ``Paid? (Yes)``,
    is the label of the arrow that leaves it when its text is one of ``conditions``
    (the labels the figure's arrows carry); any other bracket belongs to the box.
    The condition is ``""`` for an arrow without a label.
    """
    edges: list[tuple[str, str, str]] = []
    for line in description.splitlines():
        if "->" not in line and "→" not in line:
            continue
        boxes: list[tuple[str, str]] = []
        for index, part in enumerate(_ARROW.split(line)):
            part = part.strip()
            if index == 0:
                part = _LINE_LEAD.sub("", part)
            condition = ""
            bracket = _TRAILING_BRACKET.search(part)
            if bracket and normal(bracket.group(1)) in conditions:
                condition = normal(bracket.group(1))
                part = part[: bracket.start()]
            boxes.append((normal(part), condition))
        for (start, condition), (end, _unused) in zip(boxes, boxes[1:], strict=False):
            if start and end:
                edges.append((start, end, condition))
    return edges


def edges_not_in_figure(
    description: str, figures: Sequence[dict[str, Any]]
) -> tuple[int, list[str]]:
    """How many arrows a description states, and which of them the figures do not have.

    An arrow is wrong when no arrow joins those two boxes (in that direction, for a
    directed one), or when it carries a label that none of the arrows between those
    two boxes carries. Box texts have to be copied as printed to count as the box.
    """
    known: dict[tuple[str, str], set[str]] = {}
    for figure in figures:
        for fact in figure["facts"]:
            if fact["type"] != "edge":
                continue
            start, end = normal(fact["from"]), normal(fact["to"])
            condition = normal(fact.get("condition") or "")
            known.setdefault((start, end), set()).add(condition)
            if not fact.get("directed", True):
                known.setdefault((end, start), set()).add(condition)
    if not known:
        return 0, []
    conditions = {condition for found in known.values() for condition in found if condition}
    stated = stated_edges(description, conditions)
    wrong = [
        f"{start} -> {end}" + (f" ({condition})" if condition else "")
        for start, end, condition in stated
        if (start, end) not in known or (condition and condition not in known[(start, end)])
    ]
    return len(stated), wrong


def _html_grid(table: str) -> list[list[str]]:
    """Rows of an HTML table, with a cell that spans rows or columns put in its first place."""
    grid: list[list[str]] = []
    covered: dict[int, int] = {}  # column -> rows below that a rowspan still covers
    for row_match in _HTML_ROW.finditer(table):
        cells = _HTML_SPAN_CELL.findall(row_match.group(0))
        row: list[str] = []
        following: dict[int, int] = {}
        taken = 0
        while taken < len(cells) or covered.get(len(row), 0) > 0:
            column = len(row)
            if covered.get(column, 0) > 0:
                row.append("")
                if covered[column] > 1:
                    following[column] = covered[column] - 1
                continue
            attributes, inner = cells[taken]
            taken += 1
            spans = {name.lower(): int(size) for name, size in _SPAN.findall(attributes)}
            for offset in range(max(1, spans.get("col", 1))):
                row.append(normal(inner) if offset == 0 else "")
                if spans.get("row", 1) > 1:
                    following[column + offset] = spans["row"] - 1
        covered = following
        grid.append(row)
    return grid


_HEADING_LINE_MAX = 200  # a longer line above a row is a paragraph, not a heading


def _pipe_row(line: str) -> list[str] | None:
    """The normalised cells of a Markdown table line; None for a separator or another line."""
    if "|" not in line or _SEPARATOR_ROW.match(line):
        return None
    return [normal(cell) for cell in line.strip().strip("|").split("|")]


def output_tables(markdown: str) -> list[list[list[str]]]:
    """Every Markdown pipe table and HTML table of a page, as rows of normalised cells."""
    tables: list[list[list[str]]] = []
    text = markdown or ""
    for match in _HTML_TABLE.finditer(text):
        grid = _html_grid(match.group(0))
        if grid:
            tables.append(grid)
    current: list[list[str]] = []
    for line in [*_HTML_TABLE.sub("", text).splitlines(), ""]:
        if "|" in line:
            row = _pipe_row(line)
            if row is not None:
                current.append(row)
        elif current:
            tables.append(current)
            current = []
    return tables


def _filled(row: Sequence[str]) -> list[str]:
    """A header row with each empty cell taking the text to its left (a merged header cell)."""
    filled: list[str] = []
    for cell in row:
        filled.append(cell or (filled[-1] if filled else ""))
    return filled


def _spanning(row: Sequence[str]) -> str | None:
    """The text of a row whose first cell is its only filled one: a title, not a header."""
    filled = [cell for cell in row if cell]
    return filled[0] if len(filled) == 1 and row and row[0] else None


def _rows_of(table: Sequence[Sequence[str]], key: str) -> list[tuple[int, int]]:
    """Where ``key`` starts a row of ``table``: ``(first, last)`` output rows of its label.

    The label is one cell of an output row (then ``first == last``), or it is
    spelled by the first cells of rows that follow each other: a converter that
    writes every printed line of a table as a row of its own breaks a label that
    wraps ("File integrity" / "checking" / "software") over as many rows.
    """
    found = [(index, index) for index, row in enumerate(table) if key in row[1:]]
    for first in range(len(table)):
        spelled = ""
        for last in range(first, len(table)):
            cell = table[last][0] if table[last] else ""
            spelled = f"{spelled} {cell}".strip()
            if not cell or not f"{key} ".startswith(f"{spelled} "):
                break
            if spelled == key:
                found.append((first, last))
                break
    return found


def _through_continuations(table: Sequence[Sequence[str]], last: int) -> int:
    """The last output row of the table row that ends its label at ``last``.

    A row with an empty first cell continues the row above it: the later lines of
    a tall cell, written as rows of their own.
    """
    while last + 1 < len(table) and table[last + 1] and not table[last + 1][0]:
        last += 1
    return last


def _under_column_headers(markdown: str, facts: Sequence[dict[str, Any]]) -> dict[int, bool]:
    """The ``facts`` an output table shows in their row and under ``header``.

    Keys are indexes into ``facts``; the value says whether the cell was found in
    the one output row that holds the row's label, without piecing rows together.

    In each output table the rows above the first known row are its header rows;
    a row with text in its first cell only is a title and says nothing about a
    column. A cell counts when it is in the column whose header rows hold every
    part of ``header``, in the row of the fact's ``row``, and contains the value.
    """
    keys = {normal(fact["row"]) for fact in facts}
    found: dict[int, bool] = {}
    for table in output_tables(markdown):
        places = {key: _rows_of(table, key) for key in keys}
        starts = [first for rows in places.values() for first, _last in rows]
        if not starts:
            continue
        headers = [_filled(row) for row in table[: min(starts)] if _spanning(row) is None]
        for index, fact in enumerate(facts):
            value = normal(fact["value"])
            path = [normal(part) for part in fact["header"]]
            for first, last in places[normal(fact["row"])]:
                rows = table[first : _through_continuations(table, last) + 1]
                for column in range(max(len(row) for row in rows)):
                    cells = [row[column] for row in rows if column < len(row) and row[column]]
                    above = " ".join(header[column] for header in headers if column < len(header))
                    if not contains(f" {' '.join(cells)} ", value) or not all(
                        contains(f" {above} ", part) for part in path
                    ):
                        continue
                    in_one_row = first == last and column < len(rows[0])
                    whole = in_one_row and contains(f" {rows[0][column]} ", value)
                    found[index] = found.get(index, False) or whole
    return found


def _reading_order(markdown: str) -> list[tuple[str | None, str]]:
    """The page from top to bottom, tables in their place.

    A line of text is ``(None, the line)``; a table row is ``(its first cell, its
    other cells)``, normalised.
    """
    entries: list[tuple[str | None, str]] = []

    def add_lines(text: str) -> None:
        for line in text.splitlines():
            row = _pipe_row(line)
            if row is not None:
                entries.append((row[0], " ".join(cell for cell in row[1:] if cell)))
            elif line.strip() and "|" not in line:
                entries.append((None, line))

    text = markdown or ""
    position = 0
    for match in _HTML_TABLE.finditer(text):
        add_lines(text[position : match.start()])
        for row in _html_grid(match.group(0)):
            if row:
                entries.append((row[0], " ".join(cell for cell in row[1:] if cell)))
        position = match.end()
    add_lines(text[position:])
    return entries


def _label_pattern(label: str) -> re.Pattern[str]:
    """A line of text that starts with ``label``: "Clear: ...", "## Purge:", "**Notes:** ..."."""
    words = r"[\W_]+".join(re.escape(word) for word in tokens(label))
    end = r"[\s*_]*:" if label.rstrip().endswith(":") else r"[\W_]*$"
    return re.compile(rf"^[\W_]*{words}{end}", re.I)


def labelled_blocks(
    markdown: str, labels: Sequence[str]
) -> list[tuple[str, dict[str, tuple[str | None, str]]]]:
    """Blocks of labelled rows from top to bottom: ``(heading, {label: row})``.

    Some tables are a list of blocks: a heading ("Floppies") over rows that each
    start with a label ("Clear:", "Purge:", "Destroy:", "Notes:"). A converter may
    write such a table as one table, as a table per block, or as lines of text
    ("Clear: ..."), and a reader attaches a row to its heading in each of these
    forms. ``labels`` are the row labels in the order the rows come in.

    A block starts at a label that does not come later in ``labels`` than the
    label before it. Its heading is the line or table row directly above that
    label. What follows a label, up to the next label, is the text of its row.
    A row is ``(the other cells of the output table row that holds the label, all
    of its text)``; the first is None for a label that is not in a table.
    """
    order = {normal(label): rank for rank, label in enumerate(labels)}
    patterns = {normal(label): _label_pattern(label) for label in labels}
    blocks: list[tuple[str, dict[str, tuple[str | None, str]]]] = []
    above = ""  # the entry before this one, when it can be a heading
    last = ""  # the label whose row is being read
    for first, text in _reading_order(markdown):
        label, rest = "", ""
        if first is None:
            whole = normal(text)
            for name, pattern in patterns.items():
                match = pattern.match(text)
                if match:
                    label, rest = name, normal(text[match.end() :])
                    break
        else:
            whole = f"{first} {text}".strip()
            if first in order:
                label, rest = first, text
        if not label:
            if last:
                rows = blocks[-1][1]
                rows[last] = (rows[last][0], f"{rows[last][1]} {whole}".strip())
            above = whole if first is not None or len(text) <= _HEADING_LINE_MAX else ""
            continue
        if not last or order[label] <= order[last]:
            blocks.append((above, {}))
        blocks[-1][1][label] = (None if first is None else rest, rest)
        last, above = label, ""
    return blocks


def _under_block_headings(markdown: str, facts: Sequence[dict[str, Any]]) -> dict[int, bool]:
    """The ``facts`` the output shows in their row and under ``section``.

    Keys are indexes into ``facts``; the value says whether the cell was found in
    the one output table row that holds the row's label.
    """
    found: dict[int, bool] = {}
    blocks: dict[tuple[str, ...], list[tuple[str, dict[str, tuple[str | None, str]]]]] = {}
    for index, fact in enumerate(facts):
        labels = tuple(fact.get("labels") or ())
        row, value, section = (normal(fact[key]) for key in ("row", "value", "section"))
        if row not in {normal(label) for label in labels}:
            continue  # without the labels of its block a row cannot be told from a heading
        if labels not in blocks:
            blocks[labels] = labelled_blocks(markdown, labels)
        for heading, rows in blocks[labels]:
            own, everything = rows.get(row, (None, ""))
            if contains(f" {heading} ", section) and contains(f" {everything} ", value):
                whole = own is not None and contains(f" {own} ", value)
                found[index] = found.get(index, False) or whole
    return found


def cells_attached(markdown: str, cell_facts: Sequence[dict[str, Any]]) -> dict[int, bool]:
    """The ``cell_facts`` a reader of the output can attach to their row and header.

    A fact is ``{"row": first cell of its row, "value": text in the cell}`` plus
    what names the cell, one of:

    ``"header"``   the column header from the top down (``["2024", "Opening (GHS)"]``
                   under a merged header cell). The cell has to come back in a
                   table: only a table says which column a value is in.
    ``"section"``  the heading of the block of labelled rows the cell is in
                   ("Floppies" above "Clear:", "Purge:", "Destroy:"), with
                   ``"labels"``, the row labels of such a block in their order.
                   Read from top to bottom, so a block written as lines of text
                   counts like one written as a table: see ``labelled_blocks``.

    A fact that names neither never counts. Keys are indexes into ``cell_facts``.
    The value is True when the cell came back in one output table row together
    with its row label, and False when the reader has to piece the row together:
    a tall cell written as one table row per printed line, a row label broken
    over such rows, or a table written as lines of text.
    """
    columns = [(i, fact) for i, fact in enumerate(cell_facts) if not fact.get("section")]
    blocks = [(i, fact) for i, fact in enumerate(cell_facts) if fact.get("section")]
    columns = [(i, fact) for i, fact in columns if fact.get("header")]
    found = {
        columns[i][0]: whole
        for i, whole in _under_column_headers(markdown, [f for _, f in columns]).items()
    }
    found.update(
        (blocks[i][0], whole)
        for i, whole in _under_block_headings(markdown, [f for _, f in blocks]).items()
    )
    return found


def cells_under_header(markdown: str, cell_facts: Sequence[dict[str, Any]]) -> int:
    """How many of ``cell_facts`` the output shows in their row and under their header."""
    return len(cells_attached(markdown, cell_facts))


def cells_in_whole_rows(markdown: str, cell_facts: Sequence[dict[str, Any]]) -> int:
    """... and how many of those came back in one output table row with their row label."""
    return sum(cells_attached(markdown, cell_facts).values())


def score_page(
    page: dict[str, Any],
    markdown: str | None,
    running: Iterable[Sequence[str]],
    count_numbers: bool = False,
) -> dict:
    """``running`` holds the token sequences of the page's header and footer.

    ``count_numbers`` asks for the numbers in the output that the page does not
    show at all. It needs a truth that knows everything on the page, which only a
    generated page has.
    """
    running = [list(sequence) for sequence in running]
    truth = tokens(page["text"])
    output = tokens(markdown or "")
    for sequence in running:
        output = remove_sequence(output, sequence)
    result: dict[str, Any] = {
        "page": page["page"],
        "class": page["page_class"],
        "layout": page["layout"],
        "truth_chars": len(page["text"]),
        "output_chars": len(markdown or ""),
        "word_recall": round(word_recall(truth, output), 4),
        "cer": round(character_error_rate(truth, output), 4),
    }
    joined = " " + " ".join(output) + " "
    if page.get("fact"):
        result["answer_found"] = contains(joined, normal(page["fact"]["answer"]))
    if page.get("facts"):
        result["facts"] = len(page["facts"])
        result["facts_found"] = sum(1 for f in page["facts"] if has_all(joined, f["evidence"]))
    if page.get("cells"):
        wanted = [normal(cell) for row in page["cells"] for cell in row]
        wanted = [cell for cell in wanted if cell]
        in_text = sum(1 for cell in wanted if contains(joined, cell))
        have = output_cells(markdown or "")
        structured = sum(min(n, have[cell]) for cell, n in Counter(wanted).items())
        result["cell_text_recall"] = round(in_text / len(wanted), 4)
        result["cell_structure_recall"] = round(structured / len(wanted), 4)
    if page.get("cell_facts"):
        chosen = page["cell_facts"]
        attached = cells_attached(markdown or "", chosen)
        present = sum(1 for fact in chosen if contains(joined, normal(fact["value"])))
        result["cell_facts"] = len(chosen)
        result["cell_header_recall"] = round(len(attached) / len(chosen), 4)
        result["cell_whole_row_recall"] = round(sum(attached.values()) / len(chosen), 4)
        result["cell_value_recall"] = round(present / len(chosen), 4)
        result["cells_not_under_header"] = [
            {key: fact[key] for key in ("row", "header", "section", "value") if key in fact}
            for index, fact in enumerate(chosen)
            if index not in attached
        ]
    if page.get("figures"):
        lines = [tokens(line) for line in (markdown or "").splitlines()]
        described = description_blocks(markdown or "")
        printed = {number for figure in page["figures"] for number in figure.get("numbers", [])}
        stated = [number for block in described for number in numbers_in(block)]
        result["figures"] = [
            {
                "id": figure["id"],
                "kind": figure["kind"],
                "rendering": figure["rendering"],
                "facts": len(figure["facts"]),
                "facts_found": sum(
                    1 for fact in figure["facts"] if figure_fact_found(output, lines, fact)
                ),
            }
            for figure in page["figures"]
        ]
        result["figure_descriptions"] = len(described)
        result["figure_numbers_stated"] = len(stated)
        result["figure_numbers_not_printed"] = [n for n in stated if n not in printed]
        arrows, wrong = edges_not_in_figure("\n".join(described), page["figures"])
        result["figure_arrows_stated"] = arrows
        result["figure_arrows_not_in_figure"] = wrong
    if count_numbers:
        # Every number the page shows, wherever it is: text, table, figure, stamp, note.
        shown = [page["text"], *(" ".join(sequence) for sequence in running)]
        shown += [cell for row in page.get("cells") or [] for cell in row]
        shown += [text for figure in page.get("figures", []) for text in figure.get("printed", [])]
        shown += [fact.get("statement", "") for fact in page.get("facts", [])]
        on_page = set(numbers_in("\n".join(shown)))
        written = numbers_in(without_labels(markdown or ""))
        result["numbers_written"] = len(written)
        result["numbers_not_on_page"] = [n for n in written if n not in on_page]
    return result


def running_lines(truth: dict[str, Any], page_number: int) -> list[list[str]]:
    if not truth.get("header"):  # a real document: nothing was drawn on its pages
        return []
    return [
        tokens(truth["header"]),
        tokens(f"Page {page_number} of {truth['page_count']}"),
    ]


def summarise_figures(rows: list[dict]) -> dict[str, Any]:
    """Figure scores over the pages of ``rows`` that have a figure."""
    figures = [figure for row in rows for figure in row.get("figures", [])]
    if not figures:
        return {"figures": 0}
    pages = [row for row in rows if row.get("figures")]
    facts = sum(figure["facts"] for figure in figures)
    stated = sum(row["figure_numbers_stated"] for row in pages)
    wrong = sum(len(row["figure_numbers_not_printed"]) for row in pages)
    arrows = sum(row["figure_arrows_stated"] for row in pages)
    wrong_arrows = sum(len(row["figure_arrows_not_in_figure"]) for row in pages)
    return {
        "figures": len(figures),
        "figures_described": sum(row["figure_descriptions"] for row in pages),
        "facts": facts,
        "fact_recall": round(sum(figure["facts_found"] for figure in figures) / facts, 4)
        if facts
        else None,
        "numbers_stated": stated,
        "numbers_not_printed": wrong,
        "numbers_not_printed_share": round(wrong / stated, 4) if stated else None,
        "arrows_stated": arrows,
        "arrows_not_in_figure": wrong_arrows,
        "arrows_not_in_figure_share": round(wrong_arrows / arrows, 4) if arrows else None,
    }


def summarise(rows: list[dict]) -> dict[str, Any]:
    if not rows:
        return {"pages": 0}
    summary: dict[str, Any] = {
        "pages": len(rows),
        "word_recall": round(mean(r["word_recall"] for r in rows), 4),
        "cer": round(mean(r["cer"] for r in rows), 4),
        "pages_below_0.9_recall": sum(1 for r in rows if r["word_recall"] < 0.9),
    }
    single = [r for r in rows if "answer_found" in r]
    if single:
        summary["answer_found"] = round(mean(1.0 if r["answer_found"] else 0.0 for r in single), 4)
    several = [r for r in rows if r.get("facts")]
    if several:
        summary["facts"] = sum(r["facts"] for r in several)
        summary["facts_found"] = round(sum(r["facts_found"] for r in several) / summary["facts"], 4)
    tables = [r for r in rows if "cell_text_recall" in r]
    if tables:
        summary["table_pages"] = len(tables)
        summary["cell_text_recall"] = round(mean(r["cell_text_recall"] for r in tables), 4)
        summary["cell_structure_recall"] = round(
            mean(r["cell_structure_recall"] for r in tables), 4
        )
    headed = [r for r in rows if "cell_header_recall" in r]
    if headed:
        cells = sum(r["cell_facts"] for r in headed)
        summary["cell_facts"] = cells
        for key in ("cell_header_recall", "cell_whole_row_recall", "cell_value_recall"):
            summary[key] = round(sum(r[key] * r["cell_facts"] for r in headed) / cells, 4)
    if any(r.get("figures") for r in rows):
        summary["figure"] = summarise_figures(rows)
    counted = [r for r in rows if "numbers_written" in r]
    if counted:
        summary["numbers_written"] = sum(r["numbers_written"] for r in counted)
        summary["numbers_not_on_page"] = sum(len(r["numbers_not_on_page"]) for r in counted)
    statuses = Counter(r.get("status", "ok") for r in rows)
    summary["status"] = dict(sorted(statuses.items()))
    return summary


def score_pages(
    truth: dict[str, Any], read_page, only: Collection[int] | None = None
) -> dict[str, Any]:
    """``read_page(number) -> (status, markdown | None)`` supplies the engine output.

    ``only`` restricts the scores to those page numbers, for an arm that was
    run on part of the file; without it every page of the file counts, and a
    page the arm never produced scores zero.
    """
    rows: list[dict] = []
    # Only a generated policy page comes with everything it shows, figures included.
    complete = truth.get("profile") == "policy"
    for page in truth["pages"]:
        if only is not None and page["page"] not in only:
            continue
        status, markdown = read_page(page["page"])
        row = score_page(page, markdown, running_lines(truth, page["page"]), complete)
        row["status"] = status
        rows.append(row)
    by_class: dict[str, Any] = {}
    for name in sorted({row["class"] for row in rows}):
        by_class[name] = summarise([row for row in rows if row["class"] == name])
    # The decision rule looks at scan and table pages together.
    hard = [row for row in rows if row["class"] in ("scan", "table")]
    figures = [{**figure, "page": row["page"]} for row in rows for figure in row.get("figures", [])]

    def figure_groups(key: str) -> dict[str, Any]:
        """Figure scores per value of ``key``, each over the pages that hold such a figure."""
        groups: dict[str, Any] = {}
        for value in sorted({figure[key] for figure in figures}):
            pages = {figure["page"] for figure in figures if figure[key] == value}
            groups[value] = summarise_figures([row for row in rows if row["page"] in pages])
        return groups

    return {
        "overall": summarise(rows),
        "by_class": by_class,
        "by_layout": {
            layout: summarise([row for row in rows if row["layout"] == layout])
            for layout in sorted({row["layout"] for row in rows})
        },
        "scan_and_table": summarise(hard),
        "scan_by_layout": {
            layout: summarise(
                [row for row in rows if row["class"] == "scan" and row["layout"] == layout]
            )
            for layout in ("prose", "table")
        },
        "figures": {
            "all": summarise_figures(rows),
            "by_kind": figure_groups("kind"),
            "by_rendering": figure_groups("rendering"),
        },
        "worst_pages": [
            {key: row[key] for key in ("page", "class", "layout", "status", "word_recall", "cer")}
            for row in sorted(rows, key=lambda r: r["word_recall"])[:15]
        ],
        "pages": rows,
    }
