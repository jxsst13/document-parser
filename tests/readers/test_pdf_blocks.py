"""Lines to paragraphs, list items and titles."""
from pdfkit import LOREM, PDF, md

from document_parser import parse


def test_paragraph_lines_are_joined_and_words_healed():
    d = PDF().page().para(72, 100, ["The treatment arm received the active treat-", "ment for a long-", "term period of twelve weeks in all, after which", "every long-term result was checked."])
    assert "active treatment for a long-term period" in md(d)


def test_hyphen_kept_when_both_halves_are_words():
    d = PDF().page().para(72, 80, ["The low number of patients who received one dose each and a low-", "dose schedule with anti-", "inflammatory medicine as well as the treat-", "ment was noted."])
    t = md(d)
    assert "low-dose" in t and "anti-inflammatory" in t and "treatment" in t


def test_lists():
    d = PDF().page().para(72, 80, LOREM)
    for k, s in enumerate(["Adults of any sex", "Written consent given", "Able to attend visits"]):
        d.text(80, 140 + 16 * k, "\u2022", 11).text(95, 140 + 16 * k, s, 11)
    for k, s in enumerate(["Pregnancy", "Known allergy"]):
        d.text(80, 240 + 16 * k, f"{k + 1}.", 11).text(100, 240 + 16 * k, s, 11)
    t = md(d)
    assert "- Adults of any sex\n- Written consent given" in t and "1. Pregnancy\n2. Known allergy" in t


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


def test_formula_pieces_become_one_block():
    d = PDF().page().para(72, 60, LOREM)
    for x, y, t in ((200, 150, b"\x53"), (214, 160, b"\x61"), (240, 172, b"\xa5"), (260, 184, b"\x62\xb1"), (200, 196, b"\x67"), (240, 208, b"\xb6")):
        d.text(x, y, t, 11, "s")
    d.para(72, 240, LOREM)
    blocks = parse(d.build()).root.blocks
    assert len(blocks) == 3 and all(c in blocks[1].text for c in "Σα∞βγ∂")


def test_word_or_minus_sign_at_the_start_of_a_line_is_no_bullet():
    d = PDF().page().para(72, 80, [
        "Cada participante del estudio puede recibir en ese periodo el tratamiento activo",
        "o placebo, y el cambio medio de la temperatura en ese grupo fue de casi unos",
        "- 5 grados en comparacion con el valor inicial."])
    t = md(d)
    assert "activo o placebo" in t and "unos - 5 grados" in t


def test_dashes_that_do_begin_items():
    t = md(PDF().page().para(72, 80, ["The following were recorded:", "- weight", "- height", "- age"]))
    assert "- weight\n- height\n- age" in t
