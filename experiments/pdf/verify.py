"""Independent raster and Unicode checks for the generated PDFs."""
import io
from contextlib import closing
import json
import re
import subprocess
import unicodedata
from collections import Counter

import numpy as np
from PIL import Image
import pypdfium2 as pdfium

from run import INPUT, OUT, MODES

SCALE = 1.5


def normalized(t):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', t))


def poppler(blob, number):
    proc = subprocess.run(['pdftoppm','-singlefile','-f',str(number),'-r','108','-'],
                          input=blob,capture_output=True,check=True)
    return Image.open(io.BytesIO(proc.stdout)).convert('RGB')


def mask(shape, blocks, mode):
    keep = np.ones(shape[:2],dtype=bool)
    height = shape[0]
    def exclude(x,y,r,s):
        keep[max(0,height-int((y+1.15*s)*SCALE)-3):height-int((y-.4*s)*SCALE)+3,
             max(0,int(x*SCALE)-4):int(r*SCALE)+5] = False
    for b in blocks:
        if mode in b['draws']:
            for box in b['boxes']:
                exclude(*box)
            for x,y,w,s,_ in b['draws'][mode]:
                exclude(x,y,x+w,s)
    return keep


def check(stem):
    folder = OUT/stem
    data = json.loads((folder/'blocks.json').read_text(encoding='utf8'))
    original = (INPUT/(stem+'.pdf')).read_bytes()
    source = pdfium.PdfDocument(original)
    assert len(source)==len(data)
    blocks = [b for page in data for b in page]
    result = dict(pages=len(data), blocks=len(blocks), reasons=dict(Counter(b['keep'] for b in blocks)),
                  sample_blocks=sum(bool(b['greek']) for b in blocks),
                  sample_pages=[i+1 for i,p in enumerate(data) if any(b['greek'] for b in p)],
                  modes={})
    representative = [1,3] if stem=='document' else [1,2,21,51] if stem=='paper' else [1]
    originals = {i:poppler(original,i) for i in representative}
    for mode in (*MODES,'mupdf','pdfium'):
        key = 'greek' if mode in ('mupdf','pdfium') else mode
        blob = (folder/(mode+'.pdf')).read_bytes()
        dest = pdfium.PdfDocument(blob)
        assert len(dest)==len(data)
        sizes,ratios,per_page = [],[],[]
        for n,bs in enumerate(data,1):
            p,q = source[n-1],dest[n-1]
            assert np.allclose(p.get_size(), q.get_size(),atol=.02)
            after = q.render(scale=SCALE).to_numpy().copy()
            before = p.render(scale=SCALE).to_numpy().copy()
            assert after.shape==before.shape
            outside = mask(after.shape,bs,key)
            delta = np.any(before!=after,axis=2)
            with closing(q.get_textpage()) as textpage:
                text = normalized(textpage.get_text_bounded())
            row = dict(page=n,outside=int((delta & outside).sum()),changed=int(delta.sum()),
                       missing=[],remaining=[])
            for i,b in enumerate(bs):
                if key not in b['draws']:
                    continue
                draws = b['draws'][key]
                sizes.append(draws[0][3])
                ratios.append(draws[0][3]/b['boxes'][0][3])
                if key=='greek' and b['greek']:
                    if any(normalized(t) not in text for *_,t in draws):
                        row['missing'].append(i+1)
                    if len(b['text'])>=12 and normalized(b['text']) in text:
                        row['remaining'].append(i+1)
            if n in representative and key=='greek':
                render = poppler(blob,n)
                ref = originals[n]
                pix = np.asarray(render)
                row['poppler_outside'] = int((np.any(pix!=np.asarray(ref),axis=2) & mask(pix.shape,bs,key)).sum())
                if mode=='greek':
                    spread = Image.new('RGB',(ref.width*2+12,ref.height),'#d0d5da')
                    spread.paste(ref)
                    spread.paste(render,(ref.width+12,0))
                    spread.save(folder/f'page-{n}.png')
            per_page.append(row)
            p.close()
            q.close()
        dest.close()
        stats = dict(repainted=len(sizes),small=sum(s<7 for s in sizes),
                     shrunk=sum(r<.75 for r in ratios),
                     median_ratio=round(float(np.median(ratios)),3) if ratios else None,
                     outside=sum(r['outside'] for r in per_page),
                     missing=sum(len(r['missing']) for r in per_page),
                     remaining=sum(len(r['remaining']) for r in per_page),
                     poppler_outside=sum(r.get('poppler_outside',0) for r in per_page))
        print(stem,mode,stats,flush=True)
        result['modes'][mode] = {**stats,'details':per_page}
    source.close()
    (folder/'metrics.json').write_text(json.dumps(result,indent=2))


if __name__=='__main__':
    for name in ('document','document_single_page','paper'):
        check(name)
