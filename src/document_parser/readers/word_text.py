"""The text inside a Word paragraph: runs, fields, links, notes, symbols and equations."""
from __future__ import annotations

import re
from collections import Counter
from typing import NamedTuple

from ..model import SUP_OFF, SUP_ON
from ..structure.links import clean_url
from . import symbols
from .word_file import MC, VML, WP, A, M, R, W, font_name, is_on, to_int, value

MAX_NESTING = 60
# Deleted by a tracked change, not text, or a second copy of the same content
SKIPPED = frozenset([W + "del", W + "moveFrom", W + "pPr", W + "rPr", MC + "Fallback", W + "instrText", W + "delText"])
LINK_FIELD = re.compile(r'\s*(HYPERLINK|REF|PAGEREF|NOTEREF)\s+(?:(\\l)\s+)?"?([^"\s]+)')
HAS_SYMBOL = re.compile("[\uf000-\uf0ff]")


class Look(NamedTuple):
    size: float
    bold: bool
    italic: bool
    underline: bool


class Text(NamedTuple):
    """What one paragraph holds."""
    text: str
    looks: Counter          # Look -> number of characters
    images: list            # (relationship id, description)
    notes: list             # keys of the footnotes and endnotes it refers to
    boxes: list             # text box elements


class TextReader:
    """Reads paragraphs one after the other; some things go on from one to the next."""

    def __init__(self, styles, urls, relationships, skip_contents=True):
        self.styles, self.urls, self.relationships = styles, urls, relationships
        self.skip_contents = skip_contents
        self.is_cut = False                      # something was nested too deep to be read
        self.page = 1
        self.fields = []                         # open fields, innermost last: is it a table of contents?
        self.bookmarks = []                      # names met since they were last taken
        self.links = []                          # (words, url, bookmark), likewise
        self.notes = {}                          # ("footnote", id) -> text
        self.note_numbers = {}

    @property
    def in_contents(self):
        """Inside a table of contents, whose lines are not text of the document."""
        return self.skip_contents and any(self.fields)

    def read(self, paragraph, style_id=None) -> Text:
        return _ParagraphReader(self, style_id).read(paragraph)

    def read_notes(self, root, kind):
        for note in root if root is not None else ():
            if note.get(W + "type") in (None, "normal"):                       # others are separator lines
                paragraphs = [self.read(p).text.strip() for p in note.iter(W + "p")]
                self.notes[kind, note.get(W + "id")] = " ".join(paragraphs)
        self.page, self.fields, self.bookmarks, self.links = 1, [], [], []

    def note_number(self, key):
        """Notes are numbered in the order in which the text refers to them."""
        return self.note_numbers.setdefault(key, len(self.note_numbers) + 1)

    def take_bookmarks(self):
        taken, self.bookmarks = self.bookmarks, []
        return taken

    def take_links(self):
        taken, self.links = self.links, []
        return taken


class _ParagraphReader:
    def __init__(self, reader, style_id):
        self.reader, self.styles, self.style_id = reader, reader.styles, style_id
        self.pieces = []
        self.looks = Counter()
        self.images, self.notes, self.boxes = [], [], []
        self.fields = []                         # begun in this paragraph: [instruction, index of its first piece or None]

    def read(self, paragraph):
        self._walk(paragraph, 0)
        text = re.sub(r"\s+", " ", "".join(self.pieces)).replace(SUP_OFF + SUP_ON, "").strip()
        return Text(text, self.looks, self.images, self.notes, self.boxes)

    def _walk(self, element, depth):
        if depth > MAX_NESTING:
            self.reader.is_cut = True
            return
        for child in element:
            tag = child.tag
            if tag in SKIPPED:
                continue
            if tag == W + "r":
                self._read_run(child, depth)
            elif tag == M + "oMath":
                self._add_equation(child)
            elif tag == W + "txbxContent":
                self.boxes.append(child)
            elif tag == W + "bookmarkStart":
                self.reader.bookmarks.append(child.get(W + "name") or "")
            elif tag in (W + "hyperlink", W + "fldSimple"):
                start = len(self.pieces)
                self._walk(child, depth + 1)
                if tag == W + "fldSimple":
                    self._add_field_link(child.get(W + "instr") or "", start)
                else:
                    self._add_link(start, self.reader.urls.get(child.get(R + "id"), ""), child.get(W + "anchor") or "")
            else:
                self._walk(child, depth + 1)

    def _add_equation(self, element):
        text = equation(element)
        if text and not self.reader.in_contents:
            self.pieces.append(f" {text} ")
            self.looks[Look(self.styles.base_size, False, False, False)] += len(text)

    # ---- links and fields

    def _add_link(self, start, url, bookmark):
        """Everything read since piece number `start` leads to the url or bookmark."""
        words = re.sub(r"\s+", " ", "".join(self.pieces[start:])).strip()
        if words and (url or bookmark):
            self.reader.links.append((words, url, "" if url else bookmark))

    def _add_field_link(self, instruction, start):
        """HYPERLINK "https://...", HYPERLINK \\l "bookmark", REF bookmark"""
        match = LINK_FIELD.match(instruction)
        if not match:
            return
        kind, is_local, target = match.groups()
        if kind == "REF" or kind == "HYPERLINK" and is_local:
            self._add_link(start, "", target)
        elif kind == "HYPERLINK":
            bookmark = re.search(r'\\l\s+"?([^"\s]+)', instruction)
            self._add_link(start, clean_url(target), bookmark[1] if bookmark else "")

    def _read_field_marks(self, run):
        """A field is written as runs: begin, instruction, separate, the text it shows, end."""
        for child in run:
            if child.tag == W + "instrText":
                text = child.text or ""
                if self.reader.fields and re.match(r"\s*TOC\b", text):
                    self.reader.fields[-1] = True
                if self.fields:
                    self.fields[-1][0] += text
                continue
            if child.tag != W + "fldChar":
                continue
            mark = child.get(W + "fldCharType")
            if mark == "begin":
                self.reader.fields.append(False)
                self.fields.append(["", None])
                box = child.find(f"{W}ffData/{W}checkBox")
                if box is not None:
                    checked = is_on(box, "checked")
                    self.pieces.append("☒ " if (is_on(box, "default") if checked is None else checked) else "☐ ")
            elif mark == "separate" and self.fields:
                self.fields[-1][1] = len(self.pieces)
            elif mark == "end" and self.reader.fields:
                self.reader.fields.pop()
                if self.fields:
                    instruction, start = self.fields.pop()
                    if start is not None:
                        self._add_field_link(instruction, start)

    # ---- runs: pieces of text with one look

    def _read_run(self, run, depth):
        self._read_field_marks(run)              # they count even in hidden text
        properties = run.find(W + "rPr")
        run_style = value(properties, "rStyle")

        def is_set(tag, key):
            """Is the property on, in the run itself, its style, or the style of the paragraph?"""
            setting = is_on(properties, tag)
            if setting is None and run_style:
                setting = self.styles.get(run_style, key)
            return self.styles.get(self.style_id, key) if setting is None else setting

        def own_or_run_style(tag, key):
            return value(properties, tag) or (self.styles.get(run_style, key) if run_style else None)
        if is_set("vanish", "hidden") or self.reader.in_contents:
            return
        font = font_name(properties) or self.styles.get(run_style, "font") or self.styles.get(self.style_id, "font") or ""
        text = self._run_text(run, symbols.kind(font), depth)
        if not text:
            return
        if is_set("caps", "caps"):
            text = "".join(c if c in "µμ" else c.upper() for c in text)        # Μ would read as M: µg -> MG
        if text.strip() and (is_set("strike", "strike") or is_set("dstrike", "strike")):
            text = _wrap(text, "~~", "~~")
        if own_or_run_style("vertAlign", "vertical_align") == "superscript" and text.strip() and SUP_ON not in text:
            text = _wrap(text, SUP_ON, SUP_OFF)
        self.pieces.append(text)
        size = own_or_run_style("sz", "size") or self.styles.get(self.style_id, "size")          # in half points
        look = Look(to_int(size, 2 * self.styles.base_size) / 2,
                    *(bool(is_set(*names)) for names in (("b", "bold"), ("i", "italic"), ("u", "underline"))))
        self.looks[look] += len(text.strip())

    def _run_text(self, run, symbol_font, depth):
        reader, pieces = self.reader, []
        for child in run:
            tag = child.tag
            if tag == W + "t":
                text = child.text or ""
                if symbol_font is not None or HAS_SYMBOL.search(text):
                    text = "".join(c if c.isspace() else symbols.translate(ord(c), symbol_font) or c for c in text)
                pieces.append(text)
            elif tag in (W + "tab", W + "br", W + "cr", W + "ptab"):
                if tag == W + "br" and child.get(W + "type") == "page":
                    reader.page += 1
                pieces.append(" ")
            elif tag == W + "lastRenderedPageBreak":
                reader.page += 1
            elif tag == W + "ruby":              # East Asian text with its reading above it
                base, reading = ("".join(self._run_text(r, symbol_font, depth + 1) for r in child.findall(f"{W}{part}/{W}r"))
                                 for part in ("rubyBase", "rt"))
                pieces.append(f"{base}({reading})" if reading else base)
            elif tag == W + "noBreakHyphen":
                pieces.append("-")
            elif tag == W + "sym":
                code = _from_hex(child.get(W + "char"))
                meaning = symbols.translate(code, symbols.kind(child.get(W + "font") or ""))
                pieces.append(meaning or (chr(code) if 32 <= code < 0xE000 else ""))
            elif tag in (W + "footnoteReference", W + "endnoteReference"):
                key = tag[len(W):-len("Reference")], child.get(W + "id")
                if key in reader.notes:
                    self.notes.append(key)
                    pieces.append(f"{SUP_ON}{reader.note_number(key)}{SUP_OFF}")
            elif tag in (W + "drawing", W + "pict", W + "object", MC + "AlternateContent"):
                self._read_drawing(child, depth)
        return "".join(pieces)

    def _read_drawing(self, drawing, depth):
        pictures = [picture.get(R + "embed") for picture in drawing.iter(A + "blip")]
        pictures = pictures or [picture.get(R + "id") for picture in drawing.iter(VML + "imagedata")]          # the old way
        for relationship in pictures:
            if relationship in self.reader.relationships:
                about = next(drawing.iter(WP + "docPr"), None)
                self.images.append((relationship, (about.get("descr") or "") if about is not None else ""))
        self._walk(drawing, depth + 1)           # for text boxes


def _wrap(text, before, after):
    """Put marks around the text, inside its spaces."""
    core = text.strip()
    start = text.index(core)
    return text[:start] + before + core + after + text[start + len(core):]


def _from_hex(text):
    try:
        return int(text, 16)
    except (TypeError, ValueError):
        return 0


# ---- equations --------------------------------------------------------------------------

def equation(element, depth=0) -> str:
    """An equation on one line: (a)/(b), x^(2), x_(i), √(x), [1, 0; 0, 1]."""
    if depth > MAX_NESTING:
        return "".join(t.text or "" for t in element.iter(M + "t"))
    return "".join(_equation_part(child, depth) for child in element)


def _equation_part(element, depth):
    kind = element.tag.replace(M, "")

    def part(tag):
        child = element.find(M + tag)
        return "" if child is None else equation(child, depth + 1)

    def parts(parent, tag):
        return [equation(child, depth + 1) for child in parent.findall(M + tag)]

    def group(tag):
        text = part(tag)
        return text if re.fullmatch(r"[\w.]*", text) else f"({text})"

    def setting(path, default):
        child = element.find("/".join(M + tag for tag in path.split("/")))
        return default if child is None else child.get(M + "val", default)
    if kind == "t":
        return element.text or ""
    if kind == "f":
        return f"{group('num')}/{group('den')}"
    if kind == "sSup":
        return f"{part('e')}^{group('sup')}"
    if kind == "sSub":
        return f"{part('e')}_{group('sub')}"
    if kind == "sSubSup":
        return f"{part('e')}_{group('sub')}^{group('sup')}"
    if kind == "rad":
        degree = part("deg")
        return f"√{f'[{degree}]' if degree else ''}({part('e')})"
    if kind == "d":                              # in brackets
        inner = ", ".join(parts(element, "e"))
        return setting("dPr/begChr", "(") + inner + setting("dPr/endChr", ")")
    if kind == "nary":                           # sum, integral
        return f"{setting('naryPr/chr', '∫')}_{group('sub')}^{group('sup')} {part('e')}"
    if kind == "m":                              # a matrix
        return "[" + "; ".join(", ".join(parts(row, "e")) for row in element.findall(M + "mr")) + "]"
    if kind == "eqArr":                          # equations below each other
        return "; ".join(parts(element, "e"))
    if kind == "sPre":                           # indexes in front: ^(14)_(6)C
        return f"^({part('sup')})_({part('sub')}){part('e')}"
    if kind in ("limLow", "limUpp"):
        return f"{part('e')}{'_' if kind == 'limLow' else '^'}{group('lim')}"
    if kind == "func":
        name, argument = part("fName"), part("e")
        return f"{name} {argument}" if argument[:1].isalnum() else name + argument
    if kind == "acc":
        return part("e") + setting("accPr/chr", "\u0302")
    if kind == "bar":
        return part("e") + "\u0305"
    return "" if kind.endswith("Pr") else equation(element, depth + 1)
