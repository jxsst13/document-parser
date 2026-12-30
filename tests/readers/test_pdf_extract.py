"""Pages, turned or not, and form fields."""
import re
import time

from pdfkit import LOREM, PDF, md

from document_parser import parse


def test_rotated_page_reads_upright():
    d = PDF()
    d.page(rotate=90)
    for k, s in enumerate(LOREM):
        d.text(100 + 14 * k, 700, s, 11, angle=90)
    assert "Participants will be assessed at every visit" in md(d) and "electronic case report form" in md(d)


def test_form_fields_are_read():
    b = PDF().page().text(72, 100, "Dose:").build()
    a = b"/Annots [<< /Type /Annot /Subtype /Widget /FT /Tx /T (d) /V (40 mg) /Rect [110 685 200 700] >> << /Type /Annot /Subtype /Widget /FT /Btn /T (c) /AS /Yes /Rect [72 640 84 652] >>]"
    b = b.replace(b"/Rotate 0", b"/Rotate 0 " + a)
    assert "Dose: 40 mg" in md(b) and "☒" in md(b)


def filled_in(field, parent=""):
    """A page with one form field. field, parent: PDF code of the field and of the one it belongs to."""
    d = PDF().page().text(72, 100, "Weight:", 11)
    d.links.append((0, (200, 680, 300, 700), "FIELD"))
    b = d.build().replace(b"/Subtype /Link", b"/Subtype /Widget").replace(b"FIELD", field.encode())
    number = re.search(rb"(\d+) 0 obj\n<< /Type /Annot", b)[1].decode()
    top = "500" if parent else number
    b = b.replace(b"/Type /Catalog", f"/Type /Catalog /AcroForm << /Fields [{top} 0 R] >>".encode())
    b = b[:b.rindex(b"xref\n0")]
    if parent:
        b += f"500 0 obj\n<< {parent} /Kids [{number} 0 R] >>\nendobj\n".encode()
    return parse(b + b"trailer << /Root 1 0 R >>\n%%EOF").to_markdown()


def test_form_value_kept_with_the_parent_field():
    assert "72.5 kg" in filled_in("/Parent 500 0 R", "/FT /Tx /T (w) /V (72.5 kg)")


def test_choices_of_a_form_are_shown_by_name():
    several = "/FT /Ch /T (w) /Ff 2097152 /Opt [(alpha) (beta) (gamma)] /V [(alpha) (beta)]"
    assert "alpha; beta" in filled_in(several) and "gamma" not in filled_in(several)
    assert "One thing" in filled_in("/FT /Ch /T (w) /Ff 131072 /Opt [[(1) (One thing)] [(2) (Two)]] /V (1)")


def test_word_of_absurd_width_costs_nothing():
    b = PDF().page().para(72, 60, LOREM).text(72, 200, "wide", 11).build()
    d = PDF().page()
    for k in range(20):
        d.text(72, 60 + 20 * k, "some words", 11)
    d._op(b"BT /r 11 Tf 9000000 Tz 1 0 0 1 72 100 Tm (wide words) Tj ET")
    started = time.perf_counter()
    parse(d.build())
    assert time.perf_counter() - started < 5 and parse(b)
