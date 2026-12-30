"""Compare the looks of headings: which style stands above which.

A style is the tuple made by `style_of`. Nothing here reads the words of a heading, except to
see whether it is in capitals, or begins with a letter or a Roman number.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import NamedTuple

from .titles import LETTER, ROMAN, is_capitals


class Style(NamedTuple):
    size: float
    bold: bool
    italic: bool
    underline: bool
    capitals: bool
    color: int          # 0 for black and nearly black
    numbering: str      # "R" for a Roman number in front, "L" for a letter, else ""


def _numbering(text):
    if ROMAN.match(text) and not re.match(r"^[CDLM]\.", text):
        return "R"
    if LETTER.match(text):
        return "L"
    return ""


def style_of(block):
    brightest = max(block.color >> 16, block.color >> 8 & 255, block.color & 255) if block.color else 0
    color = 0 if brightest < 60 else block.color
    return Style(block.size, block.bold, block.italic, block.underline, is_capitals(block.text), color, _numbering(block.text))


def _emphasis(style):
    """How much a style stands out apart from its size."""
    return (1.3 * style.capitals + 1.0 * style.bold + .4 * style.underline - .35 * style.italic
            + .3 * bool(style.color) + {"R": 1.5, "L": .6, "": 0}[style.numbering])


def prominence(style):
    """One number for how much a style stands out, size included."""
    return 1.6 * style.size + _emphasis(style)


class _Evidence:
    """What the order of the headings in the document says about their styles."""

    def __init__(self, blocks, headings):
        self.sequence = [blocks[i].key for i in headings]
        self.count = Counter(self.sequence)
        self.first = {}
        for position, style in enumerate(self.sequence):
            self.first.setdefault(style, position)
        # (a, b): how often b follows a directly, with no text in between
        self.stacked = Counter()
        for i, j in zip(headings, headings[1:]):
            nothing_between = all(blocks[k].dead for k in range(i + 1, j))
            if blocks[i].key != blocks[j].key and nothing_between:
                self.stacked[blocks[i].key, blocks[j].key] += 1
        self.pages = defaultdict(list)
        for i in headings:
            self.pages[blocks[i].key].append(blocks[i].page)
        # "Part A", "Volume 2": styles that say themselves that they are a tier
        self.parts = Counter(blocks[i].key for i in headings
                             if re.match(r"(part|volume|module|book|unit)\b", blocks[i].text, re.I))

    def above(self, a, b):
        """Positive if style a stands above style b, negative if below; the size of the number is how sure that is."""
        bigger = a.size - b.size
        if abs(bigger) >= 1:
            score = 3 if bigger > 0 else -3
        else:
            score = 1.5 * (bigger > 0) - 1.5 * (bigger < 0)
        a_then_b, b_then_a = self.stacked[a, b], self.stacked[b, a]
        both = a_then_b + b_then_a
        if both:
            score += 2.5 * (a_then_b - b_then_a) / both * min(1, both / 2)
        score += _emphasis(a) - _emphasis(b)
        score += .4 if self.first[a] < self.first[b] else -.4
        rarer = (self.count[b] > self.count[a]) - (self.count[b] < self.count[a])
        score += .4 * rarer
        return score


def rank_styles(blocks, headings):
    """{style: level}, from the outermost style (1) to the innermost, using pairwise evidence."""
    seen = _Evidence(blocks, headings)
    last_page = max(b.page for b in blocks) or 1
    opening = max(4, .12 * last_page)
    outside = _outside_the_body(seen, len(headings), opening, last_page)
    styles = [s for s in seen.count if s not in outside]

    def wins(style):
        scores = [seen.above(style, other) for other in styles if other != style]
        return sum(1 for s in scores if s > 0), sum(scores)
    order = sorted(styles, key=wins, reverse=True)

    levels = _tiers(seen, order, last_page)
    late = []
    for style in sorted(outside, key=prominence, reverse=True):
        parents = [levels[other] for other in styles if seen.above(other, style) > 0]
        pages = seen.pages[style]
        first_after_opening = min(p for p in pages if p > opening or p == max(pages))
        if first_after_opening >= .5 * last_page:                    # an attachment: its styles nest among themselves
            parents += [levels[other] for other in late if seen.above(other, style) > .8]
            late.append(style)
        levels[style] = 1 + max(parents, default=0)
    return levels


def _outside_the_body(seen, n_headings, opening, last_page):
    """Styles confined to the opening pages or to the back half of the document.

    A cover, a signature block, an attached form or an amendment history is not a tier of the
    hierarchy, however large its type; ranking it would push every real section one level down.
    A true top tier is there from the start.
    """
    outside = set()
    if last_page > 8:
        for style, count in seen.count.items():
            pages = seen.pages[style]
            in_the_middle = any(opening < p < .5 * last_page for p in pages)
            only_at_the_ends = all(p <= opening or p >= .88 * last_page for p in pages)
            if count <= 5 and only_at_the_ends or not in_the_middle and count <= .15 * n_headings:
                outside.add(style)
    return outside if len(outside) < len(seen.count) else set()


def _tiers(seen, order, last_page):
    """Turn styles in order of rank into levels; styles that are peers share one."""
    rank = {style: n for n, style in enumerate(order)}
    # (a, b): does style b ever open directly inside a section headed by style a?
    inside = Counter()
    for a, b in zip(seen.sequence, seen.sequence[1:]):
        if a in rank and b in rank and rank[a] < rank[b]:
            inside[a, b] += 1
    shared_top = _shared_top(seen, order, last_page)

    levels, level, tier = {}, 0, []                    # tier: the styles on the current level
    for n, style in enumerate(order):
        nearly_equal = n > 0 and seen.above(order[n - 1], style) < .8 and not seen.stacked[order[n - 1], style]

        def is_minor(other):
            """A rare style that never contains this one is its sibling, not its parent.

            Two or three uses in a long document are a cover or annex title rather than a tier,
            unless they say so themselves ("Part A").
            """
            never_contains = not inside[other, style] or seen.count[other] <= 3 and not seen.parts[other]
            return seen.count[other] <= .2 * seen.count[style] and never_contains
        sibling = n > 0 and all(is_minor(other) for other in tier) or 0 < n <= shared_top
        if n == 0 or not (nearly_equal or sibling):
            level += 1
            tier = []
        levels[style] = level
        tier.append(style)
    return levels


def _shared_top(seen, order, last_page):
    """Position of the first style that recurs through the document, if all ranked above it are rare: they share its level.

    Real chapters recur. A large style found in one corner of the document is not a tier.
    """
    if last_page <= 8:
        return 0

    def spread(style):
        """In how many fifths of the document the style is used."""
        return len({5 * page // (last_page + 1) for page in seen.pages[style]})
    for n, style in enumerate(order):
        if spread(style) >= 3:
            rare = all(spread(other) < 3 and seen.count[style] >= 5 * seen.count[other] and not seen.parts[other]
                       for other in order[:n])
            return n if rare else 0
    return 0
