"""Reconcile pdfminer's interpreted text with pypdf's editable content streams."""

from collections.abc import Iterator
from dataclasses import replace
from itertools import zip_longest
from math import hypot, isfinite
from pathlib import Path
import re
import unicodedata

from pdfminer.cmapdb import CMap, IdentityCMap, IdentityCMapByte
from pdfminer.layout import LTChar
from pdfminer.pdfdevice import PDFTextDevice
from pdfminer.pdffont import PDFType3Font, PDFUnicodeNotDefined
from pdfminer.pdfinterp import PDFContentParser, PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage as MinerPage
from pdfminer.pdftypes import PDFStream, list_value, stream_value
from pdfminer.psparser import PSEOF, PSKeyword, PSLiteral
from pdfminer.utils import apply_matrix_pt, mult_matrix, translate_matrix
from pypdf import PdfReader
from pypdf.generic import ArrayObject, BooleanObject, ContentStream, NameObject, NullObject, TextStringObject

from .encoding import SYMBOL_MARKS
from .layout import make_blocks, union
from .model import Diagnostic, Glyph, Invocation, Operation, PdfPage

STYLE = re.compile(r"(bold|black|demi|^cmb|^cmssbx)|(italic|oblique|^cmti|^cmsl)", re.I)


class PdfExtractionError(ValueError):
    """The input cannot be paired and parsed as a PDF document."""


def _signature(value):
    if isinstance(value, TextStringObject):
        return value.original_bytes
    if isinstance(value, NameObject):
        return ("name", str(value)[1:])
    if isinstance(value, PSLiteral):
        return ("name", value.name)
    if isinstance(value, (list, tuple)):
        return tuple(_signature(item) for item in value)
    if isinstance(value, dict):
        return {str(key).lstrip("/"): _signature(item) for key, item in value.items()}
    if isinstance(value, NullObject):
        return None
    if isinstance(value, BooleanObject):
        return value.value
    return value


def _codes(font, data):
    """Return exact code boundaries, rejecting CMaps that silently skip bytes."""
    decoded = list(font.decode(data))
    if not font.is_multibyte() or isinstance(font.cmap, IdentityCMapByte):
        ends = list(range(1, len(data) + 1))
    elif isinstance(font.cmap, IdentityCMap):
        ends = list(range(2, len(data) + 1, 2))
    elif isinstance(font.cmap, CMap):
        root = node = font.cmap.code2cid
        ends = []
        for end, byte in enumerate(data, 1):
            node = node.get(byte)
            if isinstance(node, int):
                ends.append(end)
                node = root
            elif node is None:
                return None
    else:
        return None
    if len(ends) != len(decoded) or (ends[-1] if ends else 0) != len(data):
        return None
    return zip(decoded, [0, *ends[:-1]], ends)


def _rect(matrix, box):
    x0, y0, x1, y1 = box
    points = [apply_matrix_pt(matrix, pt) for pt in ((x0, y0), (x0, y1), (x1, y0), (x1, y1))]
    return min(x for x, _ in points), min(y for _, y in points), max(x for x, _ in points), max(y for _, y in points)


class _Device(PDFTextDevice):
    def __init__(self, manager, number, rotation):
        super().__init__(manager)
        self.number = number
        self.rotation = rotation
        self.glyphs = []
        self.diagnostics = []
        self.rules = []
        self.artwork = []

    def paint_path(self, graphics, stroke, fill, evenodd, path):
        if not path or any(segment[0] not in {"m", "l", "h"} for segment in path):
            return
        points = [apply_matrix_pt(self.ctm, segment[1:]) for segment in path if segment[0] != "h"]
        if sum(segment[0] == "m" for segment in path) != 1 or len(points) < 2:
            return
        box = union((x, y, x, y) for x, y in points)
        if min(box[2] - box[0], box[3] - box[1]) <= 2 and max(box[2] - box[0], box[3] - box[1]) >= 12:
            self.rules.append(box)


class _Interpreter(PDFPageInterpreter):
    def __init__(self, manager, device, reader, streams, resources, path=(), parent=None):
        super().__init__(manager, device)
        self.reader = reader
        self.streams = streams
        self.edit_resources = resources
        self.path = path
        self.parent = parent
        self.operation = None
        self.clips = ()
        self.clip_stack = []
        self.in_text = False
        self.text_clip = False
        self.valid_font = False
        self.font_resource = ""
        self.font_path = ()

    def init_state(self, ctm):
        super().init_state(ctm)
        if self.parent is not None:
            self.graphicstate = self.parent.graphicstate.copy()
            self.textstate = self.parent.textstate.copy()
            self.valid_font = self.parent.valid_font
            self.font_resource = self.parent.font_resource
            self.font_path = self.parent.font_path

    def _diagnose(self, reason, detail, box=None):
        self.device.diagnostics.append(Diagnostic(reason, detail, box, self.operation, self.path))

    def execute(self, streams):
        start = len(self.device.glyphs)
        mismatch = len(streams) != len(self.streams)
        for stream_index, pair in enumerate(zip_longest(streams, self.streams)):
            miner, editable = pair
            if miner is None:
                continue
            miner = stream_value(miner)
            editable_id = getattr(editable, "idnum", None)
            if miner.objid != editable_id:
                mismatch = True
            try:
                ops = ContentStream(editable, self.reader).operations if editable is not None else []
                mismatch |= self._execute_stream(miner, ops, stream_index)
            except PSEOF:
                mismatch |= bool(miner.get_data().strip())
            except (TypeError, ValueError, KeyError, IndexError, AssertionError, ArithmeticError, RecursionError) as error:
                self._diagnose("stream_error", f"{type(error).__name__}: {error}")
                mismatch = True
        if mismatch:
            glyphs = self.device.glyphs[start:]
            self._diagnose("correspondence", "Content stream operator or operand disagrees with pypdf",
                           union(g.box for g in glyphs) if glyphs else None)
            self.device.glyphs[start:] = [replace(g, reason="correspondence") for g in glyphs]

    def _execute_stream(self, stream, operations, index):
        parser = PDFContentParser([stream])
        operands = []
        number = 0
        mismatch = False
        while True:
            try:
                _, obj = parser.nextobject()
            except PSEOF:
                return mismatch or number != len(operations) or bool(operands)
            if not isinstance(obj, PSKeyword):
                operands.append(obj)
                continue
            op = obj.name
            self.operation = Operation(index, number, op, stream.objid)
            if number < len(operations):
                edit_args, edit_op = operations[number]
                if op == b"EI" and edit_op == b"INLINE IMAGE" and len(operands) == 1:
                    # The engines delimit image bytes differently. Only pypdf addresses image edits.
                    mismatch |= not isinstance(operands[0], PDFStream)
                else:
                    mismatch |= op != edit_op or _signature(operands) != _signature(edit_args)
            else:
                mismatch = True
            number += 1
            method = op.decode("ascii").replace("*", "_a").replace('"', "_w").replace("'", "_q")
            handler = getattr(self, f"do_{method}", None)
            if handler is None:
                self._diagnose("unsupported_operator", repr(op))
                mismatch = True
            elif op in {b"SC", b"sc", b"SCN", b"scn"}:
                self.argstack = operands
                handler()
                self.argstack = []
            elif len(operands) == handler.__code__.co_argcount - 1:
                handler(*operands)
            else:
                self._diagnose("invalid_operands", repr(op))
                mismatch = True
            operands = []

    def do_BT(self):
        super().do_BT()
        self.in_text = True

    def do_ET(self):
        self.in_text = False
        if self.text_clip:
            self.clips = (*self.clips, None)
            self.text_clip = False

    def do_Tf(self, fontid, fontsize):
        self.valid_font = isinstance(fontid, PSLiteral) and fontid.name in self.fontmap
        self.font_resource = "/" + fontid.name if self.valid_font else ""
        self.font_path = self.path
        super().do_Tf(fontid, fontsize)

    def do_q(self):
        super().do_q()
        self.clip_stack.append((self.clips, self.valid_font, self.font_resource, self.font_path))

    def do_Q(self):
        super().do_Q()
        if self.clip_stack:
            self.clips, self.valid_font, self.font_resource, self.font_path = self.clip_stack.pop()

    def do_W(self):
        points = [segment[1:] for segment in self.curpath if segment[0] in {"m", "l"}]
        clip = None
        if "".join(segment[0] for segment in self.curpath) in {"mlllh", "mllll"}:
            corners = set(points)
            if len(corners) == 4 and len({x for x, _ in corners}) == len({y for _, y in corners}) == 2:
                if abs(self.ctm[1]) < 1e-6 and abs(self.ctm[2]) < 1e-6:
                    clip = union((*pt, *pt) for pt in (apply_matrix_pt(self.ctm, p) for p in corners))
        self.clips = (*self.clips, clip)

    do_W_a = do_W

    def do_EI(self, image):
        if isinstance(image, PDFStream):
            self.device.artwork.append(_rect(self.ctm, (0, 0, 1, 1)))

    def do_Do(self, name):
        key = "/" + name.name
        resources = self.edit_resources["/XObject"] if "/XObject" in self.edit_resources else None
        name_object = NameObject(key)
        if resources is None or name_object not in resources or name.name not in self.xobjmap:
            self._diagnose("unmapped_xobject", key)
            return
        ref = resources.raw_get(name_object)
        obj = ref.get_object()
        miner = stream_value(self.xobjmap[name.name])
        if obj.get("/Subtype") == "/Image":
            self.device.artwork.append(_rect(self.ctm, (0, 0, 1, 1)))
            return
        if obj.get("/Subtype") != "/Form" or "/BBox" not in obj:
            self._diagnose("unsupported_xobject", key)
            return
        identity = (1, 0, 0, 1, 0, 0)
        matrix = tuple(map(float, obj["/Matrix"])) if "/Matrix" in obj else identity
        bbox = tuple(map(float, obj["/BBox"]))
        object_id = getattr(ref, "idnum", None)
        ctm = mult_matrix(matrix, self.ctm)
        box = _rect(ctm, bbox)
        if (object_id is None or miner.objid != object_id or matrix != tuple(list_value(miner.get("Matrix", identity)))
                or bbox != tuple(list_value(miner.get("BBox"))) or len(self.path) >= 32
                or any(step.object_id == object_id for step in self.path)):
            self._diagnose("unmapped_form", key, box)
            return
        start = len(self.device.glyphs)
        images = len(self.device.artwork)
        path = (*self.path, Invocation(self.operation, key, object_id))
        resources = obj["/Resources"] if "/Resources" in obj else self.edit_resources
        child = _Interpreter(self.rsrcmgr, self.device, self.reader, [ref], resources, path, self)
        child.clips = (*self.clips, box if abs(ctm[1]) < 1e-6 and abs(ctm[2]) < 1e-6 else None)
        try:
            child.render_contents(miner.get("Resources", self.resources), [miner], ctm=ctm)
        finally:
            self.device.set_ctm(self.ctm)
        if len(self.device.artwork) > images:
            for i in range(start, len(self.device.glyphs)):
                glyph = self.device.glyphs[i]
                self.device.glyphs[i] = replace(glyph, reason=glyph.reason or "decorative_form")

    def do_TJ(self, seq):
        state = self.textstate
        font = state.font
        if not font or not self.in_text or not isinstance(seq, list):
            self._diagnose("invalid_text_state", "Text drawing without a valid text object, font or operand")
            return
        matrix = mult_matrix(state.matrix, self.ctm)
        scaling = state.scaling / 100
        divisor = state.fontsize * scaling / 1000
        if not isfinite(divisor) or divisor <= 0 or font.is_vertical():
            self._diagnose("vertical_or_invalid_text", font.fontname)
            return
        reason = ""
        if self.operation.operator not in {b"Tj", b"TJ"}:
            reason = "unsupported_text_operator"
        elif self.device.rotation or matrix[0] <= 0 or matrix[3] <= 0 or max(abs(matrix[1]), abs(matrix[2])) > .01:
            reason = "rotation"
        elif state.render != 0:
            reason = "clipping_text" if state.render >= 4 else "text_render_mode"
        elif not self.valid_font:
            reason = "unknown_font"
        elif isinstance(font, PDFType3Font) and (
            font.matrix[0] <= 0 or font.matrix[3] <= 0 or font.matrix[1] or font.matrix[2]
        ):
            reason = "type3_font_transform"
        self.text_clip |= state.render in {4, 5, 6, 7}
        color = self.graphicstate.ncolor
        if not isinstance(color, tuple):
            color = (color,)
        fontname = str(font.fontname)
        styles = STYLE.findall(fontname.split("+")[-1])
        x, y = state.linematrix
        glyphs = []
        operand_start = 2 if self.operation.operator == b'"' else 0
        for operand, item in enumerate(seq, operand_start):
            if isinstance(item, (int, float)):
                x -= item * divisor
                continue
            codes = _codes(font, item) if isinstance(item, bytes) else None
            if codes is None:
                self._diagnose("undecodable_operand", f"{fontname}, operand {operand}")
                glyphs = [replace(g, reason="undecodable_operand") for g in glyphs]
                reason = "undecodable_operand"
                if isinstance(item, bytes):
                    # Keep subsequent text positions as close as the font decoder allows.
                    x += sum(self._advance(font, cid, state, scaling) for cid in font.decode(item))
                continue
            for cid, start, end in codes:
                glyph_reason = reason
                try:
                    text = font.to_unichr(cid)
                except PDFUnicodeNotDefined:
                    text = "\ufffd"
                if not text or "\ufffd" in text or any(
                    unicodedata.category(c) in {"Co", "Cc", "Cs"} and c not in SYMBOL_MARKS for c in text
                ):
                    glyph_reason = glyph_reason or "undecodable_glyph"
                transform = translate_matrix(matrix, (x, y))
                char = LTChar(transform, font, state.fontsize, scaling, state.rise, text,
                              font.char_width(cid), font.char_disp(cid), self.graphicstate.ncs, self.graphicstate)
                advance = self._advance(font, cid, state, scaling, item[start:end])
                if any(clip is None or not _contains(clip, char.bbox) for clip in self.clips):
                    glyph_reason = glyph_reason or "clipping_path"
                glyphs.append(Glyph(
                    self.device.number, self.path, self.operation, operand, start, end, item[start:end], text,
                    advance, -advance / divisor, transform,
                    apply_matrix_pt(transform, (0, state.rise))[1], char.bbox, fontname,
                    state.fontsize * hypot(matrix[2], matrix[3]), any(a for a, _ in styles),
                    any(b for _, b in styles), color, self.graphicstate.ncs.name, glyph_reason,
                    self.font_resource, self.font_path, state.fontsize, state.scaling, state.rise,
                ))
                x += advance
        state.linematrix = (x, y)
        self.device.glyphs.extend(glyphs)
        for issue in sorted({g.reason for g in glyphs} - {""}):
            self._diagnose(issue, fontname, union(g.box for g in glyphs if g.reason == issue))

    @staticmethod
    def _advance(font, cid, state, scaling, encoded=b""):
        wordspace = state.wordspace if encoded == b" " else 0
        return (font.char_width(cid) * state.fontsize + state.charspace + wordspace) * scaling


def _contains(outer, inner):
    # Font descent boxes extend slightly farther than the visible glyph.
    return all(a <= b + .75 for a, b in zip(outer[:2], inner[:2])) and all(
        a >= b - .75 for a, b in zip(outer[2:], inner[2:]))


def _streams(page):
    if "/Contents" not in page:
        return []
    ref = page.raw_get("/Contents")
    obj = ref.get_object()
    return list(obj) if isinstance(obj, ArrayObject) else [ref]


def parse_pdf(path: str | Path) -> Iterator[PdfPage]:
    """Yield immutable pages in source order without writing files or calling providers."""
    path = Path(path)
    manager = PDFResourceManager()
    entry = 1
    references = False
    with path.open("rb") as source, path.open("rb") as editable:
        reader = PdfReader(editable)
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfExtractionError("A password is required to read this PDF")
        pairs = zip_longest(MinerPage.get_pages(source), reader.pages)
        for number, (miner, page) in enumerate(pairs, 1):
            if miner is None or page is None or miner.pageid != page.indirect_reference.idnum:
                raise PdfExtractionError(f"PDF page correspondence failed at page {number}")
            device = _Device(manager, number, miner.rotate)
            resources = page["/Resources"] if "/Resources" in page else {}
            interpreter = _Interpreter(manager, device, reader, _streams(page), resources)
            interpreter.process_page(miner)
            crop = tuple(map(float, page.cropbox))
            box = _rect(interpreter.ctm, crop)
            blocks, notes, entry, references = make_blocks(
                number, box, device.glyphs, device.rules, device.artwork, entry, references,
            )
            assigned = {id(g) for block in blocks for line in block.lines for g in line.glyphs}
            unassigned = tuple(g for g in device.glyphs if id(g) not in assigned)
            yield PdfPage(number, box, blocks, (*device.diagnostics, *notes), tuple(device.artwork), unassigned)
