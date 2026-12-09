"""Experimental extraction. Coordinates in PDF points, bottom left origin."""
from dataclasses import dataclass, field
import re
import unicodedata

from pdfminer.converter import PDFPageAggregator
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage


class Device(PDFPageAggregator):
    def begin_page(self, page, ctm):
        super().begin_page(page, ctm)
        self.runs = []
        self.forms = []

    def render_string(self, state, seq, ncs, graphics):
        start = state.linematrix[0]
        offset = len(self.cur_item)
        super().render_string(state, seq, ncs, graphics)
        chars = list(self.cur_item)[offset:] if self._stack else self.cur_item._objs[offset:]
        if self._stack:
            self.forms.extend(chars)
            return
        # A numeric TJ adjustment advances the text matrix without painting.
        advance = (start - state.linematrix[0]) * 1000 / (state.fontsize * state.scaling / 100)
        self.runs.append((chars, advance))


def pages(path):
    manager = PDFResourceManager()
    device = Device(manager)
    interpreter = PDFPageInterpreter(manager, device)
    with path.open('rb') as stream:
        for page in PDFPage.get_pages(stream):
            interpreter.process_page(page)
            yield device.runs, device.forms


@dataclass
class Line:
    ids: list
    text: str
    x: float
    right: float
    y: float
    size: float
    font: str
    reason: str
    color: object = None


@dataclass
class Block:
    lines: list = field(default_factory=list)

    @property
    def text(self):
        return re.sub(r'(?<=[a-z])-(?: )(?=[a-z])', '', ' '.join(l.text for l in self.lines))

    def accepts(self, line):
        prev = self.lines[-1]
        s = prev.size
        return (not line.reason and not prev.reason and prev.font.rstrip('I') == line.font.rstrip('I')
                and abs(line.size - s) < .35 and .92*s < prev.y-line.y < 1.48*s
                and abs(prev.x-line.x) < 1.8*s and prev.right-prev.x > 15*s
                and prev.right >= max(l.right for l in self.lines) - 5*s
                and not re.search(r'[.!?:]$', prev.text)
                and not re.match(r'\d+[.) ]|- ', line.text))


def make_line(items, bibliography):
    glyphs = [g for _, run in items for g in run]
    first = glyphs[0]
    size = first.size
    text = ''
    last = first.x0
    for g in glyphs:
        if g.x0-last > size*.16:
            text += ' '
        text += g.get_text()
        last = g.x1
    text = ' '.join(unicodedata.normalize('NFKC', text).split())
    name = first.fontname.split('+')[-1].lower()
    family = 'Times' if name.startswith('cm') or 'times' in name else 'Arial'
    bold = 'bold' in name or 'cmb' in name
    italic = 'italic' in name or 'cmti' in name
    face = family + ('B' if bold else '') + ('I' if italic else '')
    reason = ''
    if bibliography:
        reason = 'references'
    elif any(re.search('CMMI|CMSY|CMEX|Symbol|Courier|MSBM|CMMIB', g.fontname) for g in glyphs):
        reason = 'math/code'
    elif '(cid:' in text or any(ord(c) >= 0xe000 or ord(c)<32 for c in text):
        reason = 'encoding'
    elif re.search(r'https?://|ap_bookmark|\. \. \.|^SM-|@', text):
        reason = 'literal/contents'
    elif not re.search('[a-zA-Z]{2}', text):
        reason = 'symbol/number'
    elif any(abs(g.matrix[1])>.01 or abs(g.matrix[2])>.01 for g in glyphs):
        reason = 'rotation'
    return Line([i for i,_ in items], text, first.x0, max(g.x1 for g in glyphs),
                first.matrix[5], size, face, reason, first.graphicstate.ncolor)


def layout(runs, forms, bibliography=False):
    items = []
    for i, (chars, _) in enumerate(runs):
        chars = [g for g in chars if g.get_text().strip()]
        if chars:
            start = 0
            for j in range(1, len(chars)):
                if chars[j].x0 - chars[j-1].x1 > 1.5*chars[j].size:
                    items.append((i, chars[start:j]))
                    start = j
            items.append((i, chars[start:]))
    items.sort(key=lambda t: -t[1][0].matrix[5])
    rows = []
    for item in items:
        if not rows or abs(rows[-1][0][1][0].matrix[5]-item[1][0].matrix[5]) > 1:
            rows.append([])
        rows[-1].append(item)
    lines = []
    for row in rows:
        segment = []
        for i, chars in sorted(row, key=lambda t:t[1][0].x0):
            if segment:
                prev = segment[-1][1][-1]
                gap = chars[0].x0 - prev.x1
                if gap > .9*prev.size or gap < -1 or 'Symbol' in prev.fontname:
                    lines.append(make_line(segment, bibliography))
                    segment = []
            segment.append((i, chars))
        lines.append(make_line(segment, bibliography))
    blocks = []
    for line in lines:
        if not blocks or not blocks[-1].accepts(line):
            blocks.append(Block())
        blocks[-1].lines.append(line)
    if forms:
        for g in forms:
            if g.get_text().strip():
                lines = [Line([], 'Nested artwork', min(c.x0 for c in forms), max(c.x1 for c in forms),
                              g.matrix[5], g.size, 'Arial', 'form')]
                blocks.append(Block(lines))
                break
    return blocks
