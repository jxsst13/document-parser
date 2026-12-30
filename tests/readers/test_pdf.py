"""Whole PDFs: what is left out, kept, and reported."""
import pytest
from pdfkit import LOREM, PDF, md

from document_parser import parse, to_chunks


def test_redacted_text_is_left_out_and_reported():
    d = PDF().page().para(72, 80, LOREM).text(72, 200, "Lead investigator: Secret Name", 11).rect(160, 188, 300, 204)
    doc = parse(d.build())
    assert "Secret" not in doc.to_markdown() and "Lead investigator" in doc.to_markdown()
    assert any("Blacked-out" in w for w in doc.warnings)


def test_scanned_page_is_reported():
    d = PDF().page().para(72, 80, LOREM)
    d.page().image(0, 0, 612, 792)
    w = parse(d.build()).warnings
    assert len(w) == 1 and "No text layer on 1 page(s)" in w[0] and ": 2." in w[0]


def test_undecodable_font_is_reported():
    from document_parser.readers.pdf import ODD_LETTERS
    assert ODD_LETTERS.findall("ᴤ꞉ok≥µ\ufffd") == ["ᴤ", "\ua789", "\ufffd"]


@pytest.mark.parametrize("images", ["ignore", "reference"])
def test_text_over_a_picture_stays(images):
    d = PDF().page().image(60, 60, 490, 500).para(72, 100, LOREM).para(72, 200, LOREM)
    assert md(d, images=images).count("case report form") == 2
    d = PDF().page().para(72, 60, LOREM).image(150, 150, 300, 200).text(200, 250, "Arm A: 10 mg", 9)
    assert "Arm A: 10 mg" in md(d, images=images)
    assert "Arm A: 10 mg" in " ".join(c["text"] for c in to_chunks(parse(d.build(), images=images)))


def test_black_frame_under_a_white_cell_is_not_a_redaction():
    d = PDF().page().rect(70, 88, 400, 108).rect(71, 89, 399, 107, (1, 1, 1)).text(80, 102, "Maximum dose is 40 mg per day")
    doc = parse(d.build())
    assert "40 mg" in doc.to_markdown() and not doc.warnings


def test_sideways_and_upside_down_text_is_kept():
    d = PDF().page().para(72, 80, LOREM).para(72, 200, LOREM).text(560, 400, "Max dose 40 mg", 11, angle=90)
    assert "Max dose 40 mg" in md(d)
    d = PDF().page().para(72, 80, LOREM).para(72, 200, LOREM)
    d._op("BT /r 11 Tf -1 0 0 -1 300 100 Tm (Stop at grade 3) Tj ET".encode())
    assert "Stop at grade 3" in md(d)


def test_checkboxes_and_starred_notes_in_pdf():
    d = PDF().page().para(72, 60, LOREM).text(72, 140, "*").text(90, 140, "Only if clinically indicated")
    assert "\\* Only if clinically" in md(d)


def test_table_caption_beside_the_words_of_an_ignored_picture():
    d = PDF().page().para(72, 60, LOREM).image(150, 150, 300, 200).text(200, 250, "Arm A", 9).text(150, 370, "Table 1. Study arms", 10, "b").para(72, 420, LOREM)
    t = md(d, images="ignore")
    assert "Arm A" in t and "Table 1. Study arms" in t


def test_black_shape_in_a_drawing_is_not_a_redaction():
    d = PDF().page().para(72, 60, LOREM)
    for k in range(8):
        d.curve(150 + 10 * k, 200, 400 - 10 * k, 330)
    d.rect(250, 250, 300, 270).para(72, 420, LOREM)
    assert not parse(d.build()).warnings
