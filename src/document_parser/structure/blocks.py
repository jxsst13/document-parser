"""What the readers tell the structure steps about each paragraph, table and figure."""
from __future__ import annotations


class Block:
    """A paragraph with one style, or a table/figure in `item`."""
    __slots__ = (
        "item", "text", "page", "nlines",
        "size", "bold", "italic", "underline", "color",
        "body_size",                             # size of the running text around it
        "distinct",                              # looks different from the running text
        "air",                                   # has more white space above than lines of a paragraph have
        "apart",                                 # stands apart: short and centred, or with a bold opening
        "shared_row",                            # other text stands beside it
        "runin",                                 # a title cut from the start of a paragraph
        "marker",                                # its bullet or list number
        "tag",                                   # what the accessibility tags of the file call it
        "dead",                                  # its text was moved elsewhere
        "level",                                 # 0 for text, else the depth of a heading
        "source", "conf",                        # evidence for the level, and how sure it is
        "key", "depth",                          # used while headings are ranked
    )

    def __init__(self, text="", page=0, item=None):
        self.text, self.page, self.item, self.nlines = text, page, item, 0
        self.size = self.body_size = self.color = 0
        self.bold = self.italic = self.underline = False
        self.distinct = self.air = self.apart = self.shared_row = self.runin = self.dead = False
        self.marker = self.tag = self.key = None
        self.level, self.source, self.conf, self.depth = 0, "", 0., 0
