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
from difflib import SequenceMatcher
from statistics import median

from .layout import BULLET, rows_of
from .extract import join_words
from .model import SUP_ON, plain

CAPTION = re.compile(r"^(supplement(ary|al)\s+)?(table|figure|fig\.?|exhibit|listing|scheme|algorithm)\s*"
                     r"([A-Z]?\d+([.\-–]\d+)*[a-z]?|[A-Z]|[IVX]+)\b\s*([.:|–—-]|$|\s+\S)", re.I)
NUMBER = re.compile(r"^(?:(section|appendix|annex|chapter|attachment)\s+)?((?:\d{1,3}|[A-Z])(?:\.\d{1,3})*)([.):]?)(?:\s+(?=\S)|$)", re.I)
ROMAN = re.compile(r"^(?=[IVX])(X{0,3}(IX|IV|V?I{0,3}))\.\s+\S")
LETTER = re.compile(r"^[A-Z]\.\s+\S")
CONTENTS = re.compile(r"^(table\s+of\s+contents?|contents|(list|table)\s+of\s+(in-?text\s+)?(tables?|figures?|appendices|attachments|tables\s+and\s+figures|abbreviations.*))(\s*\(?(continued|cont.?d?)\)?)?:?$", re.I)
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
    """Find printed contents pages; returns entries and removes their words from the pages."""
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
        hits = [h for h in hits if abs(h[2][2] / 3 - best) < 1.7]
        led = sum(1 for h in hits if h[2][3])
        nums = [int(h[2][1]) for h in hits if h[2][1].isdigit()]
        mono = sum(1 for a, b in zip(nums, nums[1:]) if b >= a) >= .75 * max(1, len(nums) - 1)
        good = mono and (led >= 3 and led >= .5 * len(hits) or title and len(hits) >= 3 or active and len(hits) >= 3)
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
    starts = [g[0] - 1.5 for g in groups]
    rank = lambda e: bisect_right(starts, e.x0)
    votes = defaultdict(Counter)
    for e in es:
        d = number_depth(e.title)
        if d:
            votes[rank(e)][d] += 1
    styles = sorted({(e.size, e.bold) for e in es}, reverse=True)
    for e in es:
        d = number_depth(e.title)
        if d:
            e.level = d
        elif votes:
            v = votes.get(rank(e))
            # unnumbered entries sit beside numbered ones of the same rank
            e.level = v.most_common(1)[0][0] if v and len(starts) > 1 else 1
        elif len(starts) > 1:
            e.level = rank(e)
        else:
            e.level = styles.index((e.size, e.bold)) + 1 if len(styles) <= 5 else 1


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
    return len(L) > 3 and sum(c.isupper() for c in L) > .9 * len(L)


def _family(t):
    if ROMAN.match(t) and not re.match(r"^[CDLM]\.", t):
        return "R"
    if LETTER.match(t):
        return "L"
    return ""


def _key(b):
    return (b.size, b.bold, b.italic, b.underline, _caps(b.text), b.color if b.color else 0, _family(b.text))


def _prominence(k):
    size, bold, italic, under, caps, color, fam = k
    return .9 * caps + 1.0 * bold + .4 * under - .35 * italic + .3 * bool(color) + {"R": 1.5, "L": .6, "": 0}[fam]


def _looks_like_heading(b, body):
    t = b.text
    if b.item is not None or b.dead or b.nlines > 3 or len(t) > 180 or CAPTION.match(t):
        return False
    letters = sum(c.isalpha() for c in t)
    if letters < 3 or letters < .45 * len(t.replace(" ", "")) or b.shared_row or t.count(SUP_ON) > 1 or BULLET.match(t.split()[0]):
        return False
    if t[-1] in ".;," and not (b.size >= body.size + 1.5 and t[-1] == "."):
        return False
    if t[0].islower() or t[0] in "([\"“" or re.search(r"@|https?:|www\.", t):
        return False
    if b.size < body.size - .6:
        return False
    if t.endswith(":") and not (b.bold or b.size > body.size + .8):
        return False
    return b.distinct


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
    toc_depth = max((e.level for e in toc if e.block is not None), default=0)
    anchored = {}
    for src, es, ok in (("toc", toc, nt >= 3 or bool(toc) and nt == len(toc)), ("bookmark", marks, use_marks)):
        if ok:
            for e in es:
                if e.block is not None:
                    anchored[e.block] = (e.level, src)
    # -- 2. candidates
    cand = []
    last_num = ()
    seen_nums = {()}
    for i, b in enumerate(live):
        b.level, b.source, b.conf = 0, "", 0.0
        if b.item is not None or b.dead:
            continue
        depth = number_depth(b.text)
        ok = i in anchored
        styled = _looks_like_heading(b, body)
        m = NUMBER.match(b.text)
        num = ()
        if depth and m:
            num = tuple(b_ for b_ in m.group(2).upper().rstrip(".").split("."))
            while len(num) > 1 and num[-1] == "0":
                num = num[:-1]
            title = b.text[m.end():]
            plausible = _follows(num, last_num, seen_nums)
            if not ok:
                if depth >= 2:
                    ok = plausible and b.nlines <= 3 and len(b.text) < 200 and title[:1].isupper() and \
                        not b.shared_row and b.text[-1] not in ".;,:" and (b.distinct or len(title) < 90)
                else:
                    ok = styled and (bool(m.group(1)) or plausible) and title[:1].isupper()
            styled = False
        elif b.tag and not ok and b.nlines <= 4 and not CAPTION.match(b.text):
            ok = True
        if ok and num:
            seen_nums.add(num)
            last_num = num
        if not ok and styled:
            if b.page == 0 and n_pages > 2 and not first_page_prose:
                continue                             # cover page typography
            ok = True
        if ok:
            b.key = _key(b)
            b.depth = depth if num and (len(num) > 1 or True) else 0
            cand.append(i)
    cand = _prune(live, cand, anchored)
    if not cand:
        return
    # -- 3. levels from anchors
    multi = any(live[i].depth > 1 for i in cand)
    votes = defaultdict(list)
    for i in cand:
        b = live[i]
        a = anchored.get(i)
        if b.depth and (multi or a is None or b.depth > 1) and not (a and a[1] == "bookmark" and not multi):
            b.level, b.source, b.conf = b.depth, "number", .97
            if a is None and b.depth == 1 and not multi:
                b.level = 0                          # "1." alone says little; let style decide
        elif a:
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
                b.level, b.source, b.conf = 1, "style", .6
            else:
                cur = _enclosing(live, cand, i, p)
                b.level, b.source, b.conf = (cur or max(above)) + 1, "style", .6
    _close_gaps(live, cand)


def _score(k):
    return 1.6 * k[0] + _prominence(k)


def _enclosing(live, cand, i, p):
    """Level of the nearest preceding anchored heading that outranks score p."""
    for j in reversed([c for c in cand if c < i]):
        b = live[j]
        if b.level and b.source != "style" and _score(b.key) > p + .3:
            return b.level
    return 0


def _follows(num, last, seen):
    """Could heading number `num` come next, given what we have seen?"""
    if num in seen:
        return False
    if len(num) == 1:
        if not last:
            return num[0] in ("0", "1", "2", "A", "I")
        if num[0].isdigit() and last[0].isdigit():
            return 0 < int(num[0]) - int(last[0]) <= 2
        return True
    if not last:
        return True
    a, b = num, last
    k = 0
    while k < min(len(a), len(b)) and a[k] == b[k]:
        k += 1
    if k >= len(a):
        return False
    if k == len(b):                       # going deeper
        return len(a) - k <= 2 and all(x.isdigit() and int(x) <= 2 for x in a[k:])
    x, y = a[k], b[k]
    if x.isdigit() and y.isdigit():
        return 0 < int(x) - int(y) <= 3 and all(z.isdigit() and int(z) <= 2 for z in a[k + 1:])
    return k == 0 and x > y or y.isdigit()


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
    wins = {k: (sum(1 for j in keys if j != k and above(k, j) > 0), sum(above(k, j) for j in keys if j != k)) for k in keys}
    order = sorted(keys, key=lambda k: wins[k], reverse=True)
    out, lv = {}, 0
    for n, k in enumerate(order):
        if n == 0 or above(order[n - 1], k) >= .9 or stacked[order[n - 1], k]:
            lv += 1
        out[k] = lv
    return out


def _close_gaps(live, cand):
    """No level that no heading uses; no heading more than one deeper than its parent."""
    used = sorted({live[i].level for i in cand})
    remap = {l: n + 1 for n, l in enumerate(used)}
    if any(live[i].source == "number" for i in cand):
        remap = {l: l for l in used}
    stack = []
    for i in cand:
        b = live[i]
        lv = remap[b.level]
        while stack and stack[-1][0] >= lv:
            stack.pop()
        b.level = stack[-1][1] + 1 if stack else 1
        stack.append((lv, b.level))
