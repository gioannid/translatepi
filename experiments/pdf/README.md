# PDF feasibility study

See the [PDF implementation plan](PLAN.md) for the production design, decisions, reuse map and remaining milestones.

Open [the seven-page comparison](review/comparison.pdf) after running the experiment. Its side-by-side pages are raster proofs. Open the individual greek.pdf files for selectable text. All output is local and Git-ignored. None of these files is an official translation or a signed document.

## Reproduce

Use Python 3.12 in a separate environment, with Poppler's pdftoppm on PATH. The fonts used here are Windows Arial and Times New Roman, regular, bold, italic and bold italic. Supply their directory with --fonts on both generation commands if necessary. Font files are not included. Install the Microsoft Visual C++ runtime if Windows cannot load PyMuPDF.

From experiments/pdf run

    python -m pip install -r requirements.txt
    python run.py
    python compare.py
    python verify.py
    python booklet.py

The source PDFs are read from server/test. The experiment assumes permission to create derivatives of all three, including document.pdf which opens without a password but restricts modification. Outputs are unencrypted. No network translation is used.

## What to inspect

Each review subdirectory has the fixture's stem.

- **greek.pdf** contains manually translated samples. There are 60 replacements in document, 31 in document_single_page and 27 in paper (pages 1, 2, 21 and 51). Other text stays in English. Some adjacent strings sharing a drawing operation are also repainted.
- **layout.pdf** numbers candidate blocks in geometric order. Blue outlines mark candidates, orange marks protected content. Manual Greek overrides can replace protected passages. Nested artwork is marked approximately.
- **identity.pdf** retypesets eligible lines in English. **uppercase.pdf** transforms eligible text locally. **125.pdf** and **150.pdf** append a prefix of each block to simulate expansion. These stress tests do not represent provider translations.
- **mupdf.pdf** and **pdfium.pdf** use alternative text removal methods on the same Greek samples. All three share the same positioning and ReportLab overlay to isolate removal effects. The native engines also extract word or character counts in engines.json.
- **blocks.json** records selected operations, text, placement and sizes. **metrics.json** contains per-page raster differences and text checks. Page PNGs compare Poppler renders.

## Results and decision

All 24 PDFs reopened and rendered at 108 dpi with the original 63 pages per variant. The table counts changed pixels outside padded source and replacement boxes in the Greek samples. PDFium checked every page. Poppler checked the seven pages in the booklet.

| Removal method | PDFium | Poppler |
|---|---:|---:|
| pypdf text advances | 0 | 0 |
| PyMuPDF redaction | 883 | 473 |
| PDFium object removal | 23,708 | 8,362 |

The direct method associates pdfminer.six glyph runs with top-level Tj/TJ instructions by sequence. It substitutes equivalent numeric TJ advances, preserving the text matrix for subsequent glyphs. It keeps nested forms untouched. The comparison supports using this approach on these fixtures. Equal counts are insufficient to establish correspondence in arbitrary PDFs.

Every Greek sample line was found by normalized PDFium text extraction. No replaced source string of at least 12 characters was found intact. These checks cannot rule out individual leftover glyphs, overlaps, incorrect reading order or missing symbols. The masks deliberately exclude changed regions, so review the renders as well. Poppler reported unavailable system font substitutions on this host.

| Repainted blocks below 7 pt | document | document_single_page | paper |
|---|---:|---:|---:|
| Greek samples | 4 | 0 | 0 |
| Uppercase | 0 | 2 | 41 |
| 125% | 8 | 2 | 8 |
| 150% | 11 | 17 | 140 |

The four small Greek blocks are page counters at 6.9 pt. At 150% expansion 168 of 957 repainted blocks fall below 7 pt. The fitter retains baselines and shrinks text as requested, even when that harms readability.

## What remains unproven

The parser handles all fixture pages, but the prototype is fixture-specific. Some safe column widths are supplied manually. The formula example uses hand-selected operation ranges on page 21. Other mixed math lines are usually left intact, including adjacent prose. About 144k of 181k extracted non-bibliography characters in the paper are eligible for automatic retypesetting, including this special case. This is coverage, not an accuracy score.

The experiment makes no guarantees about catalog metadata, links, tags, signatures, rotated pages, OCR, document security or memory use on a Raspberry Pi.

## Milestone 2 extraction

The production entry point is `pdf.parser.parse_pdf(path)` with `src` on the Python import path. It yields page geometry, source and provider text, protected fragments, and diagnostics. Glyphs carry the content-stream address, byte range and text advance needed for later edits. The parser reads the source in place and preserves its bytes. The regression test also exercises copying a nested form for one invocation of a shared object.

Run the following from the repository root in an isolated environment. The extraction tests need the two production PDF libraries and ReportLab for synthetic inputs.

```sh
python -m pip install pdfminer.six==20251230 pypdf==6.21.4 reportlab==4.4.9
python -m unittest discover -s src -p test_pdf_layout.py -v
python experiments/pdf/coverage.py --production
python experiments/pdf/coverage.py --production --regions > pdf-coverage.jsonl
```

The regression checks parse all 63 pages twice and compare the complete records and source hashes. The target checks cover the table cells with shared `TJ` operands, the compliance document's encoded title and columns, the paper's contents and footnote, all six anchored page 21 formula fragments and their adjoining prose, and the page 51 bibliography transition. Synthetic inputs vary positions, font metrics and drawing order.

| Fixture | Pages | Unassisted prototype | Milestone 2 |
|---|---:|---:|---:|
| document.pdf | 4 | 2,079 | 2,497 |
| document_single_page.pdf | 1 | 1,346 | 1,293 |
| paper.pdf | 58 | 143,690 | 175,391 |

Counts are characters eligible for translation after each parser's normalization and protection rules. The prototype run used its geometry-only extraction with no supplied column edges, Greek samples or formula anchors. The compliance count decreased because the production parser protects additional identifiers and numbers. With `--regions`, each production region lists the prototype regions that overlap its geometry, along with the reason and fragment geometry for excluded text.

The targeted passages cleared manual comparison with the source renders. The paper retains two undecodable glyphs on pages 19 and 27 as separate protected regions. The surrounding prose is eligible. The report also accounts for bibliography entries, display math, inline fragments, literal identifiers, contents leaders, numbering and decorative text. Milestone 3 must verify that the recorded advances and regions preserve the original appearance when it writes a derivative.
