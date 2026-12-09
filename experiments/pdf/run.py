"""Run from any directory. Only the three named fixtures are processed."""
import argparse
import io
import json
import logging
import re
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, FloatObject
from reportlab.pdfbase import pdfmetrics as fm
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from layout import pages, layout, Block, make_line
from samples import GREEK, ANCHORS

HERE = Path(__file__).resolve().parent
OUT = HERE / 'review'
INPUT = HERE.parents[1] / 'server/test'
MODES = ('layout', 'identity', 'uppercase', '125', '150', 'greek')
logging.getLogger('pypdf').setLevel(logging.ERROR)


def fonts(folder):
    for family in ('Arial', 'Times'):
        for style, ending in zip(('', 'B', 'I', 'BI'), ('', 'bd', 'i', 'bi')):
            fm.registerFont(TTFont(family+style, str(folder/(family.lower()+ending+'.ttf'))))


def sample(block, page, stem):
    t = block.text
    if block.lines[0].reason and not t.startswith(('display of bookmarks','MIT. Email:', '1. Open the template',
            '2. Modify the -z','Place ap_bookmark.', 'To run this sample')):
        return
    if t.startswith('Page ') and stem == 'document':
        return f'Σελίδα {page} από 4'
    if stem == 'paper' and page not in (1, 2, 21, 51):
        return
    if stem == 'paper' and page == 21 and block.lines[0].ids:
        ids = block.lines[0].ids
        if ids[0] <= 36:
            return ANCHORS.get((ids[0], ids[-1]))
    for key, value in GREEK.items():
        if t.startswith(key):
            return value


def split_math(blocks, runs):
    assert blocks[0].text.startswith('Similarly, we could') and blocks[4].lines[0].ids == [36]
    parts = []
    start = 0
    for (lo, hi), _ in ANCHORS.items():
        if lo > start:
            line = make_line([(j, runs[j][0]) for j in range(start, lo)], False)
            line.reason = 'formula'
            parts.append(Block([line]))
        line = make_line([(j, runs[j][0]) for j in range(lo, hi+1)], False)
        line.reason = ''
        parts.append(Block([line]))
        start = hi+1
    return parts + blocks[5:]


def fit(block, text, limit):
    # Reuse original baselines, with a common right edge for the final short line.
    lines = block.lines
    right = max(limit, max(l.right for l in lines))
    face = lines[0].font
    def wrap(size):
        words = iter(text.split())
        word = next(words, None)
        result = []
        for l in lines:
            row = []
            while word and fm.stringWidth(' '.join(row+[word]), face, size) <= right-l.x+.01:
                row.append(word)
                word = next(words, None)
            if not row and word:
                return None
            result.append(' '.join(row))
            if not word:
                return result
    low, high = 0, lines[0].size
    best = wrap(high)
    if best:
        return high, best
    for _ in range(14):
        mid = (low+high)/2
        candidate = wrap(mid)
        if candidate:
            low, best = mid, candidate
        else:
            high = mid
    assert best
    return low, best


def replacement(mode, b, greek):
    if mode == 'greek':
        return greek
    if b.lines[0].reason:
        return None
    if mode == 'identity':
        return b.text
    if mode == 'uppercase':
        return b.text.upper()
    if mode in ('125', '150'):
        return b.text + ' ' + b.text[:max(1, round(len(b.text)*(int(mode)-100)/100))]


def paint(c, block, text, fixed=False, limit=0):
    first = block.lines[0]
    color = first.color
    c.setFillColorRGB(*(color if isinstance(color,tuple) and len(color)==3 else (0,0,0)))
    if fixed:
        size = min(l.size * min(1, (l.right-l.x)/fm.stringWidth(l.text, l.font, l.size))
                   for l in block.lines)
        rows = [l.text for l in block.lines]
    else:
        size, rows = fit(block, text, limit)
    drawn = []
    for l, row in zip(block.lines, rows):
        face = l.font if fixed else first.font
        c.setFont(face, size)
        c.drawString(l.x, l.y, row)
        drawn.append([l.x, l.y, fm.stringWidth(row, face, size), size, row])
    return drawn


def safe_edge(stem, page, line):
    # Fixture-specific column boundaries measured in points, not table detection.
    x, y = line.x, line.y
    if stem == 'paper' and page in (1,2) and 71 < x < 73 and line.font == 'TimesB' and y>150:
        return 510
    if stem == 'document_single_page':
        if 78 < x < 82 and 520 < y < 650:
            return 199
        if 75 < x < 79 and 298 < y < 355:
            return 290
        if 65 < x < 68 and line.size >= 11.5 and y > 280:
            return 535
        if 206 < x < 210 and y > 640:
            return 440
        if 89 < x < 93 and 125 < y < 129:
            return 270
        if 325 < x < 330:
            return 540
    if stem == 'document':
        if page == 1 and 62 < x < 65:
            return 218
        if page == 3 and 224 < x < 227:
            return 510
        if page == 3 and 62 < x < 65:
            return 211
        if page == 3 and 80 < x < 83:
            return 208
        if page == 2 and y > 660:
            return 290 if x < 100 else 530
    return 0


def layer(mode, blocks, samples, dims, stem, number):
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=dims, invariant=True)
    removed = set()
    changes = {}
    if mode == 'layout':
        for i,b in enumerate(blocks):
            c.setStrokeColorRGB(*((.86,.34,.1) if b.lines[0].reason else (.02,.45,.72)))
            c.setLineWidth(.45)
            for l in b.lines:
                c.rect(l.x, l.y-l.size*.22, l.right-l.x, l.size)
            l = b.lines[0]
            c.setFont('Helvetica', 5)
            c.drawRightString(l.x-1, l.y, str(i+1))
    else:
        for i,b in enumerate(blocks):
            t = replacement(mode,b,samples[i])
            if t:
                limit = safe_edge(stem, number, b.lines[0]) if len(b.lines)==1 else 0
                changes[i] = paint(c,b,t,mode=='identity',limit)
                removed.update(j for l in b.lines for j in l.ids)
        # One TJ may paint more than one cell. Rebuild untouched siblings too.
        for i,b in enumerate(blocks):
            if i not in changes:
                for l in b.lines:
                    if removed.intersection(l.ids):
                        assert set(l.ids) <= removed, 'partial cell requires finer mapping'
                        changes.setdefault(i,[]).extend(paint(c,Block([l]),l.text,True))
    c.showPage()
    c.save()
    return buf.getvalue(), removed, changes


def edit(page, runs, removed):
    stream = page.get_contents()
    ops = stream.operations
    indices = [i for i,(_,op) in enumerate(ops) if op in (b'Tj', b'TJ')]
    assert len(indices) == len(runs)
    for j in removed:
        ops[indices[j]] = ([ArrayObject([FloatObject(runs[j][1])])],b'TJ')
    stream.operations = ops
    page.replace_contents(stream)


def run(path, modes):
    stem = path.stem
    folder = OUT/stem
    folder.mkdir(exist_ok=True, parents=True)
    source = PdfReader(path)
    writers = {m:PdfWriter() for m in modes}
    report = []
    refs = False
    for number,(runs,forms) in enumerate(pages(path),1):
        src = source.pages[number-1]
        dims = tuple(map(float,(src.mediabox.width, src.mediabox.height)))
        blocks = layout(runs,forms,refs)
        if stem=='paper' and number==21:
            blocks = split_math(blocks,runs)
        for b in blocks:
            if refs:
                for l in b.lines:
                    l.reason = 'references'
            if stem=='paper' and b.text=='References':
                refs = True
        samples = [sample(b,number,stem) for b in blocks]
        data = [dict(text=b.text, keep=b.lines[0].reason, greek=samples[i],
                     boxes=[[l.x,l.y,l.right,l.size] for l in b.lines],
                     ids=[j for l in b.lines for j in l.ids], draws={})
                for i,b in enumerate(blocks)]
        for mode,writer in writers.items():
            dest = writer.add_page(src)
            buf,removed,changes = layer(mode,blocks,samples,dims,stem,number)
            if removed:
                edit(dest,runs,removed)
            if changes or mode=='layout':
                dest.merge_page(PdfReader(io.BytesIO(buf)).pages[0])
            for i,draws in changes.items():
                data[i]['draws'][mode] = draws
        report.append(data)
        if number%10==0:
            print(stem,number,flush=True)
    assert len(report)==len(source.pages)
    for m,w in writers.items():
        w.compress_identical_objects(remove_duplicates=True, remove_unreferenced=False)
        binary = io.BytesIO()
        w.write(binary)
        (folder/f'{m}.pdf').write_bytes(binary.getvalue())
    (folder/'blocks.json').write_text(json.dumps(report,ensure_ascii=False),encoding='utf8')
    print(stem, 'done',flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--fonts',type=Path,default=Path('C:/Windows/Fonts'))
    parser.add_argument('--only',choices=('document','document_single_page','paper'))
    args = parser.parse_args()
    fonts(args.fonts)
    for stem in ('document','document_single_page','paper'):
        if not args.only or stem==args.only:
            run(INPUT/(stem+'.pdf'), MODES)
