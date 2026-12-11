"""Local provider and derivative regressions for PDF translation."""

import asyncio
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

try:
    from pypdf import PdfReader
    from reportlab.pdfgen.canvas import Canvas
    from pdf.checkpoint import PdfCheckpointError, PdfOutputBusyError, fingerprint
    from pdf.content import PdfContent
    from pdf.protected import InvalidPdfTranslation, TOKEN, validate
    from pdf.renderer import PdfRenderError
    from pdf.typesetter import fonts
except ModuleNotFoundError as error:
    if error.name not in {"pdfminer", "pypdf", "reportlab"}:
        raise
    raise unittest.SkipTest("The PDF translation checks require the optional PDF libraries") from error

from translators import UppercaseTranslator


def compact(text):
    return re.sub(r"\s+", "", text)


class PdfTranslationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.source = self.directory / "fixture.pdf"
        self.output = self.directory / "fixture.translated.pdf"
        canvas = Canvas(str(self.source), pagesize=(430, 460))
        canvas.setFont("Helvetica", 11)
        canvas.drawString(34, 400, "A searchable source heading")
        words = "Consider x = y before leaving the building. Keep the entire second sentence."
        canvas.drawString(34, 350, words)
        text = canvas.beginText(34, 306)
        text.textOut("The notice includes ")
        text.setFont("Helvetica-BoldOblique", 11)
        text.textOut("strong emphasis")
        text.setFont("Helvetica", 11)
        text.textOut(" and some more explanation.")
        canvas.drawText(text)
        canvas.rect(28, 232, 372, 33)
        canvas.line(193, 232, 193, 265)
        canvas._code.append("BT /F1 11 Tf 1 0 0 1 34 245 Tm [(manual.pdf) -10900 (Description inside the cell)] TJ ET")
        canvas.drawString(34, 172, "The remaining source paragraph")
        canvas.linkURL("https://example.org", (32, 167, 193, 184))
        canvas.showPage()
        canvas.drawString(34, 400, "A second page with its own content")
        canvas.save()
        self.source_hash = fingerprint(self.source)
        self.addCleanup(self.assertEqual, self.source_hash, fingerprint(self.source))

    def content(self, scope=None, **options):
        content = PdfContent(self.source, **options)
        content.read(str(self.source), str(self.output), scope)
        return content

    def translator(self, content, transform=None, max_length=None):
        translator = UppercaseTranslator("English", "Greek", content)
        translator.DEBUG_SIMULATED_TRANSLATION_DELAY = 0
        if max_length:
            translator.max_length = max_length
        if transform is not None:
            async def translate(batch, _):
                for index, text in batch.indexed_entries(translator.max_length // 2):
                    yield index, transform(index, text, translator)

            translator.translate = translate
        return translator

    def start(self, content, transform=None, max_length=None):
        return asyncio.run(self.translator(content, transform, max_length).start())

    def entry(self, content, needle):
        return next(i for i in content.index if needle in content.original(i))

    def text(self):
        return "\n".join(page.extract_text() for page in PdfReader(self.output).pages)

    def test_identity_formulas_emphasis_and_shared_operands(self):
        content = self.content()
        self.assertEqual(self.start(content, lambda _, text, __: text), len(content))
        self.assertEqual(content.report.outcome, "success")
        self.assertEqual(content.report.render.painted, len(content))
        output = compact(self.text())
        self.assertEqual(output.count("Asearchablesourceheading"), 1)
        self.assertEqual(output.count("x=y"), 1)
        self.assertEqual(output.count("manual.pdf"), 1)
        self.assertEqual(output.count("Descriptioninsidethecell"), 1)
        self.assertIn("strongemphasis", output)
        self.assertNotIn("[[TP-", output)
        before, after = PdfReader(self.source), PdfReader(self.output)
        self.assertEqual(len(before.pages), len(after.pages))
        self.assertEqual(before.pages[0].mediabox, after.pages[0].mediabox)
        self.assertEqual(after.pages[0]["/Annots"][0].get_object()["/A"]["/URI"], "https://example.org")
        self.assertEqual(len(fonts()), 12)

    def test_uppercase_and_split_paragraph_preserve_fragments_and_join_parts(self):
        index = self.entry(self.content(), "Consider")
        content = self.content((index, index))
        self.assertEqual(self.start(content, max_length=74), 1)
        self.assertEqual(content.report.outcome, "scoped_success")
        self.assertTrue(content.report.partial)
        self.assertIn("SECOND SENTENCE", content.translation(index))
        self.assertIn("CONSIDERx=Y".casefold(), compact(self.text()).casefold())
        self.assertIn("A searchable source heading", self.text())

    def test_expansion_and_greek_bulk_edit(self):
        content = self.content()
        first = self.entry(content, "searchable")
        content.content.at[first, "Greek"] = "Μετάφραση του τίτλου σε αναζητήσιμο ελληνικό κείμενο"
        math = self.entry(content, "Consider")
        token, = TOKEN.findall(content.original(math))
        content.content.at[math, "Greek"] = f"Εξετάστε αν {token} πριν φύγετε από το κτίριο."
        content.onPersist(None)
        result = compact(self.text())
        self.assertIn(compact("Μετάφραση του τίτλου"), result)
        self.assertIn("x=y", result)
        self.assertNotIn("Asearchablesourceheading", result)
        self.assertNotIn("Consider", result)
        for expansion in (.25, .50, 7):
            source = content.original(first)
            extra = (source * 8)[:round(expansion * len(source))]
            content.content.at[first, "Greek"] = source + " " + extra
            content.onPersist(None)
            report = next(b for b in content.report.render.blocks if b.entry_index == first)
            self.assertIsNotNone(report.size)
            if expansion == 7:
                self.assertIn("below_75_percent", report.warnings)

    def test_cancellation_resume_and_scoped_restart(self):
        content = self.content()
        first = content.index[0]
        self.start(self.content((first, first)))
        saved = self.output.read_bytes()

        def stop_after_one(_, text, translator):
            translator.interrupt()
            return text.upper()

        content = self.content()
        with self.assertRaises(InterruptedError):
            self.start(content, stop_after_one, max_length=2000)
        self.assertEqual(content.report.outcome, "cancelled")
        self.assertEqual(content.report.translated, 2)
        self.assertEqual(self.output.read_bytes(), saved)
        resumed = self.content()
        second = resumed.index[1]
        self.assertEqual(self.start(resumed), len(resumed) - 2)
        self.assertEqual(resumed.report.translated, len(resumed))
        reset = self.content((second, second), restart=True)
        self.assertEqual(reset.translation(second), "")
        self.assertEqual(reset.rebuild().translated, len(resumed) - 1)
        self.assertIn("Consider", self.text())
        self.assertIn("A SEARCHABLE SOURCE HEADING", self.text())
        self.assertEqual(self.content().translation(second), "")

    def test_invalid_placeholders_retry_and_preserve_existing_output(self):
        content = self.content()
        index = self.entry(content, "Consider")
        content = self.content((index, index))
        self.start(content)
        prior = self.output.read_bytes()
        retry = self.content((index, index), restart=True)
        attempts = []

        def invalid(_, source, __):
            attempts.append(source)
            return TOKEN.sub("[[TP-UNKNOWN-1]]", source)

        self.assertEqual(self.start(retry, invalid), 0)
        self.assertGreaterEqual(len(attempts), 2)
        self.assertEqual(retry.report.outcome, "failure")
        self.assertEqual(retry.report.failures[0][0], index)
        self.assertEqual(prior, self.output.read_bytes())
        self.assertEqual(self.content().translation(index), "")
        valid = retry.original(index)
        token, = TOKEN.findall(valid)
        for response in (TOKEN.sub("", valid), valid + token, valid + "[[TP-EXTRA]]"):
            with self.assertRaises(InvalidPdfTranslation):
                validate(response, valid)
        self.assertEqual(retry.rebuild().render.painted, 0)
        self.assertIn("Consider", self.text())

    def test_render_failure_retains_last_good_pdf_and_can_rebuild(self):
        content = self.content()
        index = content.index[0]
        content = self.content((index, index))
        self.start(content)
        saved = self.output.read_bytes()
        content.content.at[index, "Greek"] = "Ένας ενημερωμένος ελληνικός τίτλος"
        with patch("pdf.renderer._verify", side_effect=PdfRenderError("test verification failure")):
            with self.assertRaises(PdfRenderError):
                content.onPersist(None)
        self.assertEqual(content.report.outcome, "failure")
        self.assertEqual(self.output.read_bytes(), saved)
        self.assertFalse(list(self.directory.glob("*.pdf.tmp")))
        with patch("pdf.content.parse_pdf", side_effect=AssertionError("checkpoint should supply the rows")):
            content = self.content()
        self.assertIn("ενημερωμένος", content.translation(index))
        self.assertEqual(content.rebuild().outcome, "rebuild")
        self.assertIn("ενημερωμένος", self.text())

    def test_unrenderable_translation_preserves_the_original_and_is_reported(self):
        content = self.content((1, 1))
        translated = "Ένας τίτλος με μη διαθέσιμο χαρακτήρα 🐍"
        content.content.at[1, "Greek"] = translated
        content.onPersist(None)
        skipped, = content.report.render.retained_translations
        self.assertIn("lacks a glyph", skipped.reason)
        self.assertEqual(skipped.translation, translated)
        self.assertIn("A searchable source heading", self.text())
        self.assertEqual(self.content().translation(1), translated)

    def test_interruption_during_publication_keeps_the_prior_derivative(self):
        first = self.content((1, 1))
        self.start(first)
        published = self.output.read_bytes()
        second = self.content((2, 2))
        translator = self.translator(second)
        with patch("pdf.renderer._verify", side_effect=lambda *args: translator.interrupt()):
            with self.assertRaises(InterruptedError):
                asyncio.run(translator.start())
        self.assertEqual(second.report.outcome, "cancelled")
        self.assertEqual(self.output.read_bytes(), published)
        self.assertEqual(self.content().completion()["translated"], 2)

    def test_translate_one_invocation_of_a_shared_nested_form(self):
        source = self.directory / "forms.pdf"
        canvas = Canvas(str(source), pagesize=(400, 400))
        canvas.beginForm("inner", 0, 0, 178, 48)
        canvas.drawString(9, 20, "Consider x = y before leaving.")
        canvas.endForm()
        canvas.beginForm("outer", 0, 0, 200, 55)
        canvas.translate(8, 3)
        canvas.doForm("inner")
        canvas.endForm()
        for x, y in ((18, 320), (160, 180)):
            canvas.saveState()
            canvas.translate(x, y)
            canvas.doForm("outer")
            canvas.restoreState()
        canvas.save()
        content = PdfContent(source)
        content.read(str(source), str(self.output), (1, 1))
        token, = TOKEN.findall(content.original(1))
        content.content.at[1, "Greek"] = f"Εξετάστε αν {token} πριν φύγετε."
        content.onPersist(None)
        result = compact(self.text())
        self.assertEqual(result.count("x=y"), 2)
        self.assertEqual(result.count("Consider"), 1)
        self.assertEqual(result.count("Εξετάστε"), 1)

    def test_checkpoint_rejects_changed_source_language_and_concurrent_writers(self):
        content, stale = self.content((1, 1)), self.content()
        content.onStartTranslation("English", "Greek")
        try:
            with self.assertRaises(PdfOutputBusyError):
                stale.rebuild()
        finally:
            content.onTranslationResult("cancelled")
        with self.assertRaises(PdfCheckpointError):
            stale.rebuild()
        with self.assertRaises(PdfCheckpointError):
            self.content(target_language="French")
        changed = self.directory / "changed.pdf"
        changed.write_bytes(self.source.read_bytes() + b"\n")
        with self.assertRaises(PdfCheckpointError):
            PdfContent(changed).read(str(changed), str(self.output))

    def test_read_only_and_dry_run_leave_no_checkpoint_or_output(self):
        untouched = set(self.directory.iterdir())
        for options in ({"read_only": True}, {"dry_run": True}):
            content = self.content((1, 1), **options)
            self.assertEqual(self.start(content), 1)
            self.assertEqual(content.report.translated, 1)
            self.assertIsNone(content.report.render)
            with self.assertRaises(PermissionError):
                content.rebuild()
            self.assertEqual(untouched, set(self.directory.iterdir()))

    def test_rejects_output_and_sidecar_aliases(self):
        with self.assertRaises(PdfCheckpointError):
            PdfContent(self.source).read(str(self.source), str(self.source))
        os.link(self.source, self.output)
        with self.assertRaises(PdfCheckpointError):
            self.content()
        self.output.unlink()
        os.link(self.source, self.output.with_name(self.output.name + ".translatepi.sqlite"))
        with self.assertRaises(PdfCheckpointError):
            self.content()

    def test_blank_page_can_rebuild_without_provider_calls(self):
        blank = self.directory / "blank.pdf"
        canvas = Canvas(str(blank))
        canvas.showPage()
        canvas.save()
        content = PdfContent(blank)
        self.assertEqual(len(content), 0)
        report = content.rebuild()
        self.assertEqual(report.render.pages, 1)
        self.assertIn("no_text", [note.reason for _, note in report.render.diagnostics])


if __name__ == "__main__":
    unittest.main()
