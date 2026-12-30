"""What one PDF page holds, in upright coordinates that start at the top left."""
from __future__ import annotations

from . import symbols


class Style:
    """How a piece of text looks. `angle` counts quarter turns, None for any other angle."""
    __slots__ = ("size", "bold", "italic", "color", "font", "angle", "mcid", "symbol")

    def __init__(self, size, bold, italic, color, font, angle, mcid):
        self.size, self.bold, self.italic, self.color = size, bold, italic, color
        self.font, self.angle = font, angle
        self.mcid = mcid                         # "marked-content id": ties the text to an accessibility tag
        self.symbol = symbols.kind(font)


class Word:
    __slots__ = ("text", "x0", "y0", "x1", "y1", "base", "style", "glue", "sup")

    def __init__(self, text, x0, y0, x1, y1, base, style, glue):
        self.text, self.x0, self.y0, self.x1, self.y1 = text, x0, y0, x1, y1
        self.base, self.style = base, style      # y of the baseline
        self.glue = glue                         # touches the word before it
        self.sup = False                         # superscript

    def __repr__(self):
        return f"Word({self.text!r} {self.x0:.0f},{self.base:.0f})"


class Page:
    """Boxes are (left, top, right, bottom)."""

    def __init__(self, index, width, height):
        self.index, self.width, self.height = index, width, height
        self.turn, self.geom = 0, None           # how to get back to PDF space: quarter turns, page box
        self.words = []                          # upright
        self.side = []                           # at a right angle to the page (turned table headers)
        self.flipped = []                        # upside down
        self.hrules, self.vrules = [], []        # horizontal (y, x0, x1) and vertical (x, y0, y1) lines
        self.fills = []                          # filled boxes: (box..., colour)
        self.black = []                          # near-black ones that hide text: redactions
        self.ink = []                            # boxes of vector drawing
        self.images = []                         # boxes of raster images
        self.links = []                          # (words, box, url, (page, x, y))
        self.roles = {}                          # marked-content id -> H1 ... H6, Title
        self.cut_off = False                     # held text outside its clipping area
        self.clipped = False                     # held more characters than are read


def area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def overlap(a, b):
    """Area that two boxes share."""
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def contains(outer, inner, tolerance=3):
    return (outer[0] - tolerance <= inner[0] and outer[1] - tolerance <= inner[1]
            and outer[2] + tolerance >= inner[2] and outer[3] + tolerance >= inner[3])


def is_under(word, box, is_upright=True):
    """Would the box, if painted black, hide the word?"""
    y = word.base - .25 * word.style.size if is_upright else (word.y0 + word.y1) / 2
    return box[0] <= (word.x0 + word.x1) / 2 <= box[2] and box[1] <= y <= box[3]


def is_inside(word, box):
    x, y = (word.x0 + word.x1) / 2, (word.y0 + word.y1) / 2
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]
