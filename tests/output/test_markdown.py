"""Markdown and the outline."""

import pytest
from pdfkit import PDF, md

from document_parser import parse, to_outline
from document_parser.model import Cell, Table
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
