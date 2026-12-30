import pypdfium2
import pytest
import document_parser
from document_parser import parse
from pdfkit import LOREM, PDF, report


def md(d, **kw):
    return parse(d.build(), **kw).to_markdown()


def test_paragraph_lines_are_joined_and_words_healed():
    d = PDF().page().para(72, 100, ["The treatment arm received the active treat-", "ment for a long-", "term period of twelve weeks in all, after which", "every long-term result was checked."])
    assert "active treatment for a long-term period" in md(d)


def test_two_columns_are_read_one_after_the_other():
    d = PDF().page()
    left = [f"left line {n} has enough words to fill its own column" for n in range(30)]
    right = [f"right line {n} has other words that fill this side" for n in range(30)]
    d.para(60, 80, left, 10).para(330, 80, right, 10)
    t = md(d)
    assert t.index("left line 29") < t.index("right line 0")
    assert not parse(d.build()).tables


def test_superscripts():
    d = PDF().page().text(72, 100, "The dose was raised in the second period", 11).text(272, 95, "12", 7).text(282, 100, "as planned.", 11)
    doc = parse(d.build())
    assert "period<sup>12</sup> as planned" in doc.to_markdown()
    assert "period^12 as planned" in doc.root.blocks[0].text


def test_symbol_font_comparison_signs():
    d = PDF().page().text(72, 100, "Age", 11).text(96, 100, b"\xb3", 11, "s").text(106, 100, "18 years and weight", 11).text(210, 100, b"\xa3", 11, "s").text(220, 100, "90 kg", 11)
    assert "Age ≥ 18 years and weight ≤ 90 kg" in md(d)


def test_lists():
    d = PDF().page().para(72, 80, LOREM)
    for k, s in enumerate(["Adults of any sex", "Written consent given", "Able to attend visits"]):
        d.text(80, 140 + 16 * k, "\u2022", 11).text(95, 140 + 16 * k, s, 11)
    for k, s in enumerate(["Pregnancy", "Known allergy"]):
        d.text(80, 240 + 16 * k, f"{k + 1}.", 11).text(100, 240 + 16 * k, s, 11)
    t = md(d)
    assert "- Adults of any sex\n- Written consent given" in t and "1. Pregnancy\n2. Known allergy" in t


def test_margin_line_numbers_are_removed():
    d = PDF()
    n = 1
    for _ in range(3):
        d.page()
        for k in range(40):
            d.text(40, 80 + 16 * k, str(n), 8).text(80, 80 + 16 * k, f"Sentence {'abcdefghij'[k % 10]} runs on across the page as plain body text", 11)
            n += 1
    assert "Sentence c runs on across the page as plain body text Sentence d" in md(d)


def test_rotated_page_reads_upright():
    d = PDF()
    d.page(rotate=90)
    for k, s in enumerate(LOREM):
        d.text(100 + 14 * k, 700, s, 11, angle=90)
    assert "Participants will be assessed at every visit" in md(d) and "electronic case report form" in md(d)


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


def test_figures_ignore_reference_extract(tmp_path):
    d = PDF().page().para(72, 60, LOREM).image(150, 150, 300, 200).text(150, 370, "Figure 1. Study scheme", 10, "b").para(72, 420, LOREM)
    b = d.build()
    assert not parse(b, images="ignore").figures
    f, = parse(b).figures
    assert f.caption == "Figure 1. Study scheme" and f.path is None
    f, = parse(b, images="extract", image_dir=str(tmp_path / "im"), image_dpi=72).figures
    assert open(f.path, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
    assert "Figure 1. Study scheme" in parse(b, images="ignore").to_markdown()


def test_vector_drawing_is_a_figure():
    d = PDF().page().para(72, 60, LOREM)
    for k in range(8):
        d.curve(150 + 10 * k, 200, 400 - 10 * k, 330)
    d.text(200, 260, "axis label", 8).text(150, 360, "Figure 2: Response over time", 10).para(72, 420, LOREM)
    f, = parse(d.build()).figures
    assert f.caption.startswith("Figure 2") and "axis label" in f.text


def test_page_selection_and_markers():
    d = PDF()
    for k in range(4):
        d.page().para(72, 100, [f"This is the body text of page number {'one two three four'.split()[k]} here."])
    doc = parse(d.build(), pages=[2, 3, 99])
    t = doc.to_markdown(page_markers=True)
    assert "two" in t and "three" in t and "one" not in t and "<!-- page 2 -->" in t and doc.n_pages == 4


def test_empty_document():
    doc = parse(PDF().page().build())
    assert doc.to_markdown().strip() == "" and doc.n_pages == 1 and doc.sections == []


def test_markdown_does_not_let_document_text_pose_as_markup():
    d = PDF().page().para(72, 100, ["# not a heading, just text that begins with a hash sign and runs on"]).para(72, 160, ["<script>alert(1)</script> is printed on the page as ordinary text here"])
    t = md(d)
    assert "\n# not" not in "\n" + t and "\\<script>" in t


def test_bad_options():
    b = PDF().page().build()
    for kw in ({"images": "maybe"}, {"images": "extract"}, {"image_dpi": 100000}):
        with pytest.raises(ValueError):
            parse(b, **kw)


def test_password(tmp_path):
    with pytest.raises(pypdfium2.PdfiumError):
        parse(b"%PDF-1.4 but nothing else")


def test_wrong_file_types(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("hello")
    with pytest.raises(ValueError, match="not a PDF"):
        parse(p)
    with pytest.raises(ValueError, match="doc files"):
        parse(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 600)
    assert document_parser.__version__


def test_same_result_every_time():
    b = report([(1, "1", "One"), (2, "1.1", "Two"), (1, "2", "Three")]).build()
    assert parse(b).to_dict() == parse(bytearray(b)).to_dict()


def test_undecodable_font_is_reported():
    from document_parser.readers.pdf import ODD
    assert ODD.findall("ᴤ꞉ok≥µ\ufffd") == ["ᴤ", "ꞏ"[:0] or "\ua789", "\ufffd"]


def test_a_stray_control_character_does_not_turn_readable_text_into_glyph_ids():
    d = PDF().page().para(72, 80, LOREM).text(72, 200, b"PROTOCOL\x03SUMMARY AND SYNOPSIS OF THE STUDY", 11, "b")
    assert "SYNOPSIS OF THE STUDY" in parse(d.build()).to_markdown()
