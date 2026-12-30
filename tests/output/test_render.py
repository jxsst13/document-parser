"""Markdown details."""

from pdfkit import PDF, md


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
