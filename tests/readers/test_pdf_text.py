"""Characters and symbols as they come out of PDFium."""
from pdfkit import LOREM, PDF, md

from document_parser import parse


def test_superscripts():
    d = PDF().page().text(72, 100, "The dose was raised in the second period", 11).text(272, 95, "12", 7).text(282, 100, "as planned.", 11)
    doc = parse(d.build())
    assert "period<sup>12</sup> as planned" in doc.to_markdown()
    assert "period^12 as planned" in doc.root.blocks[0].text


def test_symbol_font_comparison_signs():
    d = PDF().page().text(72, 100, "Age", 11).text(96, 100, b"\xb3", 11, "s").text(106, 100, "18 years and weight", 11).text(210, 100, b"\xa3", 11, "s").text(220, 100, "90 kg", 11)
    assert "Age ≥ 18 years and weight ≤ 90 kg" in md(d)


def test_symbol_font_keeps_micro_times_divide():
    d = PDF().page().text(72, 100, "Give 5 ").text(110, 100, b"\x6d", 11, "s").text(116.5, 100, "g per kg", 11)
    d.text(72, 130, "2 ").text(82, 130, b"\xb4", 11, "s").text(92, 130, "10 cells").text(72, 160, "6 ").text(82, 160, b"\xb8", 11, "s").text(92, 160, "2 days")
    t = md(d)
    assert ("5 μg per kg" in t or "5 µg per kg" in t) and "2 × 10 cells" in t and "6 ÷ 2 days" in t


def test_a_stray_control_character_does_not_turn_readable_text_into_glyph_ids():
    d = PDF().page().para(72, 80, LOREM).text(72, 200, b"PROTOCOL\x03SUMMARY AND SYNOPSIS OF THE STUDY", 11, "b")
    assert "SYNOPSIS OF THE STUDY" in parse(d.build()).to_markdown()


def test_text_outside_its_clipping_area_is_left_out_and_reported():
    d = PDF().page().para(72, 80, LOREM)
    d._op(b"q 72 300 200 100 re W n BT 0 g /r 11 Tf 1 0 0 1 80 350 Tm (seen by all) Tj ET BT /r 11 Tf 1 0 0 1 80 500 Tm (cropped away) Tj ET Q")
    doc = parse(d.build())
    assert "seen by all" in doc.to_markdown() and "cropped" not in doc.to_markdown()
    assert any("beyond the edge" in w for w in doc.warnings)
