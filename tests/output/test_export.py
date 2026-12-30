"""JSON, YAML, chunks and outline."""
import json

import pytest
import yaml
from document_parser import from_dict, parse, to_chunks, to_json, to_jsonl, to_outline, to_yaml
from pdfkit import LOREM, PDF


def test_json_and_yaml_say_the_same(pdf):
    d = parse(pdf)
    assert json.loads(to_json(d)) == yaml.safe_load(to_yaml(d)) == d.to_dict()


def test_dict_round_trip(pdf):
    d = parse(pdf)
    e = from_dict(json.loads(to_json(d)))
    assert e.to_dict() == d.to_dict() and e.to_markdown() == d.to_markdown()
    assert e.find("risks").path == ["1 Purpose", "1.1 Risks: known & unknown"]


@pytest.mark.parametrize("s", ["", " lead", "yes", "0123", "a: b", "- x", "#c", "'q'", 'say "hi"', "multi\nline", "tab\t", "\x01", "é≥", "1e3", "~", "x #y", "\u2028", "[a]", "null", "12:30", "2020-01-01"])
def test_yaml_strings(s):
    from document_parser.output.export import _yaml
    out = []
    _yaml({"k": s, "l": [s, {"m": s}]}, 0, out, "")
    assert yaml.safe_load("".join(x if x.endswith("\n") else x + "\n" for x in out)) == {"k": s, "l": [s, {"m": s}]}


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
    from document_parser.output.export import _split
    parts = _split("One sentence here. " * 50, 100)
    assert all(len(x) <= 100 and x.endswith(".") for x in parts) and len(_split("x" * 950, 100)) == 10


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


def test_heading_without_text_is_in_the_chunks():
    d = PDF().page()
    for k, (t, s) in enumerate([("5 Eligibility", 14), ("5.1 Age of at least 18 years", 11), ("5.2 Platelets above 100000 per mL", 11)]):
        d.text(72, 80 + 60 * k, t, s, "b")
    d.para(72, 300, LOREM)
    assert any("Age of at least 18" in c["text"] for c in to_chunks(parse(d.build())))
