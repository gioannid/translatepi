"""Infer reading order and safe text regions from page geometry."""

from collections import Counter
from dataclasses import dataclass
import re
from statistics import median
import unicodedata

from .encoding import SYMBOL_MARKS
from .model import Diagnostic, Fragment, PdfBlock, TextLine

MATH_FONT = re.compile(r"^(?:CMMI|CMMIB|CMSY|CMEX|MSBM|MSAM|MTMI|Symbol|STIX.*Math|CambriaMath)", re.I)
CODE_FONT = re.compile(r"Courier|Consolas|Mono|^CMTT", re.I)
MATH_OPERATOR = re.compile(r"[=+−±×÷∈∉∑∫√∞≤≥∀∃≠∧∨⇒→⊆∩∪<>∗]")
MATH_DELIMITED = re.compile(r"⌊[^⌊⌈⌋⌉]+⌋|⌈[^⌊⌈⌋⌉]+⌉")
MATH_ATOM = re.compile(r"[A-Za-z0-9](?:\d+)?|[α-ωΑ-Ω]|[A-Z]{2,5}")
TOKEN = re.compile(r"\S+")
LEADER = re.compile(r"(?<=\S) *(?:\. *){4,}(?=(?:\d+)?\s*$)")
NUMBER = re.compile(r"(?<![\w/])\d+(?:(?:[.,:/−-]\d+)+)?(?!\w)")
IDENTIFIER = re.compile(
    r"(?:https?://|www\.)\S+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|"
    r"(?<!\w)(?:[\w-]+(?:\.[A-Za-z][A-Za-z0-9]{0,5})+|"
    r"[A-Z]{2,}[/-]\s*[A-Z0-9*/-]+|[A-Z]+\d+[A-Z0-9*/-]*|"
    r"[A-Z]{2,}(?: [A-Z]{2,})+ \d+(?: \d+)*|"
    r"--?[a-zA-Z][\w-]*|\^[A-Za-z]+)(?!\w)"
)
LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
BULLET = re.compile(r"^\s*(?:[•◦▪●∗※†‡]|[*-](?=\s)|\d+[.)](?=\s)|\[\d+\])")
BOOKMARK = re.compile(r"^\d+(?:\.\d+)*\.?\s+")
BIBLIOGRAPHY = {"references", "bibliography", "works cited", "literature cited"}
LIGATURES = str.maketrans({char: unicodedata.normalize("NFKC", char) for char in "ﬀﬁﬂﬃﬄﬅﬆ"})


def union(boxes):
    iterator = iter(boxes)
    left, bottom, right, top = next(iterator)
    for x0, y0, x1, y1 in iterator:
        left, bottom, right, top = min(left, x0), min(bottom, y0), max(right, x1), max(top, y1)
    return left, bottom, right, top


def intersects(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


@dataclass(slots=True)
class _Line:
    record: TextLine
    size: float
    bold: bool
    source: str
    mapping: list
    split: bool = False
    contents: bool = False
    column: int = 0
    limits: tuple[float | None, float | None] = (None, None)
    table: tuple[float, float, float, float] | None = None

    @property
    def x(self):
        return self.record.box[0]

    @property
    def right(self):
        return self.record.box[2]

    @property
    def y(self):
        return self.record.baseline

    @property
    def width(self):
        return self.right - self.x


def _line(glyphs, y):
    raw = []
    mapping = []
    previous = None
    for glyph in glyphs:
        if previous is not None and not previous.text.isspace() and not glyph.text.isspace():
            if glyph.box[0] - previous.box[2] > .16 * min(previous.size, glyph.size):
                raw.append(" ")
                mapping.append(None)
        raw.append(glyph.text)
        mapping.extend([glyph] * len(glyph.text))
        previous = glyph
    source = "".join(raw)
    painted = [glyph for glyph in glyphs if glyph.text.strip()]
    box = union(glyph.box for glyph in painted)
    size = median(glyph.size for glyph in painted)
    return _Line(TextLine(tuple(glyphs), box, y, source), size,
                 sum(glyph.bold for glyph in painted) > len(painted) / 2, source, mapping)


def _rows(glyphs):
    rows = []
    # Establish the main baseline first so superscripts do not move the anchor.
    for glyph in sorted(glyphs, key=lambda g: (-round(g.size, 2), -g.baseline, g.box[0])):
        x, y = glyph.box[0], glyph.baseline
        nearby = [
            row for row in rows
            if abs(y - row[0]) <= min(2.2, .18 * max(glyph.size, row[1]))
            or (glyph.size < row[1] * .83 and abs(y - row[0]) < .68 * row[1]
                and row[3] - .8 * row[1] <= x <= row[4] + .8 * row[1])
        ]
        if nearby:
            row = min(nearby, key=lambda item: abs(y - item[0]))
            row[2].append(glyph)
            row[3] = min(row[3], x)
            row[4] = max(row[4], glyph.box[2])
        else:
            rows.append([y, glyph.size, [glyph], x, glyph.box[2]])
    return sorted(rows, key=lambda row: -row[0])


def _lines(glyphs, rules):
    vertical = [rule for rule in rules if rule[3] - rule[1] > 4 * (rule[2] - rule[0])]
    horizontal_rules = [rule for rule in rules if rule[2] - rule[0] > 4 * (rule[3] - rule[1])]
    rotated = {}
    horizontal = []
    for glyph in glyphs:
        if glyph.matrix[0] <= 0 or glyph.matrix[3] <= 0 or max(abs(glyph.matrix[1]), abs(glyph.matrix[2])) > .01:
            rotated.setdefault((glyph.path, glyph.operation), []).append(glyph)
        elif glyph.text.strip() or not glyph.reason:
            horizontal.append(glyph)
    result = [_line(run, run[0].baseline) for run in rotated.values() if any(g.text.strip() for g in run)]
    rows = _rows(horizontal)
    positions = []
    for y, size, glyphs, _, _ in rows:
        visible = sorted((g for g in glyphs if g.text.strip()), key=lambda g: g.box[0])
        positions.extend((y, right.box[0]) for left, right in zip(visible, visible[1:])
                         if right.box[0] - left.box[2] > 1.15 * size)
    for y, size, glyphs, _, _ in rows:
        parts = [[]]
        previous = None
        for glyph in sorted(glyphs, key=lambda g: (g.box[0], g.text.isspace())):
            if not glyph.text.strip():
                if parts[-1]:
                    parts[-1].append(glyph)
                continue
            if previous is not None:
                left, right = previous.box[2], glyph.box[0]
                gap = right - left
                rule = any(left - .5 <= (r[0] + r[2]) / 2 <= right + .5 and r[1] <= y <= r[3] for r in vertical)
                aligned = gap > 1.15 * size and sum(
                    abs(x - right) < .55 * size and .35 * size < abs(row_y - y) < 14 * size
                    for row_y, x in positions
                ) >= 2
                if rule or aligned or gap > 2.6 * size:
                    parts.append([])
            parts[-1].append(glyph)
            previous = glyph
        row_lines = []
        for part in parts:
            if not part:
                continue
            line = _line(part, y)
            previous = row_lines[-1] if row_lines else None
            bullet = previous and BULLET.match(previous.source)
            hanging = bullet and (not previous.source[bullet.end():].strip()) and line.x - previous.right < 2 * size
            leader = previous and LEADER.search(previous.source) and re.fullmatch(r"\s*\d+\s*", line.source)
            if hanging or leader:
                row_lines[-1] = _line((*row_lines[-1].record.glyphs, *line.record.glyphs), y)
            else:
                row_lines.append(line)
        for i, line in enumerate(row_lines):
            line.split = len(row_lines) > 1
            left = (row_lines[i - 1].right + line.x) / 2 if i else None
            right = (row_lines[i + 1].x + line.right) / 2 if i + 1 < len(row_lines) else None
            if i + 1 < len(row_lines):
                sibling = row_lines[i + 1]
                line.contents = bool(BOOKMARK.match(line.source) and re.fullmatch(r"\s*\d+\s*", sibling.source))
            cuts = [(r[0] + r[2]) / 2 for r in vertical if r[1] <= y <= r[3]]
            wall_left = max((x for x in cuts if x < line.x and (not i or x >= row_lines[i - 1].right)), default=None)
            wall_right = min((x for x in cuts if x > line.right and (i == len(row_lines) - 1 or x <= row_lines[i + 1].x)),
                             default=None)
            line.limits = (wall_left if wall_left is not None else left, wall_right if wall_right is not None else right)
            if wall_left is not None and wall_right is not None:
                row_edges = [(r[1] + r[3]) / 2 for r in horizontal_rules
                             if r[0] - 1 <= wall_left and r[2] + 1 >= wall_right]
                bottom = max((edge for edge in row_edges if edge <= line.record.box[1]), default=None)
                top = min((edge for edge in row_edges if edge >= line.record.box[3]), default=None)
                if bottom is not None and top is not None:
                    line.table = (wall_left, bottom, wall_right, top)
            result.append(line)
    return sorted(result, key=lambda line: (-line.y, line.x))


def _reading_order(lines, page_width):
    """Distinguish repeated prose columns from short label/value rows."""
    pairs = [(a, b) for a, b in zip(lines, lines[1:]) if a.y == b.y and a.table is None and b.table is None
             and min(a.width, b.width) > .21 * page_width and a.right < b.x
             and a.x < .5 * page_width + lines[0].x]
    if len(pairs) < 3:
        return lines
    _, exemplar = max(pairs, key=lambda pair: sum(abs(b.x - pair[1].x) < b.size for _, b in pairs))
    consistent = [(a, b) for a, b in pairs if abs(b.x - exemplar.x) < b.size]
    if len(consistent) < 3:
        return lines
    divide = (max(a.right for a, _ in consistent) + min(b.x for _, b in consistent)) / 2
    low, high = min(a.y for a, _ in consistent), max(a.y for a, _ in consistent)
    result = []
    band = []
    for line in lines:
        if low - 2 * line.size <= line.y <= high + 2 * line.size and (line.right < divide or line.x > divide):
            line.column = 1 if line.right < divide else 2
            line.split = False
            line.limits = (None, divide) if line.column == 1 else (divide, None)
            band.append(line)
        else:
            result.extend(sorted(band, key=lambda item: (item.column, -item.y)))
            band = []
            result.append(line)
    result.extend(sorted(band, key=lambda item: (item.column, -item.y)))
    return result


def _mapped(line, start, end):
    return tuple(dict.fromkeys(glyph for glyph in line.mapping[start:end] if glyph is not None))


def _math(line):
    """Use font and script evidence, then bridge operators and mathematical punctuation."""
    atoms = []
    for word in TOKEN.finditer(line.source):
        start, end = word.span()
        # Separate punctuation so adjacent prose can stay outside the fragment.
        for piece in re.finditer(r"[\w]+|[^\w]", word[0]):
            a, b = start + piece.start(), start + piece.end()
            glyphs = _mapped(line, a, b)
            if not glyphs:
                continue
            value = piece[0]
            math_font = any(MATH_FONT.search(g.font.split("+")[-1]) for g in glyphs)
            symbol = bool(MATH_OPERATOR.fullmatch(value))
            offset = [g.size < .85 * line.size and abs(g.baseline - line.y) > .16 * line.size for g in glyphs]
            script = all(offset)
            scripted_variable = any(offset) and bool(re.fullmatch(r"[a-zα-ω]\d+", value))
            seed = math_font or scripted_variable or (symbol and value not in "+=<>")
            candidate = seed or symbol or bool(MATH_ATOM.fullmatch(value)) or value in ",.()[]{}:/^|′'-"
            atoms.append((a, b, value, seed, candidate, script, symbol))
    spans = []
    index = 0
    while index < len(atoms):
        if not atoms[index][4]:
            index += 1
            continue
        end = index + 1
        while end < len(atoms) and atoms[end][4]:
            end += 1
        group = atoms[index:end]
        evidence = [i for i, item in enumerate(group) if item[3] or item[6]]
        if evidence:
            lo, hi = evidence[0], evidence[-1]
            if any(item[6] for item in group):
                while lo > 0 and MATH_ATOM.fullmatch(group[lo - 1][2]):
                    lo -= 1
                while hi + 1 < len(group) and MATH_ATOM.fullmatch(group[hi + 1][2]):
                    hi += 1
            while hi + 1 < len(group) and group[hi + 1][5]:
                hi += 1
            if lo > 0 and hi + 1 < len(group):
                opening, closing = group[lo - 1], group[hi + 1]
                if opening[2] + closing[2] in {"()", "[]", "{}"} and opening[1] == group[lo][0] and group[hi][1] == closing[0]:
                    lo, hi = lo - 1, hi + 1
            confident = any(item[3] for item in group[lo:hi + 1]) or (
                lo < hi and any(item[6] for item in group[lo:hi + 1]))
            if not confident and group[lo][2] in "<>" and len(group) == 1:
                # Navigation text commonly uses a standalone > between menu names.
                spans.append((group[lo][0], group[hi][1], "literal", False))
            else:
                spans.append((group[lo][0], group[hi][1], "math", not confident))
        index = end
    return spans


def _parts(line):
    bullet = BULLET.match(line.source) or (BOOKMARK.match(line.source) if line.contents or line.bold else None)
    leader = LEADER.search(line.source)
    if leader and not bullet:
        bullet = BOOKMARK.match(line.source)
    found = _math(line)
    for expression in MATH_DELIMITED.finditer(line.source):
        found = [part for part in found if part[1] <= expression.start() or part[0] >= expression.end()]
        found.append((*expression.span(), "math", False))
    if bullet:
        found = [part for part in found if part[0] >= bullet.end()]
        found.append((*bullet.span(), "bullet", False))
    if leader:
        # Leaders are punctuation, even when drawn with the same font as a formula.
        found = [part for part in found if part[1] <= leader.start()]
        found.append((*leader.span(), "leader", False))
    for i, character in enumerate(line.source):
        if (character in SYMBOL_MARKS or character in "※†‡⌊⌋⌈⌉") and not any(
            start <= i < end for start, end, _, _ in found
        ):
            found.append((i, i + 1, "literal", False))
    for pattern, kind in ((IDENTIFIER, "literal"), (NUMBER, "number")):
        for match in pattern.finditer(line.source):
            if not any(match.start() < end and start < match.end() for start, end, _, _ in found):
                end = match.start() + len(match[0].rstrip(".,;:!?)]"))
                found.append((match.start(), end, kind, False))
    for match in TOKEN.finditer(line.source):
        glyphs = _mapped(line, *match.span())
        if glyphs and all(CODE_FONT.search(g.font) for g in glyphs):
            if not any(match.start() < end and start < match.end() for start, end, _, _ in found):
                found.append((*match.span(), "literal", False))
    return sorted(found)


def _protection(line, parts, page_box, isolated):
    reasons = Counter(g.reason for g in line.record.glyphs if g.reason)
    if reasons:
        return reasons.most_common(1)[0][0]
    if not intersects(line.record.box, page_box):
        return "outside_crop"
    plain = "".join(c for i, c in enumerate(line.source)
                    if not any(start <= i < end for start, end, _, _ in parts))
    if LETTER.search(plain):
        if isolated and parts and parts[0][0] <= 1 and parts[0][2] == "math":
            formula = line.source[parts[0][0]:parts[0][1]]
            if MATH_OPERATOR.search(formula):
                return "display_math"
        if any(ambiguous for _, _, _, ambiguous in parts):
            return "ambiguous_math"
        return ""
    kinds = {kind for _, _, kind, _ in parts}
    if "math" in kinds:
        return "display_math"
    if "literal" in kinds:
        return "literal"
    return "number_or_decoration"


def _can_join(previous, line, first, kind, previous_kind, reason, previous_reason, rules, edge):
    if reason or previous_reason:
        return False
    if kind != previous_kind or kind in {"contents", "heading", "header", "footer"}:
        return False
    if kind == "cell" and (line.table is None or line.table != previous.table):
        return False
    size = previous.size
    dy = previous.y - line.y
    if previous.column != line.column or abs(line.size - size) > .17 * size or previous.bold != line.bold:
        return False
    if not .77 * size < dy < 1.66 * size:
        return False
    if line.x > previous.x + .45 * size:
        marker = BULLET.match(previous.source)
        if not marker or line.x - previous.x > 2.2 * size:
            return False
    if previous.x - line.x > 2.2 * size or BULLET.match(line.source):
        return False
    if any(line.y < rule[1] < previous.y and rule[2] > line.x and rule[0] < line.right for rule in rules):
        return False
    if kind != "cell" and previous.width < 12 * size:
        return False
    if previous.right < edge - 5 * size and re.search(r'[.!?][”\')"]?\s*$', previous.source):
        return False
    if line.x > first.x + (.45 if not BULLET.match(first.source) else 2.2) * size:
        return False
    return True


def _label(line, parts, box, body_size, rules):
    near_bottom = line.y - box[1] < (box[3] - box[1]) * .125
    near_top = box[3] - line.y < (box[3] - box[1]) * .075
    if line.contents or any(kind == "leader" for _, _, kind, _ in parts):
        return "contents"
    if line.y - box[1] < (box[3] - box[1]) * .19 and line.size < .91 * body_size:
        marked = bool(re.match(r"^\s*(?:[∗*※†‡]|\d+\b)", line.source))
        ruled = any(rule[0] <= line.x + line.size and line.y < rule[1] < line.y + 4 * body_size for rule in rules)
        if marked or ruled:
            return "footnote"
    if line.table:
        return "cell"
    if near_bottom and (line.size < .93 * body_size or not LETTER.search(line.source)):
        return "footer"
    if near_top and line.size < .88 * body_size:
        return "header"
    if line.split:
        return "cell"
    if line.size > 1.1 * body_size or (line.bold and line.width < 23 * line.size):
        return "heading"
    return "prose"


def make_blocks(number, box, glyphs, rules, artwork, entry, references):
    if not any(g.text.strip() for g in glyphs):
        return (), (Diagnostic("no_text", "No decoded text on this page", box),), entry, references
    lines = _reading_order(_lines(glyphs, rules), box[2] - box[0])
    sizes = Counter(round(line.size, 1) for line in lines for _ in range(max(1, len(line.source) // 15)))
    body = sizes.most_common(1)[0][0]
    groups = []
    notes = []
    vocabulary = {word.casefold() for line in lines for word in re.findall(r"[^\W\d_]+", line.source.translate(LIGATURES))}
    for i, line in enumerate(lines):
        parts = _parts(line)
        kind = _label(line, parts, box, body, rules)
        if groups and groups[-1][0] == "footnote" and kind in {"prose", "footer"}:
            previous = groups[-1][2][-1][0]
            if 0 < previous.y - line.y < 1.65 * line.size and abs(previous.size - line.size) < .15 * line.size:
                kind = "footnote"
        title = line.source.strip().casefold()
        neighbors = lines[max(0, i - 1):i] + lines[i + 1:i + 2]
        isolated = bool(neighbors) and all(abs(line.y - other.y) > 1.65 * line.size for other in neighbors)
        reason = _protection(line, parts, box, isolated)
        if references:
            reason = reason or "bibliography"
        if title in BIBLIOGRAPHY and not reason and kind in {"heading", "prose"}:
            kind = "heading"
            references = True
        if reason in {"ambiguous_math", "undecodable_glyph", "decorative_form"}:
            notes.append(Diagnostic(reason, line.source.strip(), line.record.box))
        edge = max((candidate.right for candidate in lines if candidate.column == line.column
                    and abs(candidate.size - line.size) < .15 * line.size), default=line.right)
        if groups and _can_join(groups[-1][2][-1][0], line, groups[-1][2][0][0],
                                kind, groups[-1][0], reason, groups[-1][1], rules, edge):
            groups[-1][2].append((line, parts))
        else:
            groups.append((kind, reason, [(line, parts)]))
    blocks = []
    for i, (kind, reason, group) in enumerate(groups, 1):
        block_id = f"p{number:04d}-b{i:04d}"
        records = tuple(line.record for line, _ in group)
        bounds = union(record.box for record in records)
        provider, fragments = _provider(group, block_id, vocabulary)
        region = _region(group, bounds, box, lines, rules, artwork)
        provider = provider if not reason else None
        blocks.append(PdfBlock(block_id, entry if provider else None, kind,
                               "\n".join(record.source_text.rstrip() for record in records),
                               provider, records, bounds, region, fragments, reason))
        entry += bool(provider)
    return tuple(blocks), tuple(notes), entry, references


def _provider(group, block_id, vocabulary):
    rows = []
    fragments = []
    for line, spans in group:
        parts = []
        cursor = 0
        for start, end, kind, ambiguous in spans:
            if start < cursor:
                continue
            text = line.source[start:end]
            glyphs = _mapped(line, start, end)
            if not glyphs:
                continue
            token = f"[[TP-{block_id}-{len(fragments) + 1}]]"
            fragments.append(Fragment(token, kind, text, glyphs, union(g.box for g in glyphs),
                                      line.y, ambiguous))
            parts.extend((line.source[cursor:start], token, " " if text.endswith(" ") else ""))
            cursor = end
        parts.append(line.source[cursor:])
        rows.append(" ".join(unicodedata.normalize("NFC", "".join(parts).translate(LIGATURES)).split()))
    result = rows[0]
    for continuation in rows[1:]:
        tail = re.search(r"([^\W\d_]+)-$", result)
        head = re.match(r"([^\W\d_]+)", continuation)
        joined = (tail[1] + head[1]).casefold() if tail and head else ""
        verified = joined and (joined in vocabulary or joined + "s" in vocabulary)
        # A soft hyphen or a second occurrence supports removing the painted hyphen.
        if result.endswith("\u00ad") or verified:
            result = result[:-1] + continuation
        else:
            result += " " + continuation
    return result, tuple(fragments)


def _region(group, bounds, page, lines, rules, artwork):
    x0, y0, x1, y1 = bounds
    left, bottom, right, top = page
    records = {id(line) for line, _ in group}
    for line, _ in group:
        lo, hi = line.limits
        if lo is not None:
            left = max(left, lo)
        if hi is not None:
            right = min(right, hi)
    obstacles = [line.record.box for line in lines if id(line) not in records]
    for a, b, c, d in (*obstacles, *rules, *artwork):
        if b < y1 and d > y0:
            if c <= x0:
                left = max(left, c)
            if a >= x1:
                right = min(right, a)
        if a < x1 and c > x0:
            if d <= y0:
                bottom = max(bottom, d)
            if b >= y1:
                top = min(top, b)
    return min(left, x0), min(bottom, y0), max(right, x1), max(top, y1)
