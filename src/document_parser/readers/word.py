"""Word (.docx) to Document, using only the standard library.

Word files state their structure, so this mostly reads it: outline levels,
automatic numbering, merged cells, tracked changes. When an author faked
headings with bold text, the heading rules for PDFs are applied instead.
"""
from __future__ import annotations

import os
import posixpath
import re

from ..model import SUP_OFF, SUP_ON, Cell, Document, Figure, Link, Table
from ..structure.lines import PLAIN
from ..structure.links import clean_url
from ..structure.tables import flatten
from .word_file import DocxFile, W, is_on, to_int, value
from .word_styles import Numbering, Styles, outline_level
from .word_text import Look, TextReader
from .word_tree import WordBlock, build_document

MAX_NESTING = 40             # tables in tables, text boxes in text boxes
MAX_CELLS = 1_000_000        # rows x columns of one table
MAX_COLUMNS = 200            # that one cell may span or a row may leave out
MAX_IMAGES = 200 * 1024 * 1024
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".emf", ".wmf", ".svg", ".webp"}
TYPED_MARK = re.compile(r"^([-–•‣◦●○■□☐☑☒✓✗▪▫➢➤►❖*·\uf0b7\uf0a7\uf0d8]|\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)])\s+")
CONTENTS_STYLE = re.compile(r"toc \d|table of figures|toc heading")
WRAPPERS = frozenset(W + tag for tag in ("sdt", "sdtContent", "ins", "customXml"))


def parse_docx(source, images="reference", image_dir=None, **unsupported) -> Document:
    if images not in ("ignore", "reference", "extract"):
        raise ValueError("images must be 'ignore', 'reference' or 'extract'")
    if images == "extract" and not image_dir:
        raise ValueError("images='extract' needs image_dir")
    given = [option for option, setting in unsupported.items() if setting not in (None, False)]
    if given:
        raise TypeError(f"option(s) not available for Word files: {', '.join(sorted(given))}")
    file = DocxFile(source)
    try:
        def read(skip_contents):
            image_saver = _ImageSaver(file, image_dir) if images == "extract" else None
            reader = _Reader(file, image_saver, images != "ignore", skip_contents)
            return reader, reader.read()
        reader, blocks = read(skip_contents=True)
        if reader.text.in_contents:              # its field never ends, so everything after it was skipped
            reader, blocks = read(skip_contents=False)
        return build_document(blocks, reader.styles.base_size, reader.text.page, reader.warnings)
    except RecursionError:
        raise ValueError("this Word file is nested too deeply") from None
    finally:
        file.close()


class _Reader:
    """Turns the body of the file into a flat list of blocks."""

    def __init__(self, file, image_saver, keep_images, skip_contents):
        self.image_saver, self.keep_images = image_saver, keep_images
        self.warnings = image_saver.warnings if image_saver else []
        main = "word/document.xml"
        for relationship in _children(file.xml("_rels/.rels")):
            if relationship.get("Type", "").endswith("/officeDocument"):
                main = relationship.get("Target", main).lstrip("/")
        root = file.xml(main)
        self.body = root.find(W + "body") if root is not None else None
        folder = posixpath.dirname(main)
        urls, self.parts = {}, {}                # relationship id -> address, or name of the part
        names = {kind: f"{folder}/{kind}.xml" for kind in ("styles", "numbering", "footnotes", "endnotes")}
        for relationship in _children(file.xml(f"{folder}/_rels/{posixpath.basename(main)}.rels")):
            target = relationship.get("Target", "")
            if relationship.get("TargetMode") == "External":
                urls[relationship.get("Id")] = clean_url(target)
            else:
                is_absolute = target.startswith("/")
                name = target[1:] if is_absolute else posixpath.normpath(posixpath.join(folder, target))
                self.parts[relationship.get("Id")] = name
                kind = relationship.get("Type", "").rpartition("/")[2]
                if kind in names and name in file.names:
                    names[kind] = name
        self.styles = Styles(file.xml(names["styles"]))
        self.numbering = Numbering(file.xml(names["numbering"]), self.styles)
        self.text = TextReader(self.styles, urls, self.parts, skip_contents)
        for kind in ("footnote", "endnote"):
            self.text.read_notes(file.xml(names[kind + "s"]), kind)
        self.blocks = []

    def read(self):
        if self.body is None:
            raise ValueError("not a Word document (no document body found)")
        self._read_blocks(self.body)
        if self.text.is_cut:
            self.warnings.append("Text nested too deeply (tables in tables, or fields in fields) was left out.")
        n_embedded = sum(1 for _ in self.body.iter(W + "altChunk"))
        if n_embedded:
            self.warnings.append(f"{n_embedded} embedded document(s) of another format were left out.")
        return self.blocks

    def _read_blocks(self, parent, depth=0):
        if depth > MAX_NESTING:
            self.text.is_cut = True
            return
        for element in parent:
            tag = element.tag
            if tag == W + "p":
                self._read_paragraph(element, depth)
            elif tag == W + "tbl":
                self._read_table(element, depth)
            elif tag == W + "bookmarkStart":
                self.text.bookmarks.append(element.get(W + "name") or "")
            elif tag == W + "sdt":               # a content control
                gallery = element.find(f"{W}sdtPr/{W}docPartObj/{W}docPartGallery")
                content = element.find(W + "sdtContent")
                if gallery is not None and "Contents" in (gallery.get(W + "val") or ""):
                    self.text.page += sum(1 for _ in element.iter(W + "lastRenderedPageBreak"))
                elif content is not None:
                    self._read_blocks(content, depth + 1)
            elif tag in (W + "ins", W + "customXml", W + "smartTag", W + "moveTo"):
                self._read_blocks(element, depth + 1)

    # ---- paragraphs

    def _read_paragraph(self, element, depth):
        properties = element.find(W + "pPr")
        is_deleted = properties is not None and properties.find(f"{W}rPr/{W}del") is not None
        if is_deleted and next(element.iter(W + "t"), None) is None:
            return
        style_id = value(properties, "pStyle") or self.styles.default
        style_name = self.styles.name(style_id)
        if self.text.in_contents and self.styles.heading_level(style_id) and not style_name.startswith("toc"):
            self.text.fields = []                # the contents field was never closed
        was_in_contents = self.text.in_contents
        content = self.text.read(element, style_id)
        if not content.text and (was_in_contents or self.text.in_contents) or CONTENTS_STYLE.fullmatch(style_name):
            return

        own_level = value(properties, "outlineLvl")
        level = self.styles.heading_level(style_id) if own_level is None else outline_level(own_level)
        list_mark, list_level = self._list_mark(properties, style_id, level, bool(content.text or content.images))
        if content.text:
            self._add_text(content, style_name, level, list_mark, list_level)
        for relationship, description in content.images if self.keep_images else ():
            figure = Figure(self.text.page, (), text=description)
            if self.image_saver:
                figure.path = self.image_saver.save(self.parts[relationship])
            self.blocks.append(WordBlock(page=figure.page, item=figure))
        for key in content.notes:
            note = WordBlock(f"{SUP_ON}{self.text.note_number(key)}{SUP_OFF} {self.text.notes[key]}", self.text.page)
            note.style = "footnote"
            self.blocks.append(note)
        for box in content.boxes:
            self._read_blocks(box, depth + 1)

    def _list_mark(self, properties, style_id, heading_level, has_content):
        """((text, is it a bullet?) or None, level in the list from 0)"""
        numbering = properties.find(W + "numPr") if properties is not None else None
        list_id = value(numbering, "numId") or self.styles.get(style_id, "list_id")
        if not list_id:
            return None, 0
        level = value(numbering, "ilvl") or self.styles.get(style_id, "list_level")
        level = max(heading_level - 1, 0) if level is None else to_int(level)
        return self.numbering.next(list_id, level) if has_content else None, level

    def _add_text(self, content, style_name, level, list_mark, list_level):
        looks = content.looks
        n_chars = sum(looks.values()) or 1

        def mostly(attribute):
            return sum(n for look, n in looks.items() if getattr(look, attribute)) > .85 * n_chars
        block = WordBlock(content.text, self.text.page)
        main_look = looks.most_common(1)[0][0] if looks else Look(self.styles.base_size, False, False, False)
        block.size = block.body_size = main_look.size
        block.bold, block.italic, block.underline = mostly("bold"), mostly("italic"), mostly("underline")
        block.level, block.style = level, style_name
        block.bookmarks, block.links = self.text.take_bookmarks(), self.text.take_links()

        mark, is_bullet = list_mark or ("", False)
        mark = mark.strip()
        typed = TYPED_MARK.match(content.text)
        if mark and level and not is_bullet:
            block.text = f"{mark} {content.text}"
        elif mark:
            block.marker, block.list_level = mark, list_level
        elif typed and not level:                # a list made by hand
            is_plain = typed[1] in PLAIN or ord(typed[1][0]) > 0xE000
            block.marker, block.text = "-" if is_plain else typed[1], content.text[typed.end():]
        self.blocks.append(block)

    # ---- tables

    def _read_table(self, element, depth):
        first_page = self.text.page
        # links met so far belong to the text around the table
        outer_links = self.text.take_links()
        block = WordBlock(page=first_page)
        cells, n_rows, n_cols, n_header_rows = [], 0, 0, 0
        merging = {}                             # column -> cell that may go on in the next row
        rows = (row for row in _unwrap(element, "tr") if row.find(f"{W}trPr/{W}del") is None)
        for i, row in enumerate(rows):
            properties = row.find(W + "trPr")
            if is_on(properties, "tblHeader") and n_header_rows == i:
                n_header_rows += 1
            j = min(to_int(value(properties, "gridBefore")), MAX_COLUMNS)
            for source in _unwrap(row, "tc"):
                cell_properties = source.find(W + "tcPr")
                merge = cell_properties.find(W + "vMerge") if cell_properties is not None else None
                n_spanned = max(1, min(to_int(value(cell_properties, "gridSpan"), 1), MAX_COLUMNS))
                text, links = self._read_cell(source, depth, block)
                if merge is not None and merge.get(W + "val") != "restart" and j in merging:
                    cell = merging[j]
                    cell.rowspan = i - cell.row + 1
                    if text:
                        cell.raw = f"{cell.raw} {text}".strip()
                        cell.links += links
                else:
                    cell = Cell(i, j, text, 1, n_spanned, links)
                    cells.append(cell)
                    for column in range(j, j + n_spanned):
                        merging.pop(column, None)
                    if merge is not None:
                        merging[j] = cell
                j += n_spanned
            n_rows, n_cols = i + 1, max(n_cols, j)
            if n_rows * n_cols > MAX_CELLS:
                raise ValueError(f"a table of {n_rows} x {n_cols} cells; refusing to build it")
        if not 0 < n_header_rows < n_rows:       # some files mark every row as header
            n_header_rows = 1
        block.item = Table(first_page, (), n_rows, n_cols, cells, n_header_rows)
        block.item.pages, block.item.method = list(range(first_page, self.text.page + 1)), "word"
        self.text.links = outer_links
        self.blocks.append(block)

    def _read_cell(self, element, depth, table_block):
        """(text, links) of a cell; what is nested in it is flattened into the text."""
        outer_blocks, self.blocks = self.blocks, []
        self._read_blocks(element, depth + 1)
        inner_blocks, self.blocks = self.blocks, outer_blocks
        texts, links = [], []
        for b in inner_blocks:
            if b.item is None:
                texts.append(f"{b.marker} {b.text}" if b.marker else b.text)
                links += [Link(*link) for link in b.links]
                table_block.bookmarks += b.bookmarks
            elif isinstance(b.item, Table):
                texts.append(flatten(b.item))
            else:
                table_block.figures.append(b.item)
        return " ".join(text for text in texts if text), links


def _children(element):
    return element if element is not None else ()


def _unwrap(element, tag):
    """Children with this tag, also inside content controls and tracked insertions."""
    for child in element:
        if child.tag == W + tag:
            yield child
        elif child.tag in WRAPPERS:
            yield from _unwrap(child, tag)


class _ImageSaver:
    def __init__(self, file, folder):
        self.file, self.folder, self.warnings = file, folder, []
        self.saved = {}                          # name of the part -> path or None
        self.n_bytes = 0

    def save(self, name):
        """Write an image of the file into the folder. Returns its path, or None if it was not written."""
        if name not in self.saved:
            self.saved[name] = self._write(name)
        return self.saved[name]

    def _write(self, name):
        extension = posixpath.splitext(name)[1].lower()
        if extension not in IMAGE_TYPES or self.n_bytes >= MAX_IMAGES:
            return None
        try:
            data = self.file.read(name, MAX_IMAGES, max_ratio=MAX_IMAGES)      # a white bitmap compresses extremely well
        except ValueError as e:
            self.warnings.append(f"An image was not written: {e}")
            return None
        if not data:
            return None
        self.n_bytes += len(data)
        if self.n_bytes >= MAX_IMAGES:
            self.warnings.append("Images add up to more than 200 MB; the remaining ones were not written.")
        os.makedirs(self.folder, exist_ok=True)
        # our own file name: the one inside the archive is not trusted
        n_written = sum(1 for path in self.saved.values() if path)
        path = os.path.join(self.folder, f"image{n_written + 1:04d}{extension}")
        with open(path, "wb") as f:
            f.write(data)
        return path
