"""Compare native methods on the same hand-translated regions and identical overlays."""
import argparse
from contextlib import closing
import io
import json
from pathlib import Path

import pypdfium2 as pdfium
import pymupdf as mu
from pypdf import PdfReader, PdfWriter

from run import INPUT, OUT, fonts, layer, layout, pages, sample, split_math


def compare(stem):
    src = INPUT / (stem+'.pdf')
    folder = OUT/stem
    with mu.open(src) as mupdf, pdfium.PdfDocument(src.read_bytes()) as pdf:
        overlays = {}
        stats = []
        for n,(runs,forms) in enumerate(pages(src),1):
            mp = mupdf[n-1]
            pp = pdf[n-1]
            blocks = layout(runs,forms)
            if stem=='paper' and n==21:
                blocks = split_math(blocks,runs)
            samples = [sample(b,n,stem) for b in blocks]
            buf,removed,changes = layer('greek',blocks,samples,pp.get_size(),stem,n)
            with closing(pp.get_textpage()) as textpage:
                stats.append(dict(page=n, mupdf_words=len(mp.get_text('words')),
                                  pdfium_chars=textpage.count_chars(), edits=len(changes)))
            if not removed:
                pp.close()
                continue
            overlays[n] = buf
            rects = []
            for i in removed:
                for g in runs[i][0]:
                    if not g.get_text().strip():
                        continue
                    rects.append((g.x0,g.matrix[5]-.22*g.size,g.x1,g.matrix[5]+.8*g.size))
            # Use narrow strips through each run to avoid touching adjacent lines.
            for i in removed:
                gs = [g for g in runs[i][0] if g.get_text().strip()]
                if gs:
                    baseline = mp.rect.height - gs[0].matrix[5]
                    mp.add_redact_annot(mu.Rect(gs[0].x0+.2,baseline-.5*gs[0].size,
                                                gs[-1].x1-.2,baseline-.2*gs[0].size),
                                        fill=False,cross_out=False)
            mp.apply_redactions(images=0,graphics=0,text=0)
            count = 0
            for obj in list(pp.get_objects(max_depth=1)):
                if obj.type != 1:
                    continue
                x,y,r,t = obj.get_bounds()
                if any(x < b-.1 and r > a+.1 and low <= (y+t)/2 <= high
                       for a,low,b,high in rects):
                    pp.remove_obj(obj)
                    obj.close()
                    count += 1
            stats[-1]['pdfium_removed'] = count
            pp.gen_content()
            pp.close()
        tmp = io.BytesIO()
        pdf.save(tmp)
        for engine,blob in [('pdfium',tmp.getvalue()),('mupdf',mupdf.tobytes(garbage=3))]:
            reader = PdfReader(io.BytesIO(blob))
            writer = PdfWriter()
            for n,p in enumerate(reader.pages,1):
                dest = writer.add_page(p)
                if n in overlays:
                    dest.merge_page(PdfReader(io.BytesIO(overlays[n])).pages[0])
            writer.compress_identical_objects()
            out = io.BytesIO()
            writer.write(out)
            (folder/f'{engine}.pdf').write_bytes(out.getvalue())
        (folder/'engines.json').write_text(json.dumps(stats,indent=2))
        print(stem,len(overlays),flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--fonts',type=Path,default=Path('C:/Windows/Fonts'))
    args = parser.parse_args()
    fonts(args.fonts)
    for name in ('document','document_single_page','paper'):
        compare(name)
