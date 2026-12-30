"""Characters of a PDF page to words. Coordinates are still those of the PDF here."""
from __future__ import annotations

import ctypes as C
import math
from collections import Counter

import pypdfium2.raw as R

from . import symbols
from .pdf_page import Style

MAX_CHARS = 150_000          # per page; a dense printed page has about 10,000
SPACES = frozenset([0, 9, 10, 13, 32, 160, *range(0x2000, 0x200C), 0x3000, 0xFEFF])
HYPHENS = (2, 0xAD)          # PDFium's mark for a hyphen at the end of a line, and the soft hyphen
HYPHEN = ord("-")
UNREADABLE = 0xFFFD          # visible sign that a character could not be decoded
STROKED = 2                  # text that is filled and outlined, a way to fake bold
CUT_OFF = Style(0, False, False, 0, "", 0, -1)          # text outside its clipping area: on no page a reader sees


class RawWord:
    __slots__ = ("text", "x0", "y0", "x1", "y1", "origin", "style", "glue")

    def __init__(self, text, x0, y0, x1, y1, origin, style, glue):
        self.text, self.x0, self.y0, self.x1, self.y1 = text, x0, y0, x1, y1
        self.origin, self.style, self.glue = origin, style, glue               # origin: start of the baseline

    def distance_to(self, x0, y0, x1, y1):
        """(gap along the writing direction, shift across it) between this word and the next character."""
        angle = self.style.angle
        if angle == 0:
            return x0 - self.x1, abs(y0 - self.y0)
        if angle == 1:
            return y0 - self.y1, abs(x0 - self.x0)
        if angle == 2:
            return self.x0 - x1, abs(y0 - self.y0)
        if angle == 3:
            return self.y0 - y1, abs(x0 - self.x0)
        return 0, 0

    def add(self, char, x0, y0, x1, y1):
        self.text += char
        if x0 < self.x0:
            self.x0 = x0
        if y0 < self.y0:
            self.y0 = y0
        if x1 > self.x1:
            self.x1 = x1
        if y1 > self.y1:
            self.y1 = y1


class TextReader:
    """Reads the words of one page. After read():

    words: RawWord objects; angles: characters per writing direction;
    clipped: the page has more than MAX_CHARS characters; cut_off: some lie outside their clipping area.
    """

    def __init__(self, textpage, fonts):
        self.textpage, self.fonts = textpage, fonts
        n = R.FPDFText_CountChars(textpage)
        self.n, self.clipped = min(n, MAX_CHARS), n > MAX_CHARS
        self.glyph_id_fonts = {}                 # font name -> does its text consist of glyph ids?
        self.styles = {}                         # so that equal styles are one object
        self.cut_off = False
        self.words, self.angles = [], Counter()

    def read(self):
        while not self._read_words():            # each new try knows one more font
            pass
        return self

    def _read_words(self):
        """False if a font turned out to need another reading: then start again."""
        textpage, words, angles = self.textpage, [], Counter()
        get_code, get_object, get_box = R.FPDFText_GetUnicode, R.FPDFText_GetTextObject, R.FPDFText_GetLooseCharBox
        box, origin_x, origin_y = R.FS_RECTF(), C.c_double(), C.c_double()
        box_ref = C.byref(box)
        style_of_object = {}
        word = style = None                      # word: the one being built
        object_key = ""                          # of the text object that `style` belongs to
        after_space = True
        high_half = 0                            # first half of a character that takes two code units
        for i in range(self.n):
            code = get_code(textpage, i)
            if 0xD800 <= code < 0xDC00:
                high_half = code
                continue
            if 0xDC00 <= code < 0xE000:
                code = 0x10000 + ((high_half - 0xD800) << 10) + (code - 0xDC00) if high_half else UNREADABLE
                high_half = 0
            if code in SPACES:
                word, after_space = None, True
                continue
            text_object = get_object(textpage, i)
            if code < 32 or self.glyph_id_fonts:
                if code == 3 and self._learn_font(text_object):
                    return False
                if code == 3:
                    word, after_space = None, True
                    continue
                code = self._from_glyph_id(code, text_object)
            if code in HYPHENS:
                code = HYPHEN
            elif 0x7F <= code < 0xA0:
                code = UNREADABLE

            key = C.cast(text_object, C.c_void_p).value
            if key != object_key:
                object_key = key
                if key not in style_of_object:
                    hidden = text_object and _is_cut_off(text_object)
                    style_of_object[key] = CUT_OFF if hidden else self._style(i, text_object)
                if style_of_object[key] is not style:
                    word, style = None, style_of_object[key]
            if style is CUT_OFF:
                self.cut_off = True
                continue
            if not get_box(textpage, i, box_ref):
                continue
            x0, x1 = (box.left, box.right) if box.left <= box.right else (box.right, box.left)
            y0, y1 = (box.bottom, box.top) if box.bottom <= box.top else (box.top, box.bottom)
            char = chr(code)
            if style.symbol is not None or 0xF000 <= code <= 0xF0FF:
                char = _symbol(char, style, starts_word=word is None and bool(words))
                if not char:
                    continue
            if word is not None:
                gap, shift = word.distance_to(x0, y0, x1, y1)
                if gap > .22 * style.size or shift > .3 * style.size:
                    word, after_space = None, True
                elif gap < -.6 * style.size:
                    word = None
            if word is None:
                R.FPDFText_GetCharOrigin(textpage, i, C.byref(origin_x), C.byref(origin_y))
                word = RawWord(char, x0, y0, x1, y1, (origin_x.value, origin_y.value), style, not after_space)
                words.append(word)
                after_space = False
            else:
                word.add(char, x0, y0, x1, y1)
            angles[style.angle] += 1
        self.words, self.angles = words, angles
        return True

    # ---- fonts without a table of characters
    # Their text comes as numbers of glyphs. TrueType fonts mostly put "!" at 4, that is at ASCII - 29,
    # and from glyph 98 on they follow the upper half of the MacRoman character set.

    def _learn_font(self, text_object):
        """Code 3 is a space as a glyph id, or a stray control character. True if this font was new."""
        name = self.fonts.of(text_object).name
        if name in self.glyph_id_fonts:
            return False
        codes = [R.FPDFText_GetUnicode(self.textpage, i) for i in range(self.n)
                 if self.fonts.of(R.FPDFText_GetTextObject(self.textpage, i)).name == name]

        def n_common_letters(shift):
            return sum(1 for code in codes if 32 < code + shift < 128 and chr(code + shift) in "etaoinsrETAOINSR")
        self.glyph_id_fonts[name] = n_common_letters(29) >= n_common_letters(0)
        return True

    def _from_glyph_id(self, code, text_object):
        if code in HYPHENS:
            code = HYPHEN
        elif code < 32:
            return code + 29
        if not self.glyph_id_fonts.get(self.fonts.of(text_object).name):
            return code
        if code < 98:
            return code + 29
        return ord(bytes([code + 30]).decode("mac_roman")) if code < 226 else code

    # ---- style

    def _style(self, i, text_object):
        name, bold, italic = self.fonts.of(text_object) if text_object else ("", False, False)
        size, angle = R.FPDFText_GetFontSize(self.textpage, i), 0
        matrix = R.FS_MATRIX()
        if R.FPDFText_GetMatrix(self.textpage, i, C.byref(matrix)):
            scale = math.hypot(matrix.c, matrix.d)
            size *= scale or 1
            degrees = math.degrees(math.atan2(matrix.b, matrix.a)) % 360
            quarter_turns = round(degrees / 90) % 4
            error = abs((degrees - quarter_turns * 90 + 180) % 360 - 180)
            angle = quarter_turns if error < 3 else None
            if angle == 0 and abs(matrix.c) > .15 * scale:
                italic = True                    # upright letters, slanted
        color, mcid = 0, -1
        if text_object:
            r, g, b, a = C.c_uint(), C.c_uint(), C.c_uint(), C.c_uint()
            if R.FPDFPageObj_GetFillColor(text_object, r, g, b, a):
                color = r.value << 16 | g.value << 8 | b.value
            if R.FPDFTextObj_GetTextRenderMode(text_object) == STROKED:
                bold = True
            mcid = R.FPDFPageObj_GetMarkedContentID(text_object)
        size = round(size * 2) / 2 if size < 40 else round(size)
        key = (size, bold, italic, color, name, angle, mcid)
        if key not in self.styles:
            self.styles[key] = Style(*key)
        return self.styles[key]


def _symbol(char, style, starts_word):
    """The character a glyph of a symbol font stands for; "" for one that has no meaning by itself."""
    if starts_word and style.symbol is symbols.SYMBOL and char in "xyz":
        return "•"                               # subset fonts renumber glyphs; a lone x, y or z is the bullet
    meaning = None if char in symbols.DECODED else symbols.translate(ord(char), style.symbol)
    return char if meaning is None else meaning


def _is_cut_off(text_object):
    """Does the text lie outside its clipping area? A cropped figure still holds the page it was cut from."""
    clip = R.FPDFPageObj_GetClipPath(text_object)
    n_paths = R.FPDFClipPath_CountPaths(clip) if clip else 0
    if not 0 < n_paths < 50:
        return False
    left, bottom, right, top = (C.c_float() for _ in range(4))
    if not R.FPDFPageObj_GetBounds(text_object, left, bottom, right, top):
        return False
    x, y = C.c_float(), C.c_float()
    for path in range(n_paths):
        n_points = R.FPDFClipPath_CountPathSegments(clip, path)
        if not 3 < n_points < 200:
            continue
        xs, ys = [], []
        for k in range(n_points):
            if R.FPDFPathSegment_GetPoint(R.FPDFClipPath_GetPathSegment(clip, path, k), x, y):
                xs.append(x.value)
                ys.append(y.value)
        if not xs or max(xs) - min(xs) <= 1 or max(ys) - min(ys) <= 1:
            continue
        if right.value < min(xs) or left.value > max(xs) or top.value < min(ys) or bottom.value > max(ys):
            return True
    return False
