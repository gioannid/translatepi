"""Reproduce the geometry-only baseline, optionally comparing production layout."""

import argparse
from collections import Counter
import json
import logging
from pathlib import Path
import sys

from layout import layout, pages

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ("document", "document_single_page", "paper")


def baseline(path):
    """Run the original layout without samples, column overrides or math anchors."""
    references = False
    for runs, forms in pages(path):
        regions = []
        for block in layout(runs, forms, references):
            reason = "references" if references else block.lines[0].reason
            regions.append({"text": block.text, "reason": reason, "provider": None if reason else block.text,
                            "boxes": [[line.x, line.y, line.right, line.size] for line in block.lines]})
            references |= block.text.strip().casefold() == "references"
        yield regions


def summarize(pages):
    excluded = Counter()
    eligible = 0
    for page in pages:
        for region in page:
            if region["provider"] is None:
                excluded[region["reason"]] += len(region["text"])
            else:
                eligible += region.get("eligible", len(region["text"]))
                excluded.update(region.get("protected", {}))
    return {"pages": len(pages), "eligible_characters": eligible, "excluded_characters": dict(excluded)}


def production_regions(page, baseline_regions):
    for block in page.blocks:
        protected = Counter()
        eligible = len(block.provider_text or "")
        if block.provider_text:
            for fragment in block.fragments:
                protected[fragment.kind] += len(fragment.text)
                eligible -= len(fragment.token)
        # A prototype box is [left, baseline, right, font size].
        matches = []
        for i, original in enumerate(baseline_regions, 1):
            if any(a < line.box[2] and c > line.box[0] and abs(b - line.baseline) < max(2, s * .23)
                   for a, b, c, s in original["boxes"] for line in block.lines):
                matches.append(i)
        yield {
            "id": block.id, "text": block.source_text, "reason": block.reason,
            "provider": block.provider_text, "boxes": [line.box for line in block.lines],
            "region": block.region, "eligible": eligible, "protected": dict(protected),
            "baseline_regions": matches,
            "fragments": [{"kind": fragment.kind, "text": fragment.text, "box": fragment.box,
                           "ambiguous": fragment.ambiguous} for fragment in block.fragments],
        }


def report(production):
    if production:
        sys.path.insert(0, str(ROOT / "src"))
        from pdf.parser import parse_pdf

    for fixture in FIXTURES:
        path = ROOT / "server/test" / f"{fixture}.pdf"
        original = list(baseline(path))
        data = {"fixture": fixture, "baseline": summarize(original), "baseline_regions": original}
        if production:
            parsed = list(parse_pdf(path))
            regions = [list(production_regions(page, base)) for page, base in zip(parsed, original, strict=True)]
            data.update(production=summarize(regions), production_regions=regions,
                        diagnostics=[[{"reason": d.reason, "detail": d.detail, "box": d.box}
                                      for d in page.diagnostics] for page in parsed])
        yield data


if __name__ == "__main__":
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--production", action="store_true")
    arguments.add_argument("--regions", action="store_true", help="include every region and its disposition")
    options = arguments.parse_args()
    for fixture_report in report(options.production):
        if not options.regions:
            fixture_report = {key: value for key, value in fixture_report.items()
                              if not key.endswith("_regions") and key != "diagnostics"}
        print(json.dumps(fixture_report, ensure_ascii=True))
