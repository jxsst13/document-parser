"""Markdown and the outline."""

import html
import re
import time

import pytest
from markdown_it import MarkdownIt
from pdfkit import PDF, md

from document_parser import parse, to_outline
from document_parser.model import Cell, Document, ListItem, Paragraph, Section, Table
from document_parser.output.markdown import table_markdown


def test_markdown_does_not_let_document_text_pose_as_markup():
    d = PDF().page().para(72, 100, ["# not a heading, just text that begins with a hash sign and runs on"]).para(72, 160, ["<script>alert(1)</script> is printed on the page as ordinary text here"])
    t = md(d)
    assert "\n# not" not in "\n" + t and "\\<script>" in t


def test_markdown_details():
    from document_parser.model import Document, Figure, ListItem, Paragraph, Section
    root = Section("", 0)
    doc = Document(root, None, 1)
    root.blocks = [Paragraph(1, (), "2*3*4 mL"), ListItem(1, (), "a", "-", 2), ListItem(1, (), "b", "-", 3), Paragraph(1, (), "see [1](2)"),
                   ListItem(1, (), "one", "1."), ListItem(1, (), "two", "2."), ListItem(1, (), "four", "4."), Figure(1, (), None, "", "out/my file/a.png")]
    t = doc.to_markdown(relative_to="out")
    assert "2\\*3\\*4 mL" in t and "\n- a\n    - b\n" in t and "[1]\\(2)" in t and "2. two\n- 4. four" in t and "(my%20file/a.png)" in t


def test_pipe_rendering_escapes_and_folds_headers():
    t = Table(1, (), 3, 2, [Cell(0, 0, "A"), Cell(0, 1, "x|y"), Cell(1, 0, "A"), Cell(1, 1, "b\nc"), Cell(2, 0, "<b>"), Cell(2, 1, "2*3")], 2)
    assert table_markdown(t).split("\n") == ["| A | x\\|y / b<br>c |", "| --- | --- |", "| \\<b> | 2\\*3 |"]


def test_outline_points_at_the_right_lines(pdf):
    d = parse(pdf)
    md = d.to_markdown()
    o = to_outline(d, md)
    assert "- 1.1 Risks" in o
    import re
    a, b = map(int, re.search(r"Risks.*lines (\d+)-(\d+), page 2", o).groups())
    part = "\n".join(md.split("\n")[a - 1:b])
    assert part.startswith("## 1.1 Risks") and "# 2 Treatments" not in part
    with pytest.raises(ValueError):
        to_outline(d, "# other")


def rendered(text, kind=Paragraph, **more):
    """HTML that a Markdown viewer makes of a document with this text."""
    root = Section("", 0, 1, blocks=[kind(1, (), text, **more)])
    return MarkdownIt("commonmark", {"html": True}).render(Document(root, None, 1).to_markdown())


@pytest.mark.parametrize("text", [
    ">65 years of age", "> 65 years", "# of doses taken", "- 5 degrees", "+ 5 degrees", "12. of them", "[1]: https://example.org",
    r"\<img src=x onerror=alert(1)>", "<b>bold</b>", "``` all of the rest", "~~~ all of the rest", "a `b` c", "&lt; 5", "---", "2 * 3 * 4", r"C:\*.txt",
    "[text](javascript:alert(1))", "_a_ b_c"])
@pytest.mark.parametrize("kind", [Paragraph, ListItem])
def test_text_reads_the_same_when_rendered(text, kind):
    shown = rendered(text, kind)
    assert not re.search(r"<(img|b|h1|blockquote|code|pre|hr|em|ol|a)\b", shown)
    assert html.unescape(re.sub(r"</?(p|ul|li)>", "", shown)).strip() == text


def test_number_sign_at_the_end_of_a_heading_stays():
    root = Section("", 0, 1)
    root.children = [Section("Class C #", 1, 1, parent=root)]
    assert "<h1>Class C #</h1>" in MarkdownIt("commonmark").render(Document(root, None, 1).to_markdown())


def test_table_of_header_rows_only_keeps_its_rows():
    t = Table(1, (), 3, 2, [Cell(r, c, str(5 * (r > 0) + c)) for r in range(3) for c in range(2)], header_rows=3)
    assert table_markdown(t).count("\n") == 3


def test_outline_of_many_headings_is_quick():
    root = Section("", 0, 1)
    root.children = [Section(f"Heading {n}", 1, 1, parent=root) for n in range(30000)]
    started = time.perf_counter()
    to_outline(Document(root, None, 1))
    assert time.perf_counter() - started < 5
