"""PDFium to `Page` objects: words, lines, fills, images, links and tags of each page.

Everything is mapped to upright, top-left-origin coordinates here, so no later
stage has to care about /Rotate, crop boxes or sideways landscape tables.
"""
from __future__ import annotations

import ctypes as C
import re

import pypdfium2 as pdfium
import pypdfium2.raw as R

from ..structure.links import clean_url
from .pdf_fonts import Fonts
from .pdf_graphics import GraphicsReader
from .pdf_page import Page, Style, Word, is_under
from .pdf_text import TextReader

MAX_LINKS = 3000             # per page, the same for form fields
MAX_TAGS = 20_000            # per page
HIDDEN = 2                   # annotation flag


class Extractor:
    def __init__(self, document: pdfium.PdfDocument):
        self.document = document

    def page(self, index) -> Page:
        source = self.document[index]
        try:
            return self._read_page(source, index)
        finally:
            source.close()

    def _read_page(self, source, index):
        textpage = source.get_textpage()
        try:
            text = TextReader(textpage.raw, Fonts()).read()
        finally:
            textpage.close()
        geom = left, bottom, right, top = source.get_bbox()
        rotation = (source.get_rotation() // 90) % 4
        # A sideways table on an unrotated page: turn the page so that its text is upright.
        turn = _main_direction(text.angles, rotation)
        width, height = right - left, top - bottom
        if turn % 2:
            width, height = height, width
        to_point = _upright(turn, geom)

        def to_box(x0, y0, x1, y1):
            ax, ay = to_point(x0, y0)
            bx, by = to_point(x1, y1)
            return min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)

        page = Page(index, width, height)
        page.turn, page.geom, page.clipped, page.cut_off = turn, geom, text.clipped, text.cut_off
        _place_words(page, text.words, to_point, to_box)
        _add_form_fields(source.raw, page, to_box, self.document.formenv)
        self._add_links(source.raw, page, to_box)
        GraphicsReader(source.raw, page, to_box).read()
        _drop_redacted_words(page)
        self._roles(source.raw, page)
        return page

    # ---- links

    def _add_links(self, raw_page, page, to_box):
        """Clickable areas, with the words under them."""
        position, link = C.c_int(0), R.FPDF_LINK()
        for _ in range(MAX_LINKS):
            if not R.FPDFLink_Enumerate(raw_page, C.byref(position), C.byref(link)):
                break
            url, target = self._link_target(link)
            if not url and (not target or target[0] < 1):
                continue
            for area in _link_areas(link, to_box):
                left, top, right, bottom = area
                under = [w for w in page.words if top < w.base - .25 * w.style.size < bottom
                         and min(w.x1, right) - max(w.x0, left) > .5 * (w.x1 - w.x0)]
                if 0 < len(under) < 60:
                    under.sort(key=lambda w: (round(w.base), w.x0))
                    page.links.append((under, area, url, target))

    def _link_target(self, link):
        """(url, None) or ("", [page number, x, y]) with None for what the file does not say."""
        document = self.document.raw
        url, destination = "", R.FPDFLink_GetDest(document, link)
        if not destination:
            action = R.FPDFLink_GetAction(link)
            kind = R.FPDFAction_GetType(action) if action else None
            if kind == R.PDFACTION_URI:
                length = R.FPDFAction_GetURIPath(document, action, None, 0)
                buffer = C.create_string_buffer(max(1, min(length, 4000)))
                R.FPDFAction_GetURIPath(document, action, buffer, len(buffer))
                url = clean_url(buffer.value.decode("utf-8", "replace"))
            elif kind == R.PDFACTION_GOTO:
                destination = R.FPDFAction_GetDest(document, action)
        if url or not destination:
            return url, None
        target = [R.FPDFDest_GetDestPageIndex(document, destination) + 1, None, None]
        has_x, has_y, has_zoom = C.c_int(), C.c_int(), C.c_int()
        x, y, zoom = C.c_float(), C.c_float(), C.c_float()
        if R.FPDFDest_GetLocationInPage(destination, *map(C.byref, (has_x, has_y, has_zoom, x, y, zoom))):
            target[1] = x.value if has_x.value else None
            target[2] = y.value if has_y.value else None
        return "", target

    # ---- accessibility tags

    def _roles(self, raw_page, page):
        """Map marked-content ids to H1..H6 where the authoring tool tagged them."""
        tree = R.FPDF_StructTree_GetForPage(raw_page)
        if not tree:
            return
        n_visited = 0

        def visit(element, role, depth):
            nonlocal n_visited
            n_visited += 1
            if not element or depth > 40 or n_visited > MAX_TAGS:
                return
            kind = _utf16(lambda buffer, size: R.FPDF_StructElement_GetType(element, buffer, size))
            if re.fullmatch(r"H[1-6]?|Title", kind):
                role = kind
            if role:
                for k in range(R.FPDF_StructElement_GetMarkedContentIdCount(element)):
                    mcid = R.FPDF_StructElement_GetMarkedContentIdAtIndex(element, k)
                    if mcid >= 0:
                        page.roles[mcid] = role
            for k in range(R.FPDF_StructElement_CountChildren(element)):
                child = R.FPDF_StructElement_GetChildAtIndex(element, k)
                if child:
                    visit(child, role, depth + 1)
        try:
            for k in range(R.FPDF_StructTree_CountChildren(tree)):
                visit(R.FPDF_StructTree_GetChildAtIndex(tree, k), None, 0)
        finally:
            R.FPDF_StructTree_Close(tree)


# ---- coordinates ----------------------------------------------------------------

def _main_direction(angles, rotation):
    """Quarter turns that make most of the text horizontal: the page's own rotation unless the text disagrees."""
    counts = {angle: n for angle, n in angles.items() if angle is not None}
    if not counts:
        return rotation
    most = max(counts, key=counts.get)
    return most if counts[most] > max(40, 2 * counts.get(rotation, 0)) else rotation


def _upright(turn, geom):
    """Function that maps a point of the PDF to the upright page."""
    left, bottom, right, top = geom
    return (lambda x, y: (x - left, top - y),
            lambda x, y: (y - bottom, x - left),
            lambda x, y: (right - x, y - bottom),
            lambda x, y: (top - y, right - x))[turn]


# ---- text -------------------------------------------------------------------------

def _place_words(page, raw_words, to_point, to_box):
    """Sort the words into upright, sideways and upside-down ones."""
    seen = set()
    for raw in raw_words:
        box = to_box(raw.x0, raw.y0, raw.x1, raw.y1)
        if box[2] < 0 or box[3] < 0 or box[0] > page.width or box[1] > page.height:
            continue                             # off the page
        box = _clamp(box, page)
        # Fake bold and shadows draw the same word twice in (almost) the same place.
        key = (raw.text, round(box[0] / 1.5), round(box[1] / 1.5))
        if key in seen:
            continue
        seen.add(key)
        word = Word(raw.text, *box, to_point(*raw.origin)[1], raw.style, raw.glue)
        turned = 0 if raw.style.angle is None else (raw.style.angle - page.turn) % 4
        (page.words if turned == 0 else page.flipped if turned == 2 else page.side).append(word)


def _clamp(box, page, margin=50):
    """Broken fonts give words that are miles wide; later steps take time in proportion."""
    x0, y0, x1, y1 = box
    return max(x0, -margin), max(y0, -margin), min(x1, page.width + margin), min(y1, page.height + margin)


def _add_form_fields(raw_page, page, to_box, form):
    """What was typed into form fields and text notes; it is not part of the page's own text."""
    rect = R.FS_RECTF()
    for k in range(min(R.FPDFPage_GetAnnotCount(raw_page), MAX_LINKS)):
        annotation = R.FPDFPage_GetAnnot(raw_page, k)
        if not annotation:
            continue
        try:
            text = _annotation_text(annotation, form)
            if not text or not R.FPDFAnnot_GetRect(annotation, C.byref(rect)):
                continue
        finally:
            R.FPDFPage_CloseAnnot(annotation)
        box = to_box(rect.left, rect.bottom, rect.right, rect.top)
        size = max(4.0, min(11.0, .75 * (box[3] - box[1])))
        base = (box[1] + box[3]) / 2 + .35 * size
        # it sits on the baseline of the label beside it
        nearest = min((w.base for w in page.words), key=lambda y: abs(y - base), default=base)
        if abs(nearest - base) < .6 * size:
            base = nearest
        page.words.append(Word(text, *box, base, Style(size, False, False, 0, "", 0, -1), False))


def _annotation_text(annotation, form):
    kind = R.FPDFAnnot_GetSubtype(annotation)
    if R.FPDFAnnot_GetFlags(annotation) & HIDDEN:
        return ""

    def value(key):
        return _utf16(lambda buffer, size: R.FPDFAnnot_GetStringValue(
            annotation, key, _as_wide(buffer), size))
    if kind == R.FPDF_ANNOT_FREETEXT:
        text = value(b"Contents")
    elif kind == R.FPDF_ANNOT_WIDGET:
        state = value(b"AS")                     # check boxes and radio buttons have one
        if state:
            text = "☐" if state == "Off" else "☒"
        else:                                    # the value may be kept with a parent field, or be a list
            text = form and _field_value(annotation, form) or value(b"V")
    else:
        return ""
    return " ".join(text.split())


def _field_value(annotation, form):
    """The chosen options as they are shown, or what was typed."""
    chosen = []
    for k in range(min(R.FPDFAnnot_GetOptionCount(form, annotation), 1000)):
        if R.FPDFAnnot_IsOptionSelected(form, annotation, k):
            chosen.append(_utf16(lambda buffer, size: R.FPDFAnnot_GetOptionLabel(form, annotation, k, _as_wide(buffer), size)))
    return "; ".join(chosen) or _utf16(
        lambda buffer, size: R.FPDFAnnot_GetFormFieldValue(form, annotation, _as_wide(buffer), size))


def _drop_redacted_words(page):
    """Drop dark text under black boxes: a reader cannot see it, so neither should we repeat it."""
    redactions, hidden = [], set()
    turned = page.side + page.flipped
    for box in page.black:
        under = [w for w in page.words if is_under(w, box)] + [w for w in turned if is_under(w, box, is_upright=False)]
        n_light = sum(1 for w in under if _brightness(w.style.color) > 120)
        if n_light and n_light >= .5 * len(under):
            continue                             # white on black: a table header
        redactions.append(box)
        hidden.update(map(id, under))
    if redactions:
        page.fills = [f for f in page.fills if f[:4] not in redactions]
        page.words, page.side, page.flipped = ([w for w in words if id(w) not in hidden]
                                               for words in (page.words, page.side, page.flipped))
    page.black = redactions


def _brightness(color):
    return max(color >> 16, color >> 8 & 255, color & 255)


# ---- PDFium helpers -----------------------------------------------------------------

def _link_areas(link, to_box):
    """A long link has one area per line."""
    areas, quad, rect = [], R.FS_QUADPOINTSF(), R.FS_RECTF()
    for k in range(min(R.FPDFLink_CountQuadPoints(link), 50)):
        if R.FPDFLink_GetQuadPoints(link, k, C.byref(quad)):
            xs, ys = (quad.x1, quad.x2, quad.x3, quad.x4), (quad.y1, quad.y2, quad.y3, quad.y4)
            areas.append(to_box(min(xs), min(ys), max(xs), max(ys)))
    if not areas and R.FPDFLink_GetAnnotRect(link, C.byref(rect)):
        areas.append(to_box(rect.left, rect.bottom, rect.right, rect.top))
    return areas


def _as_wide(buffer):
    return C.cast(buffer, C.POINTER(R.FPDF_WCHAR)) if buffer else None


def _utf16(get):
    """Call a PDFium function that writes text into get(buffer, size) and returns the size it needs."""
    size = get(None, 0)
    if size <= 2:
        return ""
    buffer = C.create_string_buffer(size)
    get(buffer, size)
    return buffer.raw[:size - 2].decode("utf-16-le", "replace")


def bookmarks(document) -> list:
    """[(level from 1, title, page index or None)]"""
    marks = []
    try:
        for bookmark in document.get_toc(max_depth=12):
            title = " ".join((bookmark.get_title() or "").split())
            try:
                destination = bookmark.get_dest()
                page = destination.get_index() if destination else None
            except Exception:                    # a damaged entry should not cost us the others
                page = None
            if title:
                marks.append((bookmark.level + 1, title, page))
    except Exception:                            # nor a damaged outline the document
        pass
    return marks
