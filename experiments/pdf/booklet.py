"""Build a short review packet from the Poppler comparisons."""
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.colors import HexColor
from run import OUT

PAGES = [
    ('document_single_page', 1, 'Compliance statement', 'The logo, horizontal rules and signature remain in place. Column widths were measured by hand.'),
    ('document', 1, 'Artwork and mixed typography', 'The screenshot stays in English. Compare the table labels, bullets and paragraph breaks.'),
    ('document', 3, 'A table with shared text instructions', 'Each filename and description was drawn together. Their horizontal separation lets us rebuild the two cells.'),
    ('paper', 1, 'Abstract and contents', 'The Greek abstract uses nine original baselines. Only selected contents entries are translated.'),
    ('paper', 2, 'Contents and section headings', 'Most rows with dot leaders remain intact. Automatic separation of the title, leaders and page number needs more work.'),
    ('paper', 21, 'Formulas embedded in prose', 'The opening passage uses hand-selected boundaries. Anchoring the formulas preserves notation but creates uneven gaps.'),
    ('paper', 51, 'Bibliography boundary', 'Only headings change here. Bibliographic entries remain in their original language.'),
]


def build():
    pdf = Canvas(str(OUT/'comparison.pdf'),pagesize=(1152,890),invariant=True)
    pdf.setTitle('TranslatePi | PDF translation feasibility')
    for index,(stem,n,title,note) in enumerate(PAGES,1):
        def label(x,y,t,size=11,bold=False,color='#173049'):
            pdf.setFillColor(HexColor(color))
            pdf.setFont('Helvetica-Bold' if bold else 'Helvetica',size)
            pdf.drawString(x,y,t)
        label(32,862,'TRANSLATEPI    /    PDF EXPERIMENTS                                    '+stem+'.pdf    /    PAGE '+str(n),10,True,'#006962')
        label(1075,862,f'{index}  /  {len(PAGES)}',10,True)
        label(32,827,title,25,True)
        label(32,804,note,13)
        pdf.setFillColor(HexColor('#e8eff3'))
        pdf.rect(0,0,1152,782,fill=1,stroke=0)
        label(45,756,'ORIGINAL',11,True)
        label(598,756,'GREEK SAMPLE    /    EXPERIMENTAL',11,True,'#006962')
        pdf.drawImage(str(OUT/stem/f'page-{n}.png'),22,24,1108,720,preserveAspectRatio=True)
        pdf.showPage()
    pdf.save()


if __name__=='__main__':
    build()
