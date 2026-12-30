"""Pages, turned or not, and form fields."""
from pdfkit import LOREM, PDF, md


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
