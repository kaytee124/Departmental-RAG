"""Generate benchmark PDFs whose content is known exactly.

Every page is drawn by this module, so the text, the table cells and the planted
facts are available as ground truth. ``generate`` makes the mixed file of the
first benchmark, with four page classes and one fact per page:

``prose``       single column, text layer
``two_column``  two columns, text layer
``table``       ruled table with a caption, text layer
``scan``        a prose or table page rendered to an image, skewed and degraded,
                with no text layer (what a scanner produces)

``generate_policy`` makes a short file of the pages a text converter finds hard,
with several facts per page:

``chart``       a bar, line or pie chart with data labels: drawn as vectors (its
                labels are in the text layer), pasted as a picture, or on a
                scanned page
``diagram``     a flowchart or an organisation chart, in the same three forms
``hard_table``  a table with merged header cells, one without ruling lines, and
                one that continues on the next page
``hard_scan``   a scanned page with a stamp, a handwritten note, faint print or
                a skew of 3 to 5 degrees
``prose``       as above

``scan_copy`` turns pages of a real PDF into scans of themselves and takes each
page's own text layer as the truth (classes ``text``, ``table``, ``figure``,
``scan``).

The generators are deterministic for a given seed.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import random
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from benchlib import figures as figure_module
from pdf_convert.figures import numbers_in

# 1: one planted fact per page. 2: adds `facts`, `figures` and `cell_facts` per page,
# and files whose truth is the text layer of a real document (`fact` is then null).
TRUTH_SCHEMA = 2
READABLE_SCHEMAS = (1, 2)

PAGE_WIDTH, PAGE_HEIGHT = 595.0, 842.0  # A4 in points
LEFT, RIGHT = 62.0, 533.0
TOP, BOTTOM = 92.0, 768.0
HEADER_Y, FOOTER_Y = 40.0, 812.0  # inside the 8% bands the quality gate ignores

CLASSES = ("prose", "two_column", "table", "scan")
POLICY_CLASSES = ("prose", "chart", "diagram", "hard_table", "hard_scan")
REAL_CLASSES = ("text", "table", "figure", "scan")
ALL_CLASSES = tuple(dict.fromkeys((*CLASSES, *POLICY_CLASSES, *REAL_CLASSES)))
# Share of each class in a file: 120 / 60 / 60 / 60 in a 300-page file.
CLASS_SHARE = {"prose": 0.4, "two_column": 0.2, "table": 0.2, "scan": 0.2}
SCAN_TABLE_SHARE = 1 / 3  # scan pages that show a table rather than prose

SCAN_DPI = 150
SCAN_JPEG_QUALITY = 55

DOCUMENT_TITLE = "Enterprise Operations Manual"

TOPICS: list[tuple[str, list[str]]] = [
    (
        "Settlement operations",
        [
            "settlement file",
            "clearing batch",
            "net position",
            "value date",
            "settlement window",
            "suspense account",
            "nostro balance",
            "funding instruction",
        ],
    ),
    (
        "Chargeback handling",
        [
            "chargeback claim",
            "dispute ticket",
            "evidence pack",
            "issuer response",
            "reversal entry",
            "arbitration case",
            "cardholder statement",
            "liability decision",
        ],
    ),
    (
        "Merchant onboarding",
        [
            "merchant application",
            "ownership record",
            "site inspection",
            "risk rating",
            "terminal request",
            "bank mandate",
            "screening result",
            "service agreement",
        ],
    ),
    (
        "Agent network management",
        [
            "agent float",
            "cash position",
            "commission statement",
            "liquidity request",
            "outlet register",
            "rebalancing trip",
            "till count",
            "agent contract",
        ],
    ),
    (
        "Fraud monitoring",
        [
            "alert queue",
            "velocity rule",
            "watch list",
            "case file",
            "device fingerprint",
            "blocked wallet",
            "investigation note",
            "loss estimate",
        ],
    ),
    (
        "Financial reporting",
        [
            "trial balance",
            "accrual schedule",
            "journal entry",
            "variance analysis",
            "closing checklist",
            "ledger extract",
            "provision estimate",
            "management pack",
        ],
    ),
    (
        "Procurement",
        [
            "purchase requisition",
            "supplier quotation",
            "tender evaluation",
            "delivery note",
            "goods receipt",
            "framework contract",
            "price schedule",
            "payment voucher",
        ],
    ),
    (
        "Internal audit",
        [
            "audit programme",
            "sample selection",
            "working paper",
            "control test",
            "finding record",
            "management response",
            "follow-up review",
            "engagement letter",
        ],
    ),
    (
        "Customer support",
        [
            "support ticket",
            "call recording",
            "refund request",
            "service credit",
            "escalation path",
            "resolution note",
            "satisfaction survey",
            "complaint register",
        ],
    ),
    (
        "Regulatory compliance",
        [
            "licence condition",
            "regulatory return",
            "suspicious activity report",
            "sanctions check",
            "policy attestation",
            "training record",
            "breach notice",
            "retention schedule",
        ],
    ),
    (
        "Treasury",
        [
            "liquidity forecast",
            "cash sweep",
            "placement ticket",
            "exposure limit",
            "counterparty file",
            "rate sheet",
            "hedging memo",
            "funding plan",
        ],
    ),
    (
        "Payroll and benefits",
        [
            "payroll run",
            "overtime claim",
            "leave balance",
            "pension remittance",
            "tax deduction",
            "salary advance",
            "allowance schedule",
            "staff loan",
        ],
    ),
]

ACTORS = [
    "the reconciliation analyst",
    "the branch supervisor",
    "the treasury desk",
    "the compliance officer",
    "the internal auditor",
    "the operations lead",
    "the finance controller",
    "the support agent",
    "the regional manager",
    "the risk committee",
    "the head of department",
    "the duty officer",
]
VERBS = [
    "reviews",
    "confirms",
    "records",
    "approves",
    "archives",
    "validates",
    "reconciles",
    "signs",
    "checks",
    "updates",
]
TIMES = [
    "each working day",
    "before the daily cut-off",
    "at month end",
    "within two working days",
    "every quarter",
    "after each processing run",
    "at the start of every shift",
    "before the weekly meeting",
    "on the last Friday of the month",
    "as soon as the report is issued",
]
REASONS = [
    "so that unmatched items are cleared promptly",
    "to keep the ledger aligned with the bank statement",
    "because late corrections distort the monthly figures",
    "so that the next team can rely on the result",
    "to give the reviewer a complete trail",
    "because the regulator may ask for the evidence",
    "so that customers are not charged twice",
    "to make sure the exception list stays short",
]
TEMPLATES = [
    "{Actor} {verb} the {a} {time} {reason}.",
    "Where the {a} differs from the {b}, {actor} notes the cause in the register.",
    "No {a} may be released until {actor} has signed the {b}.",
    "{Actor} keeps a copy of every {a} for seven years.",
    "If the {a} is missing, the case goes back to {actor} without delay.",
    "The {a} is compared with the {b} {time}.",
    "A second person always {verb} the {a} when the amount is above the branch limit.",
    "{Actor} reports any gap between the {a} and the {b} to the head office.",
    "Changes to the {a} take effect only after {actor} {verb} them.",
    "Each {a} carries a reference number that links it to the {b}.",
    "{Actor} may reject the {a} when the supporting {b} is incomplete.",
    "The team reviews the {a} again {time} {reason}.",
    "Exceptions found in the {a} are listed, dated and assigned to an owner.",
    "Before closing the file, {actor} {verb} that the {b} agrees with the {a}.",
]
SECTION_WORDS = [
    "Scope",
    "Responsibilities",
    "Daily procedure",
    "Exceptions",
    "Records",
    "Review and approval",
    "Timelines",
    "Escalation",
    "Controls",
    "Reporting",
    "Definitions",
    "Evidence",
]
CHANNELS = ["POS", "Mobile", "Web", "Agent", "ATM", "USSD"]
STATUSES = ["Settled", "Pending", "Reversed", "Held"]
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
NAME_ONSETS = ["b", "d", "f", "g", "k", "l", "m", "n", "p", "r", "s", "t", "w", "y", "z"]
NAME_VOWELS = ["a", "e", "i", "o", "u"]
SITE_KINDS = ["branch", "depot", "service centre", "outlet", "office"]

TABLE_KINDS = [
    {
        "title": "Channel summary",
        "columns": ["Reference", "Site", "Channel", "Transactions", "Value (GHS)", "Status"],
        "widths": [0.17, 0.2, 0.13, 0.17, 0.19, 0.14],
        "align": ["l", "l", "l", "r", "r", "l"],
    },
    {
        "title": "Exception register",
        "columns": ["Reference", "Site", "Open items", "Oldest item (days)", "Value (GHS)"],
        "widths": [0.19, 0.23, 0.17, 0.22, 0.19],
        "align": ["l", "l", "r", "r", "r"],
    },
    {
        "title": "Float position",
        "columns": ["Reference", "Site", "Opening (GHS)", "Closing (GHS)", "Status"],
        "widths": [0.19, 0.23, 0.2, 0.2, 0.18],
        "align": ["l", "l", "r", "r", "l"],
    },
]


@dataclass
class Fact:
    style: str  # "keyword" (terms taken from the page) or "paraphrase" (reworded)
    statement: str
    question: str
    answer: str


@dataclass
class PageTruth:
    page: int
    page_class: str
    layout: str  # what the page shows: "prose", "table", "bar:vector", "stamp:prose", ...
    text: str  # body text in reading order, without the running header and footer
    cells: list[list[str]] | None  # table rows, header row first
    fact: Fact | None  # the one planted fact of a `generate` page
    section: str | None = None
    # Every fact a question can ask for: kind, question, answer, evidence, statement.
    facts: list[dict] = field(default_factory=list)
    # Charts and diagrams: id, kind, rendering, title, facts, printed, numbers.
    figures: list[dict] = field(default_factory=list)
    # Table cells with what names them: row (the row's first cell), value, and either
    # header (the column header, top down) or section (the heading of a block of labelled
    # rows) with labels (the row labels of such a block, in order). See score.py.
    cell_facts: list[dict] = field(default_factory=list)


@dataclass
class Truth:
    file: str
    sha256: str
    seed: int
    header: str | None  # the running header drawn on every page; None for a real document
    pages: list[PageTruth] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)
    profile: str = "mixed"  # "mixed", "policy" or "real"
    notes: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict:
        present = {page.page_class for page in self.pages}
        return {
            "schema": TRUTH_SCHEMA,
            "profile": self.profile,
            "file": self.file,
            "sha256": self.sha256,
            "seed": self.seed,
            "header": self.header,
            "page_count": len(self.pages),
            "class_counts": {
                name: sum(1 for p in self.pages if p.page_class == name)
                for name in ALL_CLASSES
                if name in present or (self.profile == "mixed" and name in CLASSES)
            },
            "notes": self.notes,
            "pages": [asdict(p) for p in self.pages],
            "questions": self.questions,
        }


def load_truth(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") not in READABLE_SCHEMAS:
        raise ValueError(f"{path}: unsupported truth schema {data.get('schema')!r}")
    return data


# --------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------


class Names:
    """Unique made-up site names and reference numbers for one file."""

    def __init__(self, rng: random.Random) -> None:
        self._rng = rng
        self._names: set[str] = set()
        self._numbers: set[int] = set()

    def site(self) -> str:
        while True:
            syllables = self._rng.choice((3, 3, 4))
            name = "".join(
                self._rng.choice(NAME_ONSETS) + self._rng.choice(NAME_VOWELS)
                for _ in range(syllables)
            ).capitalize()
            if name not in self._names:
                self._names.add(name)
                return name

    def code(self, prefix: str) -> str:
        while True:
            number = self._rng.randrange(100_000, 1_000_000)
            if number not in self._numbers:
                self._numbers.add(number)
                return f"{prefix}-{number}"


def money(rng: random.Random, low: int = 800, high: int = 950_000) -> str:
    return f"{rng.randrange(low, high):,}.{rng.randrange(0, 100):02d}"


def count(rng: random.Random, low: int = 12, high: int = 48_000) -> str:
    return f"{rng.randrange(low, high):,}"


def sentence(rng: random.Random, nouns: list[str]) -> str:
    a, b = rng.sample(nouns, 2)
    actor = rng.choice(ACTORS)
    text = rng.choice(TEMPLATES).format(
        Actor=actor[0].upper() + actor[1:],
        actor=actor,
        verb=rng.choice(VERBS),
        a=a,
        b=b,
        time=rng.choice(TIMES),
        reason=rng.choice(REASONS),
    )
    return text


def paragraph(rng: random.Random, nouns: list[str], low: int = 3, high: int = 6) -> list[str]:
    return [sentence(rng, nouns) for _ in range(rng.randint(low, high))]


def prose_fact(rng: random.Random, names: Names) -> Fact:
    """A fact stated in a sentence. Half are looked up by a code, half are reworded."""
    site = names.site()
    kind = rng.choice(SITE_KINDS)
    month, year = rng.choice(MONTHS), rng.randrange(2012, 2026)
    if rng.random() < 0.5:
        variant = rng.randrange(3)
        if variant == 0:
            code, amount = names.code("VX"), money(rng)
            return Fact(
                "keyword",
                f"The approval limit for vendor account {code} is GHS {amount}.",
                f"What is the approval limit for vendor account {code}?",
                amount,
            )
        if variant == 1:
            code, days = names.code("CR"), str(rng.randrange(5, 180))
            return Fact(
                "keyword",
                f"Control reference {code} is owned by the {site} desk and must be tested "
                f"every {days} days.",
                f"Control reference {code} must be tested every how many days?",
                days,
            )
        code, units = names.code("PO"), count(rng, 5, 900)
        return Fact(
            "keyword",
            f"Purchase order {code} for {units} card readers was delivered to the {site} {kind}.",
            f"How many card readers were delivered under purchase order {code}?",
            units,
        )
    variant = rng.randrange(3)
    if variant == 0:
        number = count(rng, 20, 9_000)
        return Fact(
            "paraphrase",
            f"In {month} {year}, the {site} {kind} logged {number} unreconciled wallet transfers.",
            f"How many wallet transfers were left unmatched at {site} in {month} {year}?",
            number,
        )
    if variant == 1:
        number = str(rng.randrange(2, 60))
        return Fact(
            "paraphrase",
            f"The {site} {kind} closed its {year} audit with {number} open findings.",
            f"How many issues were still unresolved when {site} finished the {year} audit?",
            number,
        )
    number = count(rng, 40, 6_000)
    return Fact(
        "paraphrase",
        f"Staff at the {site} {kind} completed {number} hours of fraud awareness "
        f"training during {year}.",
        f"How much time did {site} employees spend learning about fraud in {year}?",
        number,
    )


# --------------------------------------------------------------------------
# Layout
# --------------------------------------------------------------------------


class Fonts:
    def __init__(self) -> None:
        self.fonts = {name: pymupdf.Font(name) for name in ("tiro", "tibo", "helv", "hebo")}
        self._widths: dict[tuple[str, str], float] = {}

    def width(self, text: str, font: str, size: float) -> float:
        key = (font, text)
        unit = self._widths.get(key)
        if unit is None:
            unit = self.fonts[font].text_length(text, fontsize=1)
            if len(self._widths) < 400_000:
                self._widths[key] = unit
        return unit * size

    def wrap(self, text: str, font: str, size: float, width: float) -> list[str]:
        space = self.width(" ", font, size)
        lines: list[str] = []
        current: list[str] = []
        used = 0.0
        for word in text.split():
            w = self.width(word, font, size)
            if current and used + space + w > width:
                lines.append(" ".join(current))
                current, used = [word], w
            else:
                used = used + space + w if current else w
                current.append(word)
        if current:
            lines.append(" ".join(current))
        return lines


class Column:
    """A rectangle that is filled from the top; knows how much room is left."""

    def __init__(self, writer: pymupdf.TextWriter, fonts: Fonts, left: float, right: float) -> None:
        self.writer = writer
        self.fonts = fonts
        self.left, self.right = left, right
        self.y = TOP
        self.bottom = BOTTOM

    @property
    def width(self) -> float:
        return self.right - self.left

    def room_for(self, lines: int, leading: float) -> bool:
        return self.y + lines * leading <= self.bottom

    def write_lines(self, lines: list[str], font: str, size: float, leading: float) -> None:
        for line in lines:
            self.y += leading
            self.writer.append(
                (self.left, self.y), line, font=self.fonts.fonts[font], fontsize=size
            )

    def heading(self, text: str, size: float) -> bool:
        lines = self.fonts.wrap(text, "hebo", size, self.width)
        leading = size * 1.3
        if not self.room_for(len(lines) + 3, leading):
            return False
        self.y += size * 0.5
        self.write_lines(lines, "hebo", size, leading)
        self.y += size * 0.45
        return True

    def paragraph(
        self, sentences: list[str], size: float, leading: float, *, font: str = "tiro"
    ) -> list[str]:
        """Place as many whole sentences as fit; return the ones that were placed.

        A cut paragraph is placed only if it still has two lines: a lone line at
        the foot of a page is what typesetters avoid, and it reads as a footer.
        """
        placed = list(sentences)
        while placed:
            lines = self.fonts.wrap(" ".join(placed), font, size, self.width)
            if self.room_for(len(lines), leading):
                if len(placed) < len(sentences) and len(lines) < 2:
                    return []
                self.write_lines(lines, font, size, leading)
                self.y += leading * 0.55
                return placed
            placed.pop()
        return []


def draw_running_lines(page: pymupdf.Page, fonts: Fonts, header: str, footer: str) -> None:
    writer = pymupdf.TextWriter(page.rect)
    font = fonts.fonts["helv"]
    writer.append((LEFT, HEADER_Y), header, font=font, fontsize=8)
    width = fonts.width(footer, "helv", 8)
    writer.append(((PAGE_WIDTH - width) / 2, FOOTER_Y), footer, font=font, fontsize=8)
    writer.write_text(page, color=(0.35, 0.35, 0.35))


@dataclass
class PageContent:
    layout: str
    blocks: list[str]  # body text in reading order
    cells: list[list[str]] | None
    fact: Fact | None
    section: str | None
    facts: list[dict] = field(default_factory=list)
    figures: list[dict] = field(default_factory=list)
    cell_facts: list[dict] = field(default_factory=list)
    end_y: float = 0.0  # where the body text stops, for what is put on the page afterwards


def draw_prose(
    page: pymupdf.Page,
    fonts: Fonts,
    rng: random.Random,
    names: Names,
    nouns: list[str],
    headings: list[tuple[str, float]],
) -> PageContent:
    writer = pymupdf.TextWriter(page.rect)
    column = Column(writer, fonts, LEFT, RIGHT)
    blocks: list[str] = []
    for text, size in headings:
        if column.heading(text, size):
            blocks.append(text)
    fact = prose_fact(rng, names)
    fact_paragraph = rng.randrange(0, 3)
    index = 0
    while True:
        sentences = paragraph(rng, nouns)
        if index == fact_paragraph:
            sentences.insert(rng.randint(0, len(sentences)), fact.statement)
        placed = column.paragraph(sentences, 11, 15)
        if index == fact_paragraph and fact.statement not in placed:
            raise AssertionError("fact sentence did not fit on the page")
        if placed:
            blocks.append(" ".join(placed))
        if len(placed) < len(sentences):
            break
        index += 1
    writer.write_text(page)
    return PageContent("prose", blocks, None, fact, headings[-1][0] if headings else None)


def draw_two_column(
    page: pymupdf.Page,
    fonts: Fonts,
    rng: random.Random,
    names: Names,
    nouns: list[str],
    headings: list[tuple[str, float]],
) -> PageContent:
    writer = pymupdf.TextWriter(page.rect)
    title = Column(writer, fonts, LEFT, RIGHT)
    blocks: list[str] = []
    for text, size in headings:
        if title.heading(text, size):
            blocks.append(text)
    gutter = 22.0
    middle = (LEFT + RIGHT) / 2
    columns = [
        Column(writer, fonts, LEFT, middle - gutter / 2),
        Column(writer, fonts, middle + gutter / 2, RIGHT),
    ]
    for column in columns:
        column.y = title.y + 4
    fact = prose_fact(rng, names)
    # One of the first paragraphs of either column; those always fit.
    fact_column = rng.randrange(0, 2)
    fact_paragraph = rng.randrange(0, 3)
    for column_index, column in enumerate(columns):
        index = 0
        while True:
            sentences = paragraph(rng, nouns, 2, 4)
            if column_index == fact_column and index == fact_paragraph:
                sentences.insert(rng.randint(0, len(sentences)), fact.statement)
            placed = column.paragraph(sentences, 10, 13.5)
            if placed:
                blocks.append(" ".join(placed))
            if len(placed) < len(sentences):
                break
            index += 1
    if not any(fact.statement in block for block in blocks):
        raise AssertionError("fact sentence did not fit on the two-column page")
    writer.write_text(page)
    return PageContent("two_column", blocks, None, fact, headings[-1][0] if headings else None)


def draw_table(
    page: pymupdf.Page,
    fonts: Fonts,
    rng: random.Random,
    names: Names,
    nouns: list[str],
    headings: list[tuple[str, float]],
    table_number: str,
    intro_statement: str | None = None,
) -> PageContent:
    writer = pymupdf.TextWriter(page.rect)
    column = Column(writer, fonts, LEFT, RIGHT)
    blocks: list[str] = []
    for text, size in headings:
        if column.heading(text, size):
            blocks.append(text)
    intro_sentences = paragraph(rng, nouns, 2, 3)
    if intro_statement:
        intro_sentences.insert(rng.randint(0, len(intro_sentences)), intro_statement)
    intro = column.paragraph(intro_sentences, 11, 15)
    if intro_statement and intro_statement not in intro:
        raise AssertionError("fact sentence did not fit above the table")
    if intro:
        blocks.append(" ".join(intro))

    kind = rng.choice(TABLE_KINDS)
    quarter, year = f"Q{rng.randint(1, 4)}", rng.randrange(2012, 2026)
    caption = f"Table {table_number}: {kind['title']}, {quarter} {year}"
    column.y += 6
    column.write_lines([caption], "tibo", 10.5, 14)
    blocks.append(caption)
    column.y += 6

    header = list(kind["columns"])
    rows: list[list[str]] = []
    for _ in range(rng.randint(9, 15)):
        row = []
        for name in header:
            if name == "Reference":
                row.append(names.code("TR"))
            elif name == "Site":
                row.append(names.site())
            elif name == "Channel":
                row.append(rng.choice(CHANNELS))
            elif name == "Status":
                row.append(rng.choice(STATUSES))
            elif "GHS" in name:
                row.append(money(rng))
            elif "days" in name:
                row.append(str(rng.randrange(1, 400)))
            else:
                row.append(count(rng))
        rows.append(row)

    # The fact is one row of the table.
    fact_row = rng.choice(rows)
    value_column = next(i for i, name in enumerate(header) if "GHS" in name)
    count_column = next(
        (i for i, name in enumerate(header) if name in ("Transactions", "Open items")), None
    )
    if rng.random() < 0.5 or count_column is None:
        fact = Fact(
            "keyword",
            " | ".join(fact_row),
            f"What is the {header[value_column]} for reference {fact_row[0]}?",
            fact_row[value_column],
        )
    else:
        what = (
            "payments were processed"
            if header[count_column] == "Transactions"
            else ("exceptions were still outstanding")
        )
        fact = Fact(
            "paraphrase",
            " | ".join(fact_row),
            f"How many {what} at {fact_row[1]} in {quarter} {year}?",
            fact_row[count_column],
        )

    row_height, size, pad = 19.0, 9.5, 7.0
    edges = [column.left]
    for share in kind["widths"]:
        edges.append(edges[-1] + share * column.width)
    top = column.y
    shape = page.new_shape()
    for r, row in enumerate([header, *rows]):
        baseline = top + r * row_height + row_height * 0.68
        font = "hebo" if r == 0 else "helv"
        for c, cell in enumerate(row):
            if kind["align"][c] == "r":
                x = edges[c + 1] - pad - fonts.width(cell, font, size)
            else:
                x = edges[c] + pad
            writer.append((x, baseline), cell, font=fonts.fonts[font], fontsize=size)
    bottom = top + (len(rows) + 1) * row_height
    for r in range(len(rows) + 2):
        y = top + r * row_height
        shape.draw_line((edges[0], y), (edges[-1], y))
    for x in edges:
        shape.draw_line((x, top), (x, bottom))
    shape.finish(color=(0, 0, 0), width=0.6)
    shape.commit()
    column.y = bottom + 8

    closing = column.paragraph(paragraph(rng, nouns, 2, 3), 11, 15)
    if closing:
        blocks.append(" ".join(closing))
    writer.write_text(page)

    cells = [header, *rows]
    table_text = " ".join(" ".join(row) for row in cells)
    position = blocks.index(caption) + 1
    blocks.insert(position, table_text)
    return PageContent(
        "table", blocks, cells, fact, headings[-1][0] if headings else None, end_y=column.y
    )


def _page_image(page: pymupdf.Page) -> Image.Image:
    pixmap = page.get_pixmap(dpi=SCAN_DPI, colorspace=pymupdf.csGRAY, alpha=False)
    grey = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width)
    return Image.fromarray(grey)  # 2-D uint8 array: greyscale


def degrade(page: pymupdf.Page, rng: random.Random) -> bytes:
    """Render a page and make it look scanned: skew, uneven light, noise, blur."""
    image = _page_image(page)
    angle = rng.uniform(0.5, 2.0) * rng.choice((-1, 1))
    image = image.rotate(angle, resample=Image.BICUBIC, fillcolor=255)
    image = image.filter(ImageFilter.GaussianBlur(radius=rng.uniform(0.5, 0.9)))
    return _scanner(image, rng)


def _scanner(image: Image.Image, rng: random.Random, ink: float | None = None) -> bytes:
    """Paper tint, uneven light, noise and specks, then JPEG.

    ``ink`` below 1 is faint print: what is darker than the paper keeps only that
    share of its darkness.
    """
    pixels = np.asarray(image, dtype=np.float32)
    if ink is not None:
        pixels = 255.0 - (255.0 - pixels) * ink
    height, width = pixels.shape
    noise = np.random.default_rng(rng.getrandbits(32))
    paper = rng.uniform(232, 246)  # paper is never pure white
    pixels = pixels * (paper / 255.0)
    # Light falls off towards one edge, as under a scanner lid.
    ramp = np.linspace(0.0, rng.uniform(10, 26), width, dtype=np.float32)
    if rng.random() < 0.5:
        ramp = ramp[::-1]
    pixels -= ramp[None, :]
    pixels += noise.normal(0.0, rng.uniform(3.0, 6.0), size=pixels.shape).astype(np.float32)
    # A few dark specks.
    for _ in range(rng.randint(15, 60)):
        y, x = noise.integers(0, height - 2), noise.integers(0, width - 2)
        pixels[y : y + 2, x : x + 2] = rng.uniform(40, 120)
    out = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))
    buffer = io.BytesIO()
    out.save(buffer, format="JPEG", quality=SCAN_JPEG_QUALITY)
    return buffer.getvalue()


HARD_SCAN_EFFECTS = ("stamp", "handwriting", "low_contrast", "skew")
# Fonts that ship with Windows; Pillow finds them by file name. The first that
# loads is used and named in the ground truth.
STAMP_FONTS = ("arialbd.ttf", "DejaVuSans-Bold.ttf")
HANDWRITING_FONTS = ("Inkfree.ttf", "segoepr.ttf", "LHANDW.TTF", "comic.ttf")


def _load_font(candidates: Iterable[str], size: int) -> tuple[ImageFont.ImageFont, str]:
    for name in candidates:
        try:
            return ImageFont.truetype(name, size), name
        except OSError:
            continue
    return ImageFont.load_default(size), "pillow-default"


def _ink_layer(
    lines: list[str],
    font: ImageFont.ImageFont,
    *,
    ink: int,
    frame: bool,
    angle: float,
    leading: float,
    title_font: ImageFont.ImageFont | None = None,
) -> Image.Image:
    """Lines of text on white, optionally in a frame, turned by ``angle`` degrees."""
    fonts = [title_font or font] + [font] * (len(lines) - 1)
    probe = ImageDraw.Draw(Image.new("L", (8, 8), 255))
    boxes = [probe.textbbox((0, 0), line, font=f) for line, f in zip(lines, fonts, strict=True)]
    heights = [box[3] - box[1] for box in boxes]
    width = max(box[2] - box[0] for box in boxes)
    pad = 26 if frame else 6
    step = [int(height * leading) for height in heights]
    layer = Image.new("L", (width + 2 * pad, sum(step) + 2 * pad), 255)
    draw = ImageDraw.Draw(layer)
    y = pad
    for line, line_font, box, advance in zip(lines, fonts, boxes, step, strict=True):
        x = (layer.width - (box[2] - box[0])) // 2 if frame else pad
        draw.text((x - box[0], y - box[1]), line, font=line_font, fill=ink)
        y += advance
    if frame:
        draw.rounded_rectangle(
            (5, 5, layer.width - 6, layer.height - 6), radius=18, outline=ink, width=6
        )
    return layer.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=255)


def _print_over(image: Image.Image, layer: Image.Image, left: int, top: int) -> None:
    """Multiply ``layer`` onto ``image``: what is under the ink stays visible, as on paper."""
    left = max(0, min(left, image.width - layer.width))
    top = max(0, min(top, image.height - layer.height))
    box = (left, top, left + layer.width, top + layer.height)
    image.paste(ImageChops.multiply(image.crop(box), layer), box)


def degrade_hard(
    page: pymupdf.Page,
    rng: random.Random,
    effect: str,
    *,
    lines: list[str] | None = None,
    at: tuple[float, float] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """``degrade`` with one of the things that make real scans hard to read.

    ``stamp``         a rubber stamp (``lines``) printed over the page at ``at``
    ``handwriting``   a handwritten note (``lines``) at ``at``
    ``low_contrast``  faint print: the ink keeps about a third of its darkness
    ``skew``          the page lies 3 to 5 degrees askew, not up to 2

    ``at`` is the top left corner of the stamp or note in page points. Returns
    the JPEG and what was done, for the ground truth.
    """
    if effect not in HARD_SCAN_EFFECTS:
        raise ValueError(f"unknown hard-scan effect {effect!r}")
    image = _page_image(page)
    scale = SCAN_DPI / 72.0
    done: dict[str, Any] = {"effect": effect}
    if effect in ("stamp", "handwriting"):
        if not lines or at is None:
            raise ValueError(f"effect {effect!r} needs lines and a position")
        if effect == "stamp":
            font, name = _load_font(STAMP_FONTS, int(15 * scale))
            title, _ = _load_font(STAMP_FONTS, int(21 * scale))
            layer = _ink_layer(
                lines,
                font,
                ink=rng.randrange(95, 125),
                frame=True,
                angle=rng.uniform(-12.0, 12.0),
                leading=1.45,
                title_font=title,
            )
        else:
            font, name = _load_font(HANDWRITING_FONTS, int(19 * scale))
            layer = _ink_layer(
                lines,
                font,
                ink=rng.randrange(45, 80),
                frame=False,
                angle=rng.uniform(-3.0, 3.0),
                leading=1.5,
            )
        _print_over(image, layer, int(at[0] * scale), int(at[1] * scale))
        done["font"] = name
        done["lines"] = list(lines)
    low, high = (3.0, 5.0) if effect == "skew" else (0.5, 2.0)
    angle = rng.uniform(low, high) * rng.choice((-1, 1))
    image = image.rotate(angle, resample=Image.BICUBIC, fillcolor=255)
    image = image.filter(ImageFilter.GaussianBlur(radius=rng.uniform(0.5, 0.9)))
    ink = rng.uniform(0.30, 0.40) if effect == "low_contrast" else None
    done["skew_degrees"] = round(angle, 2)
    if ink is not None:
        done["ink_share"] = round(ink, 2)
    return _scanner(image, rng, ink), done


# --------------------------------------------------------------------------
# Document
# --------------------------------------------------------------------------


def class_schedule(page_count: int, rng: random.Random) -> list[str]:
    counts = {name: int(round(page_count * share)) for name, share in CLASS_SHARE.items()}
    counts["prose"] += page_count - sum(counts.values())
    schedule = [name for name, n in counts.items() for _ in range(n)]
    rng.shuffle(schedule)
    return schedule


def pick_questions(pages: list[PageTruth], total: int, rng: random.Random) -> list[dict]:
    """Questions spread over the classes in proportion, half of each style where possible."""
    questions: list[dict] = []
    for name in CLASSES:
        wanted = int(round(total * CLASS_SHARE[name]))
        by_style: dict[str, list[PageTruth]] = {"keyword": [], "paraphrase": []}
        for page in pages:
            if page.page_class == name:
                by_style[page.fact.style].append(page)
        chosen: list[PageTruth] = []
        for style, share in (("keyword", wanted // 2), ("paraphrase", wanted - wanted // 2)):
            pool = by_style[style]
            rng.shuffle(pool)
            chosen.extend(pool[:share])
        leftovers = [p for style in by_style.values() for p in style if p not in chosen]
        rng.shuffle(leftovers)
        chosen.extend(leftovers[: max(0, wanted - len(chosen))])
        for page in sorted(chosen, key=lambda p: p.page):
            questions.append(
                {
                    "id": f"q{len(questions) + 1:04d}",
                    "page": page.page,
                    "class": page.page_class,
                    "layout": page.layout,
                    "style": page.fact.style,
                    "question": page.fact.question,
                    "answer": page.fact.answer,
                }
            )
    return questions


def generate(
    out_dir: Path,
    name: str,
    page_count: int,
    *,
    seed: int = 7,
    questions: int = 200,
    log=print,
) -> tuple[Path, Path]:
    """Write ``<name>.pdf`` and ``<name>.truth.json``; return both paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed * 1_000_003 + page_count)
    names = Names(rng)
    fonts = Fonts()
    schedule = class_schedule(page_count, rng)
    header = f"{DOCUMENT_TITLE} - {name}"

    document = pymupdf.open()
    truth = Truth(file=f"{name}.pdf", sha256="", seed=seed, header=header)

    chapter = 0
    section = 0
    pages_left_in_chapter = 0
    topic_title, nouns = TOPICS[0]
    tables_in_chapter = 0
    for number, page_class in enumerate(schedule, start=1):
        headings: list[tuple[str, float]] = []
        if pages_left_in_chapter == 0:
            chapter += 1
            section = 0
            tables_in_chapter = 0
            pages_left_in_chapter = rng.randint(6, 12)
            topic_title, nouns = TOPICS[(chapter - 1) % len(TOPICS)]
            headings.append((f"{chapter}. {topic_title}", 17.0))
        pages_left_in_chapter -= 1
        if headings or rng.random() < 0.7:
            section += 1
            headings.append((f"{chapter}.{section} {rng.choice(SECTION_WORDS)}", 12.5))

        layout = page_class
        if page_class == "scan":
            layout = "table" if rng.random() < SCAN_TABLE_SHARE else "prose"

        if page_class == "scan":
            scratch = pymupdf.open()
            target = scratch.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        else:
            scratch = None
            target = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)

        draw_running_lines(target, fonts, header, f"Page {number} of {page_count}")
        if layout == "prose":
            content = draw_prose(target, fonts, rng, names, nouns, headings)
        elif layout == "two_column":
            content = draw_two_column(target, fonts, rng, names, nouns, headings)
        else:
            tables_in_chapter += 1
            content = draw_table(
                target, fonts, rng, names, nouns, headings, f"{chapter}.{tables_in_chapter}"
            )

        if scratch is not None:
            jpeg = degrade(target, rng)
            scratch.close()
            page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
            page.insert_image(page.rect, stream=jpeg)

        truth.pages.append(
            PageTruth(
                page=number,
                page_class=page_class,
                layout=content.layout,
                text="\n".join(content.blocks),
                cells=content.cells,
                fact=content.fact,
                section=content.section,
            )
        )
        if number % 500 == 0:
            log(f"  drew {number} of {page_count} pages")

    pdf_path = out_dir / f"{name}.pdf"
    document.save(pdf_path, garbage=3, deflate=True)
    document.close()

    digest = hashlib.sha256()
    with pdf_path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    truth.sha256 = digest.hexdigest()
    truth.questions = pick_questions(truth.pages, questions, rng)

    truth_path = out_dir / f"{name}.truth.json"
    truth_path.write_text(json.dumps(truth.to_json(), ensure_ascii=False), encoding="utf-8")
    size_mb = pdf_path.stat().st_size / 2**20
    log(f"wrote {pdf_path} ({page_count} pages, {size_mb:.1f} MB) and {truth_path.name}")
    return pdf_path, truth_path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# Policy profile: text facts
# --------------------------------------------------------------------------

POLICY_TITLE = "Operations Policy Manual"
FIGURE_INSET = 20.0  # a figure is this much narrower than the text, on each side
CHART_HEIGHT = 226.0
RASTER_DPI = 170  # a figure pasted into the document as a picture
QUARTER_WORDS = {
    "Q1": "the first quarter",
    "Q2": "the second quarter",
    "Q3": "the third quarter",
    "Q4": "the fourth quarter",
}
COMPLAINT_CAUSES = ["Failed transfer", "Wrong debit", "Agent conduct", "Card fault", "Other causes"]
BUDGET_FUNCTIONS = ["Operations", "Technology", "Compliance", "Customer support", "Facilities"]
ORG_ROOTS = [
    (
        "Chief Operating Officer",
        ["Head of Settlement", "Head of Customer Support", "Head of Agent Network"],
    ),
    (
        "Chief Finance Officer",
        ["Head of Treasury", "Head of Financial Reporting", "Head of Procurement"],
    ),
    (
        "Chief Risk Officer",
        ["Head of Fraud Monitoring", "Head of Regulatory Compliance", "Head of Internal Audit"],
    ),
    ("Managing Director", ["Head of Operations", "Head of Technology", "Head of People"]),
]
LEAF_UNITS = ["branch lead", "desk supervisor", "regional analyst", "outlet coordinator"]
INITIALS = "ABCDEFGHJKLMNPRSTW"


def text_fact(rng: random.Random, names: Names, style: str) -> dict:
    """A fact stated in one sentence of body text, with the question that asks for it.

    ``exact``: the question repeats the sentence's wording and a code that is on
    the page. ``paraphrase``: the question says the same in other words.
    ``evidence`` lists what a passage has to contain to answer the question.
    """
    site = names.site()
    kind = rng.choice(SITE_KINDS)
    month, year = rng.choice(MONTHS), rng.randrange(2012, 2026)
    variant = rng.randrange(5)
    if style == "exact":
        if variant == 0:
            code, value = names.code("VX"), money(rng)
            statement = f"The approval limit for vendor account {code} is GHS {value}."
            question = f"What is the approval limit for vendor account {code}?"
        elif variant == 1:
            code, value = names.code("CR"), str(rng.randrange(5, 180))
            statement = (
                f"Control reference {code} is owned by the {site} desk and must be tested "
                f"every {value} days."
            )
            question = f"Control reference {code} must be tested every how many days?"
        elif variant == 2:
            code, value = names.code("PO"), count(rng, 5, 900)
            statement = (
                f"Purchase order {code} for {value} card readers was delivered to the "
                f"{site} {kind}."
            )
            question = f"How many card readers were delivered under purchase order {code}?"
        elif variant == 3:
            code, value = names.code("PC"), str(rng.randrange(3, 12))
            statement = (
                f"Policy clause {code} sets the retention period for dispute files at "
                f"{value} years."
            )
            question = f"What retention period does policy clause {code} set for dispute files?"
        else:
            code, value = names.code("ET"), str(rng.randrange(2, 72))
            statement = (
                f"Escalation ticket {code} must be answered within {value} hours by the "
                f"{site} service centre."
            )
            question = f"Within how many hours must escalation ticket {code} be answered?"
        evidence = [code, value]
    elif style == "paraphrase":
        if variant == 0:
            value = count(rng, 20, 9_000)
            statement = (
                f"In {month} {year}, the {site} {kind} logged {value} unreconciled wallet "
                "transfers."
            )
            question = f"How many wallet transfers were left unmatched at {site} in {month} {year}?"
        elif variant == 1:
            value = str(rng.randrange(2, 60))
            statement = f"The {site} {kind} closed its {year} audit with {value} open findings."
            question = (
                f"How many issues were still unresolved when {site} finished the {year} audit?"
            )
        elif variant == 2:
            value = count(rng, 40, 6_000)
            statement = (
                f"Staff at the {site} {kind} completed {value} hours of fraud awareness "
                f"training during {year}."
            )
            question = f"How much time did {site} employees spend learning about fraud in {year}?"
        elif variant == 3:
            value = money(rng, 2_000, 90_000)
            statement = f"The {site} {kind} may hold at most GHS {value} in its till overnight."
            question = f"What is the ceiling on cash kept after closing time at {site}?"
        else:
            value = str(rng.randrange(4, 40))
            statement = (
                f"New agents attached to the {site} {kind} serve a probation of {value} weeks."
            )
            question = f"How long is the trial period for agents who join {site}?"
        evidence = [site, value]
    else:
        raise ValueError(f"unknown text fact style {style!r}")
    return {
        "kind": style,
        "statement": statement,
        "question": question,
        "answer": value,
        "evidence": evidence,
    }


# --------------------------------------------------------------------------
# Policy profile: what the charts and diagrams show
# --------------------------------------------------------------------------


def _printed_values(
    rng: random.Random, n: int, low: float, high: float, *, decimal: bool = False
) -> tuple[list[str], list[float]]:
    """``n`` different values, as printed and as numbers."""
    values: dict[str, float] = {}
    while len(values) < n:
        if decimal:
            number = rng.randrange(int(low * 10), int(high * 10)) / 10
            values.setdefault(f"{number:,.1f}", number)
        else:
            whole = rng.randrange(int(low), int(high))
            values.setdefault(f"{whole:,}", float(whole))
    return list(values), list(values.values())


def _shares(rng: random.Random, n: int) -> tuple[list[str], list[float]]:
    """``n`` different percentages with one decimal that add up to exactly 100."""
    while True:
        weights = [rng.uniform(1.0, 6.0) for _ in range(n)]
        tenths = [round(1000 * weight / sum(weights)) for weight in weights]
        tenths[tenths.index(max(tenths))] += 1000 - sum(tenths)
        if len(set(tenths)) == n and min(tenths) >= 40:
            return [f"{value / 10:.1f}%" for value in tenths], [value / 10 for value in tenths]


def chart_material(
    kind: str, rng: random.Random, names: Names
) -> tuple[figure_module.ChartSpec, dict[str, Any]]:
    """A chart with made-up figures, and how to ask for one of its values.

    ``anchored`` quotes the chart's title; ``paraphrase`` asks in other words;
    ``thing`` names what the labels are; ``words`` maps a printed label to the
    word a question uses for it ("Mar" -> "March").
    """
    year = rng.randrange(2016, 2026)
    quarter = f"Q{rng.randint(1, 4)}"
    month = rng.choice(MONTHS)
    unit: str | None = None
    words: dict[str, str] = {}
    if kind == "bar":
        thing = "site"
        labels = [names.site() for _ in range(rng.randint(5, 6))]
        variant = rng.randrange(4)
        if variant == 0:
            title = f"Chargebacks received by site, {quarter} {year}"
            values, numbers = _printed_values(rng, len(labels), 40, 900)
            anchored = f"In the chart '{title}', how many chargebacks did {{label}} receive?"
            paraphrase = (
                f"How many disputes came in at the {{label}} site in "
                f"{QUARTER_WORDS[quarter]} of {year}?"
            )
        elif variant == 1:
            title = f"Average settlement delay by site, {year}"
            unit = "Hours"
            values, numbers = _printed_values(rng, len(labels), 1.5, 48, decimal=True)
            anchored = f"What average settlement delay does the chart '{title}' show for {{label}}?"
            paraphrase = f"How many hours did settlement take on average at {{label}} in {year}?"
        elif variant == 2:
            title = f"Float shortfall by site, {month} {year}"
            unit = "GHS thousand"
            values, numbers = _printed_values(rng, len(labels), 2, 95, decimal=True)
            anchored = f"What float shortfall does the chart '{title}' show for {{label}}?"
            paraphrase = (
                f"By how many thousand cedis were the agents at {{label}} short of float "
                f"in {month} {year}?"
            )
        else:
            title = f"Open audit findings by site at the end of {year}"
            values, numbers = _printed_values(rng, len(labels), 2, 60)
            anchored = f"How many open audit findings does the chart '{title}' show for {{label}}?"
            paraphrase = (
                f"How many audit issues were still unresolved at {{label}} when {year} closed?"
            )
    elif kind == "line":
        site = names.site()
        variant = rng.randrange(3)
        first = rng.randrange(2012, 2020)
        span = rng.randint(6, 7)
        years = [str(first + offset) for offset in range(span)]
        if variant == 0:
            thing, labels = "year", years
            title = f"Fraud alerts raised at {site}, {years[0]} to {years[-1]}"
            values, numbers = _printed_values(rng, len(labels), 800, 5_000)
            anchored = f"In the chart '{title}', how many alerts were raised in {{label}}?"
            paraphrase = f"How many fraud warnings did {site} record in {{label}}?"
        elif variant == 1:
            thing = "month"
            start = rng.randrange(0, 5)
            labels = [name[:3] for name in MONTHS[start : start + rng.randint(6, 8)]]
            words = {name[:3]: name for name in MONTHS}
            title = f"Refund requests per month at {site}, {year}"
            values, numbers = _printed_values(rng, len(labels), 150, 800)
            anchored = f"How many refund requests does the chart '{title}' show for {{label}}?"
            paraphrase = (
                f"How many customers at {site} asked for their money back in {{label}} {year}?"
            )
        else:
            thing, labels = "year", years
            title = f"Staff turnover at {site}, {years[0]} to {years[-1]}"
            unit = "Percent of staff leaving in the year"
            values, numbers = _printed_values(rng, len(labels), 5, 30, decimal=True)
            anchored = f"What staff turnover does the chart '{title}' show for {{label}}?"
            paraphrase = f"What percentage of employees left {site} during {{label}}?"
    elif kind == "pie":
        site = names.site()
        variant = rng.randrange(3)
        if variant == 0:
            thing, labels = "channel", rng.sample(CHANNELS, 5)
            title = f"Transaction value by channel at {site}, {year}"
            anchored = f"In the chart '{title}', what share does {{label}} have?"
            paraphrase = (
                f"How much of the money moved at {site} in {year} went through the "
                "{label} channel?"
            )
        elif variant == 1:
            thing, labels = "cause", list(COMPLAINT_CAUSES)
            title = f"Complaints by cause at {site}, {quarter} {year}"
            anchored = f"In the chart '{title}', what share is put down to '{{label}}'?"
            paraphrase = (
                f"What proportion of the complaints at {site} in {QUARTER_WORDS[quarter]} "
                f"of {year} had the cause '{{label}}'?"
            )
        else:
            thing, labels = "function", list(BUDGET_FUNCTIONS)
            title = f"Operating budget by function, {site} region, {year}"
            anchored = f"In the chart '{title}', what share goes to {{label}}?"
            paraphrase = (
                f"What part of the {year} budget of the {site} region was spent on {{label}}?"
            )
        values, numbers = _shares(rng, len(labels))
    else:
        raise ValueError(f"unknown chart kind {kind!r}")
    spec = figure_module.ChartSpec(kind, title, labels, values, numbers, unit)
    return spec, {"anchored": anchored, "paraphrase": paraphrase, "thing": thing, "words": words}


def chart_facts(
    spec: figure_module.ChartSpec, ask: dict[str, Any], rng: random.Random, extra: bool
) -> list[dict]:
    """Two questions about single values, and with ``extra`` one about the largest."""
    first, second = rng.sample(range(len(spec.labels)), 2)
    facts: list[dict] = []
    for style, index in (("anchored", first), ("paraphrase", second)):
        label, value = spec.labels[index], spec.values[index]
        facts.append(
            {
                "kind": "chart",
                "style": style,
                "statement": f"{label}: {value}",
                "question": ask[style].format(label=ask["words"].get(label, label)),
                "answer": value,
                "evidence": [label, value],
            }
        )
    if extra:
        top = max(range(len(spec.numbers)), key=spec.numbers.__getitem__)
        facts.append(
            {
                "kind": "chart",
                "style": "superlative",
                "statement": f"{spec.labels[top]}: {spec.values[top]}",
                "question": (
                    f"Which {ask['thing']} has the highest value in the chart '{spec.title}'?"
                ),
                "answer": spec.labels[top],
                "evidence": [spec.labels[top], spec.values[top]],
            }
        )
    return facts


def flow_material(
    script: int, rng: random.Random, names: Names
) -> tuple[figure_module.FlowSpec, list[dict]]:
    """A process of seven steps with two decisions, and four questions about it.

    Each decision sends one answer to a step at the side. The first two questions
    name nothing but what is inside the diagram; the last two quote its title.
    """
    site = names.site()
    script %= 4
    if script == 0:
        limit, days = rng.randrange(2, 20) * 500, rng.randrange(2, 10)
        title = f"Refund approval at the {site} service centre"
        main = [
            "Refund request received",
            "Support agent records the claim",
            f"Amount above GHS {limit:,}?",
            "Supervisor checks the evidence pack",
            "Evidence complete?",
            "Post the reversal entry",
            f"Notify the customer within {days} days",
        ]
        side = ("Finance controller approval", f"Return the claim to the {names.site()} desk")
        answers = ("No", "Yes", "Yes", "No")
        ask_first = f"Who has to approve a refund of more than GHS {limit:,}?"
        ask_second = "Where is a refund claim sent when the evidence pack is not complete?"
    elif script == 1:
        rating, days = rng.randrange(3, 9), rng.randrange(3, 15)
        title = f"Merchant onboarding in the {site} region"
        main = [
            "Merchant application received",
            "Screen the owners against the watch list",
            "Screening hit found?",
            "Inspect the merchant's premises",
            f"Risk rating above {rating}?",
            "Sign the service agreement",
            f"Issue the terminal within {days} working days",
        ]
        side = ("Refer the file to the compliance officer", "Decision by the risk committee")
        answers = ("No", "Yes", "No", "Yes")
        ask_first = "Who gets a merchant's file when the watch list screening finds a hit?"
        ask_second = f"Who decides on a merchant whose risk rating is above {rating}?"
    elif script == 2:
        limit, hour = rng.randrange(4, 40) * 1_000, rng.randrange(15, 19)
        title = f"Float rebalancing for {site} outlets"
        main = [
            "Liquidity request logged",
            "Duty officer confirms the till count",
            f"Shortfall above GHS {limit:,}?",
            "Regional manager approves the trip",
            "Outlet inside the city zone?",
            "Dispatch the cash van",
            f"Reconcile the float by {hour}:00",
        ]
        side = ("Treasury desk releases the funds", "Schedule delivery for the next day")
        answers = ("No", "Yes", "Yes", "No")
        ask_first = f"Who releases the money when an outlet is short by more than GHS {limit:,}?"
        ask_second = "What happens to a float request from an outlet outside the city zone?"
    else:
        limit, days = rng.randrange(2, 30) * 5_000, rng.randrange(5, 30)
        title = f"Purchase requisitions at the {site} depot"
        main = [
            "Purchase requisition raised",
            "Budget holder confirms the cost centre",
            f"Value above GHS {limit:,}?",
            "Procurement officer selects the supplier",
            "Supplier on the framework contract?",
            "Issue the purchase order",
            f"Record the goods receipt within {days} days",
        ]
        side = ("Tender evaluation with three bidders", "Waiver from the head of department")
        answers = ("No", "Yes", "Yes", "No")
        ask_first = f"What is required for a purchase worth more than GHS {limit:,}?"
        ask_second = "What is needed to buy from a supplier that is not on the framework contract?"

    shapes = ("start", "step", "decision", "step", "decision", "step", "end")
    nodes = [
        figure_module.FlowNode(f"s{row}", label, shape, 0, row)
        for row, (label, shape) in enumerate(zip(main, shapes, strict=True))
    ]
    nodes.append(figure_module.FlowNode("x1", side[0], "step", 1, 2))
    nodes.append(figure_module.FlowNode("x2", side[1], "step", 1, 4))
    stay_first, leave_first, stay_second, leave_second = answers
    edges: list[tuple[str, str, str | None]] = [
        ("s0", "s1", None),
        ("s1", "s2", None),
        ("s2", "s3", stay_first),
        ("s2", "x1", leave_first),
        ("x1", "s3", None),
        ("s3", "s4", None),
        ("s4", "s5", stay_second),
        ("s4", "x2", leave_second),
        ("s5", "s6", None),
    ]
    spec = figure_module.FlowSpec(title, nodes, edges)
    label = {node.key: node.label for node in nodes}

    def fact(style: str, question: str, start: str, end: str) -> dict:
        return {
            "kind": "diagram",
            "style": style,
            "statement": f"{label[start]} -> {label[end]}",
            "question": question,
            "answer": label[end],
            "evidence": [label[start], label[end]],
        }

    return spec, [
        fact("paraphrase", ask_first, "s2", "x1"),
        fact("paraphrase", ask_second, "s4", "x2"),
        fact("anchored", f"What is the last step in the flowchart '{title}'?", "s5", "s6"),
        fact(
            "anchored",
            f"In the flowchart '{title}', what happens after '{label['x1']}'?",
            "x1",
            "s3",
        ),
    ]


def org_material(
    script: int, rng: random.Random, names: Names
) -> tuple[figure_module.OrgSpec, list[dict]]:
    """A chart of ten posts on three levels, and four questions about it."""

    def person() -> str:
        return f"{rng.choice(INITIALS)}. {names.site()}"

    region = names.site()
    root_role, head_roles = ORG_ROOTS[script % len(ORG_ROOTS)]
    title = f"Reporting lines in the {region} region"
    root = figure_module.OrgNode(root_role, person())
    for role in head_roles:
        head = figure_module.OrgNode(role, person())
        for _ in range(2):
            head.children.append(
                figure_module.OrgNode(f"{names.site()} {rng.choice(LEAF_UNITS)}", person())
            )
        root.children.append(head)
    spec = figure_module.OrgSpec(title, root)

    first_head, second_head = rng.sample(root.children, 2)
    reporting = rng.choice(first_head.children)
    named = rng.choice(second_head.children)

    def fact(style: str, question: str, answer: str, evidence: list[str]) -> dict:
        return {
            "kind": "diagram",
            "style": style,
            "statement": " / ".join(evidence),
            "question": question,
            "answer": answer,
            "evidence": evidence,
        }

    return spec, [
        fact(
            "paraphrase",
            f"Who does the {reporting.role} report to?",
            first_head.role,
            [reporting.role, first_head.role],
        ),
        fact("paraphrase", f"Who is the {named.role}?", named.name, [named.role, named.name]),
        fact(
            "anchored",
            f"Who holds the post of {second_head.role} in the chart '{title}'?",
            second_head.name,
            [second_head.role, second_head.name],
        ),
        fact(
            "anchored",
            f"Who is at the top of the chart '{title}'?",
            root.name,
            [root.role, root.name],
        ),
    ]


# --------------------------------------------------------------------------
# Policy profile: pages
# --------------------------------------------------------------------------


def _open_page(
    page: pymupdf.Page, fonts: Fonts, headings: list[tuple[str, float]]
) -> tuple[pymupdf.TextWriter, Column, list[str]]:
    writer = pymupdf.TextWriter(page.rect)
    column = Column(writer, fonts, LEFT, RIGHT)
    blocks: list[str] = []
    for text, size in headings:
        if column.heading(text, size):
            blocks.append(text)
    return writer, column, blocks


def _intro(
    column: Column,
    blocks: list[str],
    rng: random.Random,
    names: Names,
    nouns: list[str],
    text_style: str | None,
    facts: list[dict],
) -> None:
    """The paragraph under the headings; with ``text_style`` it states a fact."""
    sentences = paragraph(rng, nouns, 2, 3)
    if text_style:
        stated = text_fact(rng, names, text_style)
        sentences.insert(rng.randint(0, len(sentences)), stated["statement"])
        facts.append(stated)
    placed = column.paragraph(sentences, 11, 15)
    if len(placed) < len(sentences):
        raise AssertionError("the opening paragraph did not fit on the page")
    blocks.append(" ".join(placed))


def _fill(column: Column, blocks: list[str], rng: random.Random, nouns: list[str]) -> None:
    """Paragraphs down to the foot of the page."""
    while True:
        sentences = paragraph(rng, nouns)
        placed = column.paragraph(sentences, 11, 15)
        if placed:
            blocks.append(" ".join(placed))
        if len(placed) < len(sentences):
            return


def place_figure(
    page: pymupdf.Page,
    fonts: Fonts,
    rect: pymupdf.Rect,
    draw: Callable[[figure_module.Canvas, pymupdf.Rect], list[dict]],
    *,
    as_picture: bool,
) -> tuple[list[dict], list[str]]:
    """Draw a figure into ``rect``: as vector graphics, or as a picture of them.

    Returns the figure's facts and every string printed in it.
    """
    if not as_picture:
        canvas = figure_module.Canvas(page, fonts)
        facts = draw(canvas, rect)
        canvas.commit()
        return facts, canvas.printed
    scratch = pymupdf.open()
    try:
        canvas = figure_module.Canvas(scratch.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT), fonts)
        facts = draw(canvas, rect)
        canvas.commit()
        png = canvas.page.get_pixmap(clip=rect, dpi=RASTER_DPI, alpha=False).tobytes("png")
    finally:
        scratch.close()
    page.insert_image(rect, stream=png)
    return facts, canvas.printed


def draw_figure_page(
    page: pymupdf.Page,
    fonts: Fonts,
    rng: random.Random,
    names: Names,
    nouns: list[str],
    headings: list[tuple[str, float]],
    *,
    kind: str,
    rendering: str,
    figure_id: str,
    figure_number: str,
    script: int = 0,
    questions: int = 2,
    extra: bool = False,
    text_style: str | None = None,
) -> PageContent:
    """Headings, a paragraph, one chart or diagram with its caption, then text.

    ``rendering`` is ``vector``, ``image`` (the figure is a picture in the page) or
    ``scan`` (drawn as vectors here; the caller turns the whole page into a scan).
    """
    writer, column, blocks = _open_page(page, fonts, headings)
    facts: list[dict] = []
    _intro(column, blocks, rng, names, nouns, text_style, facts)

    if kind in figure_module.CHART_DRAWERS:
        chart, ask = chart_material(kind, rng, names)
        title, height = chart.title, CHART_HEIGHT
        asked = chart_facts(chart, ask, rng, extra)

        def draw(canvas: figure_module.Canvas, rect: pymupdf.Rect) -> list[dict]:
            return figure_module.CHART_DRAWERS[kind](canvas, rect, chart)

    elif kind == "flowchart":
        flow, asked = flow_material(script, rng, names)
        title, height = flow.title, figure_module.flowchart_height(flow)
        asked = asked[:questions]

        def draw(canvas: figure_module.Canvas, rect: pymupdf.Rect) -> list[dict]:
            return figure_module.draw_flowchart(canvas, rect, flow)

    elif kind == "org_chart":
        org, asked = org_material(script, rng, names)
        title, height = org.title, figure_module.org_chart_height(org)
        asked = asked[:questions]

        def draw(canvas: figure_module.Canvas, rect: pymupdf.Rect) -> list[dict]:
            return figure_module.draw_org_chart(canvas, rect, org)

    else:
        raise ValueError(f"unknown figure kind {kind!r}")

    rect = pymupdf.Rect(
        LEFT + FIGURE_INSET, column.y + 4, RIGHT - FIGURE_INSET, column.y + 4 + height
    )
    drawn, printed = place_figure(page, fonts, rect, draw, as_picture=rendering == "image")
    column.y = rect.y1 + 6
    caption = f"Figure {figure_number}: {title}"
    column.write_lines(fonts.wrap(caption, "tibo", 10.5, column.width), "tibo", 10.5, 14)
    blocks.append(caption)
    column.y += 8
    _fill(column, blocks, rng, nouns)
    writer.write_text(page)

    for fact in asked:
        fact["figure"] = figure_id
    figure = {
        "id": figure_id,
        "kind": kind,
        "rendering": rendering,
        "title": title,
        "caption": caption,
        "facts": drawn,
        "printed": printed,
        "numbers": list(dict.fromkeys(numbers_in("\n".join([*printed, caption])))),
    }
    return PageContent(
        f"{kind}:{rendering}",
        blocks,
        None,
        None,
        headings[-1][0] if headings else None,
        facts=[*facts, *asked],
        figures=[figure],
        end_y=column.y,
    )


def draw_prose_facts(
    page: pymupdf.Page,
    fonts: Fonts,
    rng: random.Random,
    names: Names,
    nouns: list[str],
    headings: list[tuple[str, float]],
    styles: list[str],
    *,
    bottom: float = BOTTOM,
) -> PageContent:
    """A page of text that states one fact per style, each in one of its first paragraphs."""
    writer, column, blocks = _open_page(page, fonts, headings)
    column.bottom = bottom
    stated = [text_fact(rng, names, style) for style in styles]
    slots = dict(zip(sorted(rng.sample(range(3), len(stated))), stated, strict=True))
    index = 0
    while True:
        sentences = paragraph(rng, nouns)
        fact = slots.get(index)
        if fact:
            sentences.insert(rng.randint(0, len(sentences)), fact["statement"])
        placed = column.paragraph(sentences, 11, 15)
        if fact and fact["statement"] not in placed:
            raise AssertionError("fact sentence did not fit on the page")
        if placed:
            blocks.append(" ".join(placed))
        if len(placed) < len(sentences):
            break
        index += 1
    if index < max(slots):
        raise AssertionError("the page was full before every fact was stated")
    writer.write_text(page)
    return PageContent(
        "prose",
        blocks,
        None,
        None,
        headings[-1][0] if headings else None,
        facts=stated,
        end_y=column.y,
    )


# --------------------------------------------------------------------------
# Policy profile: hard tables
# --------------------------------------------------------------------------

ROW_HEIGHT, CELL_SIZE, CELL_PAD = 19.0, 9.2, 6.0


def table_rows(rng: random.Random, names: Names, header: list[str], n: int) -> list[list[str]]:
    rows: list[list[str]] = []
    for _ in range(n):
        row = []
        for name in header:
            if name == "Reference":
                row.append(names.code("TR"))
            elif name == "Site":
                row.append(names.site())
            elif name == "Channel":
                row.append(rng.choice(CHANNELS))
            elif name == "Status":
                row.append(rng.choice(STATUSES))
            elif "GHS" in name:
                row.append(money(rng))
            elif "days" in name:
                row.append(str(rng.randrange(1, 400)))
            else:
                row.append(count(rng))
        rows.append(row)
    return rows


def simple_cell_facts(header: list[str], rows: list[list[str]]) -> list[dict]:
    """Every cell right of the first column, with its row's first cell and its column header."""
    return [
        {"row": row[0], "header": [header[column]], "value": row[column]}
        for row in rows
        for column in range(1, len(row))
    ]


def _cell_question(header: list[str], row: list[str], column: int, what: str) -> dict:
    return {
        "kind": "table_cell",
        "statement": " | ".join(row),
        "question": f"What is the {header[column]} for {what} {row[0]}?",
        "answer": row[column],
        "evidence": [row[0], row[column]],
    }


def _column_edges(left: float, width: float, shares: list[float]) -> list[float]:
    edges = [left]
    for share in shares:
        edges.append(edges[-1] + share * width)
    return edges


def _write_row(
    writer: pymupdf.TextWriter,
    fonts: Fonts,
    row: list[str],
    edges: list[float],
    align: list[str],
    baseline: float,
    font: str,
) -> None:
    for column, cell in enumerate(row):
        if not cell:
            continue
        width = fonts.width(cell, font, CELL_SIZE)
        if align[column] == "r":
            x = edges[column + 1] - CELL_PAD - width
        elif align[column] == "c":
            x = (edges[column] + edges[column + 1] - width) / 2
        else:
            x = edges[column] + CELL_PAD
        writer.append((x, baseline), cell, font=fonts.fonts[font], fontsize=CELL_SIZE)


def _caption(column: Column, blocks: list[str], caption: str) -> None:
    column.y += 6
    column.write_lines([caption], "tibo", 10.5, 14)
    blocks.append(caption)
    column.y += 6


def draw_merged_table(
    page: pymupdf.Page,
    fonts: Fonts,
    rng: random.Random,
    names: Names,
    nouns: list[str],
    headings: list[tuple[str, float]],
    table_number: str,
    *,
    questions: int = 1,
    text_style: str | None = None,
) -> PageContent:
    """A ruled table whose header has two rows: a year spans two columns of amounts."""
    writer, column, blocks = _open_page(page, fonts, headings)
    facts: list[dict] = []
    _intro(column, blocks, rng, names, nouns, text_style, facts)
    first = rng.randrange(2019, 2025)
    years = [str(first), str(first + 1)]
    caption = f"Table {table_number}: Float position by site, {years[0]} and {years[1]}"
    _caption(column, blocks, caption)

    leaves = ["Opening (GHS)", "Closing (GHS)"]
    rows = [
        [names.site(), money(rng), money(rng), money(rng), money(rng), rng.choice(STATUSES)]
        for _ in range(rng.randint(9, 13))
    ]
    edges = _column_edges(column.left, column.width, [0.20, 0.16, 0.16, 0.16, 0.16, 0.16])
    align = ["l", "r", "r", "r", "r", "l"]
    top = column.y
    body_top = top + 2 * ROW_HEIGHT
    bottom = body_top + len(rows) * ROW_HEIGHT
    # Header: "Site" and "Status" are two rows high, each year is two columns wide.
    tall = top + ROW_HEIGHT + 3.2
    writer.append((edges[0] + CELL_PAD, tall), "Site", font=fonts.fonts["hebo"], fontsize=CELL_SIZE)
    writer.append(
        (edges[5] + CELL_PAD, tall), "Status", font=fonts.fonts["hebo"], fontsize=CELL_SIZE
    )
    for index, year in enumerate(years):
        centre = (edges[1 + 2 * index] + edges[3 + 2 * index]) / 2
        writer.append(
            (centre - fonts.width(year, "hebo", CELL_SIZE) / 2, top + ROW_HEIGHT * 0.68),
            year,
            font=fonts.fonts["hebo"],
            fontsize=CELL_SIZE,
        )
    _write_row(
        writer,
        fonts,
        ["", *leaves, *leaves, ""],
        edges,
        ["l", "c", "c", "c", "c", "l"],
        top + ROW_HEIGHT * 1.68,
        "hebo",
    )
    for index, row in enumerate(rows):
        _write_row(writer, fonts, row, edges, align, body_top + (index + 0.68) * ROW_HEIGHT, "helv")
    shape = page.new_shape()
    shape.draw_line((edges[0], top), (edges[-1], top))
    shape.draw_line((edges[1], top + ROW_HEIGHT), (edges[5], top + ROW_HEIGHT))
    for index in range(len(rows) + 1):
        y = body_top + index * ROW_HEIGHT
        shape.draw_line((edges[0], y), (edges[-1], y))
    for index, x in enumerate(edges):
        # The lines between "Opening" and "Closing" start under the year they belong to.
        shape.draw_line((x, top + ROW_HEIGHT if index in (2, 4) else top), (x, bottom))
    shape.finish(color=(0, 0, 0), width=0.6)
    shape.commit()
    column.y = bottom + 8
    _fill(column, blocks, rng, nouns)
    writer.write_text(page)

    cells = [["Site", *years, "Status"], [*leaves, *leaves], *rows]
    blocks.insert(blocks.index(caption) + 1, " ".join(" ".join(row) for row in cells))
    cell_facts = []
    for row in rows:
        for index, year in enumerate(years):
            for offset, leaf in enumerate(leaves):
                cell_facts.append(
                    {"row": row[0], "header": [year, leaf], "value": row[1 + 2 * index + offset]}
                )
        cell_facts.append({"row": row[0], "header": ["Status"], "value": row[5]})
    for row in rng.sample(rows, questions):
        index, offset = rng.randrange(2), rng.randrange(2)
        value = row[1 + 2 * index + offset]
        facts.append(
            {
                "kind": "table_cell",
                "statement": " | ".join(row),
                "question": (
                    f"What was the {years[index]} {('opening', 'closing')[offset]} float "
                    f"in GHS at the {row[0]} site?"
                ),
                "answer": value,
                "evidence": [row[0], value],
            }
        )
    return PageContent(
        "merged_header",
        blocks,
        cells,
        None,
        headings[-1][0] if headings else None,
        facts=facts,
        cell_facts=cell_facts,
        end_y=column.y,
    )


def draw_plain_table(
    page: pymupdf.Page,
    fonts: Fonts,
    rng: random.Random,
    names: Names,
    nouns: list[str],
    headings: list[tuple[str, float]],
    table_number: str,
    *,
    questions: int = 1,
    text_style: str | None = None,
) -> PageContent:
    """A table set without any ruling lines: columns are told apart by white space alone."""
    writer, column, blocks = _open_page(page, fonts, headings)
    facts: list[dict] = []
    _intro(column, blocks, rng, names, nouns, text_style, facts)
    kind = rng.choice(TABLE_KINDS)
    quarter, year = f"Q{rng.randint(1, 4)}", rng.randrange(2012, 2026)
    caption = f"Table {table_number}: {kind['title']}, {quarter} {year}"
    _caption(column, blocks, caption)

    header = list(kind["columns"])
    rows = table_rows(rng, names, header, rng.randint(9, 14))
    edges = _column_edges(column.left, column.width, kind["widths"])
    pitch = 17.0
    top = column.y
    for index, row in enumerate([header, *rows]):
        _write_row(
            writer,
            fonts,
            row,
            edges,
            kind["align"],
            top + (index + 0.68) * pitch,
            "hebo" if index == 0 else "helv",
        )
    column.y = top + (len(rows) + 1) * pitch + 8
    _fill(column, blocks, rng, nouns)
    writer.write_text(page)

    cells = [header, *rows]
    blocks.insert(blocks.index(caption) + 1, " ".join(" ".join(row) for row in cells))
    value_column = next(i for i, name in enumerate(header) if "GHS" in name)
    for row in rng.sample(rows, questions):
        facts.append(_cell_question(header, row, value_column, "reference"))
    return PageContent(
        "no_rules",
        blocks,
        cells,
        None,
        headings[-1][0] if headings else None,
        facts=facts,
        cell_facts=simple_cell_facts(header, rows),
        end_y=column.y,
    )


def draw_continued_table(
    first_page: pymupdf.Page,
    next_page: Callable[[], pymupdf.Page],
    fonts: Fonts,
    rng: random.Random,
    names: Names,
    nouns: list[str],
    headings: list[tuple[str, float]],
    table_number: str,
    *,
    repeat_header: bool = True,
    question_on_first_page: bool = False,
) -> tuple[PageContent, PageContent]:
    """A ruled table that fills the first page to its foot and goes on overleaf.

    With ``repeat_header`` the second page starts with the header row again;
    without it the rows there have nothing above them that names the columns.
    ``next_page`` makes the second page; it is called once the first is finished,
    because adding a page to a document invalidates the pages already open.
    """
    kind = TABLE_KINDS[1]  # the exception register: every row starts with a reference
    header = list(kind["columns"])
    quarter, year = f"Q{rng.randint(1, 4)}", rng.randrange(2012, 2026)
    title = f"Table {table_number}: {kind['title']}, {quarter} {year}"
    section = headings[-1][0] if headings else None
    count_column = header.index("Open items")
    contents: list[PageContent] = []

    def grid(page: pymupdf.Page, edges: list[float], top: float, lines: int) -> None:
        shape = page.new_shape()
        for index in range(lines + 1):
            y = top + index * ROW_HEIGHT
            shape.draw_line((edges[0], y), (edges[-1], y))
        for x in edges:
            shape.draw_line((x, top), (x, top + lines * ROW_HEIGHT))
        shape.finish(color=(0, 0, 0), width=0.6)
        shape.commit()

    for part in range(2):
        page = first_page if part == 0 else next_page()
        writer, column, blocks = _open_page(page, fonts, headings if part == 0 else [])
        facts: list[dict] = []
        if part == 0:
            _intro(column, blocks, rng, names, nouns, None, facts)
        caption = title if part == 0 else f"{title} (continued)"
        _caption(column, blocks, caption)
        edges = _column_edges(column.left, column.width, kind["widths"])
        top = column.y
        with_header = part == 0 or repeat_header
        # The first page is filled to its foot; the rest of the table is shorter.
        body = int((BOTTOM - top) // ROW_HEIGHT) - 1 if part == 0 else rng.randint(10, 15)
        rows = table_rows(rng, names, header, body)
        shown = [header, *rows] if with_header else rows
        for index, row in enumerate(shown):
            _write_row(
                writer,
                fonts,
                row,
                edges,
                kind["align"],
                top + (index + 0.68) * ROW_HEIGHT,
                "hebo" if with_header and index == 0 else "helv",
            )
        grid(page, edges, top, len(shown))
        column.y = top + len(shown) * ROW_HEIGHT + 8
        if part == 1:
            _fill(column, blocks, rng, nouns)
        writer.write_text(page)
        blocks.insert(blocks.index(caption) + 1, " ".join(" ".join(row) for row in shown))
        if part == 1 or question_on_first_page:
            row = rng.choice(rows)
            facts.append(
                {
                    "kind": "table_cell",
                    "statement": " | ".join(row),
                    "question": (
                        f"How many open items does the exception register list for "
                        f"reference {row[0]}?"
                    ),
                    "answer": row[count_column],
                    "evidence": [row[0], row[count_column]],
                }
            )
        if part == 0:
            layout = "continued"
        else:
            layout = "continued" if repeat_header else "continued_no_header"
        contents.append(
            PageContent(
                layout,
                blocks,
                shown,
                None,
                section,
                facts=facts,
                cell_facts=simple_cell_facts(header, rows),
                end_y=column.y,
            )
        )
    return contents[0], contents[1]


# --------------------------------------------------------------------------
# Policy profile: the document
# --------------------------------------------------------------------------


def policy_units() -> list[dict[str, Any]]:
    """What the policy file holds, before the pages are put in a random order.

    47 units and 50 pages (a continued table takes two), with 120 questions:
    40 about charts, 28 about diagrams, 12 about table cells, 16 on hard scans
    and 24 about sentences (12 in the page's words, 12 paraphrased).
    """
    units: list[dict[str, Any]] = []
    styles = iter(["exact", "paraphrase"] * 8)
    for kind in ("bar", "line", "pie"):
        for rendering in ("vector", "image", "scan"):
            for _ in range(2):
                index = sum(1 for unit in units if unit["class"] == "chart")
                units.append(
                    {
                        "class": "chart",
                        "kind": kind,
                        "rendering": rendering,
                        "extra": index % 5 == 0,
                        "text_style": next(styles) if index % 3 == 1 else None,
                    }
                )
    for kind in ("flowchart", "org_chart"):
        for script, rendering in enumerate(("vector", "vector", "image", "scan")):
            units.append(
                {
                    "class": "diagram",
                    "kind": kind,
                    "rendering": rendering,
                    "script": script,
                    "questions": 4 if rendering == "vector" else 3,
                    "text_style": next(styles) if script % 2 == 0 else None,
                }
            )
    for layout in ("merged_header", "no_rules"):
        for index in range(3):
            units.append(
                {
                    "class": "hard_table",
                    "layout": layout,
                    "questions": 2 if index == 0 else 1,
                    "text_style": next(styles),
                }
            )
    for index in range(3):
        units.append(
            {
                "class": "hard_table",
                "layout": "continued",
                "repeat_header": index < 2,
                "question_on_first_page": index == 0,
            }
        )
    for effect in HARD_SCAN_EFFECTS:
        bases = ("prose", "prose") if effect == "handwriting" else ("prose", "table")
        for base in bases:
            units.append({"class": "hard_scan", "effect": effect, "base": base})
    for _ in range(4):
        units.append({"class": "prose"})
    return units


def _scan_fact(fact: dict, style: str | None = None) -> dict:
    """The same fact, asked for on a scanned page."""
    return {**fact, "kind": "scan", "style": style or fact["kind"]}


def generate_policy(
    out_dir: Path,
    name: str,
    *,
    seed: int = 11,
    log=print,
) -> tuple[Path, Path]:
    """Write the policy file ``<name>.pdf`` and ``<name>.truth.json``; return both paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed * 1_000_003 + 50_021)
    names = Names(rng)
    fonts = Fonts()
    units = policy_units()
    rng.shuffle(units)
    page_count = sum(2 if unit.get("layout") == "continued" else 1 for unit in units)
    header = f"{POLICY_TITLE} - {name}"

    document = pymupdf.open()
    truth = Truth(file=f"{name}.pdf", sha256="", seed=seed, header=header, profile="policy")
    overlay_fonts: dict[str, str] = {}

    chapter = section = 0
    pages_left_in_chapter = 0
    figures_in_chapter = tables_in_chapter = 0
    topic_title, nouns = TOPICS[0]
    number = 0

    def add(page_class: str, content: PageContent) -> None:
        truth.pages.append(
            PageTruth(
                page=number,
                page_class=page_class,
                layout=content.layout,
                text="\n".join(content.blocks),
                cells=content.cells,
                fact=None,
                section=content.section,
                facts=content.facts,
                figures=content.figures,
                cell_facts=content.cell_facts,
            )
        )

    for unit in units:
        headings: list[tuple[str, float]] = []
        if pages_left_in_chapter <= 0:
            chapter += 1
            section = 0
            figures_in_chapter = tables_in_chapter = 0
            pages_left_in_chapter = rng.randint(5, 9)
            topic_title, nouns = TOPICS[(chapter - 1) % len(TOPICS)]
            headings.append((f"{chapter}. {topic_title}", 17.0))
        pages_left_in_chapter -= 1
        if headings or rng.random() < 0.7:
            section += 1
            headings.append((f"{chapter}.{section} {rng.choice(SECTION_WORDS)}", 12.5))

        number += 1
        page_class = unit["class"]
        scanned = page_class == "hard_scan" or unit.get("rendering") == "scan"
        scratch = pymupdf.open() if scanned else None
        # Not `scratch or document`: a document without pages is falsy.
        owner = document if scratch is None else scratch
        target = owner.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        draw_running_lines(target, fonts, header, f"Page {number} of {page_count}")
        jpeg: bytes | None = None

        if page_class in ("chart", "diagram"):
            figures_in_chapter += 1
            content = draw_figure_page(
                target,
                fonts,
                rng,
                names,
                nouns,
                headings,
                kind=unit["kind"],
                rendering=unit["rendering"],
                figure_id=f"p{number}-f1",
                figure_number=f"{chapter}.{figures_in_chapter}",
                script=unit.get("script", 0),
                questions=unit.get("questions", 2),
                extra=unit.get("extra", False),
                text_style=unit["text_style"],
            )
            if scanned:
                jpeg = degrade(target, rng)
        elif page_class == "hard_table" and unit["layout"] == "continued":
            tables_in_chapter += 1

            def overleaf(following: int = number + 1) -> pymupdf.Page:
                page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
                draw_running_lines(page, fonts, header, f"Page {following} of {page_count}")
                return page

            content, continued = draw_continued_table(
                target,
                overleaf,
                fonts,
                rng,
                names,
                nouns,
                headings,
                f"{chapter}.{tables_in_chapter}",
                repeat_header=unit["repeat_header"],
                question_on_first_page=unit["question_on_first_page"],
            )
            add(page_class, content)
            number += 1
            pages_left_in_chapter -= 1
            content = continued
        elif page_class == "hard_table":
            tables_in_chapter += 1
            draw_one = draw_merged_table if unit["layout"] == "merged_header" else draw_plain_table
            content = draw_one(
                target,
                fonts,
                rng,
                names,
                nouns,
                headings,
                f"{chapter}.{tables_in_chapter}",
                questions=unit["questions"],
                text_style=unit["text_style"],
            )
        elif page_class == "hard_scan":
            effect, base = unit["effect"], unit["base"]
            overlaid = effect in ("stamp", "handwriting")
            if base == "prose":
                styles = ["exact"] if overlaid else ["exact", "paraphrase"]
                rng.shuffle(styles)
                content = draw_prose_facts(
                    target,
                    fonts,
                    rng,
                    names,
                    nouns,
                    headings,
                    styles,
                    bottom=BOTTOM - 100 if overlaid else BOTTOM,
                )
                content.facts = [_scan_fact(fact) for fact in content.facts]
            else:
                tables_in_chapter += 1
                stated = text_fact(rng, names, rng.choice(("exact", "paraphrase")))
                content = draw_table(
                    target,
                    fonts,
                    rng,
                    names,
                    nouns,
                    headings,
                    f"{chapter}.{tables_in_chapter}",
                    intro_statement=stated["statement"],
                )
                row = content.fact.statement.split(" | ")
                key = row[0] if content.fact.style == "keyword" else row[1]
                content.facts = [
                    {
                        "kind": "scan",
                        "style": "table_cell",
                        "statement": content.fact.statement,
                        "question": content.fact.question,
                        "answer": content.fact.answer,
                        "evidence": [key, content.fact.answer],
                    },
                    _scan_fact(stated),
                ]
                content.cell_facts = simple_cell_facts(content.cells[0], content.cells[1:])
            lines = at = None
            if effect == "stamp":
                date = f"{rng.randint(1, 28):02d} {rng.choice(MONTHS)[:3].upper()} "
                date += str(rng.randrange(2019, 2026))
                reference = names.code("RC")
                lines = ["RECEIVED", date, f"REF {reference}"]
                at = (rng.uniform(250, 330), min(content.end_y - 30, BOTTOM - 125))
                if base == "prose":
                    content.facts.append(
                        {
                            "kind": "scan",
                            "style": "stamp",
                            "statement": " ".join(lines),
                            "question": (
                                f"On what date was the document with stamp reference "
                                f"{reference} received?"
                            ),
                            "answer": date,
                            "evidence": [reference, date],
                        }
                    )
            elif effect == "handwriting":
                amount = f"{rng.randrange(2, 40) * 500:,}"
                initial, surname = rng.choice(INITIALS), names.site()
                lines = [f"Limit raised to GHS {amount}", f"approved - {initial}. {surname}"]
                at = (LEFT + rng.uniform(10, 60), content.end_y + 6)
                content.facts.append(
                    {
                        "kind": "scan",
                        "style": "handwriting",
                        "statement": " / ".join(lines),
                        "question": (
                            f"To what amount in GHS does the handwritten note approved by "
                            f"{initial}. {surname} raise the limit?"
                        ),
                        "answer": amount,
                        "evidence": [surname, amount],
                    }
                )
            jpeg, done = degrade_hard(target, rng, effect, lines=lines, at=at)
            if "font" in done:
                overlay_fonts[effect] = done["font"]
            content.layout = f"{effect}:{base}"
        else:
            content = draw_prose_facts(
                target, fonts, rng, names, nouns, headings, ["exact", "paraphrase"]
            )

        if scratch is not None:
            scratch.close()
            page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
            page.insert_image(page.rect, stream=jpeg)
        add(page_class, content)

    if number != page_count:
        raise AssertionError(f"drew {number} pages, expected {page_count}")
    pdf_path = out_dir / f"{name}.pdf"
    document.save(pdf_path, garbage=3, deflate=True)
    document.close()
    truth.sha256 = _sha256(pdf_path)
    truth.notes = {"overlay_fonts": overlay_fonts}
    for page in truth.pages:
        for fact in page.facts:
            truth.questions.append(
                {
                    "id": f"g{len(truth.questions) + 1:03d}",
                    "page": page.page,
                    "class": page.page_class,
                    "layout": page.layout,
                    "kind": fact["kind"],
                    "style": fact.get("style"),
                    "question": fact["question"],
                    "answer": fact["answer"],
                    "evidence": fact["evidence"],
                }
            )

    truth_path = out_dir / f"{name}.truth.json"
    truth_path.write_text(json.dumps(truth.to_json(), ensure_ascii=False), encoding="utf-8")
    size_mb = pdf_path.stat().st_size / 2**20
    log(f"wrote {pdf_path} ({page_count} pages, {size_mb:.1f} MB) and {truth_path.name}")
    return pdf_path, truth_path


# --------------------------------------------------------------------------
# Real documents: scans of their own pages
# --------------------------------------------------------------------------

_PAGE_NUMBER = re.compile(r"^[\divxlcdm]{1,6}$", re.IGNORECASE)


def body_text(page: pymupdf.Page, header_band: float, footer_band: float) -> str:
    """The page's text layer without its running header and its page number.

    A block that ends above ``header_band`` (points from the top) is the running
    header. A block that starts below ``footer_band`` and holds nothing but a page
    number is dropped; footnotes there stay.
    """
    parts: list[str] = []
    for _x0, y0, _x1, y1, text, _number, kind in page.get_text("blocks"):
        text = text.strip()
        if kind != 0 or not text:
            continue
        if y1 <= header_band:
            continue
        if y0 >= footer_band and _PAGE_NUMBER.match(text):
            continue
        parts.append(text)
    return "\n".join(parts)


def scan_copy(
    source: Path,
    out_dir: Path,
    name: str,
    scan_pages: Collection[int],
    *,
    seed: int = 7,
    header_band: float = 60.0,
    footer_band: float = 690.0,
    annotations: dict[str, Any] | None = None,
    log=print,
) -> tuple[Path, Path]:
    """Copy a real PDF with ``scan_pages`` replaced by scans of themselves.

    Each of those pages becomes a picture of the page, degraded as a scanner
    would (``degrade``), with no text layer. The truth of every page is the text
    layer of the original. ``annotations`` adds what a text layer cannot tell::

        {"pages": {"25": {"class": "figure", "figures": [...], "cell_facts": [...]}}}

    A page without an entry has class ``text``. Returns the PDF and its truth file.
    """
    source, out_dir = Path(source), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed * 1_000_003 + 77)
    noted = {int(page): entry for page, entry in ((annotations or {}).get("pages") or {}).items()}
    wanted = set(scan_pages)

    original = pymupdf.open(source)
    unknown = sorted(page for page in wanted | set(noted) if not 1 <= page <= original.page_count)
    if unknown:
        raise ValueError(f"{source.name} has {original.page_count} pages; no page {unknown}")
    document = pymupdf.open()
    truth = Truth(file=f"{name}.pdf", sha256="", seed=seed, header=None, profile="real")
    for index in range(original.page_count):
        number = index + 1
        page = original[index]
        entry = noted.get(number, {})
        shows = entry.get("class", "text")
        if shows not in REAL_CLASSES or shows == "scan":
            raise ValueError(f"page {number}: class must be text, table or figure, not {shows!r}")
        scanned = number in wanted
        if scanned:
            jpeg = degrade(page, rng)
            copy = document.new_page(width=page.rect.width, height=page.rect.height)
            copy.insert_image(copy.rect, stream=jpeg)
        else:
            document.insert_pdf(original, from_page=index, to_page=index)
        figures = []
        for figure in entry.get("figures", []):
            printed = list(figure.get("printed", []))
            figures.append(
                {
                    "rendering": "scan" if scanned else figure.get("rendering", "image"),
                    "numbers": list(
                        dict.fromkeys(numbers_in("\n".join([*printed, figure.get("caption", "")])))
                    ),
                    **{key: value for key, value in figure.items() if key != "rendering"},
                }
            )
        truth.pages.append(
            PageTruth(
                page=number,
                page_class="scan" if scanned else shows,
                layout=shows,
                text=body_text(page, header_band, footer_band),
                cells=None,
                fact=None,
                figures=figures,
                cell_facts=list(entry.get("cell_facts", [])),
            )
        )
    truth.notes = {
        "source": source.name,
        "source_sha256": _sha256(source),
        "scan_pages": sorted(wanted),
        "header_band": header_band,
        "footer_band": footer_band,
    }
    original.close()
    pdf_path = out_dir / f"{name}.pdf"
    document.save(pdf_path, garbage=3, deflate=True)
    document.close()
    truth.sha256 = _sha256(pdf_path)
    truth_path = out_dir / f"{name}.truth.json"
    truth_path.write_text(json.dumps(truth.to_json(), ensure_ascii=False), encoding="utf-8")
    size_mb = pdf_path.stat().st_size / 2**20
    log(
        f"wrote {pdf_path} ({len(truth.pages)} pages, {len(wanted)} of them scans, "
        f"{size_mb:.1f} MB) and {truth_path.name}"
    )
    return pdf_path, truth_path


def describe(truth: dict) -> str:
    counts = truth["class_counts"]
    chars = [len(page["text"]) for page in truth["pages"]]
    mean = sum(chars) / max(1, len(chars))
    kinds: dict[str, int] = {}
    for question in truth["questions"]:
        kind = question.get("kind") or question.get("style") or "other"
        kinds[kind] = kinds.get(kind, 0) + 1
    return (
        f"{truth['file']}: {truth['page_count']} pages "
        f"({', '.join(f'{n} {name}' for name, n in counts.items())}); "
        f"{mean:.0f} characters per page on average (sd "
        f"{math.sqrt(sum((c - mean) ** 2 for c in chars) / max(1, len(chars))):.0f}); "
        f"{len(truth['questions'])} questions "
        f"({', '.join(f'{n} {kind}' for kind, n in kinds.items())})"
    )
