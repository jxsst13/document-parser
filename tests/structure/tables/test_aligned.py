"""Tables with a few rules, or none."""
from pdfkit import LOREM, PDF, md

from document_parser import parse


def one(d, **kw):
    ts = parse(d.build(), **kw).tables
    assert len(ts) == 1, [t.grid for t in ts]
    return ts[0]


def test_journal_table_with_horizontal_rules_only():
    d = PDF().page().para(72, 60, LOREM)
    rows = [["Arm", "Mean", "SD", "N"], ["Placebo", "4.1", "1.2", "50"], ["Low", "3.7", "1.1", "49"], ["High", "2.2", "0.9", "51"]]
    for y in (120, 140, 205):
        d.line(72, y, 430, y)
    for i, r in enumerate(rows):
        for x, c in zip((74, 200, 280, 360), r):
            d.text(x, 134 + 20 * i, c, 10)
    assert one(d).grid == rows


def test_two_tables_with_rules_and_a_shaded_row():
    d = PDF().page()
    for k in (0, 1):
        y = 80 + 200 * k
        d.text(72, y - 8, f"Table {k + 1}: Results of run {k + 1}", 10)
        for yy in (0, 20, 104):
            d.hline(72, 540, y + yy) if hasattr(d, "hline") else d.rect(72, y + yy, 540, y + yy + .6)
        d.rect(72, y + 84, 540, y + 103, (.85, .85, .85))
        for r, row in enumerate([["Method", "Score", "Error"], ["Alpha", f"{k}1.5", "0.1"], ["Beta", f"{k}2.5", "0.2"], ["Gamma", f"{k}3.5", "0.3"], ["Ours", f"{k}9.5", "0.4"]]):
            for x, c in zip((80, 250, 420), row):
                d.text(x, y + 14 + 20 * r, c, 10)
    ts = parse(d.build()).tables
    assert [len(t.grid) for t in ts] == [5, 5] and ts[1].grid[-1][0] == "Ours" and md(d).count("02.5") == 1


def test_table_without_a_rule_at_its_foot_ends_at_the_next_caption():
    d = PDF().page()
    for k, y in enumerate((80, 200)):
        d.text(72, y - 8, f"Table {k + 1}: Results of run {k + 1}", 10)
        for yy in (0, 20) if k == 0 else (0, 20, 84):
            d.rect(72, y + yy, 540, y + yy + .6)
        for r, row in enumerate([["Method", "Score", "Error"], ["Alpha", f"{k}1.5", "0.1"], ["Beta", f"{k}2.5", "0.2"], ["Gamma", f"{k}3.5", "0.3"]]):
            for x, c in zip((80, 250, 420), row):
                d.text(x, y + 14 + 20 * r, c, 10)
    ts = parse(d.build()).tables
    assert [[r[0] for r in t.grid] for t in ts] == [["Method", "Alpha", "Beta", "Gamma"]] * 2


def test_aligned_table_without_any_rules():
    d = PDF().page().para(72, 60, LOREM)
    rows = [["Country", "Sites", "Enrolled", "Screened"], ["France", "12", "110", "150"], ["Japan", "8", "75", "91"], ["Brazil", "5", "60", "77"], ["Kenya", "3", "44", "52"]]
    for i, r in enumerate(rows):
        for x, c in zip((72, 220, 320, 420), r):
            d.text(x, 150 + 15 * i, c, 10)
    assert one(d).grid == rows


def test_table_without_rules_whose_numbers_are_set_to_the_right():
    d = PDF().page().para(72, 60, LOREM)
    rows = [("Group", "N", "%", "N", "%"), ("Age group",), ("Under 40", "10,071", "20.1", "71", "17.3"), ("40 to 64", "9,986", "9.9", "8", "2.0"), ("65 and over", "617", "1.2", "215", "52.8"),
            ("Smoking",), ("Never", "41,575", "83.0", "323", "78.6"), ("Once", "4,483", "9.0", "58", "14.1"), ("Often", "661", "1.3", "5", "1.2")]
    for k, r in enumerate(rows):
        for x, c in zip((90 + 8 * (k > 1 and len(r) > 1), 280, 350, 420, 500), r):
            d.text(x - (len(c) * 5 if x > 200 else 0), 200 + 14 * k, c, 10)
    t, = parse(d.para(72, 360, LOREM).build()).tables
    assert [tuple(c for c in r if c) for r in t.grid] == rows and t.n_cols == 5


def test_column_heads_between_a_longer_line_and_the_rules():
    d = PDF().page().text(66, 95, "Table 2. Checks made at each visit").line(60, 102, 534, 102)
    for x, head in zip((72, 280, 430), ("Check", "4 h", "24 h")):
        d.text(x, 116, head, 10, "b")
    for k, name in enumerate(("Weight", "Height", "Blood pressure", "Pulse")):
        d.line(68, 120 + 14 * k, 530, 120 + 14 * k).text(72, 130 + 14 * k, name, 10).text(280 + 150 * (k % 2), 130 + 14 * k, "x", 10)
    d.line(68, 176, 530, 176)
    t, = parse(d.build()).tables
    assert t.grid[0] == ["Check", "4 h", "24 h"] and t.header_rows == 1 and t.grid[2] == ["Height", "", "x"]
