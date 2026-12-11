"""Adobe Symbol uses private-use code points for variants of these marks."""

from pdfminer.glyphlist import glyphname2unicode

SYMBOL_MARKS = frozenset(
    glyphname2unicode[name + style]
    for name in ("copyright", "register", "trademark")
    for style in ("sans", "serif")
)
