"""parse() itself: options, wrong input, whole-document behaviour."""

import pypdfium2
import pytest
from pdfkit import PDF, report

import document_parser
from document_parser import parse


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


def test_page_choice_that_matches_nothing():
    with pytest.raises(ValueError, match="pages 1 to 1"):
        parse(PDF().page().build(), pages=[7])
