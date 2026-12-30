"""Names and styles of the fonts of a PDF."""
from __future__ import annotations

import ctypes as C
import re
from typing import NamedTuple

import pypdfium2.raw as R

NAMELESS = re.compile(r"(cidfont|font|tt|t|f|)[\W_]*f?\d*$", re.I)        # "F1", "CIDFont+F3"
BOLD = re.compile(r"bold|black|heavy|semibold|demi|[-,]bd|medi(?!um)|cmbx", re.I)
ITALIC = re.compile(r"ital|obli|[-,]it\b|cmti", re.I)
FLAG_ITALIC, FLAG_BOLD = 1 << 6, 1 << 18         # PDF 32000-1, table 123
MAX_FONT_FILE = 1 << 25
FONT_FILE_KINDS = (b"\0\1\0\0", b"true", b"OTTO")


class Font(NamedTuple):
    name: str
    bold: bool
    italic: bool


class Fonts:
    """Looks each font up once. Handles do not outlive their page, so make a new one per page."""

    def __init__(self):
        self.known = {}

    def of(self, text_object) -> Font:
        handle = R.FPDFTextObj_GetFont(text_object)
        key = C.cast(handle, C.c_void_p).value if handle else 0
        font = self.known.get(key)
        if font is None:
            font = self.known[key] = _read_font(handle) if handle else Font("", False, False)
        return font


def _read_font(handle):
    length = R.FPDFFont_GetBaseFontName(handle, None, 0)
    buffer = C.create_string_buffer(max(length, 1))
    R.FPDFFont_GetBaseFontName(handle, buffer, length)
    name = buffer.value.decode("utf-8", "replace").split("+")[-1]              # "ABCDEF+Arial"
    flags = max(R.FPDFFont_GetFlags(handle), 0)
    bold = bool(BOLD.search(name) or flags & FLAG_BOLD)
    italic = bool(ITALIC.search(name) or flags & FLAG_ITALIC)
    if NAMELESS.match(name):
        file_bold, file_italic = style_in_font_file(handle)
        bold, italic = bold or file_bold, italic or file_italic
    return Font(name, bold, italic)


def style_in_font_file(handle):
    """(bold, italic) as the embedded font file states it, for fonts the PDF gives no real name."""
    size = C.c_size_t()
    if not R.FPDFFont_GetFontData(handle, None, 0, size) or not 12 < size.value < MAX_FONT_FILE:
        return False, False
    buffer = (C.c_uint8 * size.value)()
    if not R.FPDFFont_GetFontData(handle, buffer, size.value, size):
        return False, False
    data = memoryview(buffer).cast("B")
    if bytes(data[:4]) not in FONT_FILE_KINDS:
        return False, False

    def number(at, length):
        return int.from_bytes(data[at:at + length], "big")
    n_tables = min(number(4, 2), 64)
    for entry in range(12, 12 + 16 * n_tables, 16):                           # the list of tables in the file
        if bytes(data[entry:entry + 4]) == b"head":
            mac_style = number(number(entry + 8, 4) + 44, 2)
            return bool(mac_style & 1), bool(mac_style & 2)
    return False, False
