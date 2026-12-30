"""Which lines are headings, and their levels."""
from pdfkit import LOREM, PDF, report

from document_parser import parse
from document_parser.structure.headings import _best_sequence

SECTIONS = [(1, "1", "Introduction"), (2, "1.1", "Background"), (3, "1.1.1", "Disease burden"), (3, "1.1.2", "Current care"),
            (2, "1.2", "Rationale"), (1, "2", "Objectives"), (2, "2.1", "Primary objective"), (2, "2.2", "Secondary objectives"),
            (1, "3", "Study design"), (2, "3.1", "Overview"), (3, "3.1.1", "Screening period"), (3, "3.1.2", "Treatment period"),
            (2, "3.2", "Dose rationale"), (1, "4", "Population"), (2, "4.1", "Inclusion criteria"), (2, "4.2", "Exclusion criteria"),
            (1, "5", "Statistics"), (2, "5.1", "Sample size")]


SAME = {1: (12, "b"), 2: (12, "b"), 3: (12, "b")}


def got(d, numbers=True):
    return [(s.level, s.title) for s in d.walk()]


def want(numbers=True):
    return [(lv, f"{n} {t}" if numbers else t) for lv, n, t in SECTIONS]


def test_numbers_give_levels_even_when_every_heading_looks_the_same():
    assert got(parse(report(SECTIONS, styles=SAME).build())) == want()


def test_without_numbers_type_size_gives_levels():
    assert got(parse(report(SECTIONS, numbers=False).build())) == want(False)


def uneven(*wrong):
    """A contents page that indents these titles one step too far."""
    return [72 + 18 * (lv - 1 + (t in wrong)) for lv, _, t in SECTIONS]


def test_clear_type_corrects_an_uneven_contents_page():
    wrong = uneven("Rationale", "Dose rationale", "Sample size")
    assert got(parse(report(SECTIONS, contents=wrong, numbers=False).build())) == want(False)


def test_contents_page_stands_where_one_style_serves_two_levels():
    wrong = uneven("Rationale", "Dose rationale", "Sample size")
    two_levels = {1: (16, "b"), 2: (12, "b"), 3: (12, "b")}
    levels = dict((t, lv) for lv, t in got(parse(report(SECTIONS, contents=wrong, numbers=False, styles=two_levels).build())))
    assert (levels["Overview"], levels["Screening period"], levels["Rationale"]) == (2, 3, 3)


def test_a_single_exception_on_the_contents_page_stands():
    levels = dict((t, lv) for lv, t in got(parse(report(SECTIONS, contents=uneven("Dose rationale"), numbers=False).build())))
    assert levels["Dose rationale"] == 3 and levels["Rationale"] == 2


def test_bookmarks_give_levels():
    r = report(SECTIONS, numbers=False, styles=SAME)
    for k, (lv, _, t) in enumerate(SECTIONS):
        r.bookmark(lv, t, k // 3 + 2)
    d = parse(r.build())
    assert got(d) == want(False)
    assert {s.source for s in d.walk()} == {"bookmark"}


def test_title_and_running_headers():
    d = parse(report(SECTIONS).build())
    assert d.title == "A Study of Something"
    md = d.to_markdown()
    assert "Confidential" not in md and "Page 2" not in md
    assert "Confidential" in parse(report(SECTIONS).build(), keep_headers=True).to_markdown()


def test_path_and_find():
    d = parse(report(SECTIONS).build())
    s = d.find("screening")
    assert s.path == ["3 Study design", "3.1 Overview", "3.1.1 Screening period"]
    assert s.page == 5 and d.find("nothing like this") is None
    assert d.outline().split("\n")[2] == "    1.1.1 Disease burden"


def test_numbered_attachment_does_not_renumber_the_document():
    main = [(lv, n, t) for lv, n, t in SECTIONS]
    r = report(main, numbers=False)
    p = r.page()
    p.text(72, 60, "Attachment", 16, "b").para(72, 85, LOREM)
    for k, t in enumerate(("1 Purpose", "2 Definitions", "3 Reporting")):
        p.text(72, 180 + 120 * k, t, 12, "b").para(72, 205 + 120 * k, LOREM)
    lv = {s.title: s.level for s in parse(r.build()).walk()}
    assert lv["Introduction"] == 1 and lv["Background"] == 2 and lv["Disease burden"] == 3
    assert lv["Attachment"] == 1 and lv["2 Definitions"] == 2


def test_list_items_and_values_are_not_headings():
    r = report(SECTIONS)
    r.page().para(72, 90, ["1. Take the capsule with water.", "2. Wait for ten minutes.", "3. Record the time."], lead=2)
    r.text(72, 250, "0.23 Fraction of patients expected to leave the study early for any reason at all,")
    titles = " ".join(s.title for s in parse(r.build()).walk())
    assert "capsule" not in titles and "Fraction" not in titles


def test_number_chain_outvotes_a_wrong_early_number():
    items = [(0, ("23",), 1.6), (1, ("1",), 1.6), (2, ("1", "1"), 2), (3, ("2",), 1.6), (4, ("7", "5"), .8), (5, ("2", "1"), 2), (6, ("3",), 1.6)]
    assert _best_sequence(items) == {1, 2, 3, 5, 6}
    assert _best_sequence([]) == set()


def test_reference_list_set_small_closes_the_document_and_its_entries_are_not_headings():
    d = report(SECTIONS, numbers=False).page().text(72, 60, "References", 9.5, "b")
    d.para(72, 90, ["Fc, B. (2013). The validation of a scale for staff who leave."], 9.5, "b").para(72, 120, LOREM, 9.5)
    assert got(parse(d.build())) == want(False) + [(1, "References")]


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


def headings_in(names, style="b"):
    d, y = PDF(), 999
    for n, t in enumerate(names):
        if y > 600:
            d.page()
            y = 60
        d.text(72, y, t, 11, style if isinstance(style, str) else style(t)).para(72, y + 24, LOREM)
        y += 130
    return parse(d.build())


def test_main_sections_stand_above_headings_that_look_the_same():
    doc = headings_in(["Introduction", "Methods", "Study population", "Statistical analysis", "Results", "Main findings", "Discussion", "Funding", "References"])
    assert [(s.level, s.title) for s in doc.walk()] == [
        (1, "Introduction"), (1, "Methods"), (2, "Study population"), (2, "Statistical analysis"), (1, "Results"), (2, "Main findings"),
        (1, "Discussion"), (1, "Funding"), (1, "References")]


def test_same_looking_headings_stay_peers_without_the_main_sections():
    doc = headings_in(["Purpose", "Scope", "Methods", "Budget", "Staff", "Timeline"])
    assert {s.level for s in doc.walk()} == {1}


def test_plain_capitals_on_their_own_line_for_a_main_section():
    doc = headings_in(["INTRODUCTION", "METHODS", "RESULTS", "DISCUSSION:", "NOT A USUAL SECTION:"], lambda t: "r" if ":" in t else "b")
    assert [s.title for s in doc.walk()] == ["INTRODUCTION", "METHODS", "RESULTS", "DISCUSSION:"]
