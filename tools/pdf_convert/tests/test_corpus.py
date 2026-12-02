"""The policy test file, scans of real pages, and the scores for figures and table cells."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pymupdf
import pytest

from benchlib import corpus, score
from fakes import TEXT, make_pdf
from pdf_convert.figures import FIGURE_LABEL


@pytest.fixture(scope="module")
def policy(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    out = tmp_path_factory.mktemp("policy")
    pdf, truth_path = corpus.generate_policy(out, "policy", seed=3, log=lambda _message: None)
    return pdf, corpus.load_truth(truth_path)


def test_policy_file_has_the_planned_pages_and_questions(policy) -> None:
    _pdf, truth = policy

    assert truth["page_count"] == 50
    assert truth["class_counts"] == {
        "prose": 4,
        "chart": 18,
        "diagram": 8,
        "hard_table": 12,
        "hard_scan": 8,
    }
    kinds = Counter(question["kind"] for question in truth["questions"])
    assert kinds == {
        "chart": 40,
        "diagram": 28,
        "table_cell": 12,
        "scan": 16,
        "exact": 12,
        "paraphrase": 12,
    }
    renderings = Counter(
        (figure["kind"], figure["rendering"])
        for page in truth["pages"]
        for figure in page["figures"]
    )
    assert all(
        renderings[(kind, rendering)] == 2
        for kind in ("bar", "line", "pie")
        for rendering in ("vector", "image", "scan")
    )
    assert renderings[("flowchart", "vector")] == renderings[("org_chart", "vector")] == 2
    layouts = Counter(page["layout"] for page in truth["pages"])
    assert layouts["merged_header"] == layouts["no_rules"] == 3
    assert layouts["continued"] == 5 and layouts["continued_no_header"] == 1


def test_what_the_truth_says_is_what_the_pdf_shows(policy) -> None:
    """On pages with a text layer, every fact's evidence can be read from the PDF itself."""
    pdf, truth = policy
    document = pymupdf.open(pdf)
    checked = 0
    for page in truth["pages"]:
        layer = " " + score.normal(document[page["page"] - 1].get_text("text")) + " "
        scanned = page["page_class"] == "hard_scan" or page["layout"].endswith(":scan")
        if scanned:
            assert layer.strip() == "", f"page {page['page']} is a scan but has a text layer"
            continue
        picture = page["layout"].endswith(":image")
        for fact in page["facts"]:
            if picture and fact["kind"] in ("chart", "diagram"):
                continue  # the figure is a picture: its labels are not in the text layer
            assert score.has_all(layer, fact["evidence"]), (page["page"], fact)
            checked += 1
        for figure in page["figures"]:
            if not picture:
                assert all(score.contains(layer, score.normal(text)) for text in figure["printed"])
    document.close()
    # 120 facts in all; those on scanned pages and in pictures cannot be read this way.
    assert checked >= 55


def test_policy_file_is_the_same_for_the_same_seed(tmp_path: Path, policy) -> None:
    _pdf, first = policy
    _again, truth_path = corpus.generate_policy(
        tmp_path, "policy", seed=3, log=lambda _message: None
    )
    second = corpus.load_truth(truth_path)

    assert [page["text"] for page in second["pages"]] == [page["text"] for page in first["pages"]]
    assert second["questions"] == first["questions"]


def test_a_vector_chart_scores_full_marks_on_its_own_text_layer_and_none_without(policy) -> None:
    pdf, truth = policy
    page = next(p for p in truth["pages"] if p["layout"] == "bar:vector")
    figure = page["figures"][0]
    # A description that lists every label with its value, as the prompt asks for.
    lines = [f"{fact['label']}: {fact['value']}" for fact in figure["facts"]]
    described = page["text"] + "\n\n" + FIGURE_LABEL.format(model="test") + " bar chart\n"
    described += "\n".join(lines) + "\n"

    with_description = score.score_page(page, described, [])
    without = score.score_page(page, page["text"], [])

    assert with_description["figures"][0]["facts_found"] == len(figure["facts"])
    assert with_description["figure_numbers_not_printed"] == []
    assert without["figures"][0]["facts_found"] == 0
    assert without["figure_descriptions"] == 0
    chart_facts = [fact for fact in page["facts"] if fact["kind"] == "chart"]
    assert with_description["facts_found"] == len(page["facts"])
    assert without["facts_found"] == len(page["facts"]) - len(chart_facts)


def test_a_misread_value_is_a_missing_fact_and_a_number_that_is_not_in_the_figure() -> None:
    page = {
        "page": 1,
        "page_class": "chart",
        "layout": "bar:image",
        "text": "Figure 1: Chargebacks by site",
        "cells": None,
        "fact": None,
        "figures": [
            {
                "id": "f1",
                "kind": "bar",
                "rendering": "image",
                "facts": [
                    {"type": "value", "label": "Bokafu", "value": "4,210"},
                    {"type": "value", "label": "Mesola", "value": "388"},
                ],
                "numbers": ["4210", "388", "0", "2500", "5000", "1"],
            }
        ],
    }
    label = FIGURE_LABEL.format(model="m")
    markdown = f"Figure 1: Chargebacks by site\n\n{label} bar chart\nBokafu: 4,270\nMesola: 388\n"

    row = score.score_page(page, markdown, [])

    assert row["figures"][0]["facts_found"] == 1
    assert row["figure_numbers_stated"] == 2
    assert row["figure_numbers_not_printed"] == ["4270"]
    summary = score.summarise_figures([row])
    assert summary["fact_recall"] == 0.5
    assert summary["numbers_not_printed"] == 1


def test_a_value_counts_only_next_to_its_label() -> None:
    far = "mobile " + "word " * 20 + "4210"
    assert score.value_fact_found(score.tokens("Mobile: 4,210"), "Mobile", "4,210")
    assert score.value_fact_found(score.tokens("4,210 payments came by Mobile"), "Mobile", "4,210")
    assert not score.value_fact_found(score.tokens(far), "Mobile", "4,210")
    assert not score.value_fact_found(score.tokens("Mobile: 4,211"), "Mobile", "4,210")


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("Amount above GHS 5,000? -> Finance controller approval (Yes)", True),
        ("Amount above GHS 5,000? (Yes) -> Finance controller approval", True),
        ("If yes: Amount above GHS 5,000? then Finance controller approval", True),
        ("Amount above GHS 5,000? -> Finance controller approval (No)", False),  # wrong branch
        ("Finance controller approval -> Amount above GHS 5,000? (Yes)", False),  # wrong way
        (
            "Amount above GHS 5,000? is checked. Later on, much later in the process, "
            "there is a Finance controller approval (Yes)",
            False,
        ),  # not an arrow
    ],
)
def test_an_arrow_needs_both_ends_its_direction_and_its_condition(line: str, found: bool) -> None:
    fact = {
        "type": "edge",
        "from": "Amount above GHS 5,000?",
        "to": "Finance controller approval",
        "condition": "Yes",
        "directed": True,
    }
    assert score.edge_fact_found([score.tokens(line)], fact) is found


def test_a_reporting_line_may_be_written_either_way_round() -> None:
    fact = {
        "type": "edge",
        "from": "Head of Treasury",
        "to": "Bokafu branch lead",
        "condition": None,
        "directed": False,
    }
    assert score.edge_fact_found([score.tokens("Head of Treasury -> Bokafu branch lead")], fact)
    assert score.edge_fact_found(
        [score.tokens("Bokafu branch lead reports to Head of Treasury")], fact
    )
    assert score.edge_fact_found(
        [score.tokens("Bokafu branch lead: K. Tizowo, reports to Head of Treasury")], fact
    )
    assert not score.edge_fact_found(
        [score.tokens("Head of Treasury"), score.tokens("Bokafu branch lead")], fact
    )


MERGED_FACTS = [
    {"row": "Bokafu", "header": ["2024", "Opening (GHS)"], "value": "1,200.50"},
    {"row": "Bokafu", "header": ["2024", "Closing (GHS)"], "value": "1,300.75"},
    {"row": "Bokafu", "header": ["2025", "Opening (GHS)"], "value": "2,400.00"},
    {"row": "Bokafu", "header": ["2025", "Closing (GHS)"], "value": "2,500.25"},
    {"row": "Bokafu", "header": ["Status"], "value": "Settled"},
]


def test_cells_are_counted_under_a_merged_header_in_a_pipe_table() -> None:
    markdown = (
        "| Site | 2024 | | 2025 | | Status |\n"
        "|---|---|---|---|---|---|\n"
        "| | Opening (GHS) | Closing (GHS) | Opening (GHS) | Closing (GHS) | |\n"
        "| Bokafu | 1,200.50 | 1,300.75 | 2,400.00 | 2,500.25 | Settled |\n"
    )
    assert score.cells_under_header(markdown, MERGED_FACTS) == 5


def test_cells_are_counted_under_a_merged_header_in_an_html_table() -> None:
    markdown = (
        "<table><tr><th rowspan='2'>Site</th><th colspan='2'>2024</th>"
        "<th colspan='2'>2025</th><th rowspan='2'>Status</th></tr>"
        "<tr><th>Opening (GHS)</th><th>Closing (GHS)</th>"
        "<th>Opening (GHS)</th><th>Closing (GHS)</th></tr>"
        "<tr><td>Bokafu</td><td>1,200.50</td><td>1,300.75</td><td>2,400.00</td>"
        "<td>2,500.25</td><td>Settled</td></tr></table>"
    )
    assert score.cells_under_header(markdown, MERGED_FACTS) == 5


def test_a_cell_in_the_wrong_column_or_without_a_header_does_not_count() -> None:
    shifted = (
        "| Site | 2024 | | 2025 | | Status |\n"
        "|---|---|---|---|---|---|\n"
        "| | Opening (GHS) | Closing (GHS) | Opening (GHS) | Closing (GHS) | |\n"
        "| Bokafu | 1,300.75 | 1,200.50 | 2,400.00 | 2,500.25 | Settled |\n"
    )
    no_header = "| Bokafu | 1,200.50 | 1,300.75 | 2,400.00 | 2,500.25 | Settled |\n"
    lost_years = (
        "| Site | Opening (GHS) | Closing (GHS) | Opening (GHS) | Closing (GHS) | Status |\n"
        "|---|---|---|---|---|---|\n"
        "| Bokafu | 1,200.50 | 1,300.75 | 2,400.00 | 2,500.25 | Settled |\n"
    )
    plain_text = "Bokafu 1,200.50 1,300.75 2,400.00 2,500.25 Settled"

    assert score.cells_under_header(shifted, MERGED_FACTS) == 3
    assert score.cells_under_header(no_header, MERGED_FACTS) == 0
    assert score.cells_under_header(lost_years, MERGED_FACTS) == 1  # only "Status"
    assert score.cells_under_header(plain_text, MERGED_FACTS) == 0


def test_a_table_row_written_line_by_line_is_pieced_together() -> None:
    """Marker fast writes every printed line of a table as a table row of its own."""
    markdown = (
        "Table D-1: Cryptographic Erase Considerations\n\n"
        "| Area | Consideration(s) | Relevant |\n"
        "|---|---|---|\n"
        "| | | Doc(s) |\n"
        "| Key Generation | The level of entropy of the random number | SP 800-90 |\n"
        "| | sources and quality of whitening procedures | SP 800-90A |\n"
        "| | | SP 800-133 |\n"
        "| Media Encryption | The security strength | FIPS 197 |\n"
        "| Key Level and | The key being sanitized might not be the | SP 800-38F |\n"
        "| Wrapping | media encryption key | SP 800-131A |\n"
        "| | | SP 800-57 |\n"
        "| Key Level | Another row, whose label starts like the one above | SP 800-88 |\n"
    )
    facts = [
        # In the output row that holds the row's label: nothing to piece together.
        {"row": "Key Generation", "header": ["Relevant Doc(s)"], "value": "SP 800-90"},
        {"row": "Media Encryption", "header": ["Consideration(s)"], "value": "security strength"},
        # In a later line of a tall cell.
        {"row": "Key Generation", "header": ["Relevant Doc(s)"], "value": "SP 800-133"},
        {
            "row": "Key Generation",
            "header": ["Consideration(s)"],
            "value": "random number sources and quality of whitening procedures",
        },
        # In a row whose label is broken over two output rows.
        {"row": "Key Level and Wrapping", "header": ["Relevant Doc(s)"], "value": "SP 800-131A"},
        {"row": "Key Level and Wrapping", "header": ["Relevant Doc(s)"], "value": "SP 800-57"},
    ]
    wrong = [
        # The last line of one row is not part of the next row, nor of the one before.
        {"row": "Media Encryption", "header": ["Relevant Doc(s)"], "value": "SP 800-133"},
        {"row": "Key Generation", "header": ["Relevant Doc(s)"], "value": "FIPS 197"},
        # Right row, wrong column.
        {"row": "Key Generation", "header": ["Consideration(s)"], "value": "SP 800-133"},
        # A label that only starts like the row's label is another row.
        {"row": "Key Level", "header": ["Relevant Doc(s)"], "value": "SP 800-131A"},
        {"row": "Key Level and Wrapping", "header": ["Relevant Doc(s)"], "value": "SP 800-88"},
    ]

    assert score.cells_attached(markdown, facts) == {
        0: True, 1: True, 2: False, 3: False, 4: False, 5: False
    }  # fmt: skip
    assert score.cells_under_header(markdown, facts) == 6
    assert score.cells_in_whole_rows(markdown, facts) == 2
    assert score.cells_under_header(markdown, wrong) == 0


LABELS = ["Clear:", "Clear/ Purge:", "Purge:", "Destroy:", "Notes:"]
SHRED = "Shred, Disintegrate, Pulverize, or Incinerate"


def block_fact(row: str, section: str, value: str, labels: list[str] | None = LABELS) -> dict:
    fact = {"row": row, "section": section, "value": value}
    return fact if labels is None else {**fact, "labels": labels}


BLOCK_FACTS = [
    block_fact("Notes:", "Dynamic Random Access Memory (DRAM)", "at least five minutes"),
    block_fact("Clear/ Purge:", "Electronically Alterable PROM (EAPROM)", "a full chip Purge"),
    block_fact("Destroy:", "Electronically Alterable PROM (EAPROM)", SHRED),
]
WRONG_BLOCK_FACTS = [
    # The text is in the output, in a row with this label, but under the other heading.
    block_fact("Clear/ Purge:", "Dynamic Random Access Memory (DRAM)", "a full chip Purge"),
    block_fact("Notes:", "Electronically Alterable PROM (EAPROM)", "at least five minutes"),
    # The same text is in both blocks, in another row.
    block_fact("Notes:", "Dynamic Random Access Memory (DRAM)", SHRED),
    # Without the labels of its block a row cannot be told from a heading.
    block_fact("Notes:", "Dynamic Random Access Memory (DRAM)", "at least five minutes", None),
    # Names nothing.
    {"row": "Notes:", "value": "at least five minutes"},
]
DRAM_ROWS = (
    "| Clear/ Purge: | Power off device containing DRAM, remove from the power source. |\n"
    "| Destroy: | Shred, Disintegrate, Pulverize, or Incinerate by burning the device. |\n"
    "| Notes: | The DRAM must remain without power for a period |\n"
    "| | of at least five minutes. |\n"
)
EAPROM_ROWS = (
    "| Clear/ Purge: | Perform a full chip Purge as per manufacturer's data sheets. |\n"
    "| Destroy: | Shred, Disintegrate, Pulverize, or Incinerate by burning the device. |\n"
    "| Notes: | None. |\n"
)
BLOCK_OUTPUTS = {
    "one table, a heading row above each block": (
        "| RAM and ROM-Based Storage Devices | |\n|---|---|\n"
        "| Dynamic Random Access Memory (DRAM) | |\n"
        + DRAM_ROWS
        + "| Electronically Alterable PROM (EAPROM) | |\n"
        + EAPROM_ROWS
    ),
    "a table per block, the heading as its header row or as a line above it": (
        "| Dynamic Random Access Memory (DRAM) | |\n|---|---|\n"
        + DRAM_ROWS
        + "\nElectronically Alterable PROM (EAPROM)\n\n"
        + EAPROM_ROWS.replace("sheets. |\n", "sheets. |\n|---|---|\n", 1)
    ),
    "a heading row with a remark in its second cell": (
        "| Dynamic Random Access Memory (DRAM) | (volatile) |\n|---|---|\n"
        + DRAM_ROWS
        + "| Electronically Alterable PROM (EAPROM) | (see the data sheet) |\n"
        + EAPROM_ROWS
    ),
    "lines of text": (
        "## RAM and ROM-Based Storage Devices\n\n"
        "Dynamic Random Access Memory (DRAM)\n\n"
        "Clear/ Purge: Power off device containing DRAM, remove from the power source.\n\n"
        "## Destroy:\n\nShred, Disintegrate, Pulverize, or Incinerate by burning the device.\n\n"
        "Notes: The DRAM must remain without power for a period\nof at least five minutes.\n\n"
        "Electronically Alterable PROM (EAPROM)\n\n"
        "**Clear/Purge:** Perform a full chip Purge as per manufacturer's data sheets.\n\n"
        "**Destroy:**  \nShred, Disintegrate, Pulverize, or Incinerate by burning the device.\n\n"
        "**Notes:** None.\n"
    ),
    "an HTML table": (
        "<table><tr><td colspan='2'>Dynamic Random Access Memory (DRAM)</td></tr>"
        "<tr><td>Clear/ Purge:</td><td>Power off device containing DRAM.</td></tr>"
        "<tr><td>Destroy:</td><td>Shred, Disintegrate, Pulverize, or Incinerate.</td></tr>"
        "<tr><td>Notes:</td><td>The DRAM must remain without power for a period of at least "
        "five minutes.</td></tr>"
        "<tr><td colspan='2'>Electronically Alterable PROM (EAPROM)</td></tr>"
        "<tr><td>Clear/ Purge:</td><td>Perform a full chip Purge as per data sheets.</td></tr>"
        "<tr><td>Destroy:</td><td>Shred, Disintegrate, Pulverize, or Incinerate.</td></tr>"
        "<tr><td>Notes:</td><td>None.</td></tr></table>"
    ),
}


@pytest.mark.parametrize("form", sorted(BLOCK_OUTPUTS))
def test_a_row_is_counted_under_the_heading_of_its_block_however_it_is_written(form: str) -> None:
    markdown = BLOCK_OUTPUTS[form]

    assert score.cells_under_header(markdown, BLOCK_FACTS) == len(BLOCK_FACTS)
    assert score.cells_under_header(markdown, WRONG_BLOCK_FACTS) == 0


def test_a_block_whose_heading_is_not_in_the_output_does_not_count() -> None:
    """The page starts in the middle of a block, or the converter lost the heading."""
    continued = DRAM_ROWS.split("\n", 1)[1]  # starts at "Destroy:": the heading was a page ago
    lost = (
        "| Dynamic Random Access Memory (DRAM) | |\n|---|---|\n" + DRAM_ROWS + EAPROM_ROWS
    )  # the second block follows without its heading

    assert score.cells_under_header(continued, BLOCK_FACTS) == 0
    assert score.cells_under_header(lost, BLOCK_FACTS) == 1  # the DRAM note only
    assert score.cells_under_header(lost, WRONG_BLOCK_FACTS) == 0


def test_a_block_may_start_with_another_label_than_the_one_before_it() -> None:
    """ "Clear:" and "Purge:" in one block, "Clear/ Purge:" in the next, and the other way."""
    markdown = (
        "| Floppies | |\n|---|---|\n"
        "| Clear: | Overwrite media. |\n"
        "| Purge: | Degauss in an approved degausser. |\n"
        "| Destroy: | Incinerate floppy disks. |\n"
        "| CD, DVD, BD | |\n"
        "| Clear/ Purge: | N/A |\n"
        "| Destroy: | Use optical disk media shredders. |\n"
        "| Flash memory | |\n"
        "| Clear: | Overwrite with a fixed data value. |\n"
    )
    right = [
        block_fact("Purge:", "Floppies", "Degauss"),
        block_fact("Clear/ Purge:", "CD, DVD, BD", "N/A"),
        block_fact("Destroy:", "CD, DVD, BD", "optical disk media shredders"),
        block_fact("Clear:", "Flash memory", "fixed data value"),
    ]
    wrong = [
        block_fact("Destroy:", "Floppies", "optical disk media shredders"),
        block_fact("Clear:", "CD, DVD, BD", "fixed data value"),
    ]

    assert score.cells_under_header(markdown, right) == len(right)
    assert score.cells_under_header(markdown, wrong) == 0


def test_a_caption_does_not_stand_in_for_a_column_header() -> None:
    """The caption names both years; that does not say which column is which year."""
    markdown = (
        "Table 1.2: Float position by site, 2024 and 2025\n\n"
        "| Site | Opening (GHS) | Closing (GHS) | Opening (GHS) | Closing (GHS) | Status |\n"
        "|---|---|---|---|---|---|\n"
        "| Bokafu | 1,200.50 | 1,300.75 | 2,400.00 | 2,500.25 | Settled |\n"
    )
    assert score.cells_under_header(markdown, MERGED_FACTS) == 1  # only "Status"


def test_scan_copy_replaces_pages_by_pictures_and_keeps_their_text_as_truth(
    tmp_path: Path,
) -> None:
    source = make_pdf(tmp_path / "real.pdf", [TEXT] * 4)
    annotations = {"pages": {"3": {"class": "table"}}}

    pdf, truth_path = corpus.scan_copy(
        source,
        tmp_path / "corpus",
        "real_copy",
        [2, 3],
        annotations=annotations,
        log=lambda _message: None,
    )
    truth = corpus.load_truth(truth_path)
    document = pymupdf.open(pdf)

    assert truth["profile"] == "real" and truth["header"] is None
    assert [page["page_class"] for page in truth["pages"]] == ["text", "scan", "scan", "text"]
    assert [page["layout"] for page in truth["pages"]] == ["text", "text", "table", "text"]
    assert truth["class_counts"] == {"scan": 2, "text": 2}
    assert truth["notes"]["scan_pages"] == [2, 3]
    assert document.page_count == 4
    for number, page in enumerate(truth["pages"], start=1):
        assert f"Page {number} body text" in page["text"]  # the truth is the original's text
        layer = document[number - 1].get_text("text").strip()
        assert (layer == "") is (number in (2, 3))
    assert document[1].get_images() and not document[0].get_images()
    document.close()
    assert score.running_lines(truth, 1) == []


def test_scan_copy_refuses_a_page_the_file_does_not_have(tmp_path: Path) -> None:
    source = make_pdf(tmp_path / "real.pdf", [TEXT] * 2)
    with pytest.raises(ValueError, match="no page"):
        corpus.scan_copy(source, tmp_path / "corpus", "copy", [5], log=lambda _message: None)


def test_the_mixed_generator_still_states_one_fact_per_page(tmp_path: Path) -> None:
    _pdf, truth_path = corpus.generate(
        tmp_path, "mixed", 10, seed=7, questions=8, log=lambda _message: None
    )
    truth = corpus.load_truth(truth_path)

    assert truth["profile"] == "mixed"
    assert set(truth["class_counts"]) == set(corpus.CLASSES)
    assert all(page["fact"]["answer"] for page in truth["pages"])
    rows = score.score_pages(truth, lambda number: ("ok", truth["pages"][number - 1]["text"]))
    assert rows["overall"]["word_recall"] == 1.0
    assert rows["overall"]["answer_found"] == 1.0
