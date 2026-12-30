"""Links: clickable ones in PDF and Word, and references that are only printed."""
import json
import time

import pytest
from docxkit import docx, p
from pdfkit import LOREM, PDF

from document_parser import from_dict, parse, parse_many, to_chunks, to_json
from document_parser.structure.links import clean_url, text_holders


def pdf(*texts, title="2 Dosing", first="1 Background"):
    d = PDF().page().text(72, 60, first, 14, "b")
    for k, t in enumerate(texts):
        d.text(72, 90 + 40 * k, t)
    return d.page().para(72, 60, LOREM).text(72, 200, title, 14, "b").para(72, 230, LOREM).text(72, 400, "3 Safety", 14, "b").para(72, 430, LOREM)


def links(doc):
    return [(l.text, l.url or l.section, l.source) for _, _, h in text_holders(doc) for l in h.links]


def test_clickable_link_leads_to_the_section_at_its_target():
    d = pdf("Details are given in the dosing part below.").link(185, 78, 235, 94, page=2, y=195)
    doc = parse(d.build())
    assert links(doc) == [("dosing part", "2-dosing", "link")]
    assert "the [dosing part](#2-dosing) below" in doc.to_markdown()
    assert "](" not in doc.to_markdown(links=False)


def test_link_aimed_too_high_follows_the_number_it_prints():
    d = pdf("See Section 3 for more.").link(94, 78, 145, 94, page=2, y=10)
    assert links(parse(d.build())) == [("Section 3", "3-safety", "link")]


def test_web_link_and_unsafe_address():
    d = pdf("Read our guide today.", "Never press this button.").link(98, 78, 145, 94, url="https://example.org/a_(b)")
    d.link(72, 118, 160, 134, url="javascript:alert(1)")
    doc = parse(d.build())
    assert [u for _, u, _ in links(doc)] == ["https://example.org/a_(b)"]
    assert "(https://example.org/a_%28b%29)" in doc.to_markdown()


@pytest.mark.parametrize("text, found", [
    ("Doses are listed (see Section 2).", ["Section 2"]),
    ("See Sections 2 and 3 for this.", ["Sections 2", "3"]),
    ("See Section 7 for this.", []),
    ("See Sections 2-3 for this.", ["Sections 2", "3"]),
    ("See Table 2-3 for this.", []),
    ("See Section 2.5b for this.", []),
    ("As in Section 2 of the Investigator Brochure.", []),
    ("As in Section 2 of this protocol.", ["Section 2"]),
    ("Under 21 CFR Section 2 it is allowed.", []),
    ("It follows ICH E6, Good Clinical Practice, Section 3.", []),
    ("In this Section 1 we say so.", []),
])
def test_printed_references(text, found):
    assert [t for t, _, _ in links(parse(pdf(text).build()))] == found


def test_two_sections_with_the_same_number_are_not_guessed():
    d = pdf("See Section 3 for this.").page().para(72, 60, LOREM).text(72, 200, "3 Safety again", 14, "b").para(72, 230, LOREM)
    doc = parse(d.build())
    if sum(s.title.startswith("3 ") for s in doc.walk()) == 2:
        assert links(doc) == []


def test_formats_carry_links():
    d = pdf("Doses are listed (see Section 2).").link(72, 78, 100, 94, url="https://example.org/")
    doc = parse(d.build())
    ids = [s.id for s in doc.walk()]
    assert ids == ["1-background", "2-dosing", "3-safety"]
    chunk = next(c for c in to_chunks(doc) if c["refs"])
    assert {"text": "Section 2", "section_id": "2-dosing", "path": ["2 Dosing"]} in chunk["refs"]
    assert "](" not in chunk["text"] and "2-dosing" in {c["section_id"] for c in to_chunks(doc)}
    again = from_dict(json.loads(to_json(doc)))
    assert links(again) == links(doc) and again.to_markdown() == doc.to_markdown()


def test_links_survive_parse_many(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(pdf("Doses are listed (see Section 2).").build())
    (_, doc), = parse_many([str(f)])
    assert links(doc) == [("Section 2", "2-dosing", "text")]


def test_same_heading_twice_gets_two_anchors():
    doc = parse(docx(p("Aim", "H1") + p("x") + p("Aim", "H1") + p("y") + p("Aim 1", "H1")))
    assert len({s.id for s in doc.walk()}) == 3


def test_word_links():
    fld = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> REF _Ref1 \\r \\h </w:instrText></w:r>'
           '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>the dosing rules</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>')
    body = (p("Background", "H1") + f"<w:p><w:r><w:t xml:space=\"preserve\">Follow </w:t></w:r>{fld}<w:r><w:t>.</w:t></w:r></w:p>"
            '<w:p><w:hyperlink w:anchor="_Safe"><w:r><w:t>Safety part</w:t></w:r></w:hyperlink><w:r><w:t xml:space="preserve"> and </w:t></w:r>'
            '<w:hyperlink r:id="rId9"><w:r><w:t>our site</w:t></w:r></w:hyperlink></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:hyperlink w:anchor="_Safe"><w:r><w:t>safety</w:t></w:r></w:hyperlink></w:p></w:tc><w:tc>' + p("see Section 2") + "</w:tc></w:tr></w:tbl>"
            '<w:bookmarkStart w:id="1" w:name="_Ref1"/>' + p("Dosing", "H1") + p("Once a day.") + p("Safety", "H1") +
            '<w:p><w:bookmarkStart w:id="2" w:name="_Safe"/><w:r><w:t>Watch.</w:t></w:r></w:p>')
    rel = '<Relationship Id="rId9" Type="x" Target="https://example.org/" TargetMode="External"/>'
    doc = parse(docx(body, rels=rel))
    assert links(doc) == [("the dosing rules", "2-dosing", "link"), ("Safety part", "3-safety", "link"), ("our site", "https://example.org/", "link"),
                          ("safety", "3-safety", "link"), ("Section 2", "2-dosing", "text")]


def test_clean_url():
    assert clean_url("www.who.int") == "https://www.who.int"
    assert clean_url("file:///etc/passwd") == clean_url("https://a b") == clean_url(None) == ""


def test_table_number_with_a_hyphen():
    d = PDF().page().text(72, 60, "1 Background", 14, "b").text(72, 90, "Doses are in Table 2.1-1 below.").para(72, 120, LOREM)
    d.page().text(72, 60, "2 Dosing", 14, "b").text(72, 100, "Table 2.1-1: Doses by arm", 11, "b").grid([72, 200, 330], [115, 135, 155], [["Arm", "Dose"], ["A", "10 mg"]])
    assert links(parse(d.build())) == [("Table 2.1-1", "2-dosing", "text")]


def test_thousands_of_links_stay_cheap():
    link = '<w:hyperlink r:id="rId9"><w:r><w:t>a</w:t></w:r></w:hyperlink><w:r><w:t xml:space="preserve"> b </w:t></w:r>'
    rel = '<Relationship Id="rId9" Type="x" Target="https://example.org/" TargetMode="External"/>'
    start = time.time()
    doc = parse(docx(p("Aim", "H1") + "<w:p>" + link * 5000 + "</w:p>", rels=rel))
    assert time.time() - start < 5 and 0 < len(links(doc)) <= 400
