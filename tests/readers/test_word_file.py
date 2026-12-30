"""Damaged and hostile .docx files."""

import pytest
from docxkit import docx, p

from document_parser import parse


@pytest.mark.parametrize("pad", ["", "<!--" + "x" * 9000 + "-->"])
def test_entity_expansion_is_refused(pad):
    bomb = pad + '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>'
    with pytest.raises(ValueError, match="DTD"):
        parse(docx(p("x"), prolog=bomb))


def test_entity_expansion_in_utf16_is_refused():
    import io
    import zipfile
    b = io.BytesIO(docx(p("x")))
    with zipfile.ZipFile(b, "a") as z:
        z.writestr("word/footnotes.xml", '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE x [<!ENTITY a "b">]><x/>'.encode("utf-16"))
    with pytest.raises(ValueError, match="DTD"):
        parse(b.getvalue())


def test_zip_bomb_is_refused():
    with pytest.raises(ValueError, match="refusing"):
        parse(docx(p("x"), {"word/footnotes.xml": b" " * 60_000_000}))


def test_damaged_files():
    good = docx(p("x"))
    for bad in (good[:200], b"PK\x03\x04" + b"0" * 500, docx("<w:p>")):
        with pytest.raises(ValueError):
            parse(bad)
    import io
    import zipfile
    z = io.BytesIO()
    zipfile.ZipFile(z, "w").writestr("a.txt", "hello")
    b = z.getvalue()
    with pytest.raises(ValueError, match="not a Word document"):
        parse(b"PK\x03\x04" + b[4:])
