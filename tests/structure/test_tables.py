"""Tables."""
from document_parser import parse
from document_parser.model import Cell, Table
from document_parser.output.markdown import table_markdown
from pdfkit import LOREM, PDF

ROWS = [["Visit", "Day", "Procedure"], ["Screening", "-28", "Consent"], ["Baseline", "1", "Randomise"], ["Follow-up", "30", "Phone call"]]


def one(d, **kw):
    ts = parse(d.build(), **kw).tables
    assert len(ts) == 1, [t.grid for t in ts]
    return ts[0]


def test_ruled_table():
    d = PDF().page().para(72, 60, LOREM).grid([72, 200, 300, 450], [120, 140, 160, 180, 200], ROWS).para(72, 240, LOREM)
    t = one(d)
    assert t.grid == ROWS and t.method == "ruled" and t.header_rows == 1 and not t.has_spans
    md = parse(d.build()).to_markdown()
    assert "| Screening | -28 | Consent |" in md and md.index("Participants") < md.index("| Visit")


def test_borders_drawn_as_thin_filled_boxes():
    d = PDF().page()
    for x in (72, 200, 300, 450):
        d.rect(x, 120, x + .6, 200)
    for y in (120, 140, 160, 180, 200):
        d.rect(72, y, 450, y + .6)
    for i, r in enumerate(ROWS):
        for x, c in zip((76, 204, 304), r):
            d.text(x, 133 + 20 * i, c, 10)
    assert one(d).grid == ROWS


def test_merged_cells():
    d = PDF().page()
    for y in (100, 140, 160, 180):
        d.line(72, y, 400, y)
    d.line(180, 120, 400, 120)
    for x in (72, 180, 400):
        d.line(x, 100, x, 180)
    d.line(290, 120, 290, 180)
    d.text(76, 113, "Outcome", 10).text(184, 113, "Dose group", 10).text(184, 133, "10 mg", 10).text(294, 133, "20 mg", 10)
    for y, r in ((153, ("Pain", "4", "5")), (173, ("Sleep", "6", "7"))):
        for x, c in zip((76, 184, 294), r):
            d.text(x, y, c, 10)
    t = one(d)
    assert t.has_spans
    c = {c.text: c for c in t.cells}
    assert (c["Outcome"].rowspan, c["Outcome"].colspan) == (2, 1) and (c["Dose group"].rowspan, c["Dose group"].colspan) == (1, 2)
    assert t.grid[1] == ["Outcome", "10 mg", "20 mg"]
    doc = parse(d.build())
    assert 'colspan="2"' in doc.to_markdown() and "<table>" not in doc.to_markdown(tables="pipe")
    assert "<table>" in doc.to_markdown(tables="html")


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


def test_journal_table_with_horizontal_rules_only():
    d = PDF().page().para(72, 60, LOREM)
    rows = [["Arm", "Mean", "SD", "N"], ["Placebo", "4.1", "1.2", "50"], ["Low", "3.7", "1.1", "49"], ["High", "2.2", "0.9", "51"]]
    for y in (120, 140, 205):
        d.line(72, y, 430, y)
    for i, r in enumerate(rows):
        for x, c in zip((74, 200, 280, 360), r):
            d.text(x, 134 + 20 * i, c, 10)
    assert one(d).grid == rows


def test_columns_told_by_gaps_in_row_borders():
    d, ys = PDF().page(), [100, 120, 150, 180, 210, 230]
    for y in ys:
        d.line(72, y, 200, y).line(200.5, y, 500, y)
    d.text(76, 113, "Item", 10).text(204, 113, "Details", 10)
    cells = [("Dose for", "Period 1", "40 units per kg, rounded up to", "the next vial"), ("Dose for", "Period 2", "60 units per kg, rounded up to", "the next vial"),
             ("Route", "", "Under the skin, by the participant", "or by a carer"), ("Form", "", "Powder", "")]
    for y, (a, b, c, e) in zip(ys[1:], cells):
        for x, dy, s in ((76, 13, a), (76, 25, b), (204, 13, c), (204, 25, e)):
            if s:
                d.text(x, y + (dy if y != 210 else 13), s, 10)
    t = one(d)
    assert t.grid[1] == ["Dose for Period 1", "40 units per kg, rounded up to the next vial"]
    assert t.grid[3][0] == "Route" and t.n_rows == 5


def test_aligned_table_without_any_rules():
    d = PDF().page().para(72, 60, LOREM)
    rows = [["Country", "Sites", "Enrolled", "Screened"], ["France", "12", "110", "150"], ["Japan", "8", "75", "91"], ["Brazil", "5", "60", "77"], ["Kenya", "3", "44", "52"]]
    for i, r in enumerate(rows):
        for x, c in zip((72, 220, 320, 420), r):
            d.text(x, 150 + 15 * i, c, 10)
    assert one(d).grid == rows


def test_rotated_column_heads():
    d = PDF().page()
    d.grid([72, 200, 230, 260], [100, 180, 200, 220], [[], ["Vital signs", "X", ""], ["Blood draw", "", "X"]])
    d.text(76, 170, "Procedure", 10).text(219, 175, "Screening", 10, angle=90).text(249, 175, "Month 1", 10, angle=90)
    assert one(d).grid[0] == ["Procedure", "Screening", "Month 1"]


def test_sideways_page():
    d = PDF().page()
    for k in range(12):
        d.text(200 + 14 * k, 700, "A note below the table that runs along the long side of the page", 10, angle=90)
    for x in (100, 120, 140, 160):
        d.line(x, 100, x, 500)
    for y in (100, 250, 400, 500):
        d.line(100, y, 160, y)
    for i, r in enumerate([["Visit", "Day", "Test"], ["One", "1", "Blood"], ["Two", "8", "Urine"]]):
        for y, c in zip((496, 396, 246), r):
            d.text(113 + 20 * i, y, c, 10, angle=90)
    assert one(d).grid == [["Visit", "Day", "Test"], ["One", "1", "Blood"], ["Two", "8", "Urine"]]


def test_nested_table_is_kept_as_text():
    d = PDF().page().grid([60, 200, 540], [100, 120, 240, 260], [["Topic", "Rule"], ["Dose", ""], ["End", "None"]])
    d.grid([220, 320, 420], [140, 160, 180, 200], [["Weight", "Units"], ["40 kg", "10"], ["80 kg", "20"]])
    t = one(d)
    assert "Weight" in t.grid[1][1] and "80 kg" in t.grid[1][1] and t.n_rows == 3


def test_caption_and_boxed_paragraph():
    d = PDF().page().text(72, 90, "Table 1: Visits", 11, "b").grid([72, 200, 300, 450], [100, 120, 140, 160, 180], ROWS)
    d.line(72, 300, 540, 300).line(72, 360, 540, 360).line(72, 300, 72, 360).line(540, 300, 540, 360).para(80, 320, LOREM)
    t = one(d)
    assert t.caption == "Table 1: Visits"
    assert "Participants will be assessed" in parse(d.build()).to_markdown()


def test_tall_empty_panel_is_not_a_table():
    d = PDF().page()
    d.rect(450, 60, 611, 740, (.95, .95, .95)).line(60, 60, 450, 60).para(72, 90, LOREM)
    r = parse(d.build())
    assert not r.tables and "Participants" in r.to_markdown()


def test_pipe_rendering_escapes_and_folds_headers():
    t = Table(1, (), 3, 2, [Cell(0, 0, "A"), Cell(0, 1, "x|y"), Cell(1, 0, "A"), Cell(1, 1, "b\nc"), Cell(2, 0, "<b>"), Cell(2, 1, "2*3")], 2)
    assert table_markdown(t).split("\n") == ["| A | x\\|y / b<br>c |", "| --- | --- |", "| \\<b> | 2\\*3 |"]


def test_redaction_bars_do_not_draw_a_table():
    d = PDF().page().para(72, 80, LOREM).rect(72, 78 + 60, 300, 78 + 74).rect(120, 78 + 74, 300, 78 + 88).rect(200, 152, 300, 180)
    d.para(72, 200, LOREM)
    assert parse(d.build()).tables == []


def test_shading_painted_line_by_line_is_one_cell():
    grey = (.8, .9, 1)
    d = PDF().page().para(72, 80, LOREM)
    for k in range(3):
        d.rect(72, 200 + 14 * k, 250, 214 + 14 * k, grey)
    d.rect(250, 200, 350, 242, grey).rect(350, 200, 450, 242, grey)
    d.line(72, 200, 450, 200).line(72, 242, 450, 242).line(72, 270, 450, 270)
    for x in (72, 250, 350, 450):
        d.line(x, 200, x, 270)
    d.para(76, 211, ["Blood glucose and", "blood pressure", "(group 1)"], 9, lead=14 / 9).text(300, 225, "x", 9).text(400, 225, "x", 9)
    d.text(76, 260, "Weight", 9).text(300, 260, "x", 9)
    t, = parse(d.build()).tables
    assert t.grid == [["Blood glucose and blood pressure (group 1)", "x", "x"], ["Weight", "x", ""]]


def test_bulleted_list_in_a_box_is_a_list():
    d = PDF().page().para(72, 80, LOREM).line(72, 180, 500, 180).line(72, 250, 500, 250)
    for k, t in enumerate(["Removed one arm", "Clarified the text", "Updated references", "Fixed some errors"]):
        d.text(76, 196 + 15 * k, "!").text(100, 196 + 15 * k, t)
    r = parse(d.build())
    assert r.tables == [] and "- Clarified the text" in r.to_markdown()


def test_rows_that_differ_only_in_a_sign_survive_stitching():
    xs = [72, 200, 400]
    d = PDF().page().grid(xs, [600, 620, 640, 660], [["Lab", "Rule"], ["ANC", "> 1000"], ["Hb", "9"]])
    d.page().grid(xs, [60, 80, 100, 120], [["Lab", "Rule"], ["ANC", "< 1000"], ["ALT", "5"]])
    t, = parse(d.build()).tables
    assert t.grid == [["Lab", "Rule"], ["ANC", "> 1000"], ["Hb", "9"], ["ANC", "< 1000"], ["ALT", "5"]] and t.header_rows == 1
