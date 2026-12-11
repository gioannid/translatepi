"""Exercise the Milestone 3 API with deterministic text and independent PDF renders."""

import argparse
import asyncio
from collections import Counter
from contextlib import closing
from dataclasses import asdict
import json
import logging
from pathlib import Path
import sys

import numpy as np
import pypdfium2 as pdfium

from verify import normalized, poppler

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from pdf.checkpoint import fingerprint
from pdf.content import PdfContent
from pdf.protected import TOKEN
from translators import UppercaseTranslator

FIXTURES = ("document", "document_single_page", "paper")
MODES = ("identity", "uppercase", "125", "150", "greek")
REVIEW_PAGES = {"document": (1, 3), "document_single_page": (1,), "paper": (1, 2, 21, 51)}
GREEK = {
    "Sample Files": "Αρχεία δείγματος",
    "Filename": "Όνομα αρχείου",
    "Description": "Περιγραφή",
    "The template design.": "Το σχέδιο του προτύπου.",
    "Statement of Compliance": "Δήλωση συμμόρφωσης",
    "Identification Number:": "Αριθμός αναγνώρισης:",
    "Product Details": "Στοιχεία προϊόντος",
    "Abstract": "Περίληψη",
    "Contents": "Περιεχόμενα",
    "References": "Βιβλιογραφία",
    "Similarly, we could think of a child": "Αντίστοιχα, ας φανταστούμε ένα παιδί",
}


def _edit(text, mode):
    if mode == "identity":
        return text
    if mode in {"125", "150"}:
        prose = " ".join(TOKEN.sub("", text).split())
        extra = prose[:round(len(prose) * (int(mode) - 100) / 100)]
        return f"{text} {extra}".rstrip()
    for source, greek in GREEK.items():
        if text == source or (source.startswith("Similarly") and text.startswith(source)):
            return text.replace(source, greek, 1)
    return ""


def _page_text(page):
    with closing(page.get_textpage()) as text:
        return normalized(text.get_text_bounded())


def _pixels(before, after, boxes, width, height):
    if before.shape != after.shape:
        raise AssertionError("Derivative image size differs from the source")
    difference = np.any(before != after, axis=2)
    sx, sy = difference.shape[1] / width, difference.shape[0] / height
    for x0, y0, x1, y1 in boxes:
        difference[max(0, int((height - y1) * sy) - 4):int((height - y0) * sy) + 5,
                   max(0, int(x0 * sx) - 4):int(x1 * sx) + 5] = False
    return int(difference.sum())


def verify(source, derivative, report, selection, stem, mode):
    source_blob, derivative_blob = source.read_bytes(), derivative.read_bytes()
    page_rows = []
    with closing(pdfium.PdfDocument(source_blob)) as original, closing(pdfium.PdfDocument(derivative_blob)) as output:
        if len(original) != len(output) or report.pages != len(original):
            raise AssertionError("Derivative page count differs from the source")
        for index in range(len(original)):
            number = index + 1
            blocks = [block for block in report.blocks if block.page == number and block.size is not None]
            boxes = [box for block in blocks for box in (block.source_box, *block.painted_boxes)]
            with closing(original[index]) as before, closing(output[index]) as after:
                if before.get_size() != after.get_size():
                    raise AssertionError(f"Derivative page {number} has different dimensions")
                width, height = before.get_size()
                with closing(before.render(scale=1.5)) as ref, closing(after.render(scale=1.5)) as result:
                    outside = _pixels(ref.to_numpy(), result.to_numpy(), boxes, width, height)
                previous_text, text = _page_text(before), _page_text(after)
            for block in blocks:
                if block.entry_index not in selection:
                    continue
                english, greek = selection[block.entry_index]
                probe = next((pair for pair in GREEK.items() if pair[1] in greek), None)
                if probe is None:
                    continue
                old, new = map(normalized, probe)
                if new not in text or (old in previous_text and text.count(old) >= previous_text.count(old)):
                    raise AssertionError(f"Greek text missing or English duplicated on {stem} page {number}: {english}")
            if stem == "paper" and number == 21:
                equation = "x+y=y+x"
                if previous_text.count(equation) < 2 or text.count(equation) != previous_text.count(equation):
                    raise AssertionError("An anchored formula was lost or duplicated")
            if stem == "document" and number == 3 and text.count("ap_bookmark.IFD") != previous_text.count("ap_bookmark.IFD"):
                raise AssertionError("A protected filename was lost or duplicated")
            row = {"page": number, "pdfium_outside": outside}
            if mode == "greek" and number in REVIEW_PAGES[stem]:
                a, b = poppler(source_blob, number), poppler(derivative_blob, number)
                row["poppler_outside"] = _pixels(np.asarray(a), np.asarray(b), boxes, width, height)
                b.save(derivative.parent / f"{stem}-page-{number}.png")
            page_rows.append(row)
    return page_rows


def run(stem, mode, folder):
    source = ROOT / "server/test" / f"{stem}.pdf"
    initial = fingerprint(source)
    destination = folder / f"{stem}-{mode}.pdf"
    content = PdfContent(source, restart=True)
    content.read(str(source), str(destination))
    selection = {}
    if mode == "uppercase":
        translator = UppercaseTranslator("English", "Greek", content)
        translator.DEBUG_SIMULATED_TRANSLATION_DELAY = 0
        asyncio.run(translator.start())
    else:
        for index in content.index:
            original = content.original(index)
            output = _edit(original, mode)
            if output:
                content.content.at[index, content.columnTranslated] = output
                if mode == "greek":
                    selection[index] = (original, output)
        content.onPersist(None)
    job = content.report
    if fingerprint(source) != initial or job.render is None or not job.render.painted:
        raise AssertionError("No verified PDF was published or the source changed")
    pages = verify(source, destination, job.render, selection, stem, mode)
    reasons = Counter(block.reason for block in job.render.retained_translations)
    details = {
        "fixture": stem, "mode": mode, "painted": job.render.painted, "translated": job.translated,
        "skipped": dict(reasons), "warnings": dict(Counter(w for b in job.render.blocks for w in b.warnings)),
        "pdfium_outside": sum(page["pdfium_outside"] for page in pages),
        "poppler_outside": sum(page.get("poppler_outside", 0) for page in pages),
    }
    (folder / f"{stem}-{mode}.json").write_text(json.dumps({
        **details, "pages": pages, "blocks": [asdict(block) for block in job.render.blocks],
    }, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(details), flush=True)
    if details["pdfium_outside"] or details["poppler_outside"]:
        raise AssertionError(f"Pixels outside the edit regions changed in {stem} {mode}")


if __name__ == "__main__":
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fixture", choices=FIXTURES, nargs="+", default=FIXTURES)
    parser.add_argument("--mode", choices=MODES, nargs="+", default=MODES)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for fixture in args.fixture:
        for variant in args.mode:
            run(fixture, variant, args.output)
