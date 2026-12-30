"""PDF to Document. `parse_pdf` opens the file; `_Reader` runs the steps in order."""
from __future__ import annotations

import os
import re
import threading
from collections import Counter

import pypdfium2 as pdfium

from ..model import Document, Figure, Paragraph, Table, plain
from ..structure import tables as T
from ..structure.blocks import Block
from ..structure.columns import find_columns, lines_in_order
from ..structure.contents import TocEntry, read_toc
from ..structure.furniture import strip_furniture, strip_line_numbers
from ..structure.headings import find_headings
from ..structure.lines import Line, join_words, rows_of
from ..structure.links import attach_pdf_links, finish_links, set_anchors
from . import pdf_figures as F
from .pdf_blocks import Hyphens, Slot, gather_formulas, make_blocks, rejoin_rejected_titles
from .pdf_extract import Extractor, bookmarks
from .pdf_page import Page, area, contains, is_inside
from .pdf_text import MAX_CHARS
from .pdf_tree import build_tree, find_title

# Letters no ordinary document uses in bulk: phonetic blocks, private use, replacement characters.
ODD_LETTERS = re.compile("[\u0250-\u02af\u1d00-\u1dff\u2c60-\u2c7f\ua700-\ua7ff\ue010-\uf8ff\ufffd]")

_PDFIUM = threading.Lock()          # PDFium is not thread-safe


def parse_pdf(source, password=None, images="reference", image_dir=None, image_dpi=150,
              keep_headers=False, pages=None) -> Document:
    if images not in ("ignore", "reference", "extract"):
        raise ValueError("images must be 'ignore', 'reference' or 'extract'")
    if images == "extract" and not image_dir:
        raise ValueError("images='extract' needs image_dir")
    if not 10 <= image_dpi <= 600:
        raise ValueError("image_dpi must be between 10 and 600")
    if isinstance(source, bytearray):
        source = bytes(source)
    elif isinstance(source, os.PathLike):
        source = os.fspath(source)
    with _PDFIUM:
        try:
            pdf = pdfium.PdfDocument(source, password=password)
        except pdfium.PdfiumError as e:
            raise ValueError(f"cannot open this PDF: {e}") from None
        try:
            _open_forms(pdf)
            document, page_objects = _read(pdf, images, keep_headers, pages)
            if images == "extract":
                F.save(pdf, document, {p.index: p for p in page_objects}, image_dir, image_dpi)
            return document
        finally:
            pdf.close()


def _open_forms(pdf):
    """Needed to read what was filled in; the rest of a file with damaged forms is still worth reading."""
    try:
        pdf.init_forms()
    except pdfium.PdfiumError:
        pass


def _read_pages(pdf, wanted):
    """(pages, numbers of those that PDFium cannot open, which stay empty)"""
    extractor, pages, unreadable = Extractor(pdf), [], []
    for index in wanted:
        try:
            pages.append(extractor.page(index))
        except pdfium.PdfiumError:
            pages.append(Page(index, 612, 792))
            unreadable.append(index + 1)
    if len(unreadable) == len(pages):
        raise ValueError("cannot read any page of this PDF; the file is damaged")
    return pages, unreadable


def _read(pdf, images, keep_headers, only_pages):
    """(Document, pages as extracted)"""
    n_pages = len(pdf)
    wanted = range(n_pages) if only_pages is None else sorted({n - 1 for n in only_pages if 1 <= n <= n_pages})
    if only_pages is not None and not wanted:
        raise ValueError(f"none of the requested pages exist; the file has pages 1 to {n_pages}")
    pages, unreadable = _read_pages(pdf, wanted)
    warnings = _page_warnings(pages)
    if unreadable:
        warnings.append(f"Page(s) {_ranges(unreadable)} are damaged and were left out.")
    grids = [T.find_grids(p) for p in pages]
    strip_line_numbers(pages, grids)
    if not keep_headers:
        strip_furniture(pages, [[g.bbox for g in page_grids] for page_grids in grids])
    contents = read_toc(pages)
    hyphens = Hyphens(pages)

    lines_by_page, turned_text, redacted = [], [], []
    for page, page_grids in zip(pages, grids):
        reader = _PageReader(page, page_grids, hyphens.vocabulary, images)
        lines_by_page.append(reader.lines())
        turned_text += [(len(lines_by_page) - 1, text) for text in reader.turned_text]
        if reader.is_redacted:
            redacted.append(page.index + 1)
        _free_memory(page, keep_words=images == "extract")
    if redacted:
        warnings.append(f"Blacked-out areas on page(s) {_ranges(redacted)}; any text beneath them was left out.")
    _add_turned_text(turned_text, pages, lines_by_page)

    body = _body_style(lines_by_page)
    leading = _usual_leading(lines_by_page, body)
    blocks = gather_formulas([b for lines in lines_by_page for b in make_blocks(lines, body, leading, hyphens)])
    title = find_title(blocks, body, contents, n_pages)
    marks = [TocEntry(text, "", 0, level=level, page=page) for level, text, page in bookmarks(pdf)]
    first_page = pages[0].index if pages else 0
    first_page_prose = any(b.page == first_page and _is_prose(b) for b in blocks)
    find_headings(blocks, body, marks, contents, n_pages, first_page_prose)
    rejoin_rejected_titles(blocks)

    document = Document(build_tree(blocks, body, hyphens), title, n_pages, warnings)
    set_anchors(document)
    attach_pdf_links(document, pages)
    finish_links(document)
    return document, pages


# ---- warnings -----------------------------------------------------------------------

def _page_warnings(pages):
    def numbers(condition):
        return [p.index + 1 for p in pages if condition(p)]

    def is_unreadable(page):
        text = "".join(w.text for w in page.words)
        return len(ODD_LETTERS.findall(text)) > max(15, .02 * len(text))
    warnings = []
    scanned = numbers(lambda p: not p.words and p.images)
    if scanned:
        warnings.append(f"No text layer on {len(scanned)} page(s) (scanned?): {_ranges(scanned)}. OCR is out of scope.")
    cut_off = numbers(lambda p: p.cut_off)
    if cut_off:
        warnings.append(f"Text beyond the edge of its frame on page(s) {_ranges(cut_off)} was left out: "
                        "it is in the file but not visible on the page.")
    too_long = numbers(lambda p: p.clipped)
    if too_long:
        warnings.append(f"Page(s) {_ranges(too_long)} hold more than {MAX_CHARS} characters; the rest of the text on them was left out.")
    unreadable = numbers(is_unreadable)
    if unreadable:
        warnings.append(f"Unreadable characters on page(s) {_ranges(unreadable)}: a font in the file maps its letters to the "
                        "wrong characters, so copying text from any viewer gives the same result.")
    return warnings


def _ranges(numbers):
    """[1, 2, 3, 7] -> '1-3, 7'"""
    parts, start = [], numbers[0]
    for number, following in zip(numbers, numbers[1:] + [None]):
        if following != number + 1:
            parts.append(str(number) if start == number else f"{start}-{number}")
            start = following
    return ", ".join(parts)


# ---- one page -------------------------------------------------------------------------

class _PageReader:
    """Takes the tables and figures out of a page, then puts what is left into lines.

    self.words are the words nothing has used yet. The order of the steps matters: what is
    certain (drawn tables) goes first, and what is a guess (aligned text) last.
    """

    def __init__(self, page, grids, vocabulary, images):
        self.page, self.vocabulary, self.images = page, vocabulary, images
        self.words = page.words
        self.items = []                          # tables and figures found
        self.table_boxes = []
        drawings = F.drawings(page, grids) + _figures_by_caption(page, grids)
        self._read_drawn_tables([g for g in grids if not any(contains(d, g.bbox) for d in drawings)])
        figures = F.figures(page, drawings, self.table_boxes)
        self.is_redacted = any(not _is_part_of_drawing(box, figures) for box in page.black)
        self._read_figures(figures)
        for table, words in T.tables_between_rules(page, self.words, self.table_boxes + figures):
            self._add_table(table, words)
        self.turned_text = _turned_text(page, [item for item in self.items if isinstance(item, Table)])
        if self.words:
            gutters, _ = find_columns(rows_of(self.words), min(w.x0 for w in self.words), max(w.x1 for w in self.words))
            for table, words in T.aligned_tables(self.words, gutters):
                self._add_table(table, words)

    def _use(self, words):
        used = set(map(id, words))
        self.words = [w for w in self.words if id(w) not in used]

    def _add_table(self, table, words):
        self._use(words)
        self.table_boxes.append(table.bbox)
        self.items.append(table)

    def _read_drawn_tables(self, grids):
        page = self.page
        insets = {}                              # box of a table -> [(table inside it, its words)]
        for grid in sorted(grids, key=lambda g: area(g.bbox)):                 # the inner ones first
            inner = insets.get(grid.bbox, ())
            inner_texts = [(t.bbox, T.flatten(t).strip()) for t, _ in inner]
            table, words = T.table_from_grid(grid, self.words, self.vocabulary, page.side, page.turn, bool(page.black), inner_texts)
            for (inner_table, inner_words), (_, text) in zip(inner, inner_texts):
                if table is None or not any(text in c.raw for c in table.cells):
                    self._add_table(inner_table, inner_words)                  # it found no place in the outer one
            if table is None or table.n_rows == 1 and T.highlighted_row(page, grid.bbox):
                continue
            host = self._host_of(grid, grids)
            if host is not None and table.n_rows > 1 and table.n_cols > 1:
                insets.setdefault(host.bbox, []).append((table, words))
                self._use(words)
            elif not any(contains(box, grid.bbox) for box in self.table_boxes):
                self._add_table(table, words + T.add_heads_above(table, self.words, page.hrules))

    def _host_of(self, grid, grids):
        """The smallest grid around this one, if that is itself a table."""
        around = [g for g in grids if g is not grid and contains(g.bbox, grid.bbox, 1)
                  and area(g.bbox) > 1.15 * area(grid.bbox) and len(g.h) + len(g.v) > 4]
        if not around:
            return None
        host = min(around, key=lambda g: area(g.bbox))
        return host if T.table_from_grid(host, self.words)[0] is not None else None

    def _read_figures(self, boxes):
        number = self.page.index + 1
        for box in boxes:
            rows = rows_of([w for w in self.words if is_inside(w, box)])
            labels = []
            if not F.is_prose(rows):             # running text over a background picture stays text
                labels = [join_words(row) for row in rows]
                self._use([w for row in rows for w in row])
            if self.images != "ignore":
                self.items.append(Figure(number, box, text=plain("\n".join(labels))))
            elif labels:                         # the picture is unwanted, what it says is not lost
                self.items.append(Paragraph(number, box, "Text in figure: " + "; ".join(labels)))

    def lines(self):
        """Lines, tables and figures in reading order."""
        page = self.page
        for item in self.items:
            item.page = page.index + 1
            if isinstance(item, Table):
                item.pages, item.regions = [item.page], [(item.page, tuple(item.bbox))]
        lines, gutters = lines_in_order(page, self.words)
        _find_underlines(lines, page.hrules)
        for line in lines if page.roles else ():
            line.role = page.roles.get(line.words[0].style.mcid)
        return _insert_items(lines, [Slot(item, page.index) for item in self.items], gutters)


def _is_part_of_drawing(box, figures):
    """A black shape inside a much larger drawing is no redaction."""
    return any(contains(figure, box) and area(figure) > 3 * area(box) for figure in figures)


def _figures_by_caption(page, grids):
    """Boxes whose own caption calls them a figure (box-and-line diagrams look like grids)."""
    captions = []                                # (baseline, left, right, is a figure)
    for row in rows_of(page.words):
        kind = row[0].text.lower().rstrip(".")
        if kind in ("figure", "fig", "table") and len(row) > 1 and re.match(r"[\dA-Z]", row[1].text):
            captions.append((row[0].base, row[0].x0, row[-1].x1, kind != "table"))
    figures = []
    for grid in grids:
        x0, y0, x1, y1 = grid.bbox
        near = []                                # (distance, is a figure)
        for base, left, right, is_figure in captions:
            distance = base - y1 if base > y1 else y0 - base
            if 0 < distance < 45 and left < x1 and right > x0:
                near.append((distance, is_figure))
        if near and min(near)[1]:
            figures.append(grid.bbox)
    return figures


def _turned_text(page, tables):
    """Lines of sideways or upside-down text that no table has used."""
    texts_of_tables = [(table.bbox, " ".join(c.raw for c in table.cells)) for table in tables]

    def is_free(w):
        return not any(is_inside(w, box) and w.text in text for box, text in texts_of_tables)
    texts = []
    for angle in range(4):
        words = [w for w in page.side if w.style.angle == angle and is_free(w)]
        if words:
            texts += T.sideways_lines(words, page.turn)
    for row in reversed(rows_of([w for w in page.flipped if is_free(w)])):
        texts.append(" ".join(w.text for w in reversed(row)))
    return [text for text in texts if re.search(r"\w", text)]


def _find_underlines(lines, rules):
    """Set line.underline where a rule, or one rule per word, runs right below the text."""
    rules = sorted(rules)
    for line in lines:
        width = line.x1 - line.x0
        below = [(start, end) for y, start, end in rules if line.base - .5 <= y <= line.base + .32 * line.size]
        for start, end in below:
            if start <= line.x0 + 3 and end >= line.x1 - 3 and end - start < 1.05 * width + 6:
                line.underline = True
        covered = sum(min(end, line.x1) - max(start, line.x0) for start, end in below if end > line.x0 and start < line.x1)
        if .8 * width < covered < 1.05 * width + 6:
            line.underline = True


def _insert_items(lines, slots, gutters):
    """Insert tables and figures into the reading order."""
    ordered = list(lines)
    for slot in sorted(slots, key=lambda s: s.y0):
        above = [i for i, l in enumerate(ordered) if l.base <= slot.base]
        below = [i for i, l in enumerate(ordered) if l.base > slot.base]
        across = any(slot.x0 < x - 8 and slot.x1 > x + 8 for x in gutters)
        if not gutters:
            slot.col = -1
            position = below[0] if below else len(ordered)
        elif not across:
            slot.col = sum(1 for x in gutters if (slot.x0 + slot.x1) / 2 >= x)
            same_column = [i for i, l in enumerate(ordered) if l.col in (slot.col, -1)]
            after_column = same_column[-1] + 1 if same_column else len(ordered)
            position = next((i for i in same_column if ordered[i].base > slot.base), after_column)
        else:
            slot.col = -1
            if above and below and below[0] < above[-1]:
                # the columns run on around the item: everything above it is read first
                ordered = [ordered[i] for i in above] + [ordered[i] for i in below]
                position = len(above)
            else:
                position = below[0] if below else len(ordered)
        ordered.insert(position, slot)
    return ordered


def _free_memory(page, keep_words):
    """Drop what is not needed after this page is read, so that long files stay small in memory."""
    links = ((join_words(words).strip(" ,;:.)(]["), area, url, target) for words, area, url, target in page.links)
    page.links = [link for link in links if link[0]]
    page.words = page.side = page.flipped = [] if keep_words else None
    page.hrules = page.vrules = page.fills = page.ink = ()


# ---- the whole document ------------------------------------------------------------------

def _add_turned_text(turned_text, pages, lines_by_page):
    """Text at another angle goes to the end of its page, unless it is a mark repeated in the margins."""
    uses = Counter(text for _, text in turned_text)
    for n, text in turned_text:
        if uses[text] < 3 or uses[text] < .2 * len(pages):
            page = pages[n]
            box = (0, page.height, page.width, page.height)
            lines_by_page[n].append(Slot(Paragraph(page.index + 1, box, text), page.index))


def _body_style(lines_by_page):
    """The style most of the text has, as an empty Block."""
    looks, sizes = Counter(), Counter()          # weighted by the number of characters
    for lines in lines_by_page:
        for l in lines:
            if isinstance(l, Line):
                looks[l.size, l.bold, l.italic, l.color] += len(l.text)
                sizes[l.size] += len(l.text)
    body = Block()
    if looks:
        body.size = sizes.most_common(1)[0][0]
        of_that_size = [look for look in looks if look[0] == body.size]
        _, body.bold, body.italic, body.color = max(of_that_size, key=lambda look: looks[look])
    return body


def _usual_leading(lines_by_page, body):
    """Line spacing of the running text: the tightest that is common, not merely the most common one."""
    spacings = Counter()
    for lines in lines_by_page:
        for a, b in zip(lines, lines[1:]):
            if isinstance(a, Line) and isinstance(b, Line) and a.size == b.size == body.size and 0 < b.base - a.base < 3 * a.size:
                spacings[round((b.base - a.base) / a.size, 1)] += 1
    most = max(spacings.values(), default=0)
    return min((spacing for spacing, n in spacings.items() if n > .4 * most), default=1.2)


def _is_prose(b):
    return b.item is None and b.nlines >= 3 and len(b.text) > 200 and re.search(r"[a-z,] [a-z]+.*\.", b.text[:2000])
