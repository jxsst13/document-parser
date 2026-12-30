"""What the words of a title say by themselves: numbers, captions, well-known section names."""
from __future__ import annotations

import re

from ..model import plain

# "Table 3 ...", "Figure 2-1. ...", "Supplementary Table S4: ..."
CAPTION = re.compile(r"^(supplement(ary|al)\s+)?(table|figure|fig\.?|exhibit|listing|scheme|algorithm)\s*"
                     r"([A-Z]?\d+([.\-–]\d+)*[a-z]?|[A-Z]|[IVX]+)\b\s*([.:|–—-]|$|\s+\S)", re.I)

# "4.2.1 Dose", "Appendix B: ...", "3) ...". Groups: 1 the word in front, 2 the number, 3 the mark behind it.
NUMBER = re.compile(r"^(?:(section|appendix|annex|chapter|attachment)\s+)?"
                    r"((?:\d{1,3}|[A-Z])(?:\.\d{1,3})*(?:(?<=\d)\.[a-z](?=[.\s):]))?)"
                    r"([.):]?)(?:\s+(?=\S)|$)", re.I)

# "II. Methods" and "A. Subjects"
ROMAN = re.compile(r"^(?=[IVX])(X{0,3}(IX|IV|V?I{0,3}))\.\s+\S")
LETTER = re.compile(r"^[A-Z]\.\s+\S")

# An entry of a reference list: "Smith J (2019). ..."
CITATION = re.compile(r"\((19|20)\d\d[a-z]?\)\.\s")

# The list of references is often set smaller than the text, its heading included.
REFERENCES = re.compile(r"^(references?|bibliography|literature(\s+cited)?|works\s+cited|list\s+of\s+references)$", re.I)

# The sections nearly every report of a study has ...
MAIN_SECTIONS = (
    ("introduction", re.compile(r"(introduction|background)$", re.I)),
    ("methods", re.compile(r"((materials?|patients|subjects|participants|online|experimental)\s+(and\s+|&\s+)?)?"
                           r"methods?(\s+(and|&)\s+materials?)?$", re.I)),
    ("results", re.compile(r"(results|findings)(\s+(and|&)\s+discussion)?$", re.I)),
    ("discussion", re.compile(r"discussion(\s+(and|&)\s+conclusions?)?$", re.I)),
    ("abstract", re.compile(r"abstract$", re.I)),
    ("conclusion", re.compile(r"(summary\W.*\b)?(conclusions?|concluding remarks)(\W.*)?$", re.I)),
    ("references", REFERENCES),
)
# ... and what usually follows them.
BACK_MATTER = re.compile(r"(acknowledg|funding|financial|conflicts? of|competing|declaration|disclosure|"
                         r"(data|code|materials?)\b.*\b(availab|shar|access)|author|credit |contribut|ethic|supplement|"
                         r"supporting info|figure|tables?\b|institutional|informed consent|abbreviation|append)", re.I)

ROMAN_DIGITS = {"I": 1, "V": 5, "X": 10, "L": 50}


def norm(text):
    """The text without case, spaces and punctuation, for comparing titles."""
    return re.sub(r"[\W_]+", "", plain(text).lower())


def strip_number(title):
    """'4.2 Dose' -> 'Dose'. A single letter counts as a number only with a mark behind it: 'A. Aims', not 'A study'."""
    match = NUMBER.match(title)
    if not match:
        return title
    word, number, mark = match.groups()
    is_number = word or re.search(r"\d", number) or mark
    return title[match.end():] if is_number else title


def number_parts(number):
    """'4.2.0' -> ['4', '2']: a zero at the end adds no depth."""
    parts = number.rstrip(".").split(".")
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return parts


def number_depth(title):
    """Depth stated by a heading number ('4.2.1 Dose' -> 3), or 0."""
    match = NUMBER.match(title)
    if not match:
        return 0
    word, number, _ = match.groups()
    if not word and not re.search(r"\d", number):
        return 0
    return len(number_parts(number))


def roman_to_int(numeral):
    """'IV' -> 4"""
    total = 0
    for position, digit in enumerate(numeral):
        value = ROMAN_DIGITS[digit]
        next_value = ROMAN_DIGITS.get(numeral[position + 1:position + 2], 0)
        total += -value if value < next_value else value          # the I of IV is subtracted
    return total


def is_capitals(text):
    """Is the text (nearly) all in capital letters?"""
    letters = [c for c in text if c.isalpha()]
    return len(letters) > 3 and sum(c.isupper() for c in letters) > .75 * len(letters)


def main_section(title):
    """Which of the usual main sections this title names ('2. Methods:' -> 'methods'), if any."""
    title = re.sub(r"[\s.:]+$", "", strip_number(plain(title)))
    return next((name for name, pattern in MAIN_SECTIONS if pattern.match(title)), None)
