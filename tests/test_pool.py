"""parse_many(): isolation, limits, and the same result as parse()."""
import os

import pytest
from pdfkit import LOREM, PDF, report

from document_parser import ParseError, parse, parse_many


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
