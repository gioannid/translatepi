# TranslatePi PDF translation implementation plan

**Status** — Milestone 1 completed as a feasibility study. Start with Milestone 2. PDF support has not shipped. The prototype demonstrated text replacement on all three fixtures, but automatic table and formula handling remain open. No production code, provider integration or full Greek translation of the paper was part of the study.

## Product decisions

- Support digitally generated English PDFs translated into Greek through the Python API, CLI, translation server and Streamlit client. Reuse existing providers and job controls. Keep the implementation practical for a low-resource Linux server.
- Keep the original byte-for-byte unchanged. Write `paper.translated.pdf` beside `paper.pdf` by default, or honor CLI `-o`. Reject aliases of the source. Never invoke the normal in-place rename to `.en.pdf` for PDF jobs.
- Keep page count, dimensions and artwork. Translate prose, headings, contents titles, captions, table text, list text, headers, footers and footnotes. Preserve equations, bibliography entries, identifiers, code, filenames, URLs, numbering, logos, signatures as graphics and text embedded in images. Translate the bibliography heading.
- Reflow within safe boundaries, then **shrink to fit** even below 7 pt. Warn below 7 pt or 75% of source size. Never clip, silently drop text or append overflow pages. When a region cannot be safely edited, keep its original appearance and report the reason and any available translation separately.

## Milestone 1 evidence and how to reuse it

The [experiment README](README.md) and [pinned dependencies](requirements.txt) accompany the code. Use an isolated Python 3.12 environment, Poppler's `pdftoppm` on PATH and locally available Arial and Times New Roman in regular, bold, italic and bold italic. The experiment defaults to Windows fonts. Pass `--fonts DIR` to both generation scripts elsewhere, using the filenames in `run.fonts`. PyMuPDF on Windows may require the MSVC runtime. Do not rely on an existing temporary installation.

From the repository root, with the environment activated, run

```sh
cd experiments/pdf
python -m pip install -r requirements.txt
python run.py
python compare.py
python verify.py
python booklet.py
```

The commands use only the three PDFs in `server/test` and local translations. Generated `review/` files are Git-ignored and can be regenerated. Preserve a copy of the baseline outside that directory before changing the experiment. Inspect `review/comparison.pdf` for seven paired renders and each fixture's `greek.pdf` for selectable text. Each fixture directory also contains `layout.pdf`, `identity.pdf`, `uppercase.pdf`, `125.pdf`, `150.pdf`, `mupdf.pdf`, `pdfium.pdf`, `blocks.json`, `engines.json` and `metrics.json`. The two expansion modes append source prefixes to stress layout. They do not measure actual Greek expansion.

| Fixture | Pages | Hand-translated blocks | Below 7 pt at 150% | Review focus |
|---|---:|---:|---:|---|
| document.pdf | 4 | 60 | 11 | Page 1 artwork and bullets, page 2 code, page 3 table cells sharing an instruction, page 4 commands |
| document_single_page.pdf | 1 | 31 | 17 | Encoded fonts, headings, label/value columns, horizontal rules, logo and signature |
| paper.pdf | 58 | 27 | 140 | Pages 1–2 abstract, footnote and contents, page 21 inline math, page 51 bibliography, nested forms on pages 1 and 58 |

**Measured baseline.** All 24 output PDFs reopened and rendered. The 118 Greek replacements were hand-authored on nine pages. Normalized PDFium extraction found every expected Greek sample line and no intact replaced source string of 12 or more characters. At 150% length, 168 of 957 repainted blocks fell below 7 pt. The four small Greek sample blocks were 6.9 pt page counters. Approximately 144,000 of 181,000 extracted non-bibliography characters in the paper were eligible for retypesetting, including a manual math example. This measures eligibility, not translation quality or automatic recall.

| Removal method with common ReportLab overlay | Changed pixels outside padded regions, PDFium, all 63 pages | Poppler, 7 selected pages |
|---|---:|---:|
| pypdf numeric text advances | 0 | 0 |
| PyMuPDF redaction | 883 | 473 |
| PDFium object removal | 23,708 | 8,362 |

The Greek comparison used 108 dpi. The masks exclude both old and new text areas. They cannot detect clipping, duplicate glyphs, gaps, poor line breaks or damaged equations inside those areas. Poppler reported unavailable substitute fonts on the test host. Compare within the same renderer and environment. Investigate differences rather than treating pixel totals as a universal quality score.

### Reuse map

| Existing code | Carry forward | Replace or isolate |
|---|---|---|
| [layout.py](layout.py) | `Device.render_string`, `pages`, glyph geometry, numeric advances, line and block grouping | Private pdfminer access, sequence-only correspondence, single reading order, approximate form handling and whole-line exclusions |
| [run.py](run.py) | `edit`, `fit`, `paint`, `layer`, handling of siblings sharing an operation, in-memory writes and deduplication | `safe_edge` coordinates, `split_math` ranges, sample matching, fixed font paths and simultaneous generation of multiple variants |
| [samples.py](samples.py) | Greek text and `ANCHORS` as deterministic regression expectations | Never use source prefixes, page numbers or instruction ranges to decide production behaviour |
| [compare.py](compare.py) | Controlled comparison of removal engines using identical overlays | Keep alternate engines optional and outside production |
| [verify.py](verify.py) and [booklet.py](booklet.py) | Render checks, Unicode probes, block metrics and paired review pages | Turn diagnostic counts into assertions and add checks inside edited regions |

Keep this directory runnable as the baseline. Extract reusable logic into `src/pdf/` with tests. Production must not import `experiments` or require its review artifacts. Feed production output and recorded block geometry into the same verification routines. Do not repeat the engine selection unless a new failing case requires it.

## Milestone 2 — Accurate extraction and automatic layout

1. **Start with a reproducible regression test.** Capture expected text, protected elements and bounding regions for the review pages. Run the prototype once without hand-supplied boundaries to measure unassisted coverage separately. Add small synthetic documents with changed positions, fonts, column widths and operation ordering so fixture constants cannot pass.
2. **Track glyph provenance.** In `model.py` and `parser.py`, associate decoded glyphs with page, stream and form invocation path, operator and operand range, encoded bytes, advance, transformation, baseline, font, size, style and colour. Derive stable block IDs and sequential entry indices in reading order. Preserve source text separately from normalized provider text. Raw operands can be misleading, as the compliance title demonstrates.
3. **Validate correspondence before editing.** Extend the pdfminer device and pypdf stream walk together. Check operator type, encoded content and state, beyond matching counts. Handle nested Form XObjects with transforms and clone shared objects before instance-specific changes. Keep decorative forms intact. Unsupported operators, rotations, clipping text, ambiguous mappings or undecodable runs must produce explicit diagnostics and remain unmodified. Replace prototype assertions with checked errors.
4. **Infer layout.** Use baseline clusters and font-relative gaps, starting near 0.16 em for inferred spaces. Detect columns, table rules, whitespace gutters and repeated label positions before grouping paragraphs. Split cells even within one `TJ`. Protect siblings, bullets and numbers. Detect paragraph breaks, ligatures, conservative dehyphenation, headers, footnotes, contents leaders and bibliography boundaries. Preserve inline emphasis. Never merge across a column, cell or page.
5. **Isolate math.** Combine math-font evidence, symbols, script offsets and neighbouring operators. Group full expressions including ordinary-font operators. Store original drawing fragments, baselines and dimensions. Keep display equations fixed. Use individually identified placeholders for inline fragments, retaining adjacent prose for translation. Expose ambiguous fragments for review instead of dropping entire paragraphs.

**Exit check.** All 63 pages parse deterministically without filename or page-specific rules. Verify the table on document page 3, the compliance columns, contents and footnote on paper page 1, all anchored expressions on page 21 and the bibliography transition on page 51. Compare automatic coverage and every skipped region against the baseline. Report remaining prose exclusions by reason. Require manual review of any unresolved target passage before proceeding to provider integration.

## Milestone 3 — Translation, typesetting and persistence

- Implement `PdfContent(FileBasedContent[PdfBlock])` in `src/pdf/content.py`. Follow [FileBasedContent](../../src/translation_content.py) for lazy loading, indexed English/Greek rows, statuses, batching, retries, scope and restart. Override PDF file initialization so the source is never renamed and rendered PDFs are never reparsed as checkpoints. Use no visible signature row.
- Send paragraph or cell text to existing translators. Split long paragraphs with the existing sentence facilities, preserve tokens across splits and reunite parts before layout. Validate every protected token exactly once, reject unknown tokens and retry through the existing failure path. Retain the source block and report unresolved failures.
- In `typesetter.py`, use embeddable Greek-capable serif, sans and monospace fonts with all four styles. Test Liberation families, include redistribution notices and verify glyph coverage. Measure real widths, respect alignment and available whitespace, then adjust leading and binary-search size. Reserve inline formula widths and move each original fragment as one unit. Record actual size, ratio and warnings by page and block.
- In `renderer.py`, replace selected text painting with equivalent numeric `TJ` advances, preserve state and reconstruct affected siblings exactly once. Merge transparent ReportLab text, retaining original images, vectors, page boxes and supported links. Never cover source text with opaque rectangles. Reopen and verify a temporary output before atomic replacement. Render from the immutable source on every rebuild.
- Use `<output>.translatepi.sqlite` for transactional checkpoints containing source fingerprint, layout version, language pair, block IDs, source, translations and statuses. Validate compatibility before resume. Restart clears only the requested scope. Retain completed work outside scope and show original content where pending. Avoid concurrent writers to the same output. Cache compact geometry and process glyphs page by page.
- Implement `onPersist(index)` for incremental saves and `onPersist(None)` for bulk edits. [Translator finalization](../../src/translators.py) runs in a `finally` block. Explicitly distinguish successful completion, scoped success, cancellation and failure. On interruption checkpoint progress and preserve the last good PDF. A scoped success may publish a clearly reported partial translation. Allow an explicit rebuild without provider calls. Dry runs and read-only inspection must not write files.

**Exit check.** Run identity, Uppercase, both expansion modes and deterministic Greek replacements through production code. Confirm Greek extraction, formula preservation and no duplicate underlying text. Test interruption, resume, changed source, invalid tokens, scope, restart, rebuild, render failure and source/output aliases. Confirm input hashes remain unchanged and prior good output survives failure.

## Milestone 4 — CLI, server and client

- Register `.pdf` in [the CLI](../../src/translate-cli.py), update help and support existing flags. The planned smoke command from the repo root is `python src/translate-cli.py server/test/paper.pdf Uppercase Greek --scope 1 10`. Provider and language are positional. Run integration tests on temporary copies.
- Add `PdfJob` and `JobClass.PDF` to [the server API](../../src/server/api.py). Follow the existing job lifecycle for progress, queues, cancellation and continuation. Return the actual derivative path and warning summary. Keep providers unchanged.
- Add a PDF handler to [the Streamlit client](../../src/client/translate_client.py) for upload, selection, progress, review, manual edits, rebuild and download. Exclude generated derivatives and sidecars from discovery. The current review path calls `onPersist(None)`. Make saving explicit edits trigger a rebuild, while normal per-entry persistence remains cheap.
- Keep PDF dependencies optional and lazily loaded. Test pdfminer.six, pypdf and ReportLab on the project's Python 3.11 minimum and Linux ARM. Keep PDFium, PyMuPDF, NumPy, Pillow and Poppler in the experiment/test environment unless separately justified. Document setup, usage, output naming, checkpoint handling and limitations in the root README.

**Exit check.** Exercise Python, CLI and server/client workflows, including manual edits, cancellation and resumption. Run existing non-PDF tests with PDF dependencies absent. Verify no existing file convention changes.

## Milestone 5 — Release checks and known limits

- Render every page with PDFium and the seven review pages with Poppler. Target the baseline zero outside-region changes for direct edits. Flag all deviations and inspect affected regions. Check inside boxes for clipping, collisions, source remnants, missing glyphs, formula shifts, unexpected reading order and tiny text. Compare new and old coverage and size distributions using consistent masks.
- Review all three complete translations with an authorized provider and additional unseen documents. Confirm prose, captions and footnotes are translated, contents titles retain leaders and destinations, and bibliography entries, formulas, codes, photos and page counts survive. Report skipped blocks separately from successful translations. Measure time, peak memory and output size on the paper and a low-resource Linux target before release.
- Exclude OCR, image text translation, interactive field translation, complex rotated or vertical layouts and password-required files from v1. Detect image-only inputs and report mixed image-only pages. Substituted fonts, long translations, ambiguous math, links, tags and accessibility order may reduce fidelity.
- `document.pdf` opens without a password but restricts changes. Use authorized derivatives only and disclose encryption and signature limitations. The experimental outputs are unencrypted. A copied signature image does not authenticate a translated document. Never claim preservation of digital signatures, access restrictions or exact typography.
