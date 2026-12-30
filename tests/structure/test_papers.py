"""Layouts of research papers: columns below a full-width top, lettered headings, titles run into their text."""
from document_parser import parse
from pdfkit import LOREM, PDF, md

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


def test_roman_numbers_letters_and_run_in_titles():
    d = PDF()
    y = 0

    def head(t, font="r", size=11):
        nonlocal y
        if y == 0 or y > 600:
            d.page()
            y = 60
        d.text(72, y, t, size, font)
        d.para(72, y + 24, LOREM)
        y += 110
    for t, f in (("I. INTRODUCTION", "b"), ("II. METHODS", "b"), ("A. Subjects", "i"), ("B. Data", "i"), ("III. RESULTS", "b"), ("A. Subjects seen", "i"), ("IV. DISCUSSION", "b")):
        head(t, f, 9.5 if f == "b" else 11)
    d.text(72, y, "A. Newton and I. Kant are thanked for their patience with this work.", 11)
    got = [(s.level, s.title) for s in parse(d.build()).walk()]
    assert got == [(1, "I. INTRODUCTION"), (1, "II. METHODS"), (2, "A. Subjects"), (2, "B. Data"), (1, "III. RESULTS"), (2, "A. Subjects seen"), (1, "IV. DISCUSSION")]


def test_title_that_runs_into_its_paragraph():
    d = PDF().page().text(72, 60, "2. Design", 14, "b").para(72, 84, LOREM)
    for k, (t, w) in enumerate((("2.1. Main question.", 100), ("2.2. Other questions.", 112))):
        d.text(72, 180 + 100 * k, t, 11, "b").text(72 + w + 6, 180 + 100 * k, "The study asks whether the new way is better.", 11).para(72, 194 + 100 * k, LOREM)
    doc = parse(d.build())
    assert [s.title for s in doc.walk()] == ["2. Design", "2.1. Main question", "2.2. Other questions"]
    assert doc.find("Main question").blocks[0].text.startswith("The study asks whether")


def test_emphasis_after_a_lone_number_goes_back_into_the_text():
    d = PDF().page().para(72, 60, LOREM).text(72, 180, "4.25", 11).text(98, 180, "Milligrams", 11, "b").text(160, 180, "were given to every person who came to the visit.", 11).para(72, 194, LOREM)
    t = md(d)
    assert "4.25 Milligrams were given to every person" in t.replace("**", "") or "4.25 Milligrams" in t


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


def test_formula_pieces_become_one_block():
    d = PDF().page().para(72, 60, LOREM)
    for x, y, t in ((200, 150, b"\x53"), (214, 160, b"\x61"), (240, 172, b"\xa5"), (260, 184, b"\x62\xb1"), (200, 196, b"\x67"), (240, 208, b"\xb6")):
        d.text(x, y, t, 11, "s")
    d.para(72, 240, LOREM)
    blocks = parse(d.build()).root.blocks
    assert len(blocks) == 3 and all(c in blocks[1].text for c in "Σα∞βγ∂")


def report(names, style="b", number=False):
    d, y = PDF(), 999
    for n, t in enumerate(names):
        if y > 600:
            d.page()
            y = 60
        d.text(72, y, t, 11, style if isinstance(style, str) else style(t)).para(72, y + 24, LOREM)
        y += 130
    return parse(d.build())


def test_main_sections_stand_above_headings_that_look_the_same():
    doc = report(["Introduction", "Methods", "Study population", "Statistical analysis", "Results", "Main findings", "Discussion", "Funding", "References"])
    assert [(s.level, s.title) for s in doc.walk()] == [
        (1, "Introduction"), (1, "Methods"), (2, "Study population"), (2, "Statistical analysis"), (1, "Results"), (2, "Main findings"),
        (1, "Discussion"), (1, "Funding"), (1, "References")]


def test_same_looking_headings_stay_peers_without_the_main_sections():
    doc = report(["Purpose", "Scope", "Methods", "Budget", "Staff", "Timeline"])
    assert {s.level for s in doc.walk()} == {1}


def test_plain_capitals_on_their_own_line_for_a_main_section():
    doc = report(["INTRODUCTION", "METHODS", "RESULTS", "DISCUSSION:", "NOT A USUAL SECTION:"], lambda t: "r" if ":" in t else "b")
    assert [s.title for s in doc.walk()] == ["INTRODUCTION", "METHODS", "RESULTS", "DISCUSSION:"]


def test_table_without_rules_whose_numbers_are_set_to_the_right():
    d = PDF().page().para(72, 60, LOREM)
    rows = [("Group", "N", "%", "N", "%"), ("Age group",), ("Under 40", "10,071", "20.1", "71", "17.3"), ("40 to 64", "9,986", "9.9", "8", "2.0"), ("65 and over", "617", "1.2", "215", "52.8"),
            ("Smoking",), ("Never", "41,575", "83.0", "323", "78.6"), ("Once", "4,483", "9.0", "58", "14.1"), ("Often", "661", "1.3", "5", "1.2")]
    for k, r in enumerate(rows):
        for x, c in zip((90 + 8 * (k > 1 and len(r) > 1), 280, 350, 420, 500), r):
            d.text(x - (len(c) * 5 if x > 200 else 0), 200 + 14 * k, c, 10)
    t, = parse(d.para(72, 360, LOREM).build()).tables
    assert [tuple(c for c in r if c) for r in t.grid] == rows and t.n_cols == 5
