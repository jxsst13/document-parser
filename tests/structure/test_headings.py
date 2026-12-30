"""Headings, their levels, and contents pages."""
import pytest
from document_parser import parse
from document_parser.structure.headings import _best_sequence
from document_parser.structure.titles import NUMBER, number_depth
from pdfkit import LOREM, PDF, md, report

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


def test_without_numbers_contents_indentation_gives_levels():
    d = parse(report(SECTIONS, contents="indent", numbers=False, styles=SAME).build())
    assert got(d) == want(False)
    assert {s.source for s in d.walk()} == {"toc"}


def test_flat_contents_page_falls_back_to_type_size():
    assert got(parse(report(SECTIONS, contents="flat", numbers=False).build())) == want(False)


def test_contents_page_is_not_repeated_in_the_output():
    md = parse(report(SECTIONS, contents="indent").build()).to_markdown()
    assert "....." not in md and md.count("Disease burden") == 1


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


@pytest.mark.parametrize("text,depth", [("1 Intro", 1), ("1.0 Intro", 1), ("4.2.1 Dose", 3), ("4.2.a. Prep", 3), ("Appendix 1 Forms", 1),
                                        ("A.1 Tables", 2), ("Introduction", 0), ("A study", 0), ("12 weeks", 1)])
def test_number_depth(text, depth):
    assert number_depth(text) == depth


def test_number_chain_outvotes_a_wrong_early_number():
    items = [(0, ("23",), 1.6), (1, ("1",), 1.6), (2, ("1", "1"), 2), (3, ("2",), 1.6), (4, ("7", "5"), .8), (5, ("2", "1"), 2), (6, ("3",), 1.6)]
    assert _best_sequence(items) == {1, 2, 3, 5, 6}
    assert _best_sequence([]) == set()


def test_number_regex_ignores_abbreviations():
    assert not NUMBER.match("e.g. this") and not NUMBER.match("USA is")


def test_reference_list_set_small_closes_the_document_and_its_entries_are_not_headings():
    d = report(SECTIONS, numbers=False).page().text(72, 60, "References", 9.5, "b")
    d.para(72, 90, ["Fc, B. (2013). The validation of a scale for staff who leave."], 9.5, "b").para(72, 120, LOREM, 9.5)
    assert got(parse(d.build())) == want(False) + [(1, "References")]


def test_contents_page_with_a_page_number_column_per_level():
    d = PDF().page().text(200, 200, "A Study", 20, "b").page().text(72, 60, "Table of Contents", 14, "b")
    names = [("Alpha part", 1), ("Beta detail", 2), ("Gamma detail", 2), ("Delta part", 1), ("Epsilon detail", 2), ("Zeta detail", 2)]
    for k, (n, lv) in enumerate(names):
        d.text(72 if lv == 1 else 110, 100 + 20 * k, n + " " + "." * (60 if lv == 1 else 40)).text(520 if lv == 1 else 420, 100 + 20 * k, str(k + 1))
    for k, (n, _) in enumerate(names):
        d.page().para(72, 80 + 9 * k, LOREM).text(72, 250 + 9 * k, n, 11).para(72, 290 + 9 * k, LOREM)
    assert got(parse(d.build())) == [(lv, n) for n, lv in names]


def test_dose_table_is_not_a_contents_page():
    d = PDF().page().para(72, 60, LOREM)
    for k, (a, b) in enumerate([("Starting dose (mg)", 10), ("Usual dose (mg)", 20), ("Maximum daily dose (mg)", 40)]):
        d.text(72, 130 + 32 * k, a + " " + "." * (80 - len(a))).text(500, 130 + 32 * k, str(b))
    d.text(72, 178, "Reduce by half if creatinine clearance is below 30 mL/min.")
    t = md(d)
    assert "Maximum daily dose" in t and "Reduce by half" in t and "40" in t
