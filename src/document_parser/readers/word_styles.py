"""The styles and the automatic numbering of a Word file."""
from __future__ import annotations

import re

from .word_file import W, font_name, is_on, to_int, value


def outline_level(setting):
    """Word counts from 0, and 9 means body text. Returns the depth of the heading, or 0."""
    n = to_int(setting, 9)
    return n + 1 if n < 9 else 0


class Styles:
    """Looks up a property of a style, or of the styles it is based on."""

    def __init__(self, root):
        self.by_id = {}
        self.default = None                      # of paragraphs
        self.base_size = 10.0
        if root is None:
            return
        self.base_size = to_int(value(root.find(f"{W}docDefaults/{W}rPrDefault/{W}rPr"), "sz"), 20) / 2
        for style in root.iter(W + "style"):
            style_id = style.get(W + "styleId")
            self.by_id[style_id] = self._properties(style)
            if style.get(W + "type") == "paragraph" and style.get(W + "default") in ("1", "true"):
                self.default = style_id

    @staticmethod
    def _properties(style):
        paragraph, run = style.find(W + "pPr"), style.find(W + "rPr")
        numbering = paragraph.find(W + "numPr") if paragraph is not None else None
        return {
            "name": (value(style, "name") or "").lower(), "based_on": value(style, "basedOn"),
            "outline_level": value(paragraph, "outlineLvl"),
            "list_id": value(numbering, "numId"), "list_level": value(numbering, "ilvl"),
            "size": value(run, "sz"), "font": font_name(run), "vertical_align": value(run, "vertAlign"),
            "bold": is_on(run, "b"), "italic": is_on(run, "i"), "underline": is_on(run, "u"),
            "caps": is_on(run, "caps"), "strike": is_on(run, "strike"), "hidden": is_on(run, "vanish"),
        }

    def _with_ancestors(self, style_id):
        seen = set()
        while style_id in self.by_id and style_id not in seen:
            seen.add(style_id)
            yield self.by_id[style_id]
            style_id = self.by_id[style_id]["based_on"]

    def name(self, style_id):
        return self.by_id[style_id]["name"] if style_id in self.by_id else ""

    def get(self, style_id, key):
        return next((style[key] for style in self._with_ancestors(style_id) if style[key] not in (None, "")), None)

    def heading_level(self, style_id):
        """0 for body text, else the depth."""
        for style in self._with_ancestors(style_id):
            if style["outline_level"] is not None:
                return outline_level(style["outline_level"])
            match = re.fullmatch(r"heading (\d)", style["name"])
            if match:
                return int(match[1])
        return 0


# ---- numbering ---------------------------------------------------------------------------

def _letters(n):
    """1 -> a, 27 -> aa"""
    text = ""
    while n > 0:
        n, rest = divmod(n - 1, 26)
        text = chr(ord("a") + rest) + text
    return text


def _roman(n):
    text = ""
    for number, letters in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
                            (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= number:
            text, n = text + letters, n - number
    return text


NUMBER_FORMATS = {
    "lowerLetter": _letters, "upperLetter": lambda n: _letters(n).upper(),
    "lowerRoman": _roman, "upperRoman": lambda n: _roman(n).upper(),
    "decimalZero": lambda n: f"{n:02d}",
}
MAX_NUMBER = 100_000         # a hostile file must not ask for a Roman number of a billion


class _Level:
    """How one level of a list is numbered."""

    def __init__(self, element=None):
        self.start = to_int(value(element, "start"), 1)
        self.format = value(element, "numFmt", "decimal")
        self.text = value(element, "lvlText", "")                              # "%1.%2"
        self.is_legal = is_on(element, "isLgl")                                # all levels as plain numbers


class Numbering:
    """Word stores 'item of list 7, level 2' and computes '4.2.1' on screen; so do we."""

    def __init__(self, root, styles):
        self.layouts = {}                        # layout id -> {level: _Level}
        self.lists = {}                          # list id -> (layout id, {level: new start}, {level: own _Level})
        self.counters = {}                       # layout id -> {level: number of the last item}
        self.restarted = set()                   # (list id, level)
        if root is None:
            return
        for layout in root.findall(W + "abstractNum"):
            self.layouts[layout.get(W + "abstractNumId")] = {
                to_int(level.get(W + "ilvl")): _Level(level) for level in layout.findall(W + "lvl")}
        for numbered_list in root.findall(W + "num"):
            starts, own_levels = {}, {}
            for override in numbered_list.findall(W + "lvlOverride"):
                level, element = to_int(override.get(W + "ilvl")), override.find(W + "lvl")
                starts[level] = to_int(value(override, "startOverride"), None)
                if element is not None:
                    own_levels[level] = _Level(element)
            self.lists[numbered_list.get(W + "numId")] = value(numbered_list, "abstractNumId"), starts, own_levels
        for layout in root.findall(W + "abstractNum"):                         # "numbered as in this list style"
            other, *_ = self.lists.get(styles.get(value(layout, "numStyleLink"), "list_id"), (None,))
            if other in self.layouts and not self.layouts[layout.get(W + "abstractNumId")]:
                self.layouts[layout.get(W + "abstractNumId")] = self.layouts[other]

    def next(self, list_id, level):
        """The mark of the next item: (text, is it a bullet?), or None if the list is not known."""
        if list_id not in self.lists or list_id == "0":
            return None
        layout_id, starts, own_levels = self.lists[list_id]
        levels = {**self.layouts.get(layout_id, {}), **own_levels}
        if level not in levels:
            return None
        counter = self.counters.setdefault(layout_id, {})
        for restarted_level, start in starts.items():                          # applies when the list is first used
            if start is not None and (list_id, restarted_level) not in self.restarted:
                self.restarted.add((list_id, restarted_level))
                counter[restarted_level] = start - 1
        this = levels[level]
        counter[level] = counter.get(level, this.start - 1) + 1
        for deeper in [k for k in counter if k > level]:
            del counter[deeper]
        if this.format == "bullet":
            return "-", True
        if this.format == "none":
            return this.text, False

        def number(match):
            k = int(match[1]) - 1
            of_level = levels.get(k) or _Level()
            n = counter.setdefault(k, of_level.start)
            write = str if this.is_legal else NUMBER_FORMATS.get(of_level.format, str)
            return write(min(n, MAX_NUMBER))
        return re.sub(r"%(\d)", number, this.text), False
