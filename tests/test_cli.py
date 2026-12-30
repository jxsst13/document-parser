"""The document-parser command."""

import pytest
import yaml
from docxkit import docx, p
from pdfkit import LOREM, PDF

from document_parser.cli import main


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


def test_cli_goes_on_after_a_file_it_cannot_write(tmp_path, capsys, pdf):
    for name in "ab":
        (tmp_path / f"{name}.pdf").write_bytes(pdf)
    (tmp_path / "out" / "a.md").mkdir(parents=True)          # in the way of the result
    assert main([str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf"), "-o", str(tmp_path / "out")]) == 1
    assert (tmp_path / "out" / "b.md").is_file() and "a.pdf" in capsys.readouterr().err
