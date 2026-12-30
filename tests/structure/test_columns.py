"""Columns of a page and the order they are read in."""
from pdfkit import LOREM, PDF, md

from document_parser import parse


def test_two_columns_are_read_one_after_the_other():
    d = PDF().page()
    left = [f"left line {n} has enough words to fill its own column" for n in range(30)]
    right = [f"right line {n} has other words that fill this side" for n in range(30)]
    d.para(60, 80, left, 10).para(330, 80, right, 10)
    t = md(d)
    assert t.index("left line 29") < t.index("right line 0")
    assert not parse(d.build()).tables


LEFT = [f"left line {n} has enough words to fill its own column" for n in range(24)]


RIGHT = [f"right line {n} has other words that fill this side" for n in range(24)]


def test_columns_below_a_full_width_abstract():
    d = PDF().page().text(150, 60, "A Paper About Something", 17, "b")
    wide = [f"abstract line {n} runs across the whole width of the page and so over the gap between the two columns below" for n in range(22)]
    d.para(60, 90, wide, 10).para(60, 380, LEFT, 10).para(330, 387, RIGHT, 10)
    t = md(d)
    assert t.index("abstract line 21") < t.index("left line 0") < t.index("left line 23") < t.index("right line 0")


def test_borderless_table_is_not_taken_for_columns():
    rows = [[f"Item number {n}", f"value of {n} units", f"{n} days"] for n in range(14)]
    d = PDF().page().para(72, 60, LOREM)
    for k, r in enumerate(rows):
        for x, c in zip((72, 250, 430), r):
            d.text(x, 160 + 16 * k, c, 10)
    assert parse(d.build()).tables[0].n_cols == 3
