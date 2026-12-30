"""Heading detection and level inference.

A single cue is never reliable, so evidence is fused in order of authority:

1. explicit numbering ("4.2.1 Dose") states its own depth;
2. PDF bookmarks, the printed table of contents (its indentation *is* the
   hierarchy) and accessibility tags anchor individual headings;
3. every anchored heading teaches the level of its typographic style, and that
   mapping is applied to headings nothing anchors;
4. with no anchors at all, styles are ranked against each other from size,
   weight and, most usefully, nesting: if style A is repeatedly followed
   directly by style B, A is the parent.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter, defaultdict
from copy import copy
from difflib import SequenceMatcher

from ..model import SUP_ON, plain
from .layout import BULLET, join_words, rows_of

CAPTION = re.compile(r"^(supplement(ary|al)\s+)?(table|figure|fig\.?|exhibit|listing|scheme|algorithm)\s*"
                     r"([A-Z]?\d+([.\-–]\d+)*[a-z]?|[A-Z]|[IVX]+)\b\s*([.:|–—-]|$|\s+\S)", re.I)
NUMBER = re.compile(r"^(?:(section|appendix|annex|chapter|attachment)\s+)?((?:\d{1,3}|[A-Z])(?:\.\d{1,3})*(?:(?<=\d)\.[a-z](?=[.\s):]))?)([.):]?)(?:\s+(?=\S)|$)", re.I)
ROMAN = re.compile(r"^(?=[IVX])(X{0,3}(IX|IV|V?I{0,3}))\.\s+\S")
LETTER = re.compile(r"^[A-Z]\.\s+\S")
CONTENTS = re.compile(r"^(table\s+of\s+contents?|contents|(list|table)\s+of\s+(in-?text\s+)?(tables?|figures?|appendices|attachments|tables\s+and\s+figures|abbreviations.*))(\s*\(?(continued|cont.?d?)\)?)?:?$", re.I)
# back sections are often set smaller than the text, their heading included
BACK = re.compile(r"^(references?|bibliography|literature(\s+cited)?|works\s+cited|list\s+of\s+references)$", re.I)
# The sections nearly every report of a study has, and what usually follows them.
CORE = (("introduction", re.compile(r"(introduction|background)$", re.I)),
        ("methods", re.compile(r"((materials?|patients|subjects|participants|online|experimental)\s+(and\s+|&\s+)?)?methods?(\s+(and|&)\s+materials?)?$", re.I)),
        ("results", re.compile(r"(results|findings)(\s+(and|&)\s+discussion)?$", re.I)),
        ("discussion", re.compile(r"discussion(\s+(and|&)\s+conclusions?)?$", re.I)),
        ("abstract", re.compile(r"abstract$", re.I)),
        ("conclusion", re.compile(r"(summary\W.*\b)?(conclusions?|concluding remarks)(\W.*)?$", re.I)),
        ("references", BACK))
AFTER = re.compile(r"(acknowledg|funding|financial|conflicts? of|competing|declaration|disclosure|(data|code|materials?)\b.*\b(availab|shar|access)|"
                   r"author|credit |contribut|ethic|supplement|supporting info|figure|tables?\b|institutional|informed consent|abbreviation|append)", re.I)
CITATION = re.compile(r"\((19|20)\d\d[a-z]?\)\.\s")
ENTRY = re.compile(r"^(?P<t>.*?\S)\s*(?P<d>(?:[.…_·‥]\s*){2,})?\s*(?P<p>\d{1,4}|[ivxl]{1,6})$")


def norm(s):
    return re.sub(r"[\W_]+", "", plain(s).lower())


def strip_number(s):
    m = NUMBER.match(s)
    return s[m.end():] if m and (m.group(1) or re.search(r"\d", m.group(2)) or m.group(3)) else s


class TocEntry:
    __slots__ = ("title", "label", "x0", "bold", "size", "level", "page", "block")

    def __init__(self, title, label, x0, bold=False, size=0.0, level=0, page=None):
        self.title, self.label, self.x0, self.bold, self.size = title, label, x0, bold, size
        self.level, self.page, self.block = level, page, None


def _roman(s):
    v = {"i": 1, "v": 5, "x": 10, "l": 50}
    t = 0
    for a, b in zip(s, s[1:] + " "):
        t += -v[a] if v.get(b, 0) > v[a] else v[a]
    return t


def read_toc(pages):
    """Find printed contents pages; returns entries and removes their words from the pages.

    A price list or a dose table can look just like a contents page. The difference is that the
    lines of a contents page come back later as headings, so that is checked before anything is
    removed.
    """
    flat = {}

    def elsewhere(titles, page):
        """Share of titles that are printed on some other page too."""
        if not flat:
            flat.update({p.index: norm("".join(w.text for r in rows_of(p.words) for w in r)) for p in pages})
        keys = [k for k in (norm(re.sub(r"\(.*|[.…_]{3,}.*", "", strip_number(t)))[:24] for t in titles) if len(k) > 3]
        return sum(1 for k in keys if any(k in s for i, s in flat.items() if i != page.index)) / max(1, len(keys))
    entries, active, gap = [], False, 0
    for p in pages[:max(40, len(pages) // 5)]:
        rows = rows_of(p.words)
        if not rows:
            continue
        info = []
        for r in rows:
            text = " ".join(w.text for w in r)
            m = ENTRY.match(text)
            ok = None
            if m and re.search(r"[^\W\d_]{2}", m["t"]):
                last = r[-1]
                lead = bool(m["d"]) or bool(re.search(r"[.…]{4,}", text))
                space = len(r) > 1 and last.x0 - r[-2].x1 > 2.2 * last.style.size
                if lead or space:
                    ok = (m["t"], m["p"], last.x1, lead)
            info.append((r, text, ok))
        hits = [i for i in info if i[2]]
        title = any(CONTENTS.match(t.strip()) for _, t, _ in info[:12])
        # the page numbers of a contents page line up on the right
        edge = Counter(round(h[2][2] / 3) for h in hits)
        best = edge.most_common(1)[0][0] if edge else 0
        # (deeper entries may have a column of their own, further in)
        columns = {k for k, n in edge.items() if n >= max(2, .15 * len(hits))}
        hits = [h for h in hits if abs(h[2][2] / 3 - best) < 1.7 or
                h[2][3] and any(abs(h[2][2] / 3 - k) < 1.7 for k in columns)]
        led = sum(1 for h in hits if h[2][3])
        nums = [int(h[2][1]) for h in hits if h[2][1].isdigit()]
        mono = sum(1 for a, b in zip(nums, nums[1:]) if b >= a) >= .75 * max(1, len(nums) - 1)
        good = mono and (led >= 3 and led >= .5 * len(hits) or title and len(hits) >= 3 or active and len(hits) >= 3)
        if good:
            titles = [re.sub(r"[\s.…_·‥]{3,}$", "", plain(h[2][0])) for h in hits]
            sure = len(hits) >= 5 and led > .8 * len(hits) and sum(1 for t in titles if number_depth(t)) > .6 * len(hits)
            good = sure or elsewhere(titles, p) >= (.3 if title else .5)
        if not good:
            if entries:
                gap += 1
                active = False
                if gap > 6:
                    break
            continue
        active = True
        ids = {id(h[0]) for h in hits}
        first = next(k for k, i in enumerate(info) if id(i[0]) in ids)
        while first > 0 and CONTENTS.match(info[first - 1][1].strip()):
            first -= 1
        final = max(k for k, i in enumerate(info) if id(i[0]) in ids)
        listing = False
        pend, drop = [], set()
        for k in range(first, final + 1):
            r, text, _ = info[k]
            drop.update(map(id, r))
            if id(r) not in ids:
                if CONTENTS.match(text.strip()):
                    listing = not re.match(r"^(table\s+of\s+)?contents", text.strip(), re.I)
                    pend = []
                else:
                    pend.append(r)
                continue
            words = pend[-2:] + [r] if pend else [r]
            pend = []
            line = " ".join(join_words(q) for q in words)
            m = ENTRY.match(line)
            t = re.sub(r"[\s.…_·‥]{3,}$", "", plain(m["t"])) if m else line
            if listing or CAPTION.match(t):
                continue
            w = words[0][0]
            entries.append(TocEntry(" ".join(t.split()), m["p"] if m else "", w.x0, w.style.bold, w.style.size))
        for r, text, _ in info[:first]:          # a contents title further up
            if CONTENTS.match(text.strip()):
                drop.update(map(id, r))
        p.words = [w for w in p.words if id(w) not in drop]
    _toc_levels(entries)
    return entries


def number_depth(title):
    """Depth stated by a heading number, or 0."""
    m = NUMBER.match(title)
    if not m or not (m.group(1) or re.search(r"\d", m.group(2))):
        return 0
    parts = m.group(2).rstrip(".").split(".")
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return len(parts)


def _toc_levels(es):
    if not es:
        return
    xs = sorted(e.x0 for e in es)
    groups = [[xs[0]]]
    for x in xs[1:]:
        if x - groups[-1][-1] < 3:
            groups[-1].append(x)
        else:
            groups.append([x])
    # stray indents (wrapped lines, page numbers) are not levels
    solid = [g for g in groups if len(g) >= max(2, .015 * len(es)) and g[0] < xs[0] + 200] or groups[:1]
    if max(map(len, solid)) > .88 * len(es) > 17 or len(solid[0]) > .7 * len(es) > 14:
        solid = solid[:1]                        # one shared indent, or outermost entries outnumber the rest: flat
    starts = [g[0] - 1.5 for g in solid]
    rank = lambda e: max(1, bisect_right(starts, e.x0))
    outer = [i for i, e in enumerate(es) if rank(e) == 1]
    if len(starts) > 2 and len(outer) > 1 and outer[-1] == len(outer) - 1:
        # Outermost entries that never come back once the next level begins are front matter
        # printed without a number; they are not the parents of all that follows.
        del starts[1]
    votes = defaultdict(Counter)
    for e in es:
        d = number_depth(e.title)
        if d:
            votes[rank(e)][d] += 1
    if sum(map(lambda v: sum(v.values()), votes.values()))  < .25 * len(es) and len(es) > 7:
        votes = {}                               # "Appendix 1" among unnumbered entries: trust the indents
    looks = Counter((e.size, e.bold) for e in es)
    styles = sorted((k for k, n in looks.items() if n >= max(1, .02 * len(es))), reverse=True)
    if styles and looks[styles[0]] > .7 * len(es) > 14:
        styles = []
    for e in es:
        d = number_depth(e.title) if votes else 0
        if d:
            e.level = d
        elif votes:
            v = votes.get(rank(e))
            # unnumbered entries sit beside numbered ones of the same rank
            e.level = v.most_common(1)[0][0] if v and len(starts) > 1 else 1
        elif len(starts) > 1:
            e.level = rank(e)
        else:
            # flat list: it proves these are headings but says nothing about depth (0 = unknown)
            e.level = 1 + sum(1 for k in styles if k > (e.size, e.bold)) if 2 <= len(styles) <= 5 else 0


# ---- matching anchors to text blocks ------------------------------------------

def _match(entries, blocks, n_pages):
    """Attach each TOC/bookmark entry to the text block that carries that heading."""
    if not entries or not blocks:
        return 0
    full, bare = defaultdict(list), defaultdict(list)
    for i, b in enumerate(blocks):
        if b.item is not None or len(b.text) > 300:
            continue
        full[norm(b.text)].append(i)
        bare[norm(strip_number(b.text))].append(i)
        # a heading whose lines were separated
        for span in (2, 3):
            grp = blocks[i:i + span]
            if len(grp) == span and all(g.item is None and g.page == b.page and g.size == b.size for g in grp):
                k = norm(" ".join(g.text for g in grp))
                if len(k) < 250:
                    full[k].append((i, span))

    def page_of(c):
        return blocks[c if isinstance(c, int) else c[0]].page
    # printed page label -> physical page offset
    off = Counter()
    for e in entries:
        if e.page is None and e.label.isdigit():
            for c in full.get(norm(e.title), ()):
                off[page_of(c) - int(e.label)] += 1
    shift = off.most_common(1)[0][0] if off else 0
    pos, hits, used = -1, 0, set()
    by_page = defaultdict(list)
    for i, b in enumerate(blocks):
        if b.item is None:
            by_page[b.page].append(i)
    for e in entries:
        want = e.page if e.page is not None else (int(e.label) + shift if e.label.isdigit() else None)
        key = norm(e.title)
        if not key:
            continue
        cand = [c for c in full.get(key, ()) if c not in used] or \
               [c for c in bare.get(norm(strip_number(e.title)), ()) if c not in used]

        def cost(c):
            i = c if isinstance(c, int) else c[0]
            b = blocks[i]
            return ((min(abs(b.page - want), 6) if want is not None else 0) + (3 if i <= pos else 0)
                    - (1 if b.distinct else 0) + (0 if isinstance(c, int) else .3), i)
        cand = [c for c in cand if want is None or abs(page_of(c) - want) <= 3 or e.page is None and len(cand) == 1]
        if not cand and want is not None and len(key) > 6:
            best = (.86, None)
            for pg in (want, want + 1, want - 1):
                for i in by_page.get(pg, ()):
                    b = blocks[i]
                    if i in used or len(b.text) > 250 or not (b.distinct or b.nlines <= 2):
                        continue
                    k = norm(b.text)
                    if not .7 < (len(k) + 1) / (len(key) + 1) < 1.4:
                        continue
                    q = SequenceMatcher(None, k, key, autojunk=False).ratio()
                    if q > best[0]:
                        best = (q, i)
            if best[1] is not None:
                cand = [best[1]]
        if not cand:
            continue
        c = min(cand, key=cost)
        i = c if isinstance(c, int) else c[0]
        if CAPTION.match(blocks[i].text):
            continue
        used.add(c)
        if not isinstance(c, int):
            for k in range(i + 1, i + c[1]):
                blocks[i].text += " " + blocks[k].text
                blocks[k].dead = True
        e.block = i
        pos = i
        hits += 1
    return hits


# ---- the decision -----------------------------------------------------------------

def _caps(t):
    L = [c for c in t if c.isalpha()]
    return len(L) > 3 and sum(c.isupper() for c in L) > .75 * len(L)


def _family(t):
    if ROMAN.match(t) and not re.match(r"^[CDLM]\.", t):
        return "R"
    if LETTER.match(t):
        return "L"
    return ""


def _key(b):
    dark = not b.color or max(b.color >> 16, b.color >> 8 & 255, b.color & 255) < 60       # near-black is black
    return (b.size, b.bold, b.italic, b.underline, _caps(b.text), 0 if dark else b.color, _family(b.text))


def _prominence(k):
    size, bold, italic, under, caps, color, fam = k
    return 1.3 * caps + 1.0 * bold + .4 * under - .35 * italic + .3 * bool(color) + {"R": 1.5, "L": .6, "": 0}[fam]


def _letter_scheme(live):
    """Headings numbered I, II, III with A, B, C beneath: {index: depth}.

    Initials ("I. Newton") and list items look the same one by one. So the Roman numbers have to run
    from I without a gap, and the letters from A within one of them.
    """
    value = lambda r: sum(v * (-1 if any("IVXL".index(q) > "IVXL".index(c) for q in r[k + 1:k + 2]) else 1)
                          for k, c in enumerate(r) for v in ({"I": 1, "V": 5, "X": 10, "L": 50}[c],))
    roman, letter = [], []
    for i, b in enumerate(live):
        if b.item is not None or b.dead or b.nlines > 3 or len(b.text) > 180 or b.shared_row or not (b.distinct or b.apart):
            continue
        m = re.match(r"([A-Z]|[IVXL]+)\.\s+(\S.*)", b.text)
        if not m or b.text[-1] in ";," or not re.search(r"[^\W\d_]{3}", m[2]) or not m[2][0].isupper():
            continue
        if re.fullmatch("[IVXL]+", m[1]):
            roman.append((i, value(m[1])))
        if len(m[1]) == 1:
            letter.append((i, ord(m[1]) - 64))
    chain, at = [], 0
    for i, v in roman:
        if v == at + 1 or at + 1 < v <= at + 3 and len(roman) > 2:      # some may be missed, or merged with a line above
            chain.append(i)
            at = v
    if len(chain) < max(3, .6 * at) or live[chain[-1]].page == live[chain[0]].page and len(chain) < 4:
        return {}
    out = dict.fromkeys(chain, 1)
    for a, z in zip(chain, chain[1:] + [len(live)]):
        want = 1
        for i, v in letter:
            if a < i < z and v == want:
                out[i] = 2
                want += 1
    after, want = 0, 1                       # "1) Data sets: ..." below a letter
    for i, b in enumerate(live):
        if i in out:
            after, want = out[i], 1
        elif b.item is None and b.runin and after >= 2 and b.text.startswith(f"{want})"):
            out[i] = 3
            want += 1
    return out


def _core(t):
    """Which of the usual main sections this title names, if any."""
    t = re.sub(r"[\s.:]+$", "", strip_number(plain(t)))
    return next((k for k, r in CORE if r.match(t)), None)


def _looks_like_heading(b, body):
    t = b.text
    if b.item is not None or b.dead or b.nlines > 3 or len(t) > 180 or CAPTION.match(t) or CITATION.search(t):
        return False
    letters = sum(c.isalpha() for c in t)
    if letters < 3 or letters < .45 * len(t.replace(" ", "")) or b.shared_row or t.count(SUP_ON) > 1 or BULLET.match(t.split()[0]):
        return False
    if b.nlines == 1 and b.air and _caps(t) and b.size > body.size - 2 and _core(t) not in (None, "abstract"):
        return True                             # DISCUSSION on a line of its own needs no bold type
    if t[-1] in ".;," and not (b.size >= body.size + 1.5 and t[-1] == "."):
        return False
    if t[0].islower() or t[0] in "([\"“" or re.search(r"@|https?:|www\.", t):
        return False
    if b.size < body.size - .6 and not (b.bold and b.air and BACK.match(t)):
        return False
    if t.endswith(":") and not (b.bold or b.size > body.size + .8):
        return False
    return b.distinct or b.apart and b.air and bool(BACK.match(t))


def find_headings(blocks, body, marks, toc, n_pages, first_page_prose):
    """Set .level/.source/.conf on the blocks that are headings (level 0 = not a heading)."""
    live = [b for b in blocks]
    # -- 1. anchors
    if marks:
        tops = [m for m in marks if m.level == 1]
        if len(tops) == 1 and len(marks) > 3:        # everything hangs off the document title
            for m in marks:
                m.level = max(1, m.level - 1)
    nm = _match(marks, live, n_pages)
    nt = _match(toc, live, n_pages)
    use_marks = nm >= 3 and nm >= .4 * len(marks) or bool(marks) and nm == len(marks)
    max((e.level for e in toc if e.block is not None), default=0)
    anchored = {}
    for src, es, ok in (("toc", toc, nt >= 3 or bool(toc) and nt == len(toc)), ("bookmark", marks, use_marks)):
        if ok:
            for e in es:
                if e.block is not None:
                    anchored[e.block] = (e.level, src)
    # -- 2. candidates
    cand, numbered = [], []
    for i, b in enumerate(live):
        b.level, b.source, b.conf = 0, "", 0.0
        if b.item is not None or b.dead:
            continue
        depth = number_depth(b.text)
        m = NUMBER.match(b.text)
        if not depth or CAPTION.match(b.text):
            continue
        num = m.group(2).upper().rstrip(".").split(".")
        while len(num) > 1 and num[-1] == "0":
            num.pop()
        title = b.text[m.end():]
        styled = _looks_like_heading(b, body) or b.runin or depth == 1 and b.apart and b.air and len(title) < 120
        if i in anchored:
            w = 4.0
        elif not title[:1].isupper() or b.nlines > 3 or len(b.text) > 200 or b.shared_row:
            continue
        elif depth >= 2:
            if b.text[-1] in ".;,:" and not styled or not b.distinct and len(title) > 110:
                continue
            w = 2.0 if styled else .8
        elif styled:
            w = 1.6
        else:
            continue
        if m.group(1):                          # "Appendix 1" and "Section 1" count on their own
            if styled or i in anchored:
                b.depth = depth
            continue
        numbered.append((i, tuple(num), w))
    chain = _number_chain(numbered)
    lettered = _letter_scheme(live)
    if len(lettered) <= len(chain):
        lettered = {}
    else:
        chain = set()
        # such headings may be set smaller than the text, and so are those beside them without a number
        small = min(live[i].size for i in lettered)
        shrunk = copy(body)
        shrunk.size = min(small, body.size)
    nums = {i: len(n) for i, n, _ in numbered}
    for i, b in enumerate(live):
        if b.item is not None or b.dead:
            continue
        ok = i in anchored or i in chain or bool(b.depth)
        if i in chain:
            b.depth = nums[i]
        if i in lettered:
            b.depth, ok = lettered[i], True
        elif lettered and small <= b.size < body.size - .6 and b.bold and b.air and _caps(b.text):
            ok = _looks_like_heading(b, shrunk)
        cover = b.page == 0 and n_pages > 2 and not first_page_prose        # typography and tags alike
        if not ok and b.tag and not cover and b.distinct and b.nlines <= 4 and b.text[-1] not in ".;," and not CAPTION.match(b.text) and not CITATION.search(b.text):
            ok = True
        if not ok and _looks_like_heading(b, body):
            if cover:
                continue
            ok = True
        if ok:
            b.key = _key(b)
            cand.append(i)
    cand = _prune(live, cand, anchored)
    if not cand:
        return
    # -- 3. levels from anchors
    # Numbers rule the document only if they run through it. A handful of numbered lines, or a
    # numbered attachment at the back, says nothing about the headings around it.
    labelled = [i for i in cand if live[i].depth and (m := NUMBER.match(live[i].text)) and m.group(1)]
    deep = [i for i in cand if live[i].depth and i not in labelled]
    if not deep:                                 # "Appendix 1" alone is not a numbering scheme either
        for i in labelled:
            live[i].depth = 0
    span = live[deep[-1]].page - live[deep[0]].page + 1 if deep else 0
    local = {}
    if deep and len(deep) < .3 * len(cand) and (len(deep) < 5 or span < .4 * n_pages):
        for i in deep + labelled:
            if i not in anchored and i not in labelled:
                local[i] = live[i].depth
            live[i].depth = 0
    multi = any(live[i].depth > 1 for i in cand)
    if not multi:
        _refine(live, [i for i in cand if i in anchored and anchored[i][1] == "toc"], anchored)
    votes = defaultdict(list)
    for i in cand:
        b = live[i]
        a = anchored.get(i)
        if b.depth and (multi or a is None or b.depth > 1) and not (a and a[1] == "bookmark" and not multi):
            b.level, b.source, b.conf = b.depth, "number", .97
            if a is None and b.depth == 1 and not multi:
                b.level = 0                          # "1." alone says little; let style decide
        elif a and a[0]:
            b.level, b.source = a
            b.conf = .97 if a[1] == "bookmark" else .95
        elif b.tag and b.tag[1:].isdigit():
            b.level, b.source, b.conf = int(b.tag[1:]), "tag", .9
        if b.level:
            votes[b.key].append(b.level)
    tags = sorted({b.level for b in (live[i] for i in cand) if b.source == "tag"})
    if tags and not any(live[i].source in ("toc", "bookmark", "number") for i in cand):
        remap = {t: k + 1 for k, t in enumerate(tags)}        # documents that start at H2
        for i in cand:
            if live[i].source == "tag":
                live[i].level = remap[live[i].level]
        votes = {k: [remap.get(x, x) for x in v] for k, v in votes.items()}
    known = {}
    for k, v in votes.items():
        lv, n = Counter(v).most_common(1)[0]
        known[k] = (lv, n / len(v))
    # -- 4. styles nothing anchors
    keys = {live[i].key for i in cand}
    rest = [k for k in keys if k not in known]
    ranked = _rank_styles(live, cand)
    if not known:
        for i in cand:
            b = live[i]
            b.level, b.source, b.conf = ranked[b.key], "style", .75
    else:
        for i in cand:
            b = live[i]
            if b.level:
                continue
            lv = known.get(b.key)
            if lv and lv[1] >= .7:
                b.level, b.source, b.conf = lv[0], "style", .85
                continue
            # Compare with anchored styles: sit just below the least prominent one that outranks us,
            # measured from the section we are actually in.
            p = _score(b.key)
            above = [v[0] for k, v in known.items() if _score(k) > p + .3]
            if not above:
                # Outranks every anchored style: spread such styles over the levels left above them.
                room = max(1, min(v[0] for v in known.values()) - 1)
                bigger = sorted({ranked[k] for k in rest if all(_score(j) <= _score(k) + .3 for j in known)})
                b.level = min(room, bigger.index(ranked[b.key]) + 1) if ranked[b.key] in bigger else 1
                b.source, b.conf = "style", .6
            else:
                cur = _enclosing(live, cand, i, p)
                b.level, b.source, b.conf = (cur or max(above)) + 1, "style", .6
    base = None
    for n, i in enumerate(cand):                 # a local numbering hangs under the heading it follows
        b = live[i]
        if i in local:
            if base is None:
                base = live[cand[n - 1]].level if n else 0
            b.level, b.source, b.conf = base + local[i], "number", .8
        elif base is not None and b.level <= base:
            base = None
    last = [i for i in cand if BACK.match(live[i].text)]
    if len(last) == 1 and live[last[0]].source == "style" and live[last[0]].page > .5 * n_pages:
        live[last[0]].level = 1                      # one list of references closes the whole document
    if not any(live[i].source in ("toc", "bookmark", "tag") for i in cand) and (local or not any(live[i].source == "number" for i in cand)):
        _main_sections(live, cand)
    _close_gaps(live, cand, not local and any(live[i].source == "number" for i in cand))


def _refine(live, listed, anchored):
    """Split contents-page levels that the page typography shows to be several levels.

    Many contents pages indent less than the document nests, down to not at all. The entries are
    certain to be headings, so their styles can be ranked without the noise of bold labels.
    """
    if len(listed) < 8:
        return
    flat = len({anchored[i][0] for i in listed}) == 1
    tiers = defaultdict(Counter)
    for i in listed:
        tiers[anchored[i][0]][live[i].key] += 1
    rank = _rank_styles(live, listed)
    sub = {}
    for lv, styles in tiers.items():
        total = sum(styles.values())
        solid = [k for k, n in styles.items() if n >= max(3, .05 * total)]
        if flat:
            order = sorted({rank[k] for k in solid})
            for k in styles:
                sub[lv, k] = sum(1 for r in order if r < rank[k]) if order else 0
        else:                                    # indentation did speak: only a clear size step overrules it
            cuts = []
            for z in sorted({k[0] for k in solid}, reverse=True):
                if not cuts or cuts[-1] - z >= 1:
                    cuts.append(z)
            for k in styles:
                sub[lv, k] = max(0, sum(1 for c in cuts if c > k[0] + .5) if cuts else 0)
            deepest = max(0, len(cuts) - 1)
            for k in styles:
                sub[lv, k] = min(sub[lv, k], deepest)
    pairs = sorted({(anchored[i][0], sub[anchored[i][0], live[i].key]) for i in listed})
    if len(pairs) > len(tiers):
        new = {p: n + 1 for n, p in enumerate(pairs)}
        for i in listed:
            lv = anchored[i][0]
            anchored[i] = (new[lv, sub[lv, live[i].key]], "toc")


def _main_sections(live, cand):
    """Introduction, Methods, Results, Discussion are peers; what looks the same in between belongs under them."""
    found = {}
    for n, i in enumerate(cand):                 # the last of each: a summary at the front repeats the names
        name = _core(live[i].text)
        if name:
            found[name] = n
    main = [found[k] for k in ("introduction", "methods", "results", "discussion") if k in found]
    if len(main) < 3 or "methods" not in found or main != sorted(main) and len(main) < 4:
        return
    level = min(live[cand[n]].level for n in main)
    top = max(_score(live[cand[n]].key) for n in main) + .3
    first, last = min(main), max(main)
    peers = {*main, *(found[k] for k in ("conclusion", "references", "abstract") if k in found)}
    if any(live[i].level < level or _score(live[i].key) > top for i in cand[first:last]):
        return                                   # parts or chapters stand above them
    flat = False
    for n in range(first, len(cand)):
        b = live[cand[n]]
        if n in peers or n > last and b.level <= level and AFTER.match(strip_number(b.text)):
            b.level, flat = level, False
        elif n > last and "discussion" not in found or n > max(peers):
            break
        elif b.level <= level:
            b.level, flat = level + 1, True
        elif flat:
            b.level += 1


def _score(k):
    return 1.6 * k[0] + _prominence(k)


def _enclosing(live, cand, i, p):
    """Level of the nearest preceding anchored heading that outranks score p."""
    for j in reversed([c for c in cand if c < i]):
        b = live[j]
        if b.level and b.source != "style" and _score(b.key) > p + .3:
            return b.level
    return 0


def _order(num):
    return tuple((0, int(x)) if x.isdigit() else (1, ord(x[0])) for x in num)


def _step(last, num):
    """Cost of `num` coming right after `last` in a table of sections; None = cannot."""
    if last is None:
        return 0 if num[0] in ("0", "1", "2", "A", "I") and all(x in ("1", "2") for x in num[1:]) else 1.5
    if num in (("1",), ("1", "1"), ("0",)) and len(last) + int(last[0] != "1") > 1:
        return 5                                    # a second document in the same file
    a, b = _order(last), _order(num)
    if b <= a:
        return None
    k = 0
    while k < min(len(a), len(b)) and a[k] == b[k]:
        k += 1
    tail = sum(1 for x in b[k + 1:] if x[1] > 2 and x[0] == 0)
    if k == len(a):                                 # one level or more deeper
        return .6 * (len(b) - k - 1) + (0 if b[k][1] <= 1 or b[k][0] else 1.0) + tail
    jump = b[k][1] - a[k][1] if a[k][0] == b[k][0] else 1
    return min(3.0, .8 * (jump - 1)) + .5 * max(0, len(b) - k - 1) + tail


def _number_chain(items):
    """Pick the numbered lines that together form one plausible sequence of section numbers.

    Real section numbers only ever go up, while look-alikes (list items, cross references,
    doses, a quoted table of amendments) break the order. Scoring whole sequences instead of
    judging lines one by one lets a wrong early candidate be outvoted by what follows.
    items: [(index, number tuple, weight)] in reading order -> set of accepted indexes
    """
    best = []                                       # (score, previous)
    for n, (_, num, w) in enumerate(items):
        top = (w - (_step(None, num) or 0), None)
        for m in range(n - 1, max(-1, n - 400), -1):
            c = _step(items[m][1], num)
            if c is not None and best[m][0] + w - c > top[0]:
                top = (best[m][0] + w - c, m)
        best.append(top)
    if not best:
        return set()
    n = max(range(len(best)), key=lambda k: best[k][0])
    out = set()
    while n is not None:
        out.add(items[n][0])
        n = best[n][1]
    return out


def _prune(live, cand, anchored):
    """Drop look-alikes: long runs of emphasised lines, and styles used once for emphasis."""
    keep, cs = set(cand), set(cand)
    run = []

    def flush():
        if len(run) >= 5 or len(run) >= 3 and len({live[i].key for i in run}) == 1:
            # that many "headings" with nothing beneath them is a cover, a form or an address
            for i in run:
                if i not in anchored and not live[i].depth and not live[i].tag:
                    keep.discard(i)
        run.clear()
    for i, b in enumerate(live):
        if b.dead:
            continue
        if i in cs:
            if run and live[run[-1]].page != b.page:
                pass
            run.append(i)
        else:
            flush()
    if run:                              # nothing follows the last headings
        flush()
    uses = Counter(live[i].key for i in keep)
    for i in list(keep):
        b = live[i]
        if i in anchored or b.depth or b.tag:
            continue
        weak = not b.bold and b.size < b.body_size + .8
        if weak and (uses[b.key] < 2 or not b.air):
            if not (_caps(b.text) and b.air) and not (b.underline and uses[b.key] > 1):
                keep.discard(i)
    return sorted(keep)


def _rank_styles(live, cand):
    """Order styles from outermost to innermost using pairwise evidence."""
    seq = [live[i].key for i in cand]
    count = Counter(seq)
    first = {}
    for n, k in enumerate(seq):
        first.setdefault(k, n)
    stacked = Counter()
    for a, b in zip(cand, cand[1:]):
        if live[a].key != live[b].key and all(live[k].dead for k in range(a + 1, b)):
            stacked[live[a].key, live[b].key] += 1
    keys = list(count)

    def above(a, b):
        d = a[0] - b[0]
        s = (3 if d > 0 else -3) if abs(d) >= 1 else 1.5 * (d > 0) - 1.5 * (d < 0)
        ab, ba = stacked[a, b], stacked[b, a]
        if ab + ba:
            s += 2.5 * (ab - ba) / (ab + ba) * min(1, (ab + ba) / 2)
        s += _prominence(a) - _prominence(b)
        s += .4 if first[a] < first[b] else -.4
        s += .4 * ((count[b] > count[a]) - (count[b] < count[a]))
        return s
    # Styles confined to the opening pages (cover, signature block) or to the back half (an attached
    # form, an amendment history) are not tiers of the hierarchy, however large they are; ranking
    # them would push every real section one level down. A true top tier is there from the start.
    last_page = max(b.page for b in live) or 1
    pages = defaultdict(list)
    for i in cand:
        pages[live[i].key].append(live[i].page)
    opening, back = max(4, .12 * last_page), .5 * last_page
    front = set()
    if last_page > 8:
        for k in keys:
            middle = any(opening < p < back for p in pages[k])
            tail = all(p <= opening or p >= .88 * last_page for p in pages[k])
            if count[k] <= 5 and tail or not middle and count[k] <= .15 * len(cand):
                front.add(k)
    if len(front) < len(keys):
        keys = [k for k in keys if k not in front]
    else:
        front = set()
    wins = {k: (sum(1 for j in keys if j != k and above(k, j) > 0), sum(above(k, j) for j in keys if j != k)) for k in keys}
    order = sorted(keys, key=lambda k: wins[k], reverse=True)
    rank = {k: n for n, k in enumerate(order)}
    # Does style b ever open directly inside a section headed by style a?
    inside = Counter()
    for a, b in zip(seq, seq[1:]):
        if a in rank and b in rank and rank[a] < rank[b]:
            inside[a, b] += 1
    parts = Counter(live[i].key for i in cand if re.match(r"(part|volume|module|book|unit)\b", live[i].text, re.I))
    # Real chapters recur through the document. A large style found in one corner of it is not a tier.
    spread = {k: len({5 * p // (last_page + 1) for p in pages[k]}) for k in keys}
    base = 0
    for n, k in enumerate(order):
        if last_page > 8 and spread[k] >= 3:
            if all(spread[j] < 3 and count[k] >= 5 * count[j] and not parts[j] for j in order[:n]):
                base = n                             # everything ranked above it shares its level
            break
    out, lv, tier = {}, 0, []
    for n, k in enumerate(order):
        near = n > 0 and above(order[n - 1], k) < .8 and not stacked[order[n - 1], k]
        # A rare style that never contains the next one is its sibling, not its parent.
        # Two or three uses in a long document are a cover or annex title rather than a tier, unless
        # they say so themselves ("Part A").
        sibling = n > 0 and all(count[t] <= .2 * count[k] and (not inside[t, k] or count[t] <= 3 and not parts[t])
                                for t in tier)
        sibling = sibling or 0 < n <= base
        if n == 0 or not (near or sibling):
            lv += 1
            tier = []
        out[k] = lv
        tier.append(k)
    late = []
    for k in sorted(front, key=_score, reverse=True):
        over = [out[j] for j in keys if above(j, k) > 0]
        if min(p for p in pages[k] if p > opening or p == max(pages[k])) >= back:       # nested among themselves
            over += [out[j] for j in late if above(j, k) > .8]
            late.append(k)
        out[k] = 1 + max(over, default=0)
    return out


def _close_gaps(live, cand, numbered):
    """No level that no heading uses; no heading more than one deeper than its parent."""
    used = sorted({live[i].level for i in cand})
    remap = {l: n + 1 for n, l in enumerate(used)}
    if numbered:
        remap = {l: l for l in used}
    stack = []
    for i in cand:
        b = live[i]
        lv = remap[b.level]
        while stack and stack[-1][0] >= lv:
            stack.pop()
        b.level = stack[-1][1] + 1 if stack else 1
        stack.append((lv, b.level))
