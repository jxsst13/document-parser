import os

import pytest
from document_parser import parse
from docxkit import NS, docx, p

BODY = "Participants are seen at every visit by trained staff, and results are recorded in the case report form."


def test_styles_numbering_and_title():
    d = parse(docx(p("A Study", "T") + p("Intro", "H1") + p("Why", "H2") + p(BODY) + p("Own style", "Mine") + p("Plan", "H1") + p("How", "H2")))
    assert d.title == "A Study"
    assert [(s.level, s.title) for s in d.walk()] == [(1, "1 Intro"), (2, "1.1 Why"), (2, "1.2 Own style"), (1, "2 Plan"), (2, "2.1 How")]
    assert d.find("why").blocks[0].text == BODY


def test_lists_and_restarts():
    li = lambda t, n, i=0: p(t, ppr=f'<w:numPr><w:ilvl w:val="{i}"/><w:numId w:val="{n}"/></w:numPr>')
    d = parse(docx(li("dot", 2) + li("letter", 2, 1) + li("letter two", 2, 1) + li("roman", 2, 2) + li("seven", 3) + li("eight", 3) + p("- typed dash item")))
    got = [(b.marker, b.depth, b.text) for b in d.root.blocks]
    assert got[:6] == [("-", 0, "dot"), ("c)", 1, "letter"), ("d)", 1, "letter two"), ("I.", 2, "roman"), ("7", 0, "seven"), ("8", 0, "eight")] and got[6] == ("-", 0, "typed dash item")


def test_tracked_changes_show_the_accepted_text():
    run = lambda t: f"<w:r><w:t>{t}</w:t></w:r>"
    x = f"<w:p>{run('Dose is ')}<w:del><w:r><w:delText>10</w:delText></w:r></w:del><w:ins>{run('20')}</w:ins>{run(' mg')}</w:p>"
    gone = '<w:p><w:pPr><w:rPr><w:del/></w:rPr></w:pPr><w:del><w:r><w:delText>old</w:delText></w:r></w:del></w:p>'
    d = parse(docx(x + gone))
    assert [b.text for b in d.root.blocks] == ["Dose is 20 mg"]


def test_merged_cells_header_and_nested_table():
    tc = lambda inner, pr="": f"<w:tc><w:tcPr>{pr}</w:tcPr>{inner}</w:tc>"
    nested = f"<w:tbl><w:tr>{tc(p('n1'))}{tc(p('n2'))}</w:tr></w:tbl>"
    t = ("<w:tbl><w:tr><w:trPr><w:tblHeader/></w:trPr>" + tc(p("Visit"), '<w:vMerge w:val="restart"/>') + tc(p("Period"), '<w:gridSpan w:val="2"/>') + "</w:tr>"
         "<w:tr><w:trPr><w:tblHeader/></w:trPr>" + tc(p(), "<w:vMerge/>") + tc(p("One")) + tc(p("Two")) + "</w:tr>"
         "<w:tr>" + tc(p("Day 1")) + tc(p("X") + p("late")) + tc(nested) + "</w:tr></w:tbl>")
    tab, = parse(docx(p("Table 1. Visits", "C") + t)).tables
    assert tab.caption == "Table 1. Visits" and tab.header_rows == 2
    assert tab.grid == [["Visit", "Period", "Period"], ["Visit", "One", "Two"], ["Day 1", "X late", "n1 | n2"]]


def test_contents_field_and_footnotes_and_symbols():
    fld = lambda k: f'<w:r><w:fldChar w:fldCharType="{k}"/></w:r>'
    toc = f'<w:p>{fld("begin")}<w:r><w:instrText> TOC \\o "1-3" </w:instrText></w:r>{fld("separate")}<w:r><w:t>Intro 3</w:t></w:r></w:p><w:p><w:r><w:t>Plan 9</w:t></w:r>{fld("end")}</w:p>'
    note = '<w:p><w:r><w:t>Weight </w:t></w:r><w:r><w:sym w:font="Symbol" w:char="F0B3"/></w:r><w:r><w:t> 40 kg</w:t></w:r><w:r><w:footnoteReference w:id="2"/></w:r></w:p>'
    fn = f'<w:footnotes {NS}><w:footnote w:id="2">{p("At screening")}</w:footnote></w:footnotes>'
    d = parse(docx(toc + note, {"word/footnotes.xml": fn}))
    assert [b.text for b in d.root.blocks] == ["Weight ≥ 40 kg^1", "^1 At screening"]


def test_bold_text_used_as_headings():
    b = lambda t, sz=22: p(t, rpr=f'<w:b/><w:sz w:val="{sz}"/>')
    d = parse(docx("".join(b(h, 28) + p(BODY) + b(h + " details") + p(BODY) + p(BODY) for h in ("Aims", "Methods", "Results"))))
    assert [(s.level, s.title) for s in d.walk()][:4] == [(1, "Aims"), (2, "Aims details"), (1, "Methods"), (2, "Methods details")]


def image_doc(target="media/x.png"):
    pic = '<w:p><w:r><w:drawing><wp:inline><wp:docPr id="1" descr="scheme"/><a:graphic><a:blip r:embed="rId9"/></a:graphic></wp:inline></w:drawing></w:r></w:p>'
    rel = f'<Relationship Id="rId9" Type="image" Target="{target}"/>'
    return docx(pic + p("Figure 1. Scheme", "C"), {"word/media/x.png": b"\x89PNGdata", "evil.sh": b"boom"}, rel)


def test_images(tmp_path):
    b = image_doc()
    assert not parse(b, images="ignore").figures
    f, = parse(b).figures
    assert f.caption == "Figure 1. Scheme" and f.text == "scheme" and f.path is None
    f, = parse(b, images="extract", image_dir=str(tmp_path)).figures
    assert open(f.path, "rb").read() == b"\x89PNGdata"


def test_image_names_in_the_file_cannot_choose_where_we_write(tmp_path):
    out = tmp_path / "out"
    parse(image_doc("../evil.sh"), images="extract", image_dir=str(out))
    parse(image_doc("../../../../etc/passwd"), images="extract", image_dir=str(out))
    assert not out.exists() or all(f.startswith("image0") for f in os.listdir(out))
    assert os.listdir(tmp_path) in ([], ["out"])


@pytest.mark.parametrize("pad", ["", "<!--" + "x" * 9000 + "-->"])
def test_entity_expansion_is_refused(pad):
    bomb = pad + '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>'
    with pytest.raises(ValueError, match="DTD"):
        parse(docx(p("x"), prolog=bomb))


def test_entity_expansion_in_utf16_is_refused():
    import io, zipfile
    b = io.BytesIO(docx(p("x")))
    with zipfile.ZipFile(b, "a") as z:
        z.writestr("word/footnotes.xml", '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE x [<!ENTITY a "b">]><x/>'.encode("utf-16"))
    with pytest.raises(ValueError, match="DTD"):
        parse(b.getvalue())


def test_zip_bomb_is_refused():
    with pytest.raises(ValueError, match="refusing"):
        parse(docx(p("x"), {"word/footnotes.xml": b" " * 60_000_000}))


def test_deep_nesting_does_not_crash():
    deep = "<w:tbl><w:tr><w:tc>" * 300 + p("x") + "</w:tc></w:tr></w:tbl>" * 300
    parse(docx(deep + p("still here")))


def test_damaged_files():
    good = docx(p("x"))
    for bad in (good[:200], b"PK\x03\x04" + b"0" * 500, docx("<w:p>")):
        with pytest.raises(ValueError):
            parse(bad)
    import io, zipfile
    z = io.BytesIO()
    zipfile.ZipFile(z, "w").writestr("a.txt", "hello")
    b = z.getvalue()
    with pytest.raises(ValueError, match="not a Word document"):
        parse(b"PK\x03\x04" + b[4:])


def test_option_errors():
    with pytest.raises(TypeError, match="pages"):
        parse(docx(p("x")), pages=[1])
    with pytest.raises(ValueError):
        parse(docx(p("x")), images="extract")
    with pytest.raises(ValueError):
        parse(docx(p("x")), images="sometimes")


def test_style_loops_do_not_hang():
    st = f'<w:styles {NS}><w:style w:type="paragraph" w:styleId="A"><w:name w:val="a"/><w:basedOn w:val="B"/></w:style><w:style w:type="paragraph" w:styleId="B"><w:name w:val="b"/><w:basedOn w:val="A"/></w:style></w:styles>'
    assert parse(docx(p("x", "A"), styles=st)).root.blocks[0].text == "x"
