"""Word files."""
import io
import os
import zipfile

import pytest
from docxkit import NS, NUM, STYLES, docx, p, run
from pdfkit import md

from document_parser import parse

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


def test_deep_nesting_does_not_crash():
    deep = "<w:tbl><w:tr><w:tc>" * 300 + p("x") + "</w:tc></w:tr></w:tbl>" * 300
    parse(docx(deep + p("still here")))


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


def test_word_symbol_font_text():
    sym = '<w:rFonts w:ascii="Symbol" w:hAnsi="Symbol"/>'
    t = parse(docx(f"<w:p>{run('Give 5 ')}{run('m', sym)}{run('g/kg if age ')}{run('&#xF0B3;', sym)}{run(' 18 and ')}{run('&#xF0A3;')}{run(' 65')}</w:p>"))
    assert t.root.blocks[0].text == "Give 5 μg/kg if age ≥ 18 and ≤ 65"


def test_word_capitals_leave_micro_alone():
    assert parse(docx(p("Dose 5 µg/kg", rpr="<w:caps/>"))).root.blocks[0].text == "DOSE 5 µG/KG"


def test_word_field_in_footnote():
    f = '<w:r><w:fldChar w:fldCharType="{}"/><w:lastRenderedPageBreak/></w:r>'
    note = f'<w:footnotes {NS}><w:footnote w:id="2"><w:p>{run("See ")}{f.format("begin")}{f.format("end")}{run("above")}</w:p></w:footnote></w:footnotes>'
    d = parse(docx("<w:p>" + run("Text") + '<w:r><w:footnoteReference w:id="2"/></w:r></w:p>', {"word/footnotes.xml": note}))
    assert d.root.blocks[1].text == "^1 See above" and d.root.blocks[0].page == 1


MATH = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'


def test_word_equations():
    r = lambda t: f"<m:r><m:t>{t}</m:t></m:r>"
    eq = (f"<m:oMath {MATH}><m:f><m:num>{r('140-age')}</m:num><m:den>{r('72')}</m:den></m:f>{r('×')}<m:sSup><m:e>{r('m')}</m:e><m:sup>{r('2')}</m:sup></m:sSup>"
          f"<m:rad><m:deg/><m:e>{r('x')}</m:e></m:rad><m:d><m:e>{r('y')}</m:e></m:d></m:oMath>")
    assert parse(docx(f"<w:p>{run('Clearance =')}{eq}{run('mL')}</w:p>")).root.blocks[0].text == "Clearance = (140-age)/72×m^2√(x)(y) mL"


def test_word_unclosed_contents_field():
    beg = '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> TOC \\o </w:instrText></w:r>'
    end = '<w:r><w:rPr><w:vanish/></w:rPr><w:fldChar w:fldCharType="end"/></w:r>'
    assert "Body" in md(docx(f"<w:p>{beg}{run('Intro 3')}</w:p>" + p("Intro", "H1") + p("Body")))
    t = md(docx(f"<w:p>{beg}{run('Intro 3')}{end}{run('After')}</w:p>" + p("Body")))
    assert "After" in t and "Body" in t and "Intro 3" not in t


def test_word_checkboxes_strike_and_list_override():
    t = md(docx(p("☒ Yes") + p("□ No") + p("* Only if indicated") + f"<w:p>{run('Dose ')}{run('10 mg', '<w:strike/>')}{run(' 20 mg')}</w:p>"))
    assert "☒ Yes" in t and "□ No" in t and "\\* Only if" in t and "~~10 mg~~ 20 mg" in t
    box = '<w:p><w:r><w:fldChar w:fldCharType="begin"><w:ffData><w:checkBox><w:default w:val="0"/><w:checked/></w:checkBox></w:ffData></w:fldChar></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r><w:r><w:t>Male</w:t></w:r></w:p>'
    assert "☒ Male" in md(docx(box))
    num = f'''<w:numbering {NS}><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>
      <w:num w:numId="1"><w:abstractNumId w:val="0"/><w:lvlOverride w:ilvl="0"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="upperLetter"/><w:lvlText w:val="(%1)"/></w:lvl></w:lvlOverride></w:num></w:numbering>'''
    import io
    import zipfile
    src, out = zipfile.ZipFile(io.BytesIO(docx(p("x", ppr='<w:numPr><w:numId w:val="1"/></w:numPr>')))), io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n in src.namelist():
            z.writestr(n, num if n.endswith("numbering.xml") else src.read(n))
    assert parse(out.getvalue()).root.blocks[0].marker == "(A)"


def test_oversized_word_table_is_refused():
    tc = "<w:tc><w:p/></w:tc>"
    with pytest.raises(ValueError, match="refusing"):
        parse(docx("<w:tbl><w:tr>" + tc * 5000 + "</w:tr>" + f"<w:tr>{tc}</w:tr>" * 5000 + "</w:tbl>"))


def test_same_word_picture_is_written_once(tmp_path):
    pic = lambda n: f'<w:p><w:r><w:drawing><a:blip r:embed="r{n}"/></w:drawing></w:r></w:p>'
    rels = "".join(f'<Relationship Id="r{n}" Type="image" Target="media/x.png"/>' for n in range(5))
    d = parse(docx("".join(map(pic, range(5))), {"word/media/x.png": b"data"}, rels), images="extract", image_dir=str(tmp_path))
    assert len(d.figures) == 5 and len(os.listdir(tmp_path)) == 1


def math(content, namespace="http://schemas.openxmlformats.org/officeDocument/2006/math"):
    return f'<w:p xmlns:m="{namespace}"><w:r><w:t>Dose is </w:t></w:r><m:oMath>{content}</m:oMath></w:p>'


def m(text):
    return f"<m:r><m:t>{text}</m:t></m:r>"


@pytest.mark.parametrize("content, shown", [
    (f"<m:m><m:mr><m:e>{m(1)}</m:e><m:e>{m(20)}</m:e></m:mr><m:mr><m:e>{m(3)}</m:e><m:e>{m(4)}</m:e></m:mr></m:m>", "[1, 20; 3, 4]"),
    (f"<m:eqArr><m:e>{m('x=1')}</m:e><m:e>{m('2y=3')}</m:e></m:eqArr>", "x=1; 2y=3"),
    (f"<m:sPre><m:sub>{m(6)}</m:sub><m:sup>{m(14)}</m:sup><m:e>{m('C')}</m:e></m:sPre>", "^(14)_(6)C"),
    (f"<m:func><m:fName>{m('log')}</m:fName><m:e>{m('x')}</m:e></m:func>", "log x"),
    ("<m:e>" * 600 + m("5x") + "</m:e>" * 600, "5x"),
])
def test_equations_keep_all_their_parts(content, shown):
    assert f"Dose is {shown}" in parse(docx(math(content))).root.blocks[0].text


def renamed(package, names=(), texts=()):
    """The same Word file with other names for its parts and other text in them."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(package)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            for before, after in texts:
                data = data.replace(before.encode(), after.encode())
            new.writestr(dict(names).get(name, name), data)
    return out.getvalue()


def test_equation_in_a_strict_file():
    b = docx(math(m("5x"), "http://purl.oclc.org/ooxml/officeDocument/math"))
    b = renamed(b, texts=[("http://schemas.openxmlformats.org/wordprocessingml/2006/main", "http://purl.oclc.org/ooxml/wordprocessingml/main")])
    assert "Dose is 5x" in parse(b).to_markdown()


def test_styles_are_found_by_their_relationship():
    kind = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
    b = docx(p("Intro", "H1") + p("text"), rels=f'<Relationship Id="s" Type="{kind}" Target="styles2.xml"/>')
    assert "# 1 Intro" in parse(renamed(b, {"word/styles.xml": "word/styles2.xml"})).to_markdown()


def test_text_with_its_reading_above_it():
    ruby = "<w:ruby><w:rt><w:r><w:t>kana</w:t></w:r></w:rt><w:rubyBase><w:r><w:t>KANJI</w:t></w:r></w:rubyBase></w:ruby>"
    assert "before KANJI(kana) after" in parse(docx(f"<w:p>{run('before ')}<w:r>{ruby}</w:r>{run(' after')}</w:p>")).to_markdown()


def test_what_cannot_be_read_is_reported():
    assert "embedded document" in parse(docx(p("x") + '<w:altChunk r:id="r9"/>')).warnings[0]
    deep = "<w:sdt><w:sdtContent>" * 45 + p("DEEP") + "</w:sdtContent></w:sdt>" * 45
    d = parse(docx(p("x") + deep))
    assert "DEEP" in d.to_markdown() or "nested too deeply" in d.warnings[0]


def test_old_pictures_are_figures():
    shape = '<v:shape xmlns:v="urn:schemas-microsoft-com:vml"><v:imagedata r:id="r1"/></v:shape>'
    b = docx(f"<w:p>{run('Area = ')}<w:r><w:object>{shape}</w:object></w:r></w:p>", rels='<Relationship Id="r1" Type="x/image" Target="media/i.wmf"/>')
    assert "Figure" in parse(b).to_markdown()


def test_list_numbered_by_a_list_style():
    numbering = NUM.replace('<w:num w:numId="1">', '<w:abstractNum w:abstractNumId="5"><w:numStyleLink w:val="L"/></w:abstractNum>'
                            '<w:num w:numId="9"><w:abstractNumId w:val="5"/></w:num><w:num w:numId="1">', 1)
    styles = STYLES.replace("</w:styles>", '<w:style w:type="numbering" w:styleId="L"><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style></w:styles>')
    item = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="9"/></w:numPr>'
    b = renamed(docx(p("first", ppr=item) + p("second", ppr=item), styles=styles), texts=[(NUM, numbering)])
    assert [block.marker for block in parse(b).root.blocks] == ["1", "2"]


def test_file_that_marks_all_rows_as_header():
    rows = "".join(f"<w:tr><w:trPr><w:tblHeader/></w:trPr><w:tc>{p(a)}</w:tc><w:tc>{p(b)}</w:tc></w:tr>" for a, b in (("Arm", "Dose"), ("A", "5"), ("B", "5")))
    t, = parse(docx(f"<w:tbl>{rows}</w:tbl>")).tables
    assert t.header_rows == 1 and t.grid[1:] == [["A", "5"], ["B", "5"]]


def test_spaces_around_struck_and_raised_text_stay():
    b = docx("<w:p>" + run("take") + run(" 5", "<w:strike/>") + run(" 10 mg/m") + run("2 ", '<w:vertAlign w:val="superscript"/>') + run("3 times") + "</w:p>")
    assert "take ~~5~~ 10 mg/m<sup>2</sup> 3 times" in parse(b).to_markdown()


def test_bitmap_that_compresses_well_and_one_that_is_too_large(tmp_path, monkeypatch):
    from document_parser.readers import word
    picture = '<w:r><w:drawing><a:blip r:embed="r1"/></w:drawing></w:r>'
    b = docx(f"<w:p>{run('text')}{picture}</w:p>", rels='<Relationship Id="r1" Type="x/image" Target="media/i.bmp"/>',
             extra={"word/media/i.bmp": b"BM" + b"\xff" * 8_000_000})
    parse(b, images="extract", image_dir=tmp_path)
    assert [f.stat().st_size for f in tmp_path.iterdir()] == [8_000_002]
    monkeypatch.setattr(word, "MAX_IMAGES", 1000)
    d = parse(b, images="extract", image_dir=tmp_path / "none")
    assert "text" in d.to_markdown() and "not written" in d.warnings[0]
