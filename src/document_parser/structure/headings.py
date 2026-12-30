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

`find_headings` runs these steps. Headings are handled as positions in the list of blocks.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from copy import copy

from ..model import SUP_ON
from .contents import match_entries
from .lines import BULLET
from .styles import prominence, rank_styles, style_of
from .titles import BACK_MATTER, CAPTION, CITATION, NUMBER, REFERENCES, is_capitals, main_section, number_depth, number_parts, roman_to_int, strip_number


def find_headings(blocks, body, bookmarks, contents, n_pages, first_page_prose):
    """Set .level/.source/.conf on the blocks that are headings (level 0 = not a heading)."""
    anchored = _anchors(blocks, bookmarks, contents, n_pages)
    headings = _candidates(blocks, body, anchored, n_pages, first_page_prose)
    headings = _drop_look_alikes(blocks, headings, anchored)
    if not headings:
        return
    local = _local_numbers(blocks, headings, anchored, n_pages)
    known = _levels_from_evidence(blocks, headings, anchored)
    _levels_from_style(blocks, headings, known)
    _place_local_numbers(blocks, headings, local)

    references = [i for i in headings if REFERENCES.match(blocks[i].text)]
    if len(references) == 1:
        b = blocks[references[0]]
        if b.source == "style" and b.page > .5 * n_pages:
            b.level = 1                          # one list of references closes the whole document
    sources = {blocks[i].source for i in headings}
    numbered = "number" in sources and not local
    if not numbered and not sources & {"toc", "bookmark", "tag"}:
        _raise_main_sections(blocks, headings)
    _close_gaps(blocks, headings, numbered)


def _set(block, level, source, confidence):
    block.level, block.source, block.conf = level, source, confidence


# ---- 1. anchors: headings that bookmarks or the contents page name ------------

def _anchors(blocks, bookmarks, contents, n_pages):
    """{position: (level, "toc" or "bookmark")}. Bookmarks win where both name a heading."""
    if sum(1 for m in bookmarks or () if m.level == 1) == 1 and len(bookmarks) > 3:
        for m in bookmarks:                      # everything hangs off the document title
            m.level = max(1, m.level - 1)
    n_bookmarks = match_entries(bookmarks, blocks, n_pages)
    n_contents = match_entries(contents, blocks, n_pages)
    # A list of which hardly anything is found belongs to some other document.
    trust_bookmarks = n_bookmarks >= 3 and n_bookmarks >= .4 * len(bookmarks) or bool(bookmarks) and n_bookmarks == len(bookmarks)
    trust_contents = n_contents >= 3 or bool(contents) and n_contents == len(contents)
    anchored = {}
    for source, entries, trusted in (("toc", contents, trust_contents), ("bookmark", bookmarks, trust_bookmarks)):
        if trusted:
            anchored.update((e.block, (e.level, source)) for e in entries if e.block is not None)
    return anchored


# ---- 2. candidates: which blocks can be headings at all -----------------------

def _candidates(blocks, body, anchored, n_pages, first_page_prose):
    for b in blocks:
        _set(b, 0, "", 0.0)
    section_numbers = _section_numbers(blocks, body, anchored)
    lettered = _letter_scheme(blocks)
    smaller_body = body
    if len(lettered) > len(section_numbers):
        section_numbers = {}
        # such headings may be set smaller than the text, and so are those beside them without a number
        smallest = min(blocks[i].size for i in lettered)
        smaller_body = copy(body)
        smaller_body.size = min(smallest, body.size)
    else:
        lettered = {}

    headings = []
    for i, b in enumerate(blocks):
        if b.item is not None or b.dead:
            continue
        b.depth = lettered.get(i) or section_numbers.get(i) or b.depth
        on_cover = b.page == 0 and n_pages > 2 and not first_page_prose
        if i in anchored or b.depth:
            accepted = True
        elif lettered and smallest <= b.size < body.size - .6 and b.bold and b.air and is_capitals(b.text) \
                and looks_like_heading(b, smaller_body):
            accepted = True
        elif on_cover:                           # neither typography nor tags mean much there
            accepted = False
        else:
            accepted = _tagged_as_heading(b) or looks_like_heading(b, body)
        if accepted:
            b.key = style_of(b)
            headings.append(i)
    return headings


def _tagged_as_heading(b):
    return b.tag and b.distinct and b.nlines <= 4 and b.text[-1] not in ".;," \
        and not CAPTION.match(b.text) and not CITATION.search(b.text)


def looks_like_heading(b, body):
    """Do the type and the wording of the block allow a heading? `body` is the style of the running text."""
    text = b.text
    if b.item is not None or b.dead or b.shared_row or b.nlines > 3 or len(text) > 180:
        return False
    n_letters = sum(c.isalpha() for c in text)
    if n_letters < 3 or n_letters < .45 * len(text.replace(" ", "")):
        return False
    if CAPTION.match(text) or CITATION.search(text) or BULLET.match(text.split()[0]) or text.count(SUP_ON) > 1:
        return False
    if b.nlines == 1 and b.air and b.size > body.size - 2 and is_capitals(text) and main_section(text) not in (None, "abstract"):
        return True                              # DISCUSSION on a line of its own needs no bold type
    much_larger = b.size >= body.size + 1.5
    if text[-1] in ";," or text[-1] == "." and not much_larger:
        return False
    if text[0].islower() or text[0] in "([\"“" or re.search(r"@|https?:|www\.", text):
        return False
    is_references = bool(REFERENCES.match(text))
    if b.size < body.size - .6 and not (b.bold and b.air and is_references):
        return False
    if text.endswith(":") and not (b.bold or b.size > body.size + .8):
        return False
    return b.distinct or b.apart and b.air and is_references


def _section_numbers(blocks, body, anchored):
    """{position: depth} of the headings whose numbers form one sequence.

    Sets b.depth right away for "Appendix 1" and "Section 1", which count on their own.
    """
    numbered = []                                # (position, number, weight of the evidence)
    for i, b in enumerate(blocks):
        if b.item is not None or b.dead:
            continue
        depth = number_depth(b.text)
        if not depth or CAPTION.match(b.text):
            continue
        match = NUMBER.match(b.text)
        title = b.text[match.end():]
        styled = looks_like_heading(b, body) or b.runin or depth == 1 and b.apart and b.air and len(title) < 120
        if i in anchored:
            weight = 4.0
        elif not title[:1].isupper() or b.nlines > 3 or len(b.text) > 200 or b.shared_row:
            continue
        elif depth >= 2:
            ends_like_text = b.text[-1] in ".;,:" and not styled
            if ends_like_text or not b.distinct and len(title) > 110:
                continue
            weight = 2.0 if styled else .8
        elif styled:
            weight = 1.6
        else:
            continue
        if match.group(1):
            if styled or i in anchored:
                b.depth = depth
        else:
            numbered.append((i, tuple(number_parts(match.group(2).upper())), weight))
    in_sequence = _best_sequence(numbered)
    return {i: len(number) for i, number, _ in numbered if i in in_sequence}


def _best_sequence(items):
    """Pick the numbered lines that together form one plausible sequence of section numbers.

    Real section numbers only ever go up, while look-alikes (list items, cross references,
    doses, a quoted table of amendments) break the order. Scoring whole sequences instead of
    judging lines one by one lets a wrong early candidate be outvoted by what follows.
    items: [(index, number tuple, weight)] in reading order -> set of accepted indexes
    """
    if not items:
        return set()
    best = []                                    # for each item: (score of the best sequence ending here, item before it)
    for n, (_, number, weight) in enumerate(items):
        choice = (weight - _step_cost(None, number), None)
        for before in range(n - 1, max(-1, n - 400), -1):
            cost = _step_cost(items[before][1], number)
            if cost is not None and best[before][0] + weight - cost > choice[0]:
                choice = (best[before][0] + weight - cost, before)
        best.append(choice)
    n = max(range(len(best)), key=lambda k: best[k][0])
    accepted = set()
    while n is not None:
        accepted.add(items[n][0])
        n = best[n][1]
    return accepted


def _step_cost(before, number):
    """Cost of `number` coming right after `before` in a table of sections; None = cannot."""
    if before is None:
        is_first = number[0] in ("0", "1", "2", "A", "I") and all(part in ("1", "2") for part in number[1:])
        return 0 if is_first else 1.5
    starts_over = number in (("1",), ("1", "1"), ("0",)) and (len(before) > 1 or before[0] != "1")
    if starts_over:
        return 5                                 # a second document in the same file
    a, b = _sortable(before), _sortable(number)
    if b <= a:
        return None
    same = 0                                     # leading parts the two share
    while same < min(len(a), len(b)) and a[same] == b[same]:
        same += 1
    is_letter, value = b[same]
    high_tail = sum(1 for letter, v in b[same + 1:] if v > 2 and not letter)      # 4.7 cannot open section 4
    levels_skipped = len(b) - same - 1
    if same == len(a):                           # one level or more deeper
        return .6 * levels_skipped + (0 if value <= 1 or is_letter else 1.0) + high_tail
    was_letter, old_value = a[same]
    jump = value - old_value if was_letter == is_letter else 1
    return min(3.0, .8 * (jump - 1)) + .5 * levels_skipped + high_tail


def _sortable(number):
    """('4', '2', 'B') -> ((0, 4), (0, 2), (1, 66)): digits by value, letters after them."""
    return tuple((0, int(part)) if part.isdecimal() else (1, ord(part[0])) for part in number)


def _letter_scheme(blocks):
    """Headings numbered I, II, III with A, B, C beneath: {position: depth}.

    Initials ("I. Newton") and list items look the same one by one. So the Roman numbers have to run
    from I with hardly a gap, and the letters from A within one of them.
    """
    romans, letters = [], []                     # (position, value)
    for i, b in enumerate(blocks):
        if b.item is not None or b.dead or b.nlines > 3 or len(b.text) > 180 or b.shared_row or not (b.distinct or b.apart):
            continue
        match = re.match(r"([A-Z]|[IVXL]+)\.\s+(\S.*)", b.text)
        if not match or b.text[-1] in ";,":
            continue
        label, title = match.groups()
        if not title[0].isupper() or not re.search(r"[^\W\d_]{3}", title):
            continue
        if re.fullmatch("[IVXL]+", label):
            romans.append((i, roman_to_int(label)))
        if len(label) == 1:                      # I, V, X and L can be either
            letters.append((i, ord(label) - ord("A") + 1))

    sections, last = [], 0
    for i, value in romans:
        some_missed = last + 1 < value <= last + 3 and len(romans) > 2       # or merged with a line above
        if value == last + 1 or some_missed:
            sections.append(i)
            last = value
    if len(sections) < max(3, .6 * last):
        return {}
    if len(sections) < 4 and blocks[sections[0]].page == blocks[sections[-1]].page:
        return {}                                # a short list on one page

    depths = dict.fromkeys(sections, 1)
    for start, end in zip(sections, sections[1:] + [len(blocks)]):
        expected = 1
        for i, value in letters:
            if start < i < end and value == expected:
                depths[i] = 2
                expected += 1
    parent, expected = 0, 1                      # "1) Data sets: ..." below a letter
    for i, b in enumerate(blocks):
        if i in depths:
            parent, expected = depths[i], 1
        elif b.item is None and b.runin and parent >= 2 and b.text.startswith(f"{expected})"):
            depths[i] = 3
            expected += 1
    return depths


def _drop_look_alikes(blocks, headings, anchored):
    """Drop long runs of emphasised lines, and styles used once for emphasis."""
    def certain(i):
        return i in anchored or blocks[i].depth or blocks[i].tag
    keep, candidates = set(headings), set(headings)
    run = []

    def end_run():
        # That many "headings" with nothing beneath them are a cover, a form or an address.
        if len(run) >= 5 or len(run) >= 3 and len({blocks[i].key for i in run}) == 1:
            keep.difference_update(i for i in run if not certain(i))
        run.clear()
    for i, b in enumerate(blocks):
        if i in candidates and not b.dead:
            run.append(i)
        elif not b.dead:
            end_run()
    end_run()                                    # nothing follows the last headings

    uses = Counter(blocks[i].key for i in keep)

    def mere_emphasis(b):
        weak = not b.bold and b.size < b.body_size + .8
        if not weak or uses[b.key] > 1 and b.air:
            return False
        return not (is_capitals(b.text) and b.air) and not (b.underline and uses[b.key] > 1)
    return sorted(i for i in keep if certain(i) or not mere_emphasis(blocks[i]))


# ---- 3. levels from numbers, bookmarks, contents page and tags ----------------

def _local_numbers(blocks, headings, anchored, n_pages):
    """{position: depth} of numbers that do not rule the document; their b.depth is cleared.

    Numbers rule the document only if they run through it. A handful of numbered lines, or a
    numbered attachment at the back, says nothing about the headings around it.
    """
    def has_label(b):                            # "Appendix 1", "Section 2"
        match = NUMBER.match(b.text)
        return bool(match and match.group(1))
    with_depth = [i for i in headings if blocks[i].depth]
    labelled = [i for i in with_depth if has_label(blocks[i])]
    plain_numbers = [i for i in with_depth if not has_label(blocks[i])]
    if not plain_numbers:                        # "Appendix 1" alone is not a numbering scheme either
        for i in labelled:
            blocks[i].depth = 0
        return {}
    pages_covered = blocks[plain_numbers[-1]].page - blocks[plain_numbers[0]].page + 1
    few = len(plain_numbers) < .3 * len(headings)
    in_one_place = len(plain_numbers) < 5 or pages_covered < .4 * n_pages
    if not (few and in_one_place):
        return {}
    local = {i: blocks[i].depth for i in plain_numbers if i not in anchored}
    for i in with_depth:
        blocks[i].depth = 0
    return local


def _levels_from_evidence(blocks, headings, anchored):
    """Set the levels that something states, and return what they teach: {style: (level, share of its uses)}."""
    has_deep_numbers = any(blocks[i].depth > 1 for i in headings)
    if not has_deep_numbers:
        _split_contents_levels(blocks, [i for i in headings if i in anchored and anchored[i][1] == "toc"], anchored)
    for i in headings:
        b = blocks[i]
        anchor_level, anchor_source = anchored.get(i, (0, None))
        # Without deeper numbers "1." alone says little: a bookmark knows better, and so does style.
        number_counts = b.depth > 1 or b.depth and (has_deep_numbers or anchor_source is None)
        if number_counts and (has_deep_numbers or anchor_source != "bookmark"):
            _set(b, b.depth, "number", .97)
            if b.depth == 1 and not has_deep_numbers:
                b.level = 0                      # let style decide
        elif anchor_level:
            _set(b, anchor_level, anchor_source, .97 if anchor_source == "bookmark" else .95)
        elif b.tag and b.tag[1:].isdecimal():
            _set(b, int(b.tag[1:]), "tag", .9)

    with_level = [blocks[i] for i in headings if blocks[i].level]
    tag_levels = sorted({b.level for b in with_level if b.source == "tag"})
    if tag_levels and not any(blocks[i].source in ("toc", "bookmark", "number") for i in headings):
        for b in with_level:                     # documents that start at H2
            b.level = tag_levels.index(b.level) + 1

    if any(b.source == "toc" for b in with_level):
        _even_out_contents_levels(with_level)
    levels_of = defaultdict(Counter)
    for b in with_level:
        levels_of[b.key][b.level] += 1
    known = {}
    for style, levels in levels_of.items():
        level, n = levels.most_common(1)[0]
        known[style] = (level, n / sum(levels.values()))
    return known


def _even_out_contents_levels(headings):
    """Give headings that look the same one level where the contents page is uneven but the type is clear.

    Indents can shift from one contents page to the next, or stand elsewhere for entries without a number.
    The type decides only if every level in use has a style of its own: a document may well use one style
    for two levels, and then the contents page is all there is.
    """
    listed, stated = defaultdict(Counter), defaultdict(Counter)                # style -> levels: from the contents, from numbers
    for b in headings:
        if b.source in ("toc", "number"):
            (listed if b.source == "toc" else stated)[b.key][b.level] += 1
    number_level = {style: next(iter(levels)) for style, levels in stated.items() if len(levels) == 1 and sum(levels.values()) >= 2}
    usual = {style: levels.most_common(1)[0] for style, levels in listed.items() if sum(levels.values()) >= 3}
    shifts = Counter()                           # how much deeper numbers place a style than the contents page does
    for style in usual.keys() & number_level.keys():
        shifts[number_level[style] - usual[style][0]] += sum(listed[style].values())
    shift = shifts.most_common(1)[0][0] if shifts else 0
    level_of = {style: max(1, number_level.get(style, level + shift)) for style, (level, _) in usual.items()}

    n_listed = sum(sum(levels.values()) for levels in listed.values())
    n_usual = sum(n for _, n in usual.values())
    n_with_style = sum(sum(listed[style].values()) for style in usual)
    if n_with_style < .8 * n_listed or not .6 * n_with_style <= n_usual <= .9 * n_with_style:
        return                                   # too uneven to learn from, or a few exceptions, which may well be meant
    levels_in_use = Counter()
    for levels in listed.values():
        levels_in_use.update(levels)
    common = {level for level, n in levels_in_use.items() if n >= .1 * n_listed}
    sizes = sorted({style.size for style in level_of})
    n_size_steps = 1 + sum(1 for a, b in zip(sizes, sizes[1:]) if b - a >= .9)
    if min(n_size_steps, len(set(level_of.values()))) < max(2, len(common)):
        return                                   # one size serves two levels
    if any(a.size - b.size >= .9 and level_of[a] >= level_of[b] for a in level_of for b in level_of):
        return                                   # larger type further down: the type is not clear
    for b in headings:
        if b.source == "toc" and b.key in level_of:
            b.level = level_of[b.key]


def _split_contents_levels(blocks, listed, anchored):
    """Split contents-page levels that the page typography shows to be several levels.

    Many contents pages indent less than the document nests, down to not at all. The entries are
    certain to be headings, so their styles can be ranked without the noise of bold labels.
    """
    if len(listed) < 8:
        return
    uses = defaultdict(Counter)                  # contents level -> how often each style appears on it
    for i in listed:
        uses[anchored[i][0]][blocks[i].key] += 1
    main_level = {style: max(uses, key=lambda level: uses[level][style]) for styles in uses.values() for style in styles}
    rank = rank_styles(blocks, listed)
    sublevel = {}                                # (contents level, style) -> 0, 1, 2 ... within that level
    for level, styles in uses.items():
        enough = max(3, .05 * sum(styles.values()))
        # a style that mostly stands on another level is misplaced here, not a level of its own
        solid = [style for style, n in styles.items() if n >= enough and (main_level[style] == level or n > .5 * uses[main_level[style]][style])]
        if len(uses) == 1:                       # no indentation at all: go by rank
            ranks = {rank[style] for style in solid}
            for style in styles:
                sublevel[level, style] = sum(1 for r in ranks if r < rank[style])
        else:                                    # indentation did speak: only a clear size step overrules it
            steps = []
            for size in sorted({style.size for style in solid}, reverse=True):
                if not steps or steps[-1] - size >= 1:
                    steps.append(size)
            for style in styles:
                larger = sum(1 for size in steps if size > style.size + .5)
                sublevel[level, style] = min(larger, max(0, len(steps) - 1))

    def position(i):
        level = anchored[i][0]
        return level, sublevel[level, blocks[i].key]
    positions = sorted({position(i) for i in listed})
    if len(positions) > len(uses):
        new_level = {p: n + 1 for n, p in enumerate(positions)}
        anchored.update([(i, (new_level[position(i)], "toc")) for i in listed])


# ---- 4. levels from style ------------------------------------------------------

def _levels_from_style(blocks, headings, known):
    """Give a level to the headings that have none, from their style."""
    rank = rank_styles(blocks, headings)
    if not known:
        for i in headings:
            _set(blocks[i], rank[blocks[i].key], "style", .75)
        return
    highest_known = min(level for level, _ in known.values())

    def outranks(style, other):
        return prominence(style) > prominence(other) + .3
    unknown = {blocks[i].key for i in headings} - set(known)
    # Styles that outrank every known one are spread over the levels left above them.
    above_all = sorted({rank[s] for s in unknown if not any(outranks(k, s) for k in known)})
    for i in headings:
        b = blocks[i]
        if b.level:
            continue
        level, share = known.get(b.key, (0, 0))
        if share >= .7:
            _set(b, level, "style", .85)
            continue
        above = [known[style][0] for style in known if outranks(style, b.key)]
        if above:
            # Just below the nearest heading that outranks this one, or else the deepest style that does.
            _set(b, (_enclosing_level(blocks, headings, i, outranks) or max(above)) + 1, "style", .6)
        else:
            room = max(1, highest_known - 1)
            place = above_all.index(rank[b.key]) + 1 if rank[b.key] in above_all else 1
            _set(b, min(room, place), "style", .6)


def _enclosing_level(blocks, headings, i, outranks):
    """Level of the nearest heading before i that outranks it and got its level from something firmer than style."""
    for j in reversed([h for h in headings if h < i]):
        b = blocks[j]
        if b.level and b.source != "style" and outranks(b.key, blocks[i].key):
            return b.level
    return 0


# ---- 5. corrections ------------------------------------------------------------

def _place_local_numbers(blocks, headings, local):
    """A local numbering hangs under the heading it follows."""
    parent = None
    for n, i in enumerate(headings):
        b = blocks[i]
        if i in local:
            if parent is None:
                parent = blocks[headings[n - 1]].level if n else 0
            _set(b, parent + local[i], "number", .8)
        elif parent is not None and b.level <= parent:
            parent = None


def _raise_main_sections(blocks, headings):
    """Introduction, Methods, Results, Discussion are peers; what looks the same in between belongs under them."""
    found = {}
    for n, i in enumerate(headings):             # the last of each: a summary at the front repeats the names
        name = main_section(blocks[i].text)
        if name:
            found[name] = n
    main = [found[name] for name in ("introduction", "methods", "results", "discussion") if name in found]
    if len(main) < 3 or "methods" not in found or main != sorted(main) and len(main) < 4:
        return
    first, last = min(main), max(main)
    peers = {*main, *(found[name] for name in ("conclusion", "references", "abstract") if name in found)}
    level = min(blocks[headings[n]].level for n in main)
    most_prominent = max(prominence(blocks[headings[n]].key) for n in main)
    for i in headings[first:last]:
        if blocks[i].level < level or prominence(blocks[i].key) > most_prominent + .3:
            return                               # parts or chapters stand above them

    moved_down = False                           # did the last heading on the main level move? then what is below it moves too
    for n in range(first, len(headings)):
        b = blocks[headings[n]]
        back_matter = n > last and b.level <= level and BACK_MATTER.match(strip_number(b.text))
        if n in peers or back_matter:
            b.level, moved_down = level, False
        elif n > max(peers) or n > last and "discussion" not in found:
            break
        elif b.level <= level:
            b.level, moved_down = level + 1, True
        elif moved_down:
            b.level += 1


def _close_gaps(blocks, headings, numbered):
    """No level that no heading uses; no heading more than one deeper than its parent."""
    used = sorted({blocks[i].level for i in headings})
    open_sections = []                           # (level as found, level as set)
    for i in headings:
        b = blocks[i]
        level = b.level if numbered else used.index(b.level) + 1
        while open_sections and open_sections[-1][0] >= level:
            open_sections.pop()
        b.level = open_sections[-1][1] + 1 if open_sections else 1
        open_sections.append((level, b.level))
