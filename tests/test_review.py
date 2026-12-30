"""One test per finding of the independent review: ways in which content was lost or changed."""
import os

import pytest
from document_parser import parse, parse_many, to_chunks
from docxkit import NS, docx, p
from pdfkit import LOREM, PDF, report

MATH = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'


def md(d, **kw):
    return parse(d.build() if isinstance(d, PDF) else d, **kw).to_markdown()


def run(t, pr=""):
    return f"<w:r><w:rPr>{pr}</w:rPr><w:t xml:space=\"preserve\">{t}</w:t></w:r>"


@pytest.mark.parametrize("images", ["ignore", "reference"])
def test_text_over_a_picture_stays(images):
    d = PDF().page().image(60, 60, 490, 500).para(72, 100, LOREM).para(72, 200, LOREM)
    assert md(d, images=images).count("case report form") == 2
    d = PDF().page().para(72, 60, LOREM).image(150, 150, 300, 200).text(200, 250, "Arm A: 10 mg", 9)
    assert "Arm A: 10 mg" in md(d, images=images)
    assert "Arm A: 10 mg" in " ".join(c["text"] for c in to_chunks(parse(d.build(), images=images)))


def test_symbol_font_keeps_micro_times_divide():
    d = PDF().page().text(72, 100, "Give 5 ").text(110, 100, b"\x6d", 11, "s").text(116.5, 100, "g per kg", 11)
    d.text(72, 130, "2 ").text(82, 130, b"\xb4", 11, "s").text(92, 130, "10 cells").text(72, 160, "6 ").text(82, 160, b"\xb8", 11, "s").text(92, 160, "2 days")
    t = md(d)
    assert ("5 μg per kg" in t or "5 µg per kg" in t) and "2 × 10 cells" in t and "6 ÷ 2 days" in t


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
    import io, zipfile
    src, out = zipfile.ZipFile(io.BytesIO(docx(p("x", ppr='<w:numPr><w:numId w:val="1"/></w:numPr>')))), io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n in src.namelist():
            z.writestr(n, num if n.endswith("numbering.xml") else src.read(n))
    assert parse(out.getvalue()).root.blocks[0].marker == "(A)"


def test_opening_lines_that_differ_in_a_number_are_not_headers():
    d = PDF()
    for n in range(1, 5):
        d.page().text(72, 60, "Protocol X-1", 8).text(72, 85, f"Cohort {n}: {n}0 mg twice daily").para(72, 130, LOREM).text(280, 770, f"Page {n} of 4", 8)
    t = md(d)
    assert all(f"Cohort {n}: {n}0 mg" in t for n in range(1, 5)) and "Page 2" not in t and "X-1" not in t
    d = PDF()
    for n in (10, 20):
        d.page().text(72, 90, f"Give {n} mg each day").para(72, 130, LOREM)
    assert "Give 10 mg" in md(d) and "Give 20 mg" in md(d) and md(d).count("case report") == 2


def test_dose_table_is_not_a_contents_page():
    d = PDF().page().para(72, 60, LOREM)
    for k, (a, b) in enumerate([("Starting dose (mg)", 10), ("Usual dose (mg)", 20), ("Maximum daily dose (mg)", 40)]):
        d.text(72, 130 + 32 * k, a + " " + "." * (80 - len(a))).text(500, 130 + 32 * k, str(b))
    d.text(72, 178, "Reduce by half if creatinine clearance is below 30 mL/min.")
    t = md(d)
    assert "Maximum daily dose" in t and "Reduce by half" in t and "40" in t


def test_rows_that_differ_only_in_a_sign_survive_stitching():
    xs = [72, 200, 400]
    d = PDF().page().grid(xs, [600, 620, 640, 660], [["Lab", "Rule"], ["ANC", "> 1000"], ["Hb", "9"]])
    d.page().grid(xs, [60, 80, 100, 120], [["Lab", "Rule"], ["ANC", "< 1000"], ["ALT", "5"]])
    t, = parse(d.build()).tables
    assert t.grid == [["Lab", "Rule"], ["ANC", "> 1000"], ["Hb", "9"], ["ANC", "< 1000"], ["ALT", "5"]] and t.header_rows == 1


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


def test_oversized_word_table_is_refused():
    tc = "<w:tc><w:p/></w:tc>"
    with pytest.raises(ValueError, match="refusing"):
        parse(docx("<w:tbl><w:tr>" + tc * 5000 + "</w:tr>" + f"<w:tr>{tc}</w:tr>" * 5000 + "</w:tbl>"))


def test_large_picture_is_rendered_within_bounds(tmp_path):
    from document_parser.readers.pdf_figures import MAX_PIXELS
    d = PDF(14400, 14400).page().text(100, 100, "x", 50).image(100, 1000, 10000, 9000)
    f, = parse(d.build(), images="extract", image_dir=str(tmp_path)).figures
    import struct
    w, h = struct.unpack(">II", open(f.path, "rb").read(24)[16:])
    assert w * h <= 1.01 * MAX_PIXELS


def test_same_word_picture_is_written_once(tmp_path):
    pic = lambda n: f'<w:p><w:r><w:drawing><a:blip r:embed="r{n}"/></w:drawing></w:r></w:p>'
    rels = "".join(f'<Relationship Id="r{n}" Type="image" Target="media/x.png"/>' for n in range(5))
    d = parse(docx("".join(map(pic, range(5))), {"word/media/x.png": b"data"}, rels), images="extract", image_dir=str(tmp_path))
    assert len(d.figures) == 5 and len(os.listdir(tmp_path)) == 1


def test_checkboxes_and_starred_notes_in_pdf():
    d = PDF().page().para(72, 60, LOREM).text(72, 140, "*").text(90, 140, "Only if clinically indicated")
    assert "\\* Only if clinically" in md(d)


def test_markdown_details():
    from document_parser.model import Document, Figure, ListItem, Paragraph, Section
    root = Section("", 0)
    doc = Document(root, None, 1)
    root.blocks = [Paragraph(1, (), "2*3*4 mL"), ListItem(1, (), "a", "-", 2), ListItem(1, (), "b", "-", 3), Paragraph(1, (), "see [1](2)"),
                   ListItem(1, (), "one", "1."), ListItem(1, (), "two", "2."), ListItem(1, (), "four", "4."), Figure(1, (), None, "", "out/my file/a.png")]
    t = doc.to_markdown(relative_to="out")
    assert "2\\*3\\*4 mL" in t and "\n- a\n    - b\n" in t and "[1]\\(2)" in t and "2. two\n- 4. four" in t and "(my%20file/a.png)" in t


def test_heading_without_text_is_in_the_chunks():
    d = PDF().page()
    for k, (t, s) in enumerate([("5 Eligibility", 14), ("5.1 Age of at least 18 years", 11), ("5.2 Platelets above 100000 per mL", 11)]):
        d.text(72, 80 + 60 * k, t, s, "b")
    d.para(72, 300, LOREM)
    assert any("Age of at least 18" in c["text"] for c in to_chunks(parse(d.build())))


def test_numbered_rows_are_not_line_numbers():
    d = PDF().page().para(72, 60, LOREM)
    for n in range(1, 15):
        d.text(72, 120 + 16 * n, str(n)).text(110, 120 + 16 * n, f"Received {n * 5} mg of drug")
    t = md(d)
    assert "14" in t.replace("Received 14", "") and t.count("Received") == 14


def test_hyphen_kept_when_both_halves_are_words():
    d = PDF().page().para(72, 80, ["The low number of patients who received one dose each and a low-", "dose schedule with anti-", "inflammatory medicine as well as the treat-", "ment was noted."])
    t = md(d)
    assert "low-dose" in t and "anti-inflammatory" in t and "treatment" in t


def test_form_fields_are_read():
    b = PDF().page().text(72, 100, "Dose:").build()
    a = b"/Annots [<< /Type /Annot /Subtype /Widget /FT /Tx /T (d) /V (40 mg) /Rect [110 685 200 700] >> << /Type /Annot /Subtype /Widget /FT /Btn /T (c) /AS /Yes /Rect [72 640 84 652] >>]"
    b = b.replace(b"/Rotate 0", b"/Rotate 0 " + a)
    assert "Dose: 40 mg" in md(b) and "☒" in md(b)


def test_page_choice_that_matches_nothing():
    with pytest.raises(ValueError, match="pages 1 to 1"):
        parse(PDF().page().build(), pages=[7])


def test_parse_many_refuses_misuse(tmp_path):
    for bad in ("a.pdf", b"x"):
        with pytest.raises(TypeError):
            next(parse_many(bad))
    b = PDF().page().para(72, 60, LOREM).image(150, 150, 300, 200).build()
    got = [d.figures[0].path for _, d in parse_many([b, b], images="extract", image_dir=str(tmp_path))]
    assert len(set(got)) == 2 and all(map(os.path.exists, got))


def test_parse_and_parse_many_agree():
    b = report([(1, "1", "One"), (2, "1.1", "Two")]).build()
    assert next(parse_many([b]))[1].to_dict() == parse(b).to_dict()
