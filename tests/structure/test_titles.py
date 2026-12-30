"""Numbers in front of headings."""
import pytest

from document_parser.structure.titles import NUMBER, number_depth


@pytest.mark.parametrize("text,depth", [("1 Intro", 1), ("1.0 Intro", 1), ("4.2.1 Dose", 3), ("4.2.a. Prep", 3), ("Appendix 1 Forms", 1),
                                        ("A.1 Tables", 2), ("Introduction", 0), ("A study", 0), ("12 weeks", 1)])
def test_number_depth(text, depth):
    assert number_depth(text) == depth


def test_number_regex_ignores_abbreviations():
    assert not NUMBER.match("e.g. this") and not NUMBER.match("USA is")
