"""The printed contents page: find it, read its entries, and find the headings they stand for."""
from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from typing import NamedTuple, Optional

from ..model import plain
from .lines import join_words, rows_of
from .titles import CAPTION, norm, number_depth, strip_number

# "Table of Contents", "List of Figures (continued)"
CONTENTS = re.compile(r"^(table\s+of\s+contents?|contents|(list|table)\s+of\s+(in-?text\s+)?"
                      r"(tables?|figures?|appendices|attachments|tables\s+and\s+figures|abbreviations.*))"
                      r"(\s*\(?(continued|cont.?d?)\)?)?:?$", re.I)
OWN_CONTENTS = re.compile(r"^(table\s+of\s+)?contents", re.I)           # of the document, not a list of tables
# "4.2 Dose ........ 17"
ENTRY = re.compile(r"^(?P<title>.*?\S)\s*(?P<dots>(?:[.…_·‥]\s*){2,})?\s*(?P<page>\d{1,4}|[ivxl]{1,6})$")
DOTS_AT_END = re.compile(r"[\s.…_·‥]{3,}$")


class TocEntry:
    """One line of the contents page, or one bookmark. `block` is the heading it was matched to."""
    __slots__ = ("title", "label", "x0", "bold", "size", "level", "page", "block")

    def __init__(self, title, label, x0, bold=False, size=0.0, level=0, page=None):
        self.title, self.label, self.x0, self.bold, self.size = title, label, x0, bold, size
        self.level, self.page, self.block = level, page, None


class _Row(NamedTuple):
    """A row of a page that may be a contents page. The last four are set if it looks like an entry."""
    words: list
    text: str
    title: Optional[str] = None
    page: str = ""
    right: float = 0            # right edge of the page number
    dotted: bool = False        # with dots leading to the page number


# ---- finding and reading it ---------------------------------------------------

def read_toc(pages):
    """Find printed contents pages; returns entries and removes their words from the pages.

    A price list or a dose table can look just like a contents page. The difference is that the
    lines of a contents page come back later as headings, so that is checked before anything is
    removed.
    """
    printed = _PrintedText(pages)
    entries, previous_was_one, others_since = [], False, 0
    for page in pages[:max(40, len(pages) // 5)]:
        rows = [_read_row(words) for words in rows_of(page.words)]
        if not rows:
            continue
        hits = _aligned_entries(rows)
        if _is_contents_page(rows, hits, previous_was_one, printed, page):
            previous_was_one = True
            entries += _take_entries(page, rows, hits)
        elif entries:
            previous_was_one = False
            others_since += 1
            if others_since > 6:
                break
    _set_levels(entries)
    return entries


class _PrintedText:
    """Looks titles up in the text of the whole document."""

    def __init__(self, pages):
        self.pages, self.text = pages, None

    def share_elsewhere(self, titles, page):
        """Share of titles that are printed on some other page too."""
        if self.text is None:
            self.text = {p.index: norm("".join(w.text for row in rows_of(p.words) for w in row)) for p in self.pages}
        others = [text for index, text in self.text.items() if index != page.index]
        keys = [norm(re.sub(r"\(.*|[.…_]{3,}.*", "", strip_number(t)))[:24] for t in titles]
        keys = [k for k in keys if len(k) > 3]
        return sum(1 for k in keys if any(k in text for text in others)) / max(1, len(keys))


def _read_row(words):
    text = " ".join(w.text for w in words)
    match = ENTRY.match(text)
    if not match or not re.search(r"[^\W\d_]{2}", match["title"]):
        return _Row(words, text)
    last = words[-1]
    dotted = bool(match["dots"]) or bool(re.search(r"[.…]{4,}", text))
    wide_gap = len(words) > 1 and last.x0 - words[-2].x1 > 2.2 * last.style.size
    if not dotted and not wide_gap:
        return _Row(words, text)
    return _Row(words, text, match["title"], match["page"], last.x1, dotted)


def _aligned_entries(rows):
    """The rows whose page numbers line up on the right, as those of a contents page do."""
    entries = [r for r in rows if r.title is not None]
    if not entries:
        return []
    edges = Counter(round(r.right / 3) for r in entries)
    main = edges.most_common(1)[0][0]
    # (deeper entries may have a column of their own, further in)
    columns = {edge for edge, n in edges.items() if n >= max(2, .15 * len(entries))}

    def aligned(row, edge):
        return abs(row.right / 3 - edge) < 1.7
    return [r for r in entries if aligned(r, main) or r.dotted and any(aligned(r, c) for c in columns)]


def _is_contents_page(rows, hits, previous_was_one, printed, page):
    has_title = any(CONTENTS.match(r.text.strip()) for r in rows[:12])
    dotted = sum(1 for r in hits if r.dotted)
    numbers = [int(r.page) for r in hits if r.page.isdecimal()]
    rising = sum(1 for a, b in zip(numbers, numbers[1:]) if b >= a) >= .75 * max(1, len(numbers) - 1)
    enough = dotted >= 3 and dotted >= .5 * len(hits) or (has_title or previous_was_one) and len(hits) >= 3
    if not rising or not enough:
        return False
    titles = [DOTS_AT_END.sub("", plain(r.title)) for r in hits]
    numbered = sum(1 for t in titles if number_depth(t))
    if len(hits) >= 5 and dotted > .8 * len(hits) and numbered > .6 * len(hits):
        return True                              # nothing else looks like this
    return printed.share_elsewhere(titles, page) >= (.3 if has_title else .5)


def _take_entries(page, rows, hits):
    """Read the entries of one contents page and remove them from the page."""
    is_hit = {id(r.words) for r in hits}
    positions = [n for n, r in enumerate(rows) if id(r.words) in is_hit]
    first, last = positions[0], positions[-1]
    while first > 0 and CONTENTS.match(rows[first - 1].text.strip()):
        first -= 1
    entries = []
    list_of_tables = False                       # below "List of Tables": not headings
    waiting = []                                 # rows without a page number: the start of a wrapped entry
    for row in rows[first:last + 1]:
        if id(row.words) not in is_hit:
            if CONTENTS.match(row.text.strip()):
                list_of_tables = not OWN_CONTENTS.match(row.text.strip())
                waiting = []
            else:
                waiting.append(row.words)
            continue
        lines = waiting[-2:] + [row.words]
        waiting = []
        text = " ".join(join_words(line) for line in lines)
        match = ENTRY.match(text)
        title = DOTS_AT_END.sub("", plain(match["title"])) if match else text
        if list_of_tables or CAPTION.match(title):
            continue
        start = lines[0][0]
        entries.append(TocEntry(" ".join(title.split()), match["page"] if match else "", start.x0, start.style.bold, start.style.size))

    remove = {id(w) for row in rows[first:last + 1] for w in row.words}
    for row in rows[:first]:                     # a contents title further up
        if CONTENTS.match(row.text.strip()):
            remove.update(map(id, row.words))
    page.words = [w for w in page.words if id(w) not in remove]
    return entries


# ---- levels of the entries ----------------------------------------------------

def _set_levels(entries):
    """Set entry.level from numbers, else from the indents, else from the type. 0 = a heading of unknown level."""
    if not entries:
        return
    indents = _indents(entries)
    ranks = list(range(1, len(indents) + 1))

    def rank(entry):
        """1 for the outermost indent, 2 for the next one ..."""
        return ranks[max(0, bisect_right(indents, entry.x0) - 1)]
    outermost = [i for i, e in enumerate(entries) if rank(e) == 1]
    if len(indents) > 2 and len(outermost) > 1 and outermost[-1] == len(outermost) - 1:
        # Outermost entries that never come back once the next level begins are front matter
        # printed without a number; they are not the parents of all that follows.
        del indents[1], ranks[-1]

    depths_at = defaultdict(Counter)             # indent rank -> the depths its section numbers state
    for e in entries:
        depth = number_depth(e.title)
        if depth:
            depths_at[rank(e)][depth] += 1
    n_numbered = sum(sum(depths.values()) for depths in depths_at.values())
    if n_numbered < .25 * len(entries) and len(entries) > 7:
        depths_at = {}                           # "Appendix 1" among unnumbered entries: trust the indents
    if not depths_at:
        ranks = _join_shifted_indents(entries, indents)

    looks = Counter((e.size, e.bold) for e in entries)
    styles = sorted((look for look, n in looks.items() if n >= max(1, .02 * len(entries))), reverse=True)
    if styles and looks[styles[0]] > .7 * len(entries) > 14:
        styles = []

    for e in entries:
        depth = number_depth(e.title) if depths_at else 0
        if depth:
            e.level = depth
        elif depths_at:
            # unnumbered entries sit beside numbered ones of the same rank
            beside = depths_at.get(rank(e))
            e.level = beside.most_common(1)[0][0] if beside and ranks[-1] > 1 else 1
        elif ranks[-1] > 1:
            e.level = rank(e)
        elif 2 <= len(styles) <= 5:
            e.level = 1 + sum(1 for look in styles if look > (e.size, e.bold))
        else:
            e.level = 0                          # a flat list proves these are headings but not how deep


def _indents(entries):
    """Left edges of the levels of the contents page, outermost first."""
    edges = sorted(e.x0 for e in entries)
    groups = [[edges[0]]]
    for x in edges[1:]:
        if x - groups[-1][-1] < 3:
            groups[-1].append(x)
        else:
            groups.append([x])
    # stray indents (wrapped lines, page numbers) are not levels
    enough = max(2, .015 * len(entries))
    solid = [g for g in groups if len(g) >= enough and g[0] < edges[0] + 200] or groups[:1]
    one_shared = max(map(len, solid)) > .88 * len(entries) > 17
    second = max(map(len, solid[1:]), default=0)
    mostly_outermost = len(solid[0]) > .7 * len(entries) > 14 and second < max(8, .1 * len(entries))
    if one_shared or mostly_outermost:
        solid = solid[:1]
    return [g[0] - 1.5 for g in solid]


def _join_shifted_indents(entries, indents):
    """The rank of each indent, 1 for the outermost. Two neighbours share a rank if they are one level that moved.

    An indent can move from one contents page to the next, or where chapter 10 needs more room than chapter 9.
    Then the entries on the inner one never come below an entry on the outer one. For the chapters themselves,
    the outer one stops for good where the inner one starts, and both hold the same deeper indents.
    """
    at = [max(0, bisect_right(indents, e.x0) - 1) for e in entries]
    below = [Counter() for _ in indents]         # for each indent, the indents its entries come directly below
    enclosing = []
    for indent in at:
        while enclosing and enclosing[-1] >= indent:
            enclosing.pop()
        below[indent][enclosing[-1] if enclosing else None] += 1
        enclosing.append(indent)

    ranks = [1] * len(indents)
    for inner in range(1, len(indents)):
        outer = inner - 1
        never_below = outer > 0 and below[inner][outer] <= .05 * at.count(inner)
        first_inner, last_outer = at.index(inner), len(at) - 1 - at[::-1].index(outer)
        takes_over = first_inner > last_outer and any(below[deeper][outer] >= 2 and below[deeper][inner] >= 2
                                                      for deeper in range(inner + 1, len(indents)))
        ranks[inner] = ranks[outer] + (0 if never_below or takes_over else 1)
    return ranks


# ---- matching entries to text blocks ------------------------------------------

class _Place(NamedTuple):
    """Where a heading may be: `span` blocks from `block` on, if its lines were separated."""
    block: int
    span: int = 1


def match_entries(entries, blocks, n_pages):
    """Attach each contents entry or bookmark to the text block that carries that heading; returns how many were."""
    if not entries or not blocks:
        return 0
    by_title, by_bare_title = _index_titles(blocks)
    by_page = defaultdict(list)
    for i, b in enumerate(blocks):
        if b.item is None:
            by_page[b.page].append(i)
    offset = _page_offset(entries, blocks, by_title)

    position, used, n_matched = -1, set(), 0
    for entry in entries:
        key = norm(entry.title)
        if not key:
            continue
        page = entry.page
        if page is None and entry.label.isdecimal():
            page = int(entry.label) + offset
        places = [p for p in by_title.get(key, ()) if p not in used] or \
                 [p for p in by_bare_title.get(norm(strip_number(entry.title)), ()) if p not in used]
        only_one = entry.page is None and len(places) == 1
        places = [p for p in places if page is None or abs(blocks[p.block].page - page) <= 3 or only_one]
        if not places and page is not None and len(key) > 6:
            places = _similar(key, blocks, [i for near in (page, page + 1, page - 1) for i in by_page.get(near, ())], used)
        if not places:
            continue

        def cost(place):
            block = blocks[place.block]
            pages_off = min(abs(block.page - page), 6) if page is not None else 0
            out_of_order = 3 if place.block <= position else 0
            return pages_off + out_of_order - (1 if block.distinct else 0) + (.3 if place.span > 1 else 0), place.block
        place = min(places, key=cost)
        block = blocks[place.block]
        if CAPTION.match(block.text):
            continue
        used.add(place)
        for follower in blocks[place.block + 1:place.block + place.span]:
            block.text += " " + follower.text
            follower.dead = True
        entry.block = position = place.block
        n_matched += 1
    return n_matched


def _index_titles(blocks):
    """Places by their text, and by their text without its number."""
    by_title, by_bare_title = defaultdict(list), defaultdict(list)
    for i, b in enumerate(blocks):
        if b.item is not None or len(b.text) > 300:
            continue
        by_title[norm(b.text)].append(_Place(i))
        by_bare_title[norm(strip_number(b.text))].append(_Place(i))
        for span in (2, 3):                      # a heading whose lines were separated
            group = blocks[i:i + span]
            if len(group) == span and all(g.item is None and g.page == b.page and g.size == b.size for g in group):
                key = norm(" ".join(g.text for g in group))
                if len(key) < 250:
                    by_title[key].append(_Place(i, span))
    return by_title, by_bare_title


def _page_offset(entries, blocks, by_title):
    """Difference between the page numbers as printed and the pages of the file."""
    offsets = Counter()
    for e in entries:
        if e.page is None and e.label.isdecimal():
            for place in by_title.get(norm(e.title), ()):
                offsets[blocks[place.block].page - int(e.label)] += 1
    return offsets.most_common(1)[0][0] if offsets else 0


def _similar(key, blocks, candidates, used):
    """The block whose text is nearly the title: the two are often not spelled quite the same."""
    best_ratio, best = .86, None
    for i in candidates:
        b = blocks[i]
        if _Place(i) in used or len(b.text) > 250 or not (b.distinct or b.nlines <= 2):
            continue
        text = norm(b.text)
        if not .7 < (len(text) + 1) / (len(key) + 1) < 1.4:
            continue
        ratio = SequenceMatcher(None, text, key, autojunk=False).ratio()
        if ratio > best_ratio:
            best_ratio, best = ratio, i
    return [] if best is None else [_Place(best)]
