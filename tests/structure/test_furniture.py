"""Running headers and footers, page and line numbers."""
import time

import pytest
from pdfkit import LOREM, PDF, md

from document_parser import parse


def test_opening_lines_that_differ_in_a_number_are_not_headers():
    d = PDF()
    for n in range(1, 5):
        d.page().text(72, 60, "Protocol X-1", 8).text(72, 85, f"Cohort {n}: {n}0 mg twice daily").para(72, 130, LOREM).text(280, 770, f"Page {n} of 4", 8)
    t = md(d)
    assert all(f"Cohort {n}: {n}0 mg" in t for n in range(1, 5)) and "Page 2" not in t and "X-1" not in t
    d = PDF()
    for n in (10, 20):
        d.page().text(72, 90, f"Give {n} mg each day").para(72, 130, LOREM)
    assert "Give 10 mg" in md(d) and "Give 20 mg" in md(d) and md(d).count("case report") == 2


def test_margin_line_numbers_are_removed():
    d = PDF()
    n = 1
    for _ in range(3):
        d.page()
        for k in range(40):
            d.text(40, 80 + 16 * k, str(n), 8).text(80, 80 + 16 * k, f"Sentence {'abcdefghij'[k % 10]} runs on across the page as plain body text", 11)
            n += 1
    assert "Sentence c runs on across the page as plain body text Sentence d" in md(d)


def test_raised_or_circled_digits_in_the_margin_do_no_harm():
    d = PDF().page()
    for k in range(12):
        d.text(60, 80 + 16 * k, "\xb2", 11).text(100, 80 + 16 * k, f"Sentence {'abcdefghijkl'[k]} of the text", 11)
    assert "Sentence c of the text" in md(d)


def numbered_lines(per_page, step=1):
    d, n = PDF(), 0
    for k in per_page:
        d.page()
        for i in range(k):
            n += 1
            d.text(100, 50 + 15 * i, f"words of the text on line number {'abcdefghij'[n % 10]} of it", 11)
            if n % step == 0:
                d.text(60, 50 + 15 * i, str(n), 8)
    return md(d)


def test_line_numbers_go_also_from_a_page_with_few_lines():
    t = numbered_lines([30, 30, 3, 30, 2])
    assert not any(c.isdigit() for c in t)


def test_every_fifth_line_numbered():
    assert not any(c.isdigit() for c in numbered_lines([45, 45, 45], step=5))


def test_numbered_rows_are_not_line_numbers():
    d = PDF().page().para(72, 60, LOREM)
    for n in range(1, 15):
        d.text(72, 120 + 16 * n, str(n)).text(110, 120 + 16 * n, f"Received {n * 5} mg of drug")
    t = md(d)
    assert "14" in t.replace("Received 14", "") and t.count("Received") == 14


def test_reference_numbers_are_not_line_numbers():
    d, n = PDF(), 0
    for _ in range(2):
        d.page()
        for k in range(14):
            n += 1
            d.text(60, 60 + 45 * k, str(n), 11)
            for j, l in enumerate((f"Writer {'ABCDEFGHIJKLMNOPQRSTUVWXYZ'[n % 26]}, Author B, Someone C. The title of a paper", "that goes on over a second line and even", "a third one. Journal of Things.")):
                d.text(100, 60 + 45 * k + 13 * j, l, 11)
    t = md(d)
    assert all(f"{k} Writer" in t or f"{k}. Writer" in t for k in range(1, 29) if k % 14 > 1)   # first and last of a page may pass for a header


def test_last_line_of_a_page_that_is_just_a_number_stays():
    d = PDF()
    ends = {"dose given": "150.", "count of cells": "<5%", "age allowed": "(12)", "weight found": "131", "year of birth": "2019"}
    for what, last in ends.items():
        d.page().para(72, 80, LOREM).para(72, 676, [LOREM[0], f"and the highest {what} in this part of the whole study was equal to", last])
        d.text(300, 760, str(len(d.pages)), 9)
    t = md(d)
    assert [last for last in ends.values() if f"equal to {last}" not in t] == []


@pytest.mark.parametrize("heading", ["Visit {}", "Part {}", "Cohort {0}: 1{0} mg daily", "Dose level {}"])
def test_numbered_heading_on_top_of_each_page_stays(heading):
    d = PDF()
    for n in range(1, 7):
        d.page().text(72, 72, heading.format(n), 14, "b").para(72, 100, LOREM).text(300, 760, f"Page {n} of 6", 9)
    t = md(d)
    assert all(heading.format(n) in t for n in range(1, 7)) and "of 6" not in t


def test_running_title_with_page_number_goes_whatever_its_type():
    d = PDF()
    for n in range(1, 9):
        d.page().text(72, 60, f"{n} Somebody et al." if n % 2 == 0 else f"A paper about something {n}", 13, "b").para(72, 100, LOREM * 3)
    t = md(d)
    assert "Somebody" not in t and "A paper" not in t


def test_title_above_a_repeated_header_line_stays():
    d = PDF()
    for n in range(6):
        d.page().text(72, 40, f"{'ABCDEF'[n]} EVALUATION FORM", 14, "b").text(72, 60, "Study X-1, confidential", 9).para(72, 100, LOREM)
    t = md(d)
    assert "C EVALUATION FORM" in t and "confidential" not in t


@pytest.mark.parametrize("ruled", [True, False])
def test_column_that_numbers_the_rows_of_a_table_stays(ruled):
    d, n = PDF(), 100
    for _ in range(2):
        rows = [["No.", "Sample", "Result"]] + [[str(n + k), f"blood sample {'abcdefghij'[k % 10]}", f"{k}.5 mg"] for k in range(1, 31)]
        n += 30
        d.page()
        if ruled:
            d.grid([72, 120, 300, 450], [60 + 20 * k for k in range(32)], rows)
        else:
            for k, row in enumerate(rows):
                for x, c in zip((72, 120, 300), row):
                    d.text(x, 70 + 20 * k, c, 10)
    cells = [r[0] for t in parse(d.build()).tables for r in t.grid]
    assert [c for c in cells if c.isdigit()] == [str(k) for k in range(101, 161)]


def test_very_long_word_costs_nothing():
    d = PDF()
    for _ in range(2):
        d.page().text(20, 60, "a" * 20000, 1)
    started = time.perf_counter()
    md(d)
    assert time.perf_counter() - started < 3
