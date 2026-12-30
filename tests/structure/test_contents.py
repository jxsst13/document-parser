"""The printed contents page."""
from pdfkit import LOREM, PDF, md, report

from document_parser import parse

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


def test_without_numbers_contents_indentation_gives_levels():
    d = parse(report(SECTIONS, contents="indent", numbers=False, styles=SAME).build())
    assert got(d) == want(False)
    assert {s.source for s in d.walk()} == {"toc"}


def test_flat_contents_page_falls_back_to_type_size():
    assert got(parse(report(SECTIONS, contents="flat", numbers=False).build())) == want(False)


def test_contents_page_is_not_repeated_in_the_output():
    md = parse(report(SECTIONS, contents="indent").build()).to_markdown()
    assert "....." not in md and md.count("Disease burden") == 1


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
