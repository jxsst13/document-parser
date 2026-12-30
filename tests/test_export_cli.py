import json

import pytest
import yaml
from document_parser import ParseError, from_dict, parse, parse_many, to_chunks, to_json, to_jsonl, to_outline, to_yaml
from document_parser.cli import main
from docxkit import docx, p
from pdfkit import LOREM, PDF, report

SECTIONS = [(1, "1", "Purpose"), (2, "1.1", "Risks: known & unknown"), (1, "2", "Treatments")]


@pytest.fixture
def pdf():
    d = report(SECTIONS)
    rows = [["Name", "Value"]] + [[f"yes: {n}", "#5" if n % 2 else "null"] for n in range(30)]
    d.page().grid([72, 250, 450], [80 + 20 * k for k in range(32)], rows)
    return d.build()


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


def test_cli_batch(tmp_path, capsys, pdf):
    (tmp_path / "a").mkdir()
    one, two, word, bad = tmp_path / "x.pdf", tmp_path / "a" / "x.pdf", tmp_path / "w.docx", tmp_path / "bad.pdf"
    one.write_bytes(pdf); two.write_bytes(pdf); word.write_bytes(docx(p("Hi", "H1"))); bad.write_bytes(b"%PDF-1.7 nope")
    out = tmp_path / "out"
    assert main([str(one), str(two), str(word), str(bad), "-o", str(out), "-f", "md,json,yaml,jsonl,outline", "-j", "2"]) == 1
    names = {f.name for f in out.iterdir()}
    assert {"x.md", "x_2.md", "x.json", "x.yaml", "x.chunks.jsonl", "x.outline.md", "w.md"} <= names and "bad.md" not in names
    assert "bad.pdf: error" in capsys.readouterr().err
    # convert the saved JSON without the PDF
    assert main([str(out / "x.json"), "-f", "yaml"]) == 0
    assert yaml.safe_load(capsys.readouterr().out)["sections"][0]["title"] == "1 Purpose"


def test_cli_single_file_and_images(tmp_path, capsys):
    f = tmp_path / "f.pdf"
    f.write_bytes(PDF().page().para(72, 60, LOREM).image(150, 150, 300, 200).build())
    assert main([str(f)]) == 0 and "Participants" in capsys.readouterr().out
    assert main([str(f), "-o", str(tmp_path / "o"), "--images", "extract", "--page-markers"]) == 0
    assert (tmp_path / "o" / "f_images" / "page0001_1.png").exists()
    assert main([str(tmp_path / "missing.pdf")]) == 1


def test_cli_rejects_bad_arguments(tmp_path, capsys):
    j = tmp_path / "j.json"
    j.write_text("[1, 2]")
    assert main([str(j)]) == 1
    for a in (["a.pdf", "-f", "xml"], ["a.pdf", "b.pdf"], ["a.pdf", "--chunk-chars", "5"], ["a.pdf", "-j", "0"]):
        with pytest.raises(SystemExit):
            main(a)


def test_parse_many_isolates_failures(tmp_path, pdf):
    good = tmp_path / "g.pdf"
    good.write_bytes(pdf)
    got = dict(parse_many([good, b"%PDF-1.4 junk", b"nothing"], workers=2))
    assert got[good].to_markdown() == parse(pdf).to_markdown()
    assert isinstance(got[b"nothing"], ParseError) and isinstance(got[b"%PDF-1.4 junk"], ParseError)


def test_parse_many_keeps_superscripts():
    b = PDF().page().text(72, 100, "The dose was raised in the second period", 11).text(272, 95, "12", 7).text(282, 100, "as planned.", 11).build()
    (_, d), = parse_many([b])
    assert "<sup>12</sup>" in d.to_markdown()


def test_parse_many_stops_slow_and_greedy_documents(pdf):
    (_, r), = parse_many([pdf], timeout=0.001)
    assert isinstance(r, ParseError) and "stopped after" in str(r)
    with pytest.raises(ValueError):
        list(parse_many([pdf], workers=0))
    it = parse_many([pdf] * 4, workers=2)
    next(it)
    it.close()                                   # leaves no process behind
    import multiprocessing
    assert not multiprocessing.active_children()


def test_threads_do_not_crash(pdf):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as ex:
        assert len({d.to_markdown() for d in ex.map(parse, [pdf] * 8)}) == 1
