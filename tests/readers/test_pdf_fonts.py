"""Bold and italic of a font."""


def test_bold_is_read_from_the_font_file_when_the_pdf_hides_the_name(monkeypatch):
    from document_parser.readers import pdf_fonts as X
    assert all(X.NAMELESS.match(n) for n in ("CIDFont+F3".split("+")[-1], "F1", "TT2", "CIDFont"))
    assert not any(X.NAMELESS.match(n) for n in ("Times-Bold", "Futura", "TimesNewRomanPSMT", "Font Awesome"))

    def file(style, kind=b"\0\1\0\0"):               # a font file with nothing but its "head" table
        data = kind + b"\0\1" + bytes(6) + b"head" + bytes(4) + (28).to_bytes(4, "big") + bytes(4) + bytes(44) + style.to_bytes(2, "big") + bytes(8)

        def get(font, buf, size, n):
            if buf is not None:
                buf[:] = data
            n.value = len(data)
            return True
        return get
    for style, want in ((0, (False, False)), (1, (True, False)), (2, (False, True)), (3, (True, True))):
        monkeypatch.setattr(X.R, "FPDFFont_GetFontData", file(style))
        assert X.style_in_font_file(None) == want
    monkeypatch.setattr(X.R, "FPDFFont_GetFontData", file(3, b"junk"))
    assert X.style_in_font_file(None) == (False, False)
