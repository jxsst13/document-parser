"""Links and cross-references: from places in the file to sections of the document.

Two sources. Clickable links say exactly where they lead, so they always win. Printed references
("see Section 7.1.3") are linked only when exactly one section carries that number and the words
around them do not point to another document: a missing link costs a search, a wrong one misleads.
"""
from __future__ import annotations

import re
from collections import defaultdict

from ..model import Link, plain

MOST = 400          # links in one paragraph or cell; real pages have a few, and a hostile file must not cost minutes
SAFE = re.compile(r"^(https?://|mailto:)[^\s<>]+$", re.I)
_NUM = r"(?:\d{1,2}(?:\.\d{1,3}){0,6}[-–]\d{1,2}(?![\d.])|\d{1,2}(?:\.\d{1,3}){0,6}|[A-Z](?:\.?\d{1,2}){0,4}|[IVX]{1,5})"
REFERENCE = re.compile(rf"\b(sections?|sect?\.|appendix|appendices|annex|annexes|attachments?|tables?|figures?|figs?\.)\s+"
                       rf"({_NUM}(?!\w|\.\w)(?:\s*(?:,\s*and|,\s*or|,|and|or|&|to|through|[-–])\s*{_NUM}(?![\w%]|\.\w))*)", re.I)
ELSEWHERE = re.compile(r"^[\s,)\]]*(?:of|in|to|from)\s+(?:the\s+|an?\s+|their\s+|its\s+)?(?!(?:the\s+|this\s+|main\s+|current\s+|present\s+|study\s+|clinical\s+)*(?:protocol|document|synopsis|study\b(?!\s+(?:manual|guide|reference))))"
                       r"(?:[\w’'/-]+\s+){0,5}?(?:brochure|IB|SmPC|USPI|label(?:ing)?|insert|manual|guideline|guidance|regulations?|act|code|CFR|ICH|GCP|declaration|contract|agreement|SAP|plan|charter|appendix|ICF|form|policy|law|directive)\b", re.I)
BEFORE = re.compile(r"(?:CFR|ICH|GCP|E\d\s?\(R\d\)|brochure|SmPC|USPI|\bIB|guidelines?|\bact|\bAMG|directive|regulations?|label|insert|declaration|\bSAP|manual|clinical practice)[\s,(;:]*(?:\(?see\s+)?$", re.I)
KIND = {"sec": "section", "app": "appendix", "ann": "appendix", "att": "appendix", "tab": "table", "fig": "figure"}
HEAD = re.compile(rf"^(?:(section|appendix|annex|attachment)\s+)?({_NUM})(?=[.):\s–—-]|$)", re.I)
CAPTION = re.compile(rf"^(table|figure|fig\.?)\s*({_NUM})(?=[.:\s–—-]|$)", re.I)


def slugs(doc):
    """Give every section the anchor that GitHub, VS Code and most Markdown viewers derive from its heading."""
    used = {}
    for s in doc.root.walk():
        if not s.level:
            continue
        base = re.sub(r"[^\w\- ]", "", s.title.strip().lower()).replace(" ", "-") or "section"
        n, slug = used.get(base, 0), base
        while slug in used:
            n += 1
            slug = f"{base}-{n}"
        used[base] = n
        used.setdefault(slug, 0)
        s.id = slug


def _key(num):
    num = num.upper().rstrip(".").replace("–", "-")
    return re.sub(r"(\.0)+$", "", num)


def _numbers(doc):
    """(kind, number) -> sections that carry it, or that hold the table or figure so numbered."""
    out = defaultdict(list)
    for s in doc.root.walk():
        if s.level and (m := HEAD.match(s.title)) and (m[1] or re.match(r"\d", m[2])):
            kind = "section" if (m[1] or "section").lower() == "section" else "appendix"
            out[kind, _key(m[2])].append(s)
        for b in s.blocks:
            if b.kind in ("table", "figure") and b.caption and s.level and (m := CAPTION.match(b.caption)):
                out[KIND[m[1][:3].lower()], _key(m[2])].append(s)
    return out


def holders(doc):
    """(section, block, thing with .raw and .links): every piece of text that can hold a link."""
    for s in doc.root.walk():
        for b in s.blocks:
            if b.kind in ("paragraph", "list_item"):
                yield s, b, b
            elif b.kind == "table":
                for c in b.cells:
                    if c.raw:
                        yield s, b, c


def spans(raw, links):
    """Where the links stand in the text: [(start, end, link)], without overlaps, in order."""
    out, seen, busy = [], {}, bytearray(len(raw))
    for l in links[:MOST]:
        if l.raw not in seen:                 # the same words again: go on after the last place
            seen[l.raw] = re.finditer((r"(?<!\w)" if l.raw[:1].isalnum() else "") + re.escape(l.raw)
                                      + (r"(?!\w)" if l.raw[-1:].isalnum() else ""), raw)
        for m in seen[l.raw]:
            if 1 not in busy[m.start():m.end()]:
                busy[m.start():m.end()] = b"\1" * len(m[0])
                out.append((m.start(), m.end(), l))
                break
    return sorted(out, key=lambda t: t[:2])


def printed(doc):
    """Link the references that are only printed."""
    known = _numbers(doc)
    for s, b, h in holders(doc):
        raw = h.raw
        if len(raw) > 60000:
            continue
        busy = None
        for m in REFERENCE.finditer(raw):
            kind = KIND[m[1][:3].lower()]
            if ELSEWHERE.match(raw[m.end():m.end() + 90]) or BEFORE.search(raw[max(0, m.start() - 40):m.start()]):
                continue
            nums = []
            for n in re.finditer(_NUM + r"(?!\w)", m[2]):
                if "-" in _key(n[0]) and (kind, _key(n[0])) not in known:      # "Sections 5-7", not "Table 7.1-2"
                    cut = re.search("[-–]", n[0]).start()
                    nums += [(n.start(), n.start() + cut), (n.start() + cut + 1, n.end())] if "." not in n[0] or kind == "section" else []
                else:
                    nums.append(n.span())
            for k, (i, j) in enumerate(nums):
                to = known.get((kind, _key(m[2][i:j])), ())
                if len({id(t) for t in to}) != 1 or to[0] is s:
                    continue
                a, z = (m.start() if k == 0 else m.start(2) + i), m.start(2) + j
                if busy is None:
                    busy = bytearray(len(raw))
                    for p, q, _ in spans(raw, h.links):
                        busy[p:q] = b"\1" * (q - p)
                if 1 not in busy[a:z] and len(h.links) < MOST:
                    busy[a:z] = b"\1" * (z - a)
                    h.links.append(Link(raw[a:z], section=to[0].id, source="text"))


def finish(doc):
    """After explicit links are in place: add the printed ones and put them in reading order."""
    printed(doc)
    for _, _, h in holders(doc):
        if len(h.links) > 1:
            at = {id(l): a for a, _, l in spans(h.raw, h.links)}
            h.links = sorted((l for l in h.links if id(l) in at), key=lambda l: at[id(l)])


def clean_url(u):
    u = (u or "").strip()
    if u.lower().startswith("www."):
        u = "https://" + u
    return u if SAFE.match(u) and len(u) < 2000 else ""


# ---- PDF ------------------------------------------------------------------------

def attach_pdf(doc, pages):
    """Bring the links found on the pages to the text they belong to and the sections they lead to."""
    where = {p.index + 1: p for p in pages}
    heads = [s for s in doc.root.walk() if s.level and s.bbox]
    by_page = defaultdict(list)
    for s, b, h in holders(doc):
        if b.kind == "table":
            for pg, bb in b.regions:
                by_page[pg].append((bb, s, h))
        else:
            by_page[b.page].append((b.bbox, s, h))

    known = _numbers(doc)

    def target(text, page, x, y):
        if page not in where:
            return None
        # Many files aim links only roughly, at the top of the page or a line too high.
        # The number printed in the link tells which heading of that page is meant.
        m = REFERENCE.search(plain(text)) or re.match(r"()(\d{1,2}(?:\.\d{1,3})+)$", text)
        if m and (n := re.match(_NUM + r"(?!\w)", m[2])):
            named = known.get((KIND.get(m[1][:3].lower(), "section"), _key(n[0])), ())
            if len({id(t) for t in named}) > 1:
                named = [t for t in named if abs(t.page - page) <= 1]
            if named:
                return min(named, key=lambda t: abs(t.page - page))
        pg = where[page]
        if y is not None:
            left, bottom, right, top = pg.geom
            y = {0: top - y, 1: (x or 0) - left, 2: y - bottom, 3: right - (x or right)}[pg.turn]
        y = 0 if y is None or not 0 <= y <= pg.height else y
        near = [s for s in heads if s.page == page and y - 6 <= s.bbox[3] and s.bbox[1] <= y + 60]
        if near:
            return min(near, key=lambda s: abs(s.bbox[1] - y))
        return next((s for s in reversed(heads) if (s.page, s.bbox[1]) <= (page, y + 6)), None)
    for n, p in where.items():
        for text, box, url, dest in p.links:
            x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            link = Link(text, url=url)
            if not url:
                to = target(text, *dest)
                if to is None:
                    continue
                link.section = to.id
            here = [(not (bb and bb[0] - 3 <= x <= bb[2] + 3 and bb[1] - 3 <= y <= bb[3] + 3), k, s, h)
                    for k, (bb, s, h) in enumerate(by_page[n]) if text in h.raw]
            if not here and by_page.get(n - 1):              # a paragraph that began on the page before
                _, s, h = by_page[n - 1][-1]
                here = [(1, 0, s, h)] if text in h.raw else []
            for _, _, s, h in sorted(here, key=lambda t: t[:2]):
                if (link.section or None) == s.id:
                    break                                    # a link to the section it stands in
                if len(h.links) >= MOST:
                    continue
                had = spans(h.raw, h.links)
                if len(spans(h.raw, h.links + [link])) > len(had):
                    h.links.append(link)
                    break
