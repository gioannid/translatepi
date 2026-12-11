"""Provider text and validation for immutable glyph fragments and emphasis."""

from collections import Counter
from dataclasses import dataclass
import re
import unicodedata

from .layout import LIGATURES
from .model import Fragment, PdfBlock

TOKEN = re.compile(r"\[\[TP-[^\[\]\s]+\]\]", re.I)
STYLE_TOKEN = re.compile(r"\[\[TP-([A-Z0-9-]+)-([SE])(\d+)\]\]")


class InvalidPdfTranslation(ValueError):
    """A provider changed a protected token or returned no usable text."""


@dataclass(frozen=True, slots=True)
class PreparedBlock:
    text: str
    fragments: dict[str, Fragment]
    emphasis: dict[str, tuple[bool, bool]]
    style: tuple[bool, bool]


def prepare(block: PdfBlock) -> PreparedBlock:
    text = block.provider_text or ""
    fragments = {fragment.token.upper(): fragment for fragment in block.fragments}
    for token, fragment in fragments.items():
        text = text.replace(fragment.token, token)
    weights = Counter((g.bold, g.italic) for line in block.lines for g in line.glyphs if g.text.isalpha())
    style = weights.most_common(1)[0][0] if weights else (False, False)
    candidates = []
    for line in block.lines:
        runs = []
        for glyph in line.glyphs:
            face = (glyph.bold, glyph.italic)
            if not runs or runs[-1][0] != face:
                runs.append((face, []))
            runs[-1][1].append(glyph)
        for face, glyphs in runs:
            if face == style:
                continue
            chars = []
            for i, glyph in enumerate(glyphs):
                if i and glyph.box[0] - glyphs[i - 1].box[2] > .16 * glyph.size:
                    chars.append(" ")
                chars.append(glyph.text)
            phrase = " ".join(unicodedata.normalize("NFC", "".join(chars).translate(LIGATURES)).split())
            if len(phrase) < 2 or not any(c.isalpha() for c in phrase):
                continue
            # Only mark a unique match in the normalized source, outside existing placeholders.
            matches = list(re.finditer(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text))
            if len(matches) == 1:
                start, end = matches[0].span()
                if not any(start < token.end() and end > token.start() for token in TOKEN.finditer(text)):
                    candidates.append((start, end, face))
    slots = []
    for start, end, face in sorted(set(candidates)):
        if not slots or slots[-1][1] <= start:
            slots.append((start, end, face))
    emphasis = {}
    for i, (start, end, face) in reversed(list(enumerate(slots, 1))):
        prefix = f"[[TP-{block.id.upper()}-"
        opening, closing = f"{prefix}S{i}]]", f"{prefix}E{i}]]"
        emphasis[opening] = face
        text = text[:start] + opening + text[start:end] + closing + text[end:]
    return PreparedBlock(text, fragments, emphasis, style)


def validate(text: str, original: str, *, part=False) -> None:
    if not isinstance(text, str) or not text.strip():
        raise InvalidPdfTranslation("The PDF translation is empty")
    expected, actual = Counter(TOKEN.findall(original)), Counter(TOKEN.findall(text))
    if expected != actual or re.search(r"\[\[\s*TP\b", TOKEN.sub("", text), re.I):
        raise InvalidPdfTranslation("A PDF placeholder is missing, duplicated, changed, or unknown")
    if part:
        return
    open_style = None
    for match in TOKEN.finditer(text):
        style = STYLE_TOKEN.fullmatch(match[0])
        if style is None:
            continue
        key = style[1], style[3]
        if style[2] == "S" and open_style is None:
            open_style = key
        elif style[2] == "E" and open_style == key:
            open_style = None
        else:
            raise InvalidPdfTranslation("The PDF emphasis placeholders are out of order")
    if open_style is not None or not TOKEN.sub("", text).strip():
        raise InvalidPdfTranslation("The PDF translation has no prose or contains unpaired emphasis")
