"""Read-only extraction records. Geometry is in PDF points, with y increasing up."""

from dataclasses import dataclass
from typing import Literal

Box = tuple[float, float, float, float]
Matrix = tuple[float, float, float, float, float, float]


@dataclass(frozen=True, slots=True)
class Operation:
    stream: int
    index: int
    operator: bytes
    object_id: int | None = None


@dataclass(frozen=True, slots=True)
class Invocation:
    call: Operation
    name: str
    object_id: int | None


@dataclass(frozen=True, slots=True)
class Glyph:
    page: int
    path: tuple[Invocation, ...]
    operation: Operation
    operand: int
    start: int
    end: int
    encoded: bytes
    text: str
    advance: float
    tj_advance: float
    matrix: Matrix
    baseline: float
    box: Box
    font: str
    size: float
    bold: bool
    italic: bool
    color: tuple[float, ...]
    color_space: str
    reason: str = ""
    font_resource: str = ""
    font_path: tuple[Invocation, ...] = ()
    font_size: float = 0
    scaling: float = 100
    rise: float = 0


@dataclass(frozen=True, slots=True)
class Diagnostic:
    reason: str
    detail: str
    box: Box | None = None
    operation: Operation | None = None
    path: tuple[Invocation, ...] = ()


@dataclass(frozen=True, slots=True)
class Fragment:
    token: str
    kind: Literal["math", "literal", "number", "leader", "bullet"]
    text: str
    glyphs: tuple[Glyph, ...]
    box: Box
    baseline: float
    ambiguous: bool = False


@dataclass(frozen=True, slots=True)
class TextLine:
    glyphs: tuple[Glyph, ...]
    box: Box
    baseline: float
    source_text: str


@dataclass(frozen=True, slots=True)
class PdfBlock:
    id: str
    entry_index: int | None
    kind: str
    source_text: str
    provider_text: str | None
    lines: tuple[TextLine, ...]
    box: Box
    region: Box
    fragments: tuple[Fragment, ...] = ()
    reason: str = ""


@dataclass(frozen=True, slots=True)
class PdfPage:
    number: int
    box: Box
    blocks: tuple[PdfBlock, ...]
    diagnostics: tuple[Diagnostic, ...]
    artwork: tuple[Box, ...]
    unassigned_glyphs: tuple[Glyph, ...] = ()
