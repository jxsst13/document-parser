"""Words to lines: raised and lowered characters."""
from pdfkit import PDF, md



def test_two_raised_numbers_with_a_comma_stay_behind_their_word():
    d = PDF().page().text(72, 100, "INR").text(300, 100, "X", 12).text(309, 95, "16,", 7).text(321, 95, "17", 7)
    assert "<sup>16, 17</sup>" in md(d)
