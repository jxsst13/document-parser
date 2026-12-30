"""Pieces for search."""
import json

import pytest
from pdfkit import LOREM, PDF

from document_parser import parse, to_chunks, to_jsonl
from document_parser.model import Cell, Document, Section, Table


def test_chunks_follow_sections_and_respect_size(pdf):
    d = parse(pdf)
    cs = to_chunks(d, 500)
    assert all(len(c["text"]) <= 620 for c in cs)
    assert next(c for c in cs if "Risks" in c["title"])["path"] == ["1 Purpose", "1.1 Risks: known & unknown"]
    tabs = [c for c in cs if c["types"] == ["table"]]
    assert len(tabs) > 1 and all("| Name | Value |" in c["text"] for c in tabs)
    joined = " ".join(c["text"] for c in tabs)
    assert all(f"yes: {n} " in joined for n in range(30))
    assert [json.loads(l)["id"] for l in to_jsonl(d, 500).splitlines()] == list(range(len(cs)))


def test_long_paragraphs_are_split_between_sentences():
    from document_parser.output.chunks import split_text
    parts = split_text("One sentence here. " * 50, 100)
    assert all(len(x) <= 100 and x.endswith(".") for x in parts) and len(split_text("x" * 950, 100)) == 10


def test_heading_without_text_is_in_the_chunks():
    d = PDF().page()
    for k, (t, s) in enumerate([("5 Eligibility", 14), ("5.1 Age of at least 18 years", 11), ("5.2 Platelets above 100000 per mL", 11)]):
        d.text(72, 80 + 60 * k, t, s, "b")
    d.para(72, 300, LOREM)
    assert any("Age of at least 18" in c["text"] for c in to_chunks(parse(d.build())))


def test_merged_cell_is_not_multiplied_without_limit():
    n = 3000
    cells = [Cell(0, 0, "word " * 100_000, n, 1)] + [Cell(k, 1, str(k)) for k in range(n)]
    doc = Document(Section("", 0, 1, blocks=[Table(1, (), n, 2, cells)]), None, 1)
    assert sum(len(c["text"]) for c in to_chunks(doc)) < 5_000_000
    assert len(doc.to_markdown(tables="pipe")) < 5_000_000


def test_size_must_make_sense(pdf):
    with pytest.raises(ValueError):
        to_chunks(parse(pdf), 0)
