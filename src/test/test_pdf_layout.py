"""Fixture review and position-independent PDF extraction regressions."""

import hashlib
import io
import logging
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ByteStringObject, ContentStream, NameObject
    from reportlab.pdfgen.canvas import Canvas
    from pdf.parser import PdfExtractionError, parse_pdf
    from pdf.streams import isolate_form
except ModuleNotFoundError as error:
    if error.name not in {"pdfminer", "pypdf", "reportlab"}:
        raise
    raise unittest.SkipTest("Milestone 2 requires pdfminer.six, pypdf and ReportLab") from error


FIXTURES = Path(__file__).resolve().parents[2] / "server/test"


def block(page, text):
    return next(b for b in page.blocks if text in b.source_text)


class FixtureLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logger = logging.getLogger("pypdf")
        previous = logger.level
        logger.setLevel(logging.ERROR)
        cls.addClassCleanup(logger.setLevel, previous)
        cls.pages = {}
        for stem in ("document", "document_single_page", "paper"):
            path = FIXTURES / f"{stem}.pdf"
            original = hashlib.sha256(path.read_bytes()).digest()
            cls.pages[stem] = list(parse_pdf(path))
            for first, second in zip(cls.pages[stem], parse_pdf(path), strict=True):
                if first != second:
                    raise AssertionError(f"Unstable extraction on {stem} page {first.number}")
            if hashlib.sha256(path.read_bytes()).digest() != original:
                raise AssertionError(f"Source bytes changed for {stem}")

    def test_page_counts_and_entry_indices(self):
        self.assertEqual([len(pages) for pages in self.pages.values()], [4, 1, 58])
        for pages in self.pages.values():
            blocks = [b for page in pages for b in page.blocks]
            indices = [b.entry_index for b in blocks if b.provider_text is not None]
            self.assertEqual(indices, list(range(1, len(indices) + 1)))
            self.assertEqual(len({b.id for b in blocks}), len(blocks))
            self.assertFalse([d for page in pages for d in page.diagnostics if d.reason == "correspondence"])

    def test_table_cells_share_an_operator_but_not_bytes(self):
        page = self.pages["document"][2]
        filename = block(page, "ap_bookmark.IFD")
        description = block(page, "The template design.")
        self.assertEqual(filename.reason, "literal")
        self.assertEqual(description.provider_text, "The template design.")
        self.assertEqual(description.kind, "cell")
        self.assertLess(filename.region[2], description.box[0])
        self.assertGreaterEqual(description.region[0], filename.region[2] - 1)
        left, right = filename.lines[0].glyphs, description.lines[0].glyphs
        self.assertEqual(left[0].operation, right[0].operation)
        self.assertFalse({(g.operand, g.start) for g in left} & {(g.operand, g.start) for g in right})
        self.assertAlmostEqual(description.box[0], 225, delta=2)
        instructions = block(self.pages["document"][0], "display of bookmarks")
        self.assertIn("Reader by clicking Window", instructions.provider_text)
        self.assertEqual(len([f for f in instructions.fragments if f.text == "\uf8e8"]), 2)

    def test_compliance_cmap_and_separate_columns(self):
        page = self.pages["document_single_page"][0]
        title = block(page, "Statement of Compliance")
        self.assertEqual(title.provider_text, "Statement of Compliance")
        self.assertTrue(any(g.encoded != g.text.encode() for g in title.lines[0].glyphs))
        for label, value in (("Product:", "Mobile Phone"), ("Model(s):", "SM-S928B/DS"),
                             ("Registered trade name", "Samsung Electronics Co."),
                             ("Identification Number:", "REN/ CYBER-0048")):
            left, right = block(page, label), block(page, value)
            self.assertNotEqual(left.id, right.id)
            self.assertEqual(left.provider_text, label)
            self.assertLessEqual(left.region[2], right.box[0])
        self.assertGreaterEqual(len(page.artwork), 2)

    def test_paper_contents_footnote_and_nested_artwork(self):
        page = self.pages["paper"][0]
        contents = block(page, "What This Essay Won’t Cover")
        self.assertEqual(contents.kind, "contents")
        self.assertIn("What This Essay Won’t Cover", contents.provider_text)
        self.assertEqual([f.kind for f in contents.fragments], ["bullet", "leader", "number"])
        footnote = block(page, "This material is based upon")
        self.assertEqual(footnote.kind, "footnote")
        self.assertIn("This material is based upon", footnote.provider_text)
        self.assertLess(footnote.box[3], 150)
        self.assertTrue(any(f.text == "aaronson@csail.mit.edu" for f in footnote.fragments))
        issn = block(page, "ISSN")
        self.assertIsNone(issn.provider_text)
        self.assertTrue(issn.lines[0].glyphs[0].path)
        next_page = self.pages["paper"][1]
        self.assertEqual(block(next_page, "Drawbacks of the Basic PAC Model").kind, "contents")
        self.assertIsNotNone(block(next_page, "Introduction").provider_text)

    def test_every_anchored_expression_retains_adjacent_prose(self):
        page = self.pages["paper"][20]
        passage = block(page, "Similarly, we could think")
        math = [f for f in passage.fragments if f.kind == "math"]
        self.assertEqual([f.text for f in math], ["x + y = y + x", "x", "y", "x", "y", "∀x, y ∈ R x + y = y + x"])
        for fragment, x, y in zip(math, (159, 291, 323, 151, 183, 173), (696, 696, 696, 682, 682, 668)):
            self.assertAlmostEqual(fragment.box[0], x, delta=2)
            self.assertAlmostEqual(fragment.baseline, y, delta=1)
            self.assertEqual(passage.provider_text.count(fragment.token), 1)
        for text in ("statement of the form", "(for specific", "and", "values), immediately outputs true, without",
                     "even examining", "However, the child", "statements, such as",
                     "she still lacks the explicit knowledge", "that addition is commutative."):
            self.assertIn(text, passage.provider_text)
        self.assertIsNone(block(page, "composite?").provider_text)

    def test_bibliography_transition(self):
        page = self.pages["paper"][50]
        self.assertIsNotNone(block(page, "I am grateful").provider_text)
        self.assertEqual(block(page, "References").provider_text, "References")
        self.assertEqual(block(page, "Shor, I’ll do it").reason, "bibliography")
        self.assertEqual(block(self.pages["paper"][57], "Classifying the computational").reason, "bibliography")


class SyntheticLayoutTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "layout.pdf"

    def test_shifted_table_preserves_identifiers_and_byte_offsets(self):
        for x, y, width, font, size in ((40, 390, 118, "Helvetica", 10), (107, 520, 149, "Times-Roman", 13)):
            with self.subTest(font=font, width=width):
                canvas = Canvas(str(self.path), pagesize=(535, 650))
                canvas.line(x + width, y - 70, x + width, y + 15)
                for i in reversed(range(3)):
                    canvas.line(x - 5, y - i * 22 - 8, x + width + 210, y - i * 22 - 8)
                    literal = f"manual{i}.pdf"
                    offset = (width + 8 - canvas.stringWidth(literal, font, size)) * -1000 / size
                    canvas.setFont(font, size)
                    font_id = canvas._doc.getInternalFontName(font)
                    canvas._code.append(
                        f"BT {font_id} {size} Tf 1 0 0 1 {x} {y-i*22} Tm [({literal}) {offset} (Open the manual)] TJ ET"
                    )
                canvas.save()
                page, = parse_pdf(self.path)
                left = block(page, "manual0.pdf")
                right = block(page, "Open the manual")
                self.assertEqual(left.reason, "literal")
                self.assertEqual(right.provider_text, "Open the manual")
                self.assertAlmostEqual(right.region[0], x + width, delta=1)
                self.assertEqual(left.lines[0].glyphs[0].operation, right.lines[0].glyphs[0].operation)
                self.assertEqual(right.lines[0].glyphs[0].operand, 2)
                self.assertEqual(left.lines[0].glyphs[0].encoded, b"m")

    def test_nested_shared_forms_are_isolated(self):
        canvas = Canvas(str(self.path), pagesize=(400, 400))
        canvas.beginForm("inner", 0, 0, 120, 45)
        canvas.drawString(4, 12, "Shared content")
        canvas.endForm()
        canvas.beginForm("outer", 0, 0, 160, 65)
        canvas.translate(20, 10)
        canvas.doForm("inner")
        canvas.endForm()
        for x, y in ((18, 320), (160, 180)):
            canvas.saveState()
            canvas.translate(x, y)
            canvas.scale(1.15, 1.15)
            canvas.doForm("outer")
            canvas.restoreState()
        canvas.save()
        page, = parse_pdf(self.path)
        first, second = [b.lines[0].glyphs[0] for b in page.blocks]
        self.assertEqual(len(first.path), 2)
        self.assertNotEqual(first.path, second.path)
        self.assertEqual(first.path[-1].object_id, second.path[-1].object_id)
        self.assertAlmostEqual(first.matrix[4], 18 + 24 * 1.15)
        writer = PdfWriter(clone_from=self.path)
        isolated = isolate_form(writer, writer.pages[0], first.path)
        before = isolated.get_data()
        self.assertIn(b"Shared content", before)
        isolated.set_data(before.replace(b"Shared content", b"First instance"))
        with self.assertRaises(PdfExtractionError):
            isolate_form(writer, writer.pages[0], first.path)
        buffer = io.BytesIO()
        writer.write(buffer)
        output = PdfReader(buffer).pages[0].extract_text()
        self.assertEqual(output.count("First instance"), 1)
        self.assertEqual(output.count("Shared content"), 1)

    def test_column_order_style_and_regular_font_math(self):
        canvas = Canvas(str(self.path), pagesize=(600, 500))
        canvas.setFont("Helvetica-Bold", 17)
        canvas.drawString(35, 449, "A heading spanning both of the text columns")
        for x, name in ((325, "Right"), (35, "Left")):
            canvas.setFont("Helvetica", 11)
            for i, prose in enumerate((
                f"{name} column opens with a long sentence",
                "that continues on an aligned second row",
                "and ends with another line of plain prose.",
            )):
                canvas.drawString(x, 400 - i * 14, prose)
        canvas.setFont("Helvetica", 11)
        text = canvas.beginText(40, 290)
        text.textOut("Consider x = y and ")
        text.setFont("Helvetica-BoldOblique", 11)
        text.textOut("keep this emphasis.")
        canvas.drawText(text)
        canvas.save()
        page, = parse_pdf(self.path)
        left, right = block(page, "Left column"), block(page, "Right column")
        self.assertLess(left.entry_index, right.entry_index)
        self.assertEqual(len(left.lines), 3)
        self.assertEqual(len(right.lines), 3)
        self.assertLessEqual(left.region[2], right.region[0])
        math = block(page, "Consider")
        self.assertEqual([f.text for f in math.fragments], ["x = y"])
        self.assertTrue(any(g.bold and g.italic for g in math.lines[0].glyphs))

    def test_clipping_rotation_and_correspondence_fail_closed(self):
        canvas = Canvas(str(self.path), pagesize=(400, 400))
        canvas.drawString(20, 330, "Independent prose")
        canvas.saveState()
        canvas.translate(215, 260)
        canvas.rotate(20)
        canvas.drawString(0, 0, "Rotated prose")
        canvas.restoreState()
        text = canvas.beginText(20, 190)
        text.setTextRenderMode(4)
        text.textOut("Clipping prose")
        canvas.drawText(text)
        canvas.save()
        page, = parse_pdf(self.path)
        self.assertEqual(block(page, "Rotated prose").reason, "rotation")
        self.assertEqual(block(page, "Clipping prose").reason, "clipping_text")
        for change in (b"Tj", b"Tf"):
            def divergent_stream(*args, **kwargs):
                stream = ContentStream(*args, **kwargs)
                for operands, operator in stream.operations:
                    if operator == change:
                        operands[0] = ByteStringObject(b"different") if change == b"Tj" else NameObject("/Different")
                        break
                return stream

            with patch("pdf.parser.ContentStream", side_effect=divergent_stream):
                divergent, = parse_pdf(self.path)
            self.assertEqual(block(divergent, "Independent prose").reason, "correspondence")
            self.assertTrue(any(d.reason == "correspondence" for d in divergent.diagnostics))


if __name__ == "__main__":
    unittest.main()
