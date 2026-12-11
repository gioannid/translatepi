"""Rebuild a derivative from source streams and transparent text overlays."""

from collections import defaultdict
from dataclasses import dataclass
import io
from itertools import zip_longest
from math import isfinite
import os
from pathlib import Path
import tempfile

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject, ByteStringObject, ContentStream, DecodedStreamObject, DictionaryObject,
    FloatObject, IndirectObject, NameObject, TextStringObject,
)
from reportlab.pdfgen.canvas import Canvas

from .layout import intersects
from .model import Box, Diagnostic
from .parser import _streams, parse_pdf
from .protected import InvalidPdfTranslation, prepare
from .streams import _copy_form
from .typesetter import Layout, PdfFitError, fit


class PdfRenderError(ValueError):
    """Source correspondence or derivative verification failed."""


@dataclass(frozen=True, slots=True)
class BlockReport:
    page: int
    block_id: str
    entry_index: int | None
    source_box: Box
    painted_boxes: tuple[Box, ...] = ()
    size: float | None = None
    ratio: float | None = None
    warnings: tuple[str, ...] = ()
    reason: str = ""
    translation: str | None = None


@dataclass(frozen=True, slots=True)
class RenderReport:
    output: Path
    pages: int
    blocks: tuple[BlockReport, ...]
    diagnostics: tuple[tuple[int, Diagnostic], ...] = ()

    @property
    def painted(self):
        return sum(block.size is not None for block in self.blocks)

    @property
    def retained_translations(self):
        return tuple(block for block in self.blocks if block.reason and block.translation is not None)


@dataclass(slots=True)
class _Edits:
    glyphs: dict
    children: dict

    @classmethod
    def empty(cls):
        return cls(defaultdict(list), {})

    def remove(self, glyph):
        if glyph.reason or glyph.operation.operator not in {b"Tj", b"TJ"}:
            raise PdfRenderError(f"Unsafe glyph selected for editing on page {glyph.page}")
        node = self
        for step in glyph.path:
            if step not in node.children:
                node.children[step] = self.empty()
            node = node.children[step]
        node.glyphs[glyph.operation].append(glyph)


def _encoded(item):
    if isinstance(item, TextStringObject):
        return item.original_bytes
    return bytes(item) if isinstance(item, ByteStringObject) else None


def _suppress(operands, operator, glyphs):
    seq = operands if operator == b"Tj" else operands[0]
    parts = defaultdict(dict)
    for glyph in glyphs:
        key = glyph.start, glyph.end
        if key in parts[glyph.operand] and parts[glyph.operand][key] != glyph:
            raise PdfRenderError("Two glyphs claim the same encoded bytes")
        parts[glyph.operand][key] = glyph
    if any(not 0 <= offset < len(seq) for offset in parts):
        raise PdfRenderError("The PDF text operand no longer exists")
    result = ArrayObject()
    for offset, item in enumerate(seq):
        if offset not in parts:
            result.append(item)
            continue
        raw = _encoded(item)
        if raw is None:
            raise PdfRenderError("A selected PDF text operand is not a string")
        cursor = 0
        advance = 0.0
        for (start, end), glyph in sorted(parts[offset].items()):
            if start < cursor or end > len(raw) or raw[start:end] != glyph.encoded or not isfinite(glyph.tj_advance):
                raise PdfRenderError("The selected PDF glyph bytes or advance no longer match")
            if start > cursor:
                if advance:
                    result.append(FloatObject(advance))
                    advance = 0.0
                result.append(ByteStringObject(raw[cursor:start]))
            advance += glyph.tj_advance
            cursor = end
        if advance or cursor == len(raw):
            result.append(FloatObject(advance))
        if cursor < len(raw):
            result.append(ByteStringObject(raw[cursor:]))
    return [result], b"TJ"


def _new_name(resources, prefix):
    i = len(resources)
    while NameObject(f"/{prefix}{i}") in resources:
        i += 1
    return NameObject(f"/{prefix}{i}")


def _replace_streams(writer, refs, resources, node):
    streams = {}

    def stream(call):
        if not 0 <= call.stream < len(refs):
            raise PdfRenderError("The edited content stream no longer exists")
        if call.stream not in streams:
            streams[call.stream] = ContentStream(refs[call.stream], writer)
        instructions = streams[call.stream].operations
        if not 0 <= call.index < len(instructions) or instructions[call.index][1] != call.operator:
            raise PdfRenderError("The edited PDF operator no longer matches")
        return instructions

    for call, glyphs in node.glyphs.items():
        ops = stream(call)
        ops[call.index] = _suppress(*ops[call.index], glyphs)
    if node.children:
        xobjects = DictionaryObject(resources["/XObject"])
        for step, child in node.children.items():
            ops = stream(step.call)
            name = NameObject(step.name)
            if ops[step.call.index][0] != [name] or name not in xobjects or xobjects[name].get("/Subtype") != "/Form":
                raise PdfRenderError("A form invocation no longer matches the source")
            form_ref = xobjects.raw_get(name)
            form = form_ref.get_object()
            form_resources = form["/Resources"] if "/Resources" in form else resources
            modified, local = _replace_streams(writer, [form_ref], form_resources, child)
            duplicate = _copy_form(form, modified[0].get_object().get_data(), local)
            alias = _new_name(xobjects, "TranslatePiForm")
            xobjects[alias] = writer._add_object(duplicate)
            ops[step.call.index] = ([alias], b"Do")
        resources = DictionaryObject(resources)
        resources[NameObject("/XObject")] = xobjects

    result = list(refs)
    for index, content in streams.items():
        content.operations = content.operations
        result[index] = _stream(content.get_data()).flate_encode()
    return result, resources


def _stream(data):
    stream = DecodedStreamObject()
    stream.set_data(data)
    return stream


def _resource_font(resources, glyph):
    try:
        for step in glyph.font_path:
            form = resources["/XObject"][NameObject(step.name)]
            if "/Resources" in form:
                resources = form["/Resources"]
        return resources["/Font"].raw_get(NameObject(glyph.font_resource))
    except KeyError as error:
        raise PdfFitError("The source font for a protected fragment could not be located") from error


def _num(value):
    return f"{value:.8f}".rstrip("0").rstrip(".") or "0"


def _replay(glyph, alias, dx, dy):
    colors = {"DeviceGray": (1, "g"), "DeviceRGB": (3, "rg"), "DeviceCMYK": (4, "k")}
    count, operator = colors.get(glyph.color_space, (0, ""))
    if not count or len(glyph.color) != count or not all(
        isinstance(c, (int, float)) and 0 <= c <= 1 for c in glyph.color
    ):
        raise PdfFitError("A protected fragment uses an unsupported paint color")
    a, b, c, d, x, y = glyph.matrix
    matrix = " ".join(map(_num, (a, b, c, d, x + dx, y + dy)))
    color = " ".join(map(_num, glyph.color))
    return (f"{color} {operator} /{alias} {_num(glyph.font_size)} Tf {_num(glyph.scaling)} Tz "
            f"{_num(glyph.rise)} Ts {matrix} Tm <{glyph.encoded.hex()}> Tj")


def _paint_layer(writer, page, resources, drawn):
    buffer = io.BytesIO()
    dims = tuple(map(float, (page.mediabox.width, page.mediabox.height)))
    canvas = Canvas(buffer, pagesize=dims, invariant=True, pageCompression=1)
    font_aliases = {}
    font_refs = DictionaryObject()
    events = []
    for layout in drawn:
        events.extend((run.baseline, run.x, run) for run in layout.text)
        events.extend((item.fragment.baseline + item.dy, item.fragment.box[0] + item.dx, item) for item in layout.moved)

    for _, _, item in sorted(events, key=lambda event: (-round(event[0], 5), event[1])):
        if hasattr(item, "text"):
            setter = {1: canvas.setFillGray, 3: canvas.setFillColorRGB, 4: canvas.setFillColorCMYK}[len(item.color)]
            setter(*item.color)
            canvas.setFont(item.font, item.size)
            canvas.drawString(item.x, item.baseline, item.text)
            continue
        lines = ["q BT 0 Tc 0 Tw 0 Tr"]
        for glyph in item.fragment.glyphs:
            key = glyph.font_path, glyph.font_resource
            if key not in font_aliases:
                alias = f"TPOriginal{len(font_aliases)}"
                font_aliases[key] = alias
                font_refs[NameObject(f"/{alias}")] = _resource_font(resources, glyph)
            lines.append(_replay(glyph, font_aliases[key], item.dx, item.dy))
        canvas._code.append("\n".join((*lines, "ET Q")))
    canvas.showPage()
    canvas.save()
    reportlab = PdfReader(buffer).pages[0]
    layer_resources = reportlab["/Resources"].clone(writer)
    layer_resources["/Font"].update(font_refs)
    layer = _stream(reportlab.get_contents().get_data()).flate_encode()
    layer[NameObject("/Type")] = NameObject("/XObject")
    layer[NameObject("/Subtype")] = NameObject("/Form")
    layer[NameObject("/BBox")] = ArrayObject([FloatObject(x) for x in (0, 0, *dims)])
    layer[NameObject("/Resources")] = layer_resources
    return writer._add_object(layer)


def _append_layer(writer, page, refs, resources, layer):
    resources = DictionaryObject(resources)
    xobjects = DictionaryObject(resources["/XObject"]) if "/XObject" in resources else DictionaryObject()
    alias = _new_name(xobjects, "TranslatePiOverlay")
    xobjects[alias] = layer
    resources[NameObject("/XObject")] = xobjects
    x, y = map(float, page.mediabox.lower_left)
    prefix = writer._add_object(_stream(b"q\n"))
    suffix = writer._add_object(_stream(f"Q\nq 1 0 0 1 {_num(x)} {_num(y)} cm {alias} Do Q\n".encode("ascii")))
    contents = [ref if isinstance(ref, IndirectObject) else writer._add_object(ref) for ref in refs]
    page[NameObject("/Contents")] = ArrayObject([prefix, *contents, suffix])
    page[NameObject("/Resources")] = resources


def _overlap(target, obstacle, original):
    if not intersects(target, obstacle):
        return False
    x0, y0 = max(target[0], obstacle[0]), max(target[1], obstacle[1])
    x1, y1 = min(target[2], obstacle[2]), min(target[3], obstacle[3])
    if min(x1 - x0, y1 - y0) <= .65:
        return False
    return x0 < original[0] - .65 or y0 < original[1] - .65 or x1 > original[2] + .65 or y1 > original[3] + .65


def _render_page(writer, page, parsed, translations):
    resources = page["/Resources"] if "/Resources" in page else DictionaryObject()
    reports = []
    accepted: list[Layout] = []
    placed = []
    edits = _Edits.empty()
    for block in parsed.blocks:
        args = parsed.number, block.id, block.entry_index, block.box
        if block.entry_index not in translations:
            reports.append(BlockReport(*args, reason=block.reason or "pending"))
            continue
        block_id, original, translation = translations.pop(block.entry_index)
        if block.reason or block.provider_text is None or block.id != block_id:
            raise PdfRenderError(f"An entry in the checkpoint is no longer editable ({block.id})")
        prepared = prepare(block)
        if prepared.text != original:
            raise PdfRenderError(f"An entry in the checkpoint differs from the source ({block.id})")
        obstacles = [other.box for other in parsed.blocks if other is not block] + list(parsed.artwork) + placed
        nearby = [box for box in obstacles if intersects(box, block.region)]

        def unobstructed(candidate):
            return not any(_overlap(candidate, obstacle, block.box) for obstacle in nearby)

        try:
            layout = fit(block, prepared, translation, parsed.box, unobstructed=unobstructed)
            for item in layout.moved:
                for glyph in item.fragment.glyphs:
                    _resource_font(resources, glyph)
                    _replay(glyph, "Probe", 0, 0)
        except (PdfFitError, InvalidPdfTranslation) as error:
            reports.append(BlockReport(*args, reason=str(error), translation=translation))
            continue
        fixed = {g for fragment in layout.fixed for g in fragment.glyphs}
        for line in block.lines:
            for glyph in line.glyphs:
                if glyph not in fixed and not glyph.reason:
                    edits.remove(glyph)
        accepted.append(layout)
        placed.extend(layout.boxes)
        reports.append(BlockReport(*args, layout.boxes, layout.size, layout.ratio, layout.warnings))
    if accepted:
        layer = _paint_layer(writer, page, resources, accepted)
        refs, resources = _replace_streams(writer, _streams(page), resources, edits)
        _append_layer(writer, page, refs, resources, layer)
    return reports


def _geometry(page):
    boxes = tuple(tuple(map(float, getattr(page, name))) for name in (
        "mediabox", "cropbox", "bleedbox", "trimbox", "artbox",
    ))
    annotations = page["/Annots"] if "/Annots" in page else ()
    return boxes, page.rotation, page.user_unit, tuple(ref.get_object().get("/Subtype") for ref in annotations)


def _verify(path, expected):
    with path.open("rb") as stream:
        reader = PdfReader(stream, strict=True)
        for page, geometry in zip_longest(reader.pages, expected):
            if page is None or geometry is None or _geometry(page) != geometry:
                raise PdfRenderError("The derivative's page structure differs from the source")
            contents = page.get_contents()
            if contents is not None:
                contents.operations
            if "/Resources" in page:
                _verify_forms(page["/Resources"], reader, set())


def _verify_forms(resources, reader, visited):
    if "/XObject" not in resources:
        return
    objects = resources["/XObject"]
    for name in objects:
        if name.startswith(("/TranslatePiOverlay", "/TranslatePiForm")):
            form = objects[name]
            if id(form) in visited:
                continue
            visited.add(id(form))
            ContentStream(form, reader).operations
            if "/Resources" in form:
                _verify_forms(form["/Resources"], reader, visited)


def render_pdf(source: Path, output: Path, translations: dict, *, validate_source, check_interrupt) -> RenderReport:
    """Write and verify a temporary derivative before replacing the output."""
    updates = dict(translations)
    reports = []
    diagnostics = []
    temporary = None
    try:
        with source.open("rb") as stream:
            reader = PdfReader(stream)
            if reader.is_encrypted and not reader.decrypt(""):
                raise PdfRenderError("A password is required to read this PDF")
            expected = [_geometry(page) for page in reader.pages]
            writer = PdfWriter(clone_from=reader)
            for page, parsed in zip_longest(writer.pages, parse_pdf(source)):
                check_interrupt()
                if page is None or parsed is None:
                    raise PdfRenderError("Page correspondence failed during PDF rebuild")
                reports.extend(_render_page(writer, page, parsed, updates))
                diagnostics.extend((parsed.number, d) for d in parsed.diagnostics)
            if updates:
                raise PdfRenderError("The checkpoint contains entries missing from the source")
            with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".pdf.tmp", delete=False) as handle:
                temporary = Path(handle.name)
                writer.write(handle)
                handle.flush()
                os.fsync(handle.fileno())
        _verify(temporary, expected)
        validate_source()
        check_interrupt()
        os.replace(temporary, output)
        return RenderReport(output, len(expected), tuple(reports), tuple(diagnostics))
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
