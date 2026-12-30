"""Links and cross-references: from places in the file to sections of the document.

Two sources. Clickable links say exactly where they lead, so they always win. Printed references
("see Section 7.1.3") are linked only when exactly one section carries that number and the words
around them do not point to another document: a missing link costs a search, a wrong one misleads.
"""
from __future__ import annotations

import re
from collections import defaultdict

from ..model import Link, plain

MAX_LINKS = 400          # in one paragraph or cell; real pages have a few, and a hostile file must not cost minutes
MAX_TEXT = 60000         # longer paragraphs are not searched for printed references
SAFE_URL = re.compile(r"^(https?://|mailto:)[^\s<>]+$", re.I)

# "7", "7.1.3", "4-1", "B", "B.2", "IV"
_NUMBER = r"(?:\d{1,2}(?:\.\d{1,3}){0,6}[-–]\d{1,2}(?![\d.])|\d{1,2}(?:\.\d{1,3}){0,6}|[A-Z](?:\.?\d{1,2}){0,4}|[IVX]{1,5})"
# "Section 7.1.3", "Tables 2, 3 and 5". Groups: 1 the word, 2 the numbers
REFERENCE = re.compile(rf"\b(sections?|sect?\.|appendix|appendices|annex|annexes|attachments?|tables?|figures?|figs?\.)\s+"
                       rf"({_NUMBER}(?!\w|\.\w)(?:\s*(?:,\s*and|,\s*or|,|and|or|&|to|through|[-–])\s*{_NUMBER}(?![\w%]|\.\w))*)", re.I)
# What follows a reference to another document: "... of the Investigator's Brochure", but not "... of this protocol"
OTHER_DOCUMENT_AFTER = re.compile(
    r"^[\s,)\]]*(?:of|in|to|from)\s+(?:the\s+|an?\s+|their\s+|its\s+)?"
    r"(?!(?:the\s+|this\s+|main\s+|current\s+|present\s+|study\s+|clinical\s+)*"
    r"(?:protocol|document|synopsis|study\b(?!\s+(?:manual|guide|reference))))"
    r"(?:[\w’'/-]+\s+){0,5}?"
    r"(?:brochure|IB|SmPC|USPI|label(?:ing)?|insert|manual|guideline|guidance|regulations?|act|code|CFR|ICH|GCP|declaration|"
    r"contract|agreement|SAP|plan|charter|appendix|ICF|form|policy|law|directive)\b", re.I)
# ... and what stands in front of one: "21 CFR Section 312"
OTHER_DOCUMENT_BEFORE = re.compile(
    r"(?:CFR|ICH|GCP|E\d\s?\(R\d\)|brochure|SmPC|USPI|\bIB|guidelines?|\bact|\bAMG|directive|regulations?|label|insert|"
    r"declaration|\bSAP|manual|clinical practice)[\s,(;:]*(?:\(?see\s+)?$", re.I)
# The first three letters of the word say what is meant.
KIND = {"sec": "section", "app": "appendix", "ann": "appendix", "att": "appendix", "tab": "table", "fig": "figure"}
NUMBERED_HEADING = re.compile(rf"^(?:(section|appendix|annex|attachment)\s+)?({_NUMBER})(?=[.):\s–—-]|$)", re.I)
NUMBERED_CAPTION = re.compile(rf"^(table|figure|fig\.?)\s*({_NUMBER})(?=[.:\s–—-]|$)", re.I)


def set_anchors(doc):
    """Give every section the anchor that GitHub, VS Code and most Markdown viewers derive from its heading."""
    times_used = {}
    for section in doc.root.walk():
        if not section.level:
            continue
        base = re.sub(r"[^\w\- ]", "", section.title.strip().lower()).replace(" ", "-") or "section"
        n, anchor = times_used.get(base, 0), base
        while anchor in times_used:
            n += 1
            anchor = f"{base}-{n}"
        times_used[base] = n
        times_used.setdefault(anchor, 0)
        section.id = anchor


def clean_url(url):
    """The address if it is safe to write into the output, else ""."""
    url = (url or "").strip()
    if url.lower().startswith("www."):
        url = "https://" + url
    return url if SAFE_URL.match(url) and len(url) < 2000 else ""


def text_holders(doc):
    """(section, block, holder): every piece of text that can hold a link. The holder has .raw and .links."""
    for section in doc.root.walk():
        for block in section.blocks:
            if block.kind in ("paragraph", "list_item"):
                yield section, block, block
            elif block.kind == "table":
                for cell in block.cells:
                    if cell.raw:
                        yield section, block, cell


class _Taken:
    """Which characters of a text already belong to a link."""

    def __init__(self, text):
        self.flags = bytearray(len(text))

    def is_free(self, start, end):
        return 1 not in self.flags[start:end]

    def take(self, start, end):
        self.flags[start:end] = b"\1" * (end - start)


def link_spans(raw, links):
    """Where the links stand in the text: [(start, end, link)], without overlaps, in order."""
    found, places, taken = [], {}, _Taken(raw)
    for link in links[:MAX_LINKS]:
        if link.raw not in places:               # the same words again: go on after the last place
            before = r"(?<!\w)" if link.raw[:1].isalnum() else ""
            after = r"(?!\w)" if link.raw[-1:].isalnum() else ""
            places[link.raw] = re.finditer(before + re.escape(link.raw) + after, raw)
        for match in places[link.raw]:
            if taken.is_free(*match.span()):
                taken.take(*match.span())
                found.append((*match.span(), link))
                break
    return sorted(found, key=lambda span: span[:2])


def finish_links(doc):
    """After explicit links are in place: add the printed ones and put them in reading order."""
    _link_printed_references(doc)
    for _, _, holder in text_holders(doc):
        if len(holder.links) > 1:
            holder.links = [link for _, _, link in link_spans(holder.raw, holder.links)]


# ---- printed references ------------------------------------------------------------

def _normal(number):
    """'4.0' and '4.' -> '4'"""
    return re.sub(r"(\.0)+$", "", number.upper().rstrip(".").replace("–", "-"))


def _numbered_sections(doc):
    """{(kind, number): sections that carry it, or that hold the table or figure so numbered}"""
    found = defaultdict(list)
    for section in doc.root.walk():
        if not section.level:
            continue
        match = NUMBERED_HEADING.match(section.title)
        if match and (match[1] or match[2][0].isdigit()):
            kind = "section" if (match[1] or "section").lower() == "section" else "appendix"
            found[kind, _normal(match[2])].append(section)
        for block in section.blocks:
            if block.kind in ("table", "figure") and block.caption:
                match = NUMBERED_CAPTION.match(block.caption)
                if match:
                    found[KIND[match[1][:3].lower()], _normal(match[2])].append(section)
    return found


def _link_printed_references(doc):
    sections = _numbered_sections(doc)
    for section, _, holder in text_holders(doc):
        raw = holder.raw
        if len(raw) > MAX_TEXT:
            continue
        taken = None
        for match in REFERENCE.finditer(raw):
            before, after = raw[max(0, match.start() - 40):match.start()], raw[match.end():match.end() + 90]
            if OTHER_DOCUMENT_AFTER.match(after) or OTHER_DOCUMENT_BEFORE.search(before):
                continue
            kind = KIND[match[1][:3].lower()]
            for n, (start, end) in enumerate(_split_numbers(match[2], kind, sections)):
                targets = sections.get((kind, _normal(match[2][start:end])), ())
                if len({id(t) for t in targets}) != 1 or targets[0] is section:
                    continue
                start, end = match.start(2) + start, match.start(2) + end
                if n == 0:
                    start = match.start()        # the first link includes the word "Section"
                if taken is None:
                    taken = _Taken(raw)
                    for a, b, _ in link_spans(raw, holder.links):
                        taken.take(a, b)
                if taken.is_free(start, end) and len(holder.links) < MAX_LINKS:
                    taken.take(start, end)
                    holder.links.append(Link(raw[start:end], section=targets[0].id, source="text"))


def _split_numbers(text, kind, sections):
    """(start, end) of each number in '5, 7.1 and 8-9'."""
    spans = []
    for match in re.finditer(_NUMBER + r"(?!\w)", text):
        number = match[0]
        is_range = "-" in _normal(number) and (kind, _normal(number)) not in sections
        if not is_range:
            spans.append(match.span())
        elif "." not in number or kind == "section":              # "Sections 5-7", not "Table 7.1-2"
            dash = match.start() + re.search("[-–]", number).start()
            spans += [(match.start(), dash), (dash + 1, match.end())]
    return spans


# ---- clickable links of a PDF ------------------------------------------------------

def attach_pdf_links(doc, pages):
    """Bring the links found on the pages to the text they belong to and the sections they lead to."""
    find_target = _Targets(doc, pages).find
    holders_on = defaultdict(list)               # page number -> [(box, section, holder)]
    for section, block, holder in text_holders(doc):
        for page, box in block.regions if block.kind == "table" else [(block.page, block.bbox)]:
            holders_on[page].append((box, section, holder))

    for page in pages:
        number = page.index + 1
        for text, box, url, destination in page.links:
            link = Link(text, url=url)
            if not url:
                target = find_target(text, *destination)
                if target is None:
                    continue
                link.section = target.id
            x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2

            def is_outside(b):
                return not (b and b[0] - 3 <= x <= b[2] + 3 and b[1] - 3 <= y <= b[3] + 3)
            # Text whose box holds the link comes first; the others are there because boxes are not exact.
            candidates = sorted(((is_outside(b), n, s, h) for n, (b, s, h) in enumerate(holders_on[number]) if text in h.raw),
                                key=lambda c: c[:2])
            if not candidates and holders_on.get(number - 1):     # a paragraph that began on the page before
                _, section, holder = holders_on[number - 1][-1]
                if text in holder.raw:
                    candidates = [(True, 0, section, holder)]
            for _, _, section, holder in candidates:
                if (link.section or None) == section.id:
                    break                        # a link to the section it stands in
                if len(holder.links) >= MAX_LINKS:
                    continue
                if len(link_spans(holder.raw, holder.links + [link])) > len(link_spans(holder.raw, holder.links)):
                    holder.links.append(link)
                    break


class _Targets:
    """Finds the section a clickable link leads to."""

    def __init__(self, doc, pages):
        self.pages = {p.index + 1: p for p in pages}
        self.sections = [s for s in doc.root.walk() if s.level and s.bbox]
        self.numbered = _numbered_sections(doc)

    def find(self, text, page, x, y):
        """page, x, y: where the link leads, in the coordinates of the file."""
        if page not in self.pages:
            return None
        return self._by_number(text, page) or self._by_position(page, x, y)

    def _by_number(self, text, page):
        """Many files aim links only roughly, at the top of the page or a line too high.

        The number printed in the link tells which heading of that page is meant.
        """
        match = REFERENCE.search(plain(text)) or re.match(r"()(\d{1,2}(?:\.\d{1,3})+)$", text)
        number = match and re.match(_NUMBER + r"(?!\w)", match[2])
        if not number:
            return None
        named = self.numbered.get((KIND.get(match[1][:3].lower(), "section"), _normal(number[0])), ())
        if len({id(s) for s in named}) > 1:
            named = [s for s in named if abs(s.page - page) <= 1]
        return min(named, key=lambda s: abs(s.page - page), default=None)

    def _by_position(self, page, x, y):
        target_page = self.pages[page]
        if y is not None:                        # from the bottom of the page as stored, to the top as shown
            left, bottom, right, top = target_page.geom
            y = {0: top - y, 1: (x or 0) - left, 2: y - bottom, 3: right - (x or right)}[target_page.turn]
        if y is None or not 0 <= y <= target_page.height:
            y = 0
        near = [s for s in self.sections if s.page == page and y - 6 <= s.bbox[3] and s.bbox[1] <= y + 60]
        if near:
            return min(near, key=lambda s: abs(s.bbox[1] - y))
        return next((s for s in reversed(self.sections) if (s.page, s.bbox[1]) <= (page, y + 6)), None)
