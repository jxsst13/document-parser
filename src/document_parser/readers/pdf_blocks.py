"""Lines of a PDF page to blocks: paragraphs, list items, and runs that may be headings."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from ..structure.lines import BULLET, Line

# "a)", "(3)", "iv."
LIST_MARK = re.compile(r"^(\(?(?:\d{1,3}|[a-zA-Z]|[ivxIVX]{1,5})[.)]|\(\d{1,3}\))$")
BULLET_STUCK_TO_TEXT = re.compile(r"^[•‣◦●○■□☐☑☒✓✗▪▫➢➤►❖\uf0b7\uf0a7\uf0d8]")
# "4.2.1"
SECTION_NUMBER = re.compile(r"^\d{1,2}(\.\d{1,2})+\.?$")
MATH = re.compile("[\u0370-\u03ff\u2032\u2061-\u2064\u2190-\u2263\u2266-\u22ff\u27e8\u27e9\u2a00-\u2aff\U0001d400-\U0001d7ff]")
PREFIXES = frozenset("anti non co pre post self well low high long short once twice multi semi sub intra inter re follow end all "
                     "one two three four six open double single cross".split())


class Block:
    """A run of lines with one style, or a table/figure in `item`."""
    __slots__ = (
        "lines", "nlines", "text", "page", "col", "item",
        "size", "bold", "italic", "underline", "color", "body_size",
        "distinct",         # looks different from the running text
        "air",              # has more white space above than lines of a paragraph have
        "apart",            # stands apart: short and centred, or with a bold opening
        "shared_row",       # other text stands beside it
        "runin",            # a title cut from the start of a paragraph
        "marker",           # its bullet or list number
        "tag",              # what the accessibility tags of the file call it
        "dead",             # its text was moved elsewhere
        "level", "source", "conf", "key", "depth",                # set by find_headings
    )

    def __init__(self, lines=None, item=None, page=0):
        self.lines, self.item, self.page = lines or [], item, page
        self.nlines, self.text, self.col = len(self.lines), "", 0
        self.size = self.body_size = self.color = 0
        self.bold = self.italic = self.underline = False
        self.distinct = self.air = self.apart = self.shared_row = self.runin = self.dead = False
        self.marker = self.tag = self.key = None
        self.level, self.source, self.conf, self.depth = 0, "", 0., 0
        if lines:
            first = lines[0]
            self.page, self.col, self.color, self.tag = first.page, first.col, first.color, first.role
            self.size = max(l.size for l in lines)
            self.bold = all(l.bold for l in lines)
            self.italic = all(l.italic for l in lines)
            self.underline = all(l.underline for l in lines)

    @property
    def bbox(self):
        if self.item is not None:
            return self.item.bbox
        return (min(l.x0 for l in self.lines), min(l.y0 for l in self.lines),
                max(l.x1 for l in self.lines), max(l.y1 for l in self.lines))


class Slot:
    """Lets a table or figure take part in line ordering."""
    __slots__ = ("item", "x0", "x1", "y0", "y1", "base", "col", "page")

    def __init__(self, item, page):
        self.item, self.page, self.col = item, page, 0
        self.x0, self.y0, self.x1, self.y1 = item.bbox
        self.base = self.y0 + 6


# ---- words cut at the end of a line ----------------------------------------------

class Hyphens:
    """Decides 'treat-|ment' vs 'long-|term' from the document's own vocabulary."""

    def __init__(self, pages):
        words = (w.text.strip(".,;:()[]").lower() for p in pages for w in p.words)
        self.vocabulary = Counter(w for w in words if len(w) > 3)

    def join_lines(self, texts):
        joined = ""
        for text in texts:
            if joined.endswith("-") and len(joined) > 1 and joined[-2].isalnum():
                joined = self._join(joined, text)
            else:
                joined += " " + text if joined else text
        return joined

    def _join(self, before, after):
        """before ends with a hyphen: drop it, or keep it?"""
        head = re.search(r"([^\W\d_]+)-$", before)
        tail = re.match(r"([^\W\d_]+)", after)
        if not head or not tail or not after[0].islower():
            return before + after
        head, tail = head[1].lower(), tail[1].lower()
        n_whole, n_hyphenated = self.vocabulary[head + tail], self.vocabulary[f"{head}-{tail}"]
        two_words = head in PREFIXES or self.vocabulary[head] and self.vocabulary[tail]          # "low-|dose"
        if n_hyphenated > n_whole or not n_whole and two_words:
            return before + after
        return before[:-1] + after


# ---- lines to blocks ---------------------------------------------------------------

def make_blocks(lines, body, leading, hyphens):
    """Group a page's ordered lines into paragraphs and heading-shaped runs.

    lines: Line and Slot objects in reading order. body: a Block with the style of the running text.
    leading: its line spacing, in units of the type size.
    """
    page = _PageShape(lines)
    blocks, current = [], []                     # current: the lines of the block being built

    def add(block_lines, runin=False):
        blocks.append(_make_block(block_lines, body, page, hyphens))
        blocks[-1].runin = runin

    def end_block():
        title_and_text = _split_run_in_title(current, body)
        if title_and_text:
            add(title_and_text[0], runin=True)
            add(title_and_text[1])
        elif current:
            add(list(current))
        current.clear()
    for line in lines:
        if isinstance(line, Slot):
            end_block()
            blocks.append(Block(item=line.item, page=line.page))
            continue
        if current and _starts_new_block(line, current, body, leading, page):
            end_block()
        current.append(line)
    end_block()

    before = None
    for b in blocks:
        if b.item is None:
            if before is None or before.item is not None or before.col != b.col:
                b.air = True
            else:
                b.air = (b.lines[0].base - before.lines[-1].base) / max(b.size, 1) > 1.25 * leading
        before = b
    return blocks


class _PageShape:
    """Where the lines of a page begin and end."""

    def __init__(self, lines):
        self.rows = Counter()                    # how many lines of a column share a baseline
        columns = defaultdict(list)
        for l in lines:
            if isinstance(l, Line):
                self.rows[l.col, round(l.base / 2)] += 1
                columns[l.col].append(l)
        self.margins = {col: (sorted(l.x0 for l in ls)[len(ls) // 10], _nearly_last(sorted(l.x1 for l in ls)))
                        for col, ls in columns.items()}
        self.right_edge = {}                     # id(line) -> right edge that line could have reached
        for ls in columns.values():
            self._find_right_edges(ls)

    def _find_right_edges(self, lines):
        """Judged from the neighbours, because an indented abstract or quotation is narrower than its column."""
        ends = sorted(l.x1 for l in lines)
        column_edge = _nearly_last(ends) if len(ends) > 4 else ends[-1]
        for i, line in enumerate(lines):
            near = [l.x1 for l in lines[max(0, i - 5):i + 6] if abs(l.x0 - line.x0) < 4 and l.size == line.size]
            furthest = max(near)
            # several neighbours ending together show the real margin
            n_together = sum(1 for x in near if furthest - x < .04 * (furthest - line.x0) + 2)
            self.right_edge[id(line)] = min(furthest, column_edge) if n_together >= 3 else column_edge

    def is_shared_row(self, line):
        return self.rows[line.col, round(line.base / 2)] > 1

    def is_centred(self, line):
        left, right = self.margins[line.col]
        return abs(line.x0 + line.x1 - left - right) < 8 and line.x0 - left > .06 * (right - left)


def _nearly_last(values):
    return values[int(.9 * (len(values) - 1))]


def _make_block(lines, body, page, hyphens):
    b = Block(lines)
    b.text = hyphens.join_lines([l.text for l in lines])
    b.body_size = body.size
    in_capitals = b.text.upper() == b.text and sum(c.isalpha() for c in b.text) > 3
    other_color = b.color != body.color and b.size >= body.size
    b.distinct = (b.size >= body.size + .8 or b.bold and not body.bold or b.italic and not body.italic or b.underline
                  or other_color or in_capitals)
    b.shared_row = page.is_shared_row(lines[0])
    words = lines[0].words
    first = words[0].text
    if len(words) > 1 and (BULLET.match(first) or LIST_MARK.match(first)) and not words[0].sup:
        b.marker = first
    elif len(first) > 1 and BULLET_STUCK_TO_TEXT.match(first):
        b.marker = first[0]
    # "II. Title" with number and first word in bold, whatever formula the title holds
    bold_opening = len(words) > 2 and re.match(r"([A-Z]|[IVX]+)\.$", first) and words[0].style.bold and words[1].style.bold and not body.bold
    b.apart = b.nlines <= 3 and (bool(bold_opening) or all(page.is_centred(l) for l in lines))
    return b


def _starts_new_block(line, current, body, leading, page):
    """Does this line begin a new paragraph? current: the lines of the paragraph so far."""
    before, first_word = current[-1], line.words[0]
    gap = (line.base - before.base) / max(line.size, before.size, 1)
    normal_gap = max(1.22 * leading, 1.35) * (1.1 if line.size > body.size + .8 else 1)
    if line.col != before.col or gap <= .3 or gap > normal_gap:
        return True
    if len(line.words) > 1:
        if BULLET.match(first_word.text) or LIST_MARK.match(first_word.text):
            return True
        if SECTION_NUMBER.match(first_word.text) and line.bold == before.bold and line.x0 <= current[0].x0 + 3:
            return True
    if before.italic and not line.italic and SECTION_NUMBER.match(current[0].words[0].text):
        return True                              # an italic heading, then text

    goes_on = line.text[:1].islower()
    word_is_cut = before.text[-1:] == "-" and before.text[-2:-1].isalpha() and goes_on
    # Had the first word of this line fitted at the end of the last one, that one ended a paragraph.
    had_room = not word_is_cut and before.x1 + (first_word.x1 - first_word.x0) + .5 * line.size < page.right_edge[id(before)]

    same_size = abs(line.size - before.size) <= .6
    same_style = same_size and line.bold == before.bold and line.underline == before.underline and line.color == before.color
    neither_marked = same_size and not (line.bold or before.bold or line.underline or before.underline)
    # A paragraph may open bold and continue plain, line by line, when nothing else separates it
    runs_on = same_size and not had_room and goes_on
    if not (same_style or neither_marked or runs_on):
        return True
    both_centred = abs((line.x0 + line.x1) - (before.x0 + before.x1)) < 6 and abs(line.x0 - before.x0) > 4
    return had_room and not (both_centred and same_style)


def _split_run_in_title(lines, body):
    """Split "2.1. Dose. The dose was ..." into its emphasised title and the text that follows on the same line.

    Returns (lines of the title, lines of the text), or None.
    """
    words = [(w, l) for l in lines[:3] for w in l.words]
    if len(words) < 5:
        return None
    number = words[0][0].text
    is_part = bool(re.match(r"\d{1,2}\)$", number))               # "1) Data sets: ..." as the third level of I, A
    if not is_part and not SECTION_NUMBER.match(number):
        return None

    def title_length(is_emphasised):
        """Number of words up to the end of the title, or 0 if this emphasis marks none."""
        n = 1
        while n < len(words) and is_emphasised(words[n][0].style):
            n += 1
        title = " ".join(w.text for w, _ in words[1:n])
        is_title = 1 < n < len(words) and 3 < len(title) < 150 and title[0].isupper()
        return n if is_title and (not is_part or title[-1] in ":.") else 0
    n = title_length(lambda style: style.bold and not body.bold) or title_length(lambda style: style.italic and not body.italic)
    if not n:
        return None
    (last_word, title_line), (next_word, line) = words[n - 1], words[n]
    if line is not title_line:                   # the title fills its line: that is an ordinary heading
        return None
    at = next(i for i, w in enumerate(line.words) if w is next_word)
    if len(line.words) - at < 2 or last_word.text[-1] not in ".:" and len(words) - n < 6:
        return None
    title_part, text_part = Line(line.words[:at], line.page), Line(line.words[at:], line.page)
    title_part.col = text_part.col = line.col
    title_part.role = text_part.role = line.role
    position = lines.index(line)
    return lines[:position] + [title_part], [text_part] + lines[position + 1:]


def rejoin_rejected_titles(blocks):
    """Put titles cut from their paragraph back, where they turned out to be no headings."""
    for title, text in zip(blocks, blocks[1:]):
        if title.runin and not title.level:
            text.text = f"{title.text} {text.text}"
            text.lines = title.lines + text.lines
            text.nlines = len(text.lines)
            text.marker = title.marker
            title.dead = True


# ---- formulas ----------------------------------------------------------------------

def gather_formulas(blocks):
    """Put the scattered pieces of a displayed formula (limits, fractions, indexes) into one block.

    Their arrangement is lost in plain text either way; one line that says so little is easier to
    skip than thirty.
    """
    result, run = [], []

    def end_run():
        n_math = sum(1 for b in run if MATH.search(b.text))
        if len(run) >= 4 and n_math >= max(2, .25 * len(run)):
            formula = Block([l for b in run for l in b.lines])
            formula.text = " ".join(b.text for b in run)
            formula.body_size, formula.air = run[0].body_size, run[0].air
            formula.shared_row = True            # so that it is never taken for a heading
            result.append(formula)
        else:
            result.extend(run)
        run.clear()
    for b in blocks:
        if not _may_be_formula(b):
            end_run()
            result.append(b)
            continue
        if run:
            last = run[-1]
            far_below = b.lines[0].base - last.lines[-1].base > 3 * max(b.body_size, 6)
            if b.page != last.page or b.col != last.col or far_below:
                end_run()
        run.append(b)
    end_run()
    return result


def _may_be_formula(b):
    if b.item is not None or b.runin or b.distinct and b.bold or len(b.text) >= 160:
        return False
    has_long_word = re.search(r"[A-Za-z]{6}", b.text)
    has_two_words = re.search(r"[^\W\d_]{4,}\s+[^\W\d_]{3,}", b.text)
    is_list_item = b.marker and re.search(r"[A-Za-z]{3}", b.text)
    return not (has_long_word or has_two_words or is_list_item)
