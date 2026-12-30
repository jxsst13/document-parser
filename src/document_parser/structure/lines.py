"""Words to rows, rows to lines of text."""
from __future__ import annotations

import re
from collections import Counter

from ..model import SUP_OFF, SUP_ON

# "!" stands for the bullet of a Symbol font whose glyphs were renumbered
BULLET = re.compile(r"^([!•‣◦●○■□☐☑☒✗▪▫◆◇➢➤►✓❖–—\-*·\uf0b7\uf0a7\uf0d8\uf0a8\uf02d]|o)$")
# Bullets that carry no meaning of their own. Boxes, ticks and "*" do (a choice, a note), so they are kept.
PLAIN = frozenset("!•‣◦●○▪▫◆◇➢➤►❖–—-·o")
# "(3)", "b.", "iv)", "4.2", "A"
NUMBER_MARK = re.compile(r"^(\(?(\d{1,3}|[a-zA-Z]|[ivxIVX]{1,5})[.)]|\(\d{1,3}\)|(\d{1,3}|[A-Z])(\.\d{1,3})+\.?|\d{1,2}|[A-Z])$")
# "4.2Dose", where the space got lost
NUMBER_STUCK_TO_TITLE = re.compile(r"^(\d{1,2}(?:\.\d{1,2})+\.?|\d{1,2}\.)(?=[A-Z][A-Za-z]{2})")


class Line:
    """Words side by side, with the style most of them have."""
    __slots__ = ("words", "x0", "y0", "x1", "y1", "base", "size", "bold", "italic", "color",
                 "underline", "text", "page", "hyphen", "role", "col")

    def __init__(self, words, page):
        self.words, self.page = words, page
        self.x0 = words[0].x0
        self.x1 = max(w.x1 for w in words)
        normal = [w for w in words if not w.sup] or words
        looks = Counter()                        # weighted by the number of characters
        n_bold = n_italic = n_all = 0
        for w in normal:
            n = len(w.text)
            looks[w.style.size, w.style.color, w.base] += n
            n_all += n
            n_bold += n * w.style.bold
            n_italic += n * w.style.italic
        (self.size, self.color, self.base), _ = looks.most_common(1)[0]
        largest = max(w.style.size for w in normal)
        if self.size < largest <= 1.6 * self.size and all(w.text.upper() == w.text for w in normal):
            self.size = largest                  # SMALL CAPS set as two sizes
        self.y0 = self.base - .8 * self.size
        self.y1 = self.base + .22 * self.size
        self.bold, self.italic = n_bold > .85 * n_all, n_italic > .85 * n_all
        self.underline = False
        self.text = join_words(words)
        self.hyphen = words[-1].text.endswith("-")
        self.role = None                         # what the accessibility tags call it
        self.col = 0                             # column of the page; -1 if it runs across columns

    def __repr__(self):
        return f"Line(p{self.page} {self.x0:.0f},{self.y0:.0f} s{self.size} {self.text[:50]!r})"


def join_words(words) -> str:
    """Words of one line, in x order -> text, with superscripts marked."""
    pieces, before = [], None
    for w in words:
        if before is not None:
            gap = w.x0 - before.x1
            same_word = w.glue and gap < .22 * w.style.size
            touching = gap < .08 * min(w.style.size, before.style.size) and (w.sup != before.sup or w.glue)
            if not same_word and not touching:
                pieces.append(" ")
        pieces.append(SUP_ON + w.text + SUP_OFF if w.sup else w.text)
        before = w
    text = "".join(pieces).replace(SUP_OFF + SUP_ON, "").replace(SUP_OFF + " " + SUP_ON, " ")
    return NUMBER_STUCK_TO_TITLE.sub(r"\1 ", text)


def rows_of(words) -> list:
    """Group words that share a baseline; attaches super/subscripts to the row they belong to."""
    if not words:
        return []
    words = sorted(words, key=lambda w: (w.base, w.x0))
    rows = [[words[0]]]
    for w in words[1:]:
        if w.base - rows[-1][-1].base <= .18 * max(w.style.size, 4):
            rows[-1].append(w)
        else:
            rows.append([w])
    for row in rows:
        row.sort(key=lambda w: w.x0)
    _attach_scripts(rows)
    return [row for row in rows if row]


def _attach_scripts(rows):
    """Move small raised or lowered words into the neighbouring row they touch."""
    for i, row in enumerate(rows):
        smallest = min(w.style.size for w in row)
        for j in (i + 1, i - 1, i + 2):
            if not 0 <= j < len(rows) or not rows[j]:
                continue
            target = rows[j]
            if max(w.style.size for w in target) <= 1.15 * smallest and not any(w.sup for w in target):
                continue                         # nothing here a smaller word could attach to
            stay = []
            for w in row:
                host = _host(w, target)
                if host is None:
                    stay.append(w)
                else:
                    w.sup = host.sup or w.base < host.base - .1 * host.style.size
                    target.append(w)
            if len(stay) < len(row):
                target.sort(key=lambda w: w.x0)
                row[:] = stay
            if not row:
                break


def _host(word, row):
    """The word of the row that `word` is a superscript or subscript of, or None."""
    for other in row:
        size = other.style.size
        gap = word.x0 - other.x1
        in_series = other.text.endswith(",") and len(word.text) <= 6           # "16, 17"
        most = .6 if in_series else .2           # or the second glyph of an exponent, as in −6
        if other.sup and abs(word.base - other.base) < .12 * size and -.35 * size < gap < most * size:
            return other
        if _is_raised_beside(word, other) and -.35 * size < gap < .35 * size:
            return other
    for other in row:                            # in front of its host, as in "ᵃText"
        size = other.style.size
        if _is_raised_beside(word, other) and -.3 * size < other.x0 - word.x1 < .35 * size:
            return other
    return None


def _is_raised_beside(word, other):
    return other.style.size > 1.15 * word.style.size and abs(word.base - other.base) < .6 * other.style.size


def split_at_gaps(row, gutters) -> list:
    """Cut a row at gutters (where nothing crosses them) and at large gaps."""
    parts, current = [], [row[0]]
    for a, b in zip(row, row[1:]):
        gap = b.x0 - max(w.x1 for w in current)
        size = max(a.style.size, b.style.size)
        at_gutter = gap > .28 * size and any(a.x1 <= x + 1.5 and b.x0 >= x - 1.5 for x in gutters)
        if at_gutter or gap > max(1.6 * size, 14) and not _is_marker(current):
            parts.append(current)
            current = [b]
        else:
            current.append(b)
    parts.append(current)
    return parts


def _is_marker(words):
    """Is this just a bullet or a number, with the text set off by a tab?"""
    first = words[0].text
    if len(words) == 1:
        return bool(BULLET.match(first) or NUMBER_MARK.match(first))
    return len(words) == 2 and first.lower() in ("section", "appendix", "chapter", "part", "annex", "table", "figure")
