"""Streaming chunker: sections, page boundaries, tables, overlap."""

from __future__ import annotations

from collections.abc import Iterator

from app.rag.ingestion.chunker import TextChunk, chunk_pages, chunk_text

SENTENCE = "The settlement file is compared with the ledger line by line. "


def chunks_of(pages: list[tuple[int | None, str]], **options) -> list[TextChunk]:
    return list(chunk_pages(pages, **options))


def test_chunk_pages_is_lazy() -> None:
    """Chunks come out while pages are still being read, not after the last page."""
    requested: list[int] = []

    def pages() -> Iterator[tuple[int, str]]:
        for number in range(1, 1001):
            requested.append(number)
            yield number, f"Page {number}. " + SENTENCE * 5

    stream = chunk_pages(pages(), chunk_size=400, overlap=40)
    first = next(stream)

    assert first.page == 1
    assert max(requested) <= 2  # only as far as needed to finish page 1


def test_empty_and_blank_pages_yield_nothing() -> None:
    assert chunks_of([]) == []
    assert chunks_of([(1, ""), (2, "   \n\n  ")]) == []


def test_chunk_text_backward_compatible() -> None:
    text = "Para one.\n\n" + ("word " * 80) + "\n\nPara three."
    chunks = chunk_text(text, chunk_size=120, overlap=20)
    assert len(chunks) >= 2
    assert all(c.strip() for c in chunks)
    assert chunks[0].startswith("Para one.")
    assert chunks[-1].endswith("Para three.")


# ---- figure descriptions ----------------------------------------------------------

LABEL = "Figure (described from the image by qwen2.5vl:7b):"


def test_the_figure_label_is_the_one_the_converter_writes() -> None:
    """The converter and the backend share no code, so the wording is pinned on both sides.

    tools/pdf_convert/src/pdf_convert/figures.py has FIGURE_LABEL with the same text.
    """
    from app.rag.ingestion.chunker import FIGURE_LABEL

    assert FIGURE_LABEL.match(f"{LABEL} Kind: bar chart")
    assert FIGURE_LABEL.match("Figure (described from the image by hf.co/ibm/granite:Q4_K_M):")
    assert not FIGURE_LABEL.match("Figure 3: Chargebacks by site")
    assert not FIGURE_LABEL.match(f"See {LABEL}")


def test_a_figure_description_is_a_chunk_of_its_own() -> None:
    """Behind a paragraph it would be a small part of what the chunk's vector stands for."""
    description = f"{LABEL} Kind: bar chart\nTitle: Chargebacks by site\nBokafu: 420\nMesola: 388"
    markdown = "## 4.6 Escalation\n\n" + SENTENCE + "\n\n" + description + "\n\n" + SENTENCE

    chunks = chunks_of([(7, markdown)], chunk_size=1000, overlap=100)

    assert [c.text for c in chunks] == [
        "## 4.6 Escalation\n\n" + SENTENCE.strip(),
        description,
        SENTENCE.strip(),  # and nothing of the description is carried into what follows
    ]
    assert [c.page for c in chunks] == [7, 7, 7]
    assert [c.section for c in chunks] == ["4.6 Escalation"] * 3


def test_a_heading_right_above_a_figure_description_stays_with_it() -> None:
    description = f"{LABEL} Kind: flowchart\nStart -> Check the file"
    markdown = SENTENCE * 2 + "\n\n### Refund process\n\n" + description

    chunks = chunks_of([(2, markdown)], chunk_size=1000, overlap=100)

    assert chunks[-1].text == "### Refund process\n\n" + description
    assert chunks[-1].section == "Refund process"
    assert "Refund process" not in chunks[0].text


def test_a_split_figure_description_carries_its_label_on_every_part() -> None:
    lines = [f"Site {number:02d}: {number * 37}" for number in range(1, 61)]
    description = f"{LABEL} Kind: bar chart\n" + "\n".join(lines)

    chunks = chunks_of([(3, "Intro.\n\n" + description + "\n\nOutro.")], chunk_size=300, overlap=30)

    parts = [c for c in chunks if "Site " in c.text]
    assert len(parts) > 3
    for part in parts:
        assert f"{LABEL} Kind: bar chart" in part.text  # each part says what it is
        assert len(part.text) <= 300 + len("Intro.\n\n")
    found = [line for part in parts for line in part.text.split("\n") if line.startswith("Site ")]
    assert found == lines  # nothing lost, nothing twice, no line cut in two
    # The description does not leak into the overlap of the text that follows.
    after = next(c for c in chunks if "Outro." in c.text)
    assert "Site 60" not in after.text or LABEL in after.text


def test_a_long_first_line_is_cut_back_to_the_label() -> None:
    description = f"{LABEL} " + ("The chart shows many things. " * 40)

    parts = chunks_of([(None, description)], chunk_size=250, overlap=0)

    assert len(parts) > 2
    assert all(part.text.startswith(LABEL) for part in parts)
    assert all(len(part.text) <= 250 for part in parts)


# ---- sections ---------------------------------------------------------------------


def test_heading_path_becomes_the_section() -> None:
    markdown = (
        "# 4. Finance\n\nIntro to finance. " + SENTENCE * 6 + "\n\n"
        "## 4.2 **Tax rules**\n\nVAT is charged at the standard rate. " + SENTENCE * 6 + "\n\n"
        "### 4.2.1 Exemptions\n\nExports are exempt. " + SENTENCE * 6 + "\n\n"
        "## 4.3 Reporting\n\nReports are filed monthly. " + SENTENCE * 6
    )
    chunks = chunks_of([(None, markdown)], chunk_size=500, overlap=50)
    by_fact = {
        fact: next(c.section for c in chunks if fact in c.text)
        for fact in ("Intro to finance", "VAT is charged", "Exports are exempt", "filed monthly")
    }

    assert by_fact == {
        "Intro to finance": "4. Finance",
        "VAT is charged": "4. Finance > 4.2 Tax rules",  # emphasis markers removed
        "Exports are exempt": "4. Finance > 4.2 Tax rules > 4.2.1 Exemptions",
        "filed monthly": "4. Finance > 4.3 Reporting",  # sibling replaces 4.2 and its child
    }


def test_section_carries_over_to_later_pages() -> None:
    pages = [
        (10, "## 7. Disputes\n\n" + SENTENCE * 8),
        (11, SENTENCE * 8),
        (12, SENTENCE * 3 + "\n\n## 8. Refunds\n\n" + SENTENCE * 8),
    ]
    chunks = chunks_of(pages, chunk_size=400, overlap=40)

    assert {c.section for c in chunks if c.page in (10, 11)} == {"7. Disputes"}
    page_12 = [c for c in chunks if c.page == 12]
    assert page_12[0].section == "7. Disputes"
    assert page_12[-1].section == "8. Refunds"


def test_text_before_any_heading_has_no_section() -> None:
    chunks = chunks_of([(1, "Just a paragraph with no heading above it.")])
    assert chunks[0].section is None


def test_heading_is_not_stranded_at_the_end_of_a_chunk() -> None:
    markdown = "Short lead-in.\n\n## 2. Scope\n\n" + SENTENCE * 12
    chunks = chunks_of([(None, markdown)], chunk_size=400, overlap=40)

    assert not any(c.text.rstrip().endswith("## 2. Scope") for c in chunks)
    scope = next(c for c in chunks if "## 2. Scope" in c.text)
    assert "The settlement file" in scope.text  # heading travels with its first paragraph
    assert scope.section == "2. Scope"


def test_heading_at_the_bottom_of_a_page_moves_to_the_next_page() -> None:
    pages = [
        (1, SENTENCE * 4 + "\n\n## 3. Fees"),
        (2, "Fees are charged per transaction. " + SENTENCE * 2),
    ]
    chunks = chunks_of(pages, chunk_size=1000, overlap=100)

    assert len(chunks) == 2
    assert "## 3. Fees" not in chunks[0].text
    assert chunks[1].text.startswith("## 3. Fees")
    assert chunks[1].page == 2  # the page its content is on
    assert chunks[1].section == "3. Fees"


def test_short_sections_are_packed_together() -> None:
    markdown = "\n\n".join(f"## Item {n}\n\nOne short line for item {n}." for n in range(1, 6))
    chunks = chunks_of([(None, markdown)], chunk_size=1000, overlap=100)
    assert len(chunks) == 1
    assert chunks[0].section == "Item 1"


# ---- pages and overlap --------------------------------------------------------------


def test_chunks_end_at_page_boundaries_and_keep_exact_pages() -> None:
    pages = [(n, f"Fact for page {n}. " + SENTENCE * 3) for n in range(1, 6)]
    chunks = chunks_of(pages, chunk_size=1000, overlap=100)

    assert [c.page for c in chunks] == [1, 2, 3, 4, 5]
    for chunk in chunks:
        facts = [n for n in range(1, 6) if f"Fact for page {n}." in chunk.text]
        assert facts == [chunk.page]


def test_overlap_is_carried_across_the_page_break() -> None:
    pages = [
        (1, "Opening text. " + SENTENCE * 3 + "The refund limit for a single claim is"),
        (2, "five hundred cedis per customer per month. " + SENTENCE * 3),
    ]
    chunks = chunks_of(pages, chunk_size=1000, overlap=60)

    assert [c.page for c in chunks] == [1, 2]
    # The sentence broken by the page break is whole in the second chunk.
    assert "refund limit for a single claim is\n\nfive hundred cedis" in chunks[1].text
    assert "Opening text." not in chunks[1].text  # only the tail is repeated


def test_no_overlap_into_a_new_section_or_a_table() -> None:
    pages = [
        (1, SENTENCE * 4),
        (2, "## New section\n\n" + SENTENCE * 2),
        (3, SENTENCE * 4),
        (4, "| a | b |\n|---|---|\n| 1 | 2 |"),
    ]
    chunks = chunks_of(pages, chunk_size=1000, overlap=80)

    assert chunks[1].text.startswith("## New section")
    assert chunks[3].text.startswith("| a | b |")


def test_long_paragraph_is_split_at_sentence_ends_within_size() -> None:
    chunks = chunks_of([(7, SENTENCE * 60)], chunk_size=500, overlap=50)

    assert len(chunks) > 5
    assert all(len(c.text) <= 500 + 50 + 2 for c in chunks)
    assert all(c.page == 7 for c in chunks)
    assert all(c.text.rstrip().endswith(".") for c in chunks)  # no mid-sentence cuts
    # Each chunk opens with the last words of the one before it.
    for previous, current in zip(chunks, chunks[1:], strict=False):
        carried = current.text.split("\n\n", 1)[0]
        assert 0 < len(carried) <= 50
        assert previous.text.endswith(carried)


def test_text_without_spaces_is_still_bounded() -> None:
    chunks = chunks_of([(1, "x" * 2500)], chunk_size=400, overlap=0)
    assert all(len(c.text) <= 400 for c in chunks)
    assert sum(len(c.text) for c in chunks) == 2500


# ---- tables and code ----------------------------------------------------------------

HEADER = "| Month | Region | Revenue | Notes |"
SEPARATOR = "|-------|--------|---------|-------|"


def table(rows: int) -> str:
    body = [f"| M{n:03d} | Region {n} | {n * 1000} | settled in full |" for n in range(1, rows + 1)]
    return "\n".join([HEADER, SEPARATOR, *body])


def test_table_that_fits_stays_whole() -> None:
    markdown = SENTENCE * 6 + "\n\n" + table(8) + "\n\n" + SENTENCE * 6
    chunks = chunks_of([(3, markdown)], chunk_size=600, overlap=60)

    holders = [c for c in chunks if "| M001 |" in c.text]
    assert len(holders) == 1
    assert table(8) in holders[0].text  # every row, in one chunk, unbroken


def test_long_table_is_split_between_rows_with_the_header_repeated() -> None:
    chunks = chunks_of([(5, "## Revenue\n\n" + table(60))], chunk_size=500, overlap=50)
    table_chunks = [c for c in chunks if "| M0" in c.text]

    assert len(table_chunks) > 3
    for chunk in table_chunks:
        lines = [line for line in chunk.text.split("\n") if line.startswith("|")]
        assert lines[0] == HEADER
        assert lines[1] == SEPARATOR
        assert all(line.endswith("|") and line.count("|") == 5 for line in lines)  # whole rows
        assert chunk.section == "Revenue"
        assert chunk.page == 5
        assert len(chunk.text) <= 500 + len("## Revenue\n\n")
    seen = [line for c in table_chunks for line in c.text.split("\n") if line.startswith("| M0")]
    assert seen == [
        f"| M{n:03d} | Region {n} | {n * 1000} | settled in full |" for n in range(1, 61)
    ]  # every row exactly once, in order


def padded_table() -> str:
    """A table as Marker writes one: every cell padded to its column's width, and a tall
    cell as one row per printed line."""
    wide = 150
    rows = [
        ("Paper and microforms", ""),
        ("-" * 22, "-" * wide),
        ("Clear:", "N/A, see Destroy."),
        ("Purge:", "N/A, see Destroy"),
        (
            "Destroy:",
            "Destroy paper using cross cut shredders which produce particles of 1 mm x 5 mm",
        ),
        (
            "",
            "(0.04 in. x 0.2 in.) in size (or smaller), or pulverize/disintegrate paper materials",
        ),
        ("", "using disintegrator devices equipped with a 3/32 in. (2.4 mm) security screen."),
        (
            "",
            "Destroy microforms (microfilm, microfiche, or other reduced image photo negatives) by",
        ),
        ("", "burning."),
        ("Notes:", "When material is burned, residue must be reduced to white ash."),
    ]
    return "\n".join(
        f"|{first}|{second}|" if set(first) == {"-"} else f"| {first:<20} | {second:<{wide - 2}} |"
        for first, second in rows
    )


def test_a_padded_table_is_split_into_many_chunks_and_fits_in_one_when_compacted() -> None:
    markdown = "## Hard Copy Storage\n\n" + padded_table()

    padded = chunks_of([(35, markdown)])
    compact = chunks_of([(35, markdown)], compact_tables=True)

    assert len(padded) >= 2  # 10 lines of some 180 characters each
    assert not any("negatives) by" in c.text and "burning." in c.text for c in padded)
    assert len(compact) == 1
    text = compact[0].text
    assert "| Paper and microforms | |\n|---|---|\n| Clear: | N/A, see Destroy. |" in text
    assert "photo negatives) by |\n| | burning. |" in text  # the cell's two lines, together
    assert "  " not in text
    assert compact[0].page == 35 and compact[0].section == "Hard Copy Storage"
    # Nothing but padding is gone.
    assert (
        text.split()
        == " ".join(markdown.replace("-" * 150, "---").split()).replace("-" * 22, "---").split()
    )


def test_compacting_leaves_text_outside_tables_alone() -> None:
    markdown = "Two  spaces stay in prose.\n\n```\ncode   keeps    its columns\n```"

    chunks = chunks_of([(1, markdown)], compact_tables=True)

    assert chunks[0].text == markdown


def test_code_fence_is_kept_together_and_not_parsed_as_markdown() -> None:
    code = "```sql\n# not a heading\n| not | a table |\nSELECT 1;\n```"
    chunks = chunks_of([(1, "## Query\n\nRun this:\n\n" + code + "\n\nDone.")])

    assert len(chunks) == 1
    assert code in chunks[0].text
    assert chunks[0].section == "Query"
