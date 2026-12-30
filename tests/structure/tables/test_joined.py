"""Tables that go on over the page."""
from pdfkit import LOREM, PDF

from document_parser import parse


def one(d, **kw):
    ts = parse(d.build(), **kw).tables
    assert len(ts) == 1, [t.grid for t in ts]
    return ts[0]


def test_table_continues_on_next_page_with_repeated_header():
    xs = [72, 200, 300, 450]
    rows = [[f"Subject {n}", str(n), "Done"] for n in range(1, 61)]
    head = ["Name", "Number", "Status"]
    d = PDF()
    for p in range(2):
        part = [head] + rows[p * 30:p * 30 + 30]
        d.page().text(72, 30, "Protocol ABC-123", 8).text(500, 770, f"Page {p + 1}", 8)
        d.grid(xs, [80 + 21 * k for k in range(len(part) + 1)], part)
    t = one(d)
    assert t.pages == [1, 2] and t.grid == [head] + rows


def test_two_different_tables_stay_apart():
    d = PDF().page().grid([72, 200, 300], [100, 120, 140], [["a", "b"], ["c", "d"]])
    d.para(72, 180, LOREM).grid([72, 150, 400], [260, 280, 300], [["e", "f"], ["g", "h"]])
    assert [t.grid for t in parse(d.build()).tables] == [[["a", "b"], ["c", "d"]], [["e", "f"], ["g", "h"]]]


def test_rows_that_differ_only_in_a_sign_survive_stitching():
    xs = [72, 200, 400]
    d = PDF().page().grid(xs, [600, 620, 640, 660], [["Lab", "Rule"], ["ANC", "> 1000"], ["Hb", "9"]])
    d.page().grid(xs, [60, 80, 100, 120], [["Lab", "Rule"], ["ANC", "< 1000"], ["ALT", "5"]])
    t, = parse(d.build()).tables
    assert t.grid == [["Lab", "Rule"], ["ANC", "> 1000"], ["Hb", "9"], ["ANC", "< 1000"], ["ALT", "5"]] and t.header_rows == 1


def two_pages(rows, more, xs=(72, 250, 400), more_xs=None):
    d = PDF().page()
    d.grid(list(xs), [700 - 20 * len(rows) + 20 * k for k in range(len(rows) + 1)], rows)
    d.page().grid(list(more_xs or xs), [72 + 20 * k for k in range(len(more) + 1)], more)
    return parse(d.build()).tables


def test_data_that_repeats_below_the_header_is_kept():
    rows = [["Visit", "Dose"], ["Baseline", "0"], ["Day 1", "5"]]
    t, = two_pages(rows, [["Visit", "Dose"], ["Baseline", "0"], ["Day 1", "9"]])
    assert t.grid == rows + [["Baseline", "0"], ["Day 1", "9"]] and t.header_rows == 1


def test_tail_of_a_row_cut_below_a_merged_cell():
    from document_parser.model import Cell, Table
    from document_parser.structure.tables import join

    def table(cells, n_rows):
        t = Table(1, (0, 0, 300, 100), n_rows, 3, [Cell(*c) for c in cells])
        t.xs, t.method, t.pages = [0, 100, 200, 300], "aligned", [1]
        return t
    a = table([(0, 0, "Group"), (0, 1, "Dose"), (0, 2, "Unit"), (1, 0, "D"), (1, 1, "text over two", 1, 2)], 2)
    b = table([(0, 0, "Group"), (0, 1, "Dose"), (0, 2, "Unit columns"), (1, 0, "E"), (1, 1, "1"), (1, 2, "mg")], 2)
    join(a, b)
    assert a.grid[1] == ["D", "text over two columns", "text over two columns"] and a.grid[2] == ["E", "1", "mg"]
