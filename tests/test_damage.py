"""Damaged input must end in a result or a Python exception, never a crash or a hang."""
import random

import pytest
from docxkit import docx, p
from pdfkit import report

from document_parser import parse


@pytest.mark.parametrize("kind", ["pdf", "docx"])
def test_random_damage(kind):
    rnd = random.Random(7)
    good = report([(1, "1", "One"), (2, "1.1", "Two")]).bookmark(1, "One", 1).build() if kind == "pdf" else docx(p("A", "H1") + p("b"))
    ok = 0
    for _ in range(150):
        b = bytearray(good)
        for _ in range(rnd.choice((1, 5, 40))):
            b[rnd.randrange(8, len(b))] = rnd.randrange(256)
        if rnd.random() < .3:
            del b[rnd.randrange(8, len(b)):]
        try:
            parse(bytes(b)).to_markdown()
            ok += 1
        except (ValueError, RuntimeError, OSError):
            pass
    assert ok
