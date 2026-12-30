"""Pictures and drawings."""

from pdfkit import LOREM, PDF

from document_parser import parse


def test_figures_ignore_reference_extract(tmp_path):
    d = PDF().page().para(72, 60, LOREM).image(150, 150, 300, 200).text(150, 370, "Figure 1. Study scheme", 10, "b").para(72, 420, LOREM)
    b = d.build()
    assert not parse(b, images="ignore").figures
    f, = parse(b).figures
    assert f.caption == "Figure 1. Study scheme" and f.path is None
    f, = parse(b, images="extract", image_dir=str(tmp_path / "im"), image_dpi=72).figures
    assert open(f.path, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
    assert "Figure 1. Study scheme" in parse(b, images="ignore").to_markdown()


def test_vector_drawing_is_a_figure():
    d = PDF().page().para(72, 60, LOREM)
    for k in range(8):
        d.curve(150 + 10 * k, 200, 400 - 10 * k, 330)
    d.text(200, 260, "axis label", 8).text(150, 360, "Figure 2: Response over time", 10).para(72, 420, LOREM)
    f, = parse(d.build()).figures
    assert f.caption.startswith("Figure 2") and "axis label" in f.text


def test_large_picture_is_rendered_within_bounds(tmp_path):
    from document_parser.readers.pdf_figures import MAX_PIXELS
    d = PDF(14400, 14400).page().text(100, 100, "x", 50).image(100, 1000, 10000, 9000)
    f, = parse(d.build(), images="extract", image_dir=str(tmp_path)).figures
    import struct
    w, h = struct.unpack(">II", open(f.path, "rb").read(24)[16:])
    assert w * h <= 1.01 * MAX_PIXELS
