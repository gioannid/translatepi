"""Fit searchable text and unscaled source fragments inside a PDF block."""

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
from statistics import median
import unicodedata

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from .model import Box, Fragment, Glyph, PdfBlock
from .protected import PreparedBlock, TOKEN, validate

FONT_DIR = Path(__file__).with_name("fonts")
FAMILIES = ("Sans", "Serif", "Mono")
STYLES = {(False, False): "Regular", (True, False): "Bold",
          (False, True): "Italic", (True, True): "BoldItalic"}
GREEK = "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩαβγδεζηθικλμνξοπρσςτυφχψωάέήίόύώϊϋΐΰΆΈΉΊΌΎΏΪΫ"


class PdfFitError(ValueError):
    """A block must remain in its original form."""


@lru_cache(maxsize=1)
def fonts():
    faces = {}
    for family in FAMILIES:
        for style in STYLES.values():
            name = f"Liberation{family}-{style}"
            font = TTFont(name, str(FONT_DIR / f"{name}.ttf"))
            if any(not font.face.charToGlyph.get(ord(c)) for c in GREEK):
                raise PdfFitError(f"{name} lacks required Greek glyphs")
            pdfmetrics.registerFont(font)
            faces[name] = font
    return faces


@dataclass(frozen=True, slots=True)
class PaintedText:
    text: str
    font: str
    x: float
    baseline: float
    size: float
    color: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class PaintedFragment:
    fragment: Fragment
    dx: float
    dy: float


@dataclass(frozen=True, slots=True)
class Layout:
    text: tuple[PaintedText, ...]
    moved: tuple[PaintedFragment, ...]
    fixed: tuple[Fragment, ...]
    boxes: tuple[Box, ...]
    size: float
    ratio: float
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Piece:
    text: str = ""
    font: str = ""
    fragment: Fragment | None = None

    def width(self, size):
        if self.fragment:
            return self.fragment.box[2] - self.fragment.box[0]
        return pdfmetrics.stringWidth(self.text, self.font, size)


def _family(font):
    name = font.split("+")[-1].lower()
    if "mono" in name or "courier" in name or name.startswith("cmtt"):
        return "Mono"
    if name.startswith(("cmss", "arial", "helvetica", "calibri")) or "sans" in name:
        return "Sans"
    if name.startswith("cm") or "times" in name or "serif" in name or "garamond" in name:
        return "Serif"
    return "Sans"


def _color(glyph: Glyph):
    supported = {"DeviceGray": 1, "DeviceRGB": 3, "DeviceCMYK": 4}
    if len(glyph.color) == supported.get(glyph.color_space) and all(
        isinstance(c, (int, float)) and 0 <= c <= 1 for c in glyph.color
    ):
        return glyph.color
    raise PdfFitError(f"Unsupported PDF paint color {glyph.color_space}")


def _pieces(text, prepared, family, fixed):
    face = prepared.style
    cursor = 0
    units = []
    current = []
    space = False

    def append_plain(value):
        nonlocal current, space
        font = f"Liberation{family}-{STYLES[face]}"
        for part in re.findall(r"\s+|\S+", unicodedata.normalize("NFC", value)):
            if part.isspace():
                if current:
                    units.append((space, current))
                    current = []
                space = bool(units)
            else:
                if any(not fonts()[font].face.charToGlyph.get(ord(c)) for c in part):
                    raise PdfFitError(f"{font} lacks a glyph for {part!r}")
                current.append(_Piece(part, font))

    for match in TOKEN.finditer(text):
        append_plain(text[cursor:match.start()])
        token = match[0]
        if token in prepared.fragments and token not in fixed:
            current.append(_Piece(fragment=prepared.fragments[token]))
        elif token in prepared.emphasis:
            face = prepared.emphasis[token]
        elif token not in prepared.fragments:
            face = prepared.style
        cursor = match.end()
    append_plain(text[cursor:])
    if current:
        units.append((space, current))
    return units


def _rows(units, size, width, indent):
    rows = []
    row = []
    length = 0.0
    for has_space, word in units:
        space = (pdfmetrics.stringWidth(" ", next((p.font for p in word if p.font), "LiberationSans-Regular"), size)
                 if has_space and row else 0)
        measured = [(piece, piece.width(size)) for piece in word]
        word_width = sum(value for _, value in measured)
        limit = width - (indent if not rows else 0)
        if row and length + space + word_width > limit:
            rows.append((length, row))
            row, length, space, limit = [], 0.0, 0.0, width
        if length + space + word_width > limit + 1e-6:
            return None
        length += space
        for piece, value in measured:
            row.append((length, piece))
            length += value
    if row:
        rows.append((length, row))
    return rows


def _position(rows, size, top, bottom, source_baseline, leading):
    y = source_baseline
    positioned = []
    previous_descent = 0
    for width, pieces in rows:
        ascent, descent = .92 * size, .24 * size
        for _, piece in pieces:
            if piece.fragment:
                f = piece.fragment
                ascent = max(ascent, f.box[3] - f.baseline)
                descent = max(descent, f.baseline - f.box[1])
        if not positioned:
            y = min(y, top - ascent)
        else:
            y -= max(leading * size, previous_descent + ascent + .05 * size)
        if y - descent < bottom - 1e-6:
            return None
        positioned.append((width, pieces, y, ascent, descent))
        previous_descent = descent
    return positioned


def fit(block: PdfBlock, prepared: PreparedBlock, translation: str, page_box: Box, *, unobstructed) -> Layout:
    fonts()
    validate(translation, prepared.text)
    if block.box[0] < page_box[0] - .75 or block.box[1] < page_box[1] - .75 or (
        block.box[2] > page_box[2] + .75 or block.box[3] > page_box[3] + .75
    ):
        raise PdfFitError("The source block extends beyond the crop box")
    glyphs = [g for line in block.lines for g in line.glyphs if g.text.isalpha()]
    if not glyphs:
        raise PdfFitError("The source block has no usable text style")
    sample = Counter(glyphs_key(g) for g in glyphs).most_common(1)[0][0]
    representative = next(g for g in glyphs if glyphs_key(g) == sample)
    family = _family(representative.font)
    color = _color(representative)
    size = median(g.size for g in glyphs)
    if size <= 0:
        raise PdfFitError("The source block has no usable font size")

    x0, y0, x1, y1 = block.box
    left, bottom, right, top = block.region
    # Share gaps with neighboring blocks and keep original first-line placement.
    bottom = max(page_box[1], (bottom + y0) / 2)
    top = min(page_box[3], (top + y1) / 2)
    right = min(right, page_box[2])
    center = (x0 + x1) / 2
    page_center = (page_box[0] + page_box[2]) / 2
    centered = block.kind in {"heading", "footer", "header"} and abs(center - page_center) < .44 * size
    right_aligned = block.kind in {"header", "footer"} and not centered and center > page_center
    left = max(page_box[0], left if centered or right_aligned else x0)
    if right_aligned:
        right = x1

    fixed = {}
    if block.kind == "contents":
        for token, fragment in prepared.fragments.items():
            if fragment.kind == "bullet":
                fixed[token] = fragment
                left = max(left, fragment.box[2] + .22 * size)
            elif fragment.kind in {"leader", "number"} and fragment.box[0] > x0 + size:
                # The destination number and leader stay at their printed positions.
                if fragment.kind == "leader" or fragment.box[2] >= x1 - .5:
                    fixed[token] = fragment
                    right = min(right, fragment.box[0] - .12 * size)
        if len(block.lines) == 1:
            bottom = max(bottom, block.lines[0].baseline - .29 * size)
    indent = 0 if centered or right_aligned or fixed else min(2 * size, max(0, block.lines[0].box[0] - x0))
    units = _pieces(translation, prepared, family, fixed)
    width = right - left
    if width <= 0 or not units:
        raise PdfFitError("No unobstructed space remains for translated text")

    def row_x(row_width, first):
        if centered:
            return max(left, min(center - row_width / 2, right - row_width))
        if right_aligned:
            return right - row_width
        return left + (indent if first else 0)

    def place(candidate, leading):
        rows = _rows(units, candidate, width, indent)
        positioned = _position(rows, candidate, top, bottom, block.lines[0].baseline, leading) if rows else None
        if positioned is None:
            return None
        placed = []
        for i, (row_width, pieces, y, ascent, descent) in enumerate(positioned):
            x = row_x(row_width, i == 0)
            box = (x, y - descent, x + row_width, y + ascent)
            if not unobstructed(box):
                return None
            placed.append((x, pieces, y, box))
        return placed

    chosen = size
    rows = place(size, 1.22) or place(size, 1.04)
    if rows is None:
        low, high = 0.01, size
        rows = place(low, 1.04)
        if rows is None:
            raise PdfFitError("Translated text and protected fragments could not fit without overlap")
        for _ in range(22):
            trial = (low + high) / 2
            result = place(trial, 1.04)
            if result is None:
                high = trial
            else:
                low, rows = trial, result
        chosen = low

    painted, moved, boxes = [], [], []
    for x, pieces, y, box in rows:
        boxes.append(box)
        for offset, piece in pieces:
            if piece.fragment:
                f = piece.fragment
                moved.append(PaintedFragment(f, x + offset - f.box[0], y - f.baseline))
            elif painted and painted[-1].font == piece.font and painted[-1].baseline == y:
                prev = painted[-1]
                text_width = pdfmetrics.stringWidth(prev.text, prev.font, chosen)
                gap = x + offset - prev.x - text_width
                space = pdfmetrics.stringWidth(" ", prev.font, chosen)
                if abs(gap) <= .0001 or abs(gap - space) <= .0001:
                    painted[-1] = PaintedText(prev.text + (" " if gap > .0001 else "") + piece.text,
                                              piece.font, prev.x, y, chosen, color)
                else:
                    painted.append(PaintedText(piece.text, piece.font, x + offset, y, chosen, color))
            else:
                painted.append(PaintedText(piece.text, piece.font, x + offset, y, chosen, color))

    ratio = chosen / size
    warnings = tuple(label for predicate, label in ((chosen < 7, "below_7pt"), (ratio < .75, "below_75_percent"))
                     if predicate)
    return Layout(tuple(painted), tuple(moved), tuple(fixed.values()), tuple(boxes), chosen, ratio, warnings)


def glyphs_key(glyph):
    return glyph.font, glyph.color, glyph.color_space
