"""Lines, paragraphs, columns, running headers and line numbers."""

from document_parser import parse
from pdfkit import LOREM, PDF, md


def test_paragraph_lines_are_joined_and_words_healed():
    d = PDF().page().para(72, 100, ["The treatment arm received the active treat-", "ment for a long-", "term period of twelve weeks in all, after which", "every long-term result was checked."])
    assert "active treatment for a long-term period" in md(d)


def test_two_columns_are_read_one_after_the_other():
    d = PDF().page()
    left = [f"left line {n} has enough words to fill its own column" for n in range(30)]
    right = [f"right line {n} has other words that fill this side" for n in range(30)]
    d.para(60, 80, left, 10).para(330, 80, right, 10)
    t = md(d)
    assert t.index("left line 29") < t.index("right line 0")
    assert not parse(d.build()).tables


def test_margin_line_numbers_are_removed():
    d = PDF()
    n = 1
    for _ in range(3):
        d.page()
        for k in range(40):
            d.text(40, 80 + 16 * k, str(n), 8).text(80, 80 + 16 * k, f"Sentence {'abcdefghij'[k % 10]} runs on across the page as plain body text", 11)
            n += 1
    assert "Sentence c runs on across the page as plain body text Sentence d" in md(d)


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


def test_numbered_rows_are_not_line_numbers():
    d = PDF().page().para(72, 60, LOREM)
    for n in range(1, 15):
        d.text(72, 120 + 16 * n, str(n)).text(110, 120 + 16 * n, f"Received {n * 5} mg of drug")
    t = md(d)
    assert "14" in t.replace("Received 14", "") and t.count("Received") == 14


def test_hyphen_kept_when_both_halves_are_words():
    d = PDF().page().para(72, 80, ["The low number of patients who received one dose each and a low-", "dose schedule with anti-", "inflammatory medicine as well as the treat-", "ment was noted."])
    t = md(d)
    assert "low-dose" in t and "anti-inflammatory" in t and "treatment" in t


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
