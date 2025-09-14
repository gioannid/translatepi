import unittest
from pathlib import Path
import tempfile
import os
import sys
import logging
import asyncio
import shutil
import threading
from typing import Any
# project dependencies
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..\\..'))
print(f"Project folder detected by {__file__}: {project_root}")
sys.path.insert(0, os.path.join(project_root, 'src'))
cli = __import__("translate-cli")
import translators
import translation_content

LOGGER:Any = None
LOGGER_LOCK = threading.Lock()

class TestPersistence(unittest.TestCase):

    def setUp(self):
        with LOGGER_LOCK:
            global LOGGER
            if not LOGGER:
                LOGGER = logging.getLogger("test_translators")
                cli.setup_logging(LOGGER, logging.DEBUG, "../../server/test/test_translators_persistence.log")

    async def run_translation(self, input_file_no_ext, ext, output_file=None, scope=None, persistent=False):
        input_file = input_file_no_ext + ext
        with tempfile.TemporaryDirectory() as temp_dir:
            if output_file:
                input_file_path = Path(input_file)
                output_file_path = output_file if persistent else shutil.copy(output_file, temp_dir)
            else:
                output_file_path = None
                input_file_path = Path(input_file) if persistent else Path(shutil.copy(input_file, temp_dir))
                original_file = input_file_no_ext + translation_content.FileBasedContent.original_content_suffix(ext)
                if os.path.isfile(original_file):
                    if not persistent:
                        original_file = Path(shutil.copy(original_file, temp_dir))
                    LOGGER.info(f"Continuing translation from original file '{original_file}'")

            ContentHandler, signature = cli.get_content_handler(input_file_path)
            LOGGER.info(f"Loading content from '{input_file_path}'...")
            content_instance = ContentHandler(
                str(input_file_path), 
                signature,
                read_only=False,
                restart=persistent 
            )
            content_instance.read(str(input_file_path), output_file=str(output_file_path) if output_file_path else None, scope=scope)
            # Instantiate the UpperCaseTranslator
            translator_instance = translators.UppercaseTranslator(
                source_language=None,
                target_language="en",
                content=content_instance
            )
            LOGGER.info("Starting translation...")
            try:
                await translator_instance.start(log_file=None) # No specific log file for this test
                LOGGER.info("Translation completed.")
            except Exception as e:
                LOGGER.error(f"Translation failed: {e}", exc_info=True)
                assert False, f"Translation failed: {e}"
            finally:
                translator_instance.close()

            output_file_path = Path(content_instance.output_file)
            assert Path(content_instance.input_file).exists(), f"Input file '{content_instance.input_file}' was not created."
            assert output_file_path.exists(), f"Output file '{content_instance.output_file}' was not created."
            LOGGER.info(f"Output file '{content_instance.output_file}' was used.")
            verify = ContentHandler(
                content_instance.input_file, 
                signature,
                read_only=True
            )
            verify.read(content_instance.input_file, output_file=content_instance.output_file)
            r = range(scope[0], scope[1] + 1) if scope else verify.index
            for i in r:
                LOGGER.debug(f"{i}: {verify.original(i)} => {verify.translation(i)}")
                if verify.is_not_translatable(verify.content.loc[i]):
                    LOGGER.debug("  -- not translatable")
                else:
                    self.assertEqual(verify.convert_to_curly_quotes(verify.original(i).lower()), 
                                     verify.convert_to_curly_quotes(verify.translation(i).lower()))

    def test_01_html_original_file_updated(self):
        LOGGER.info("**** test_01_html_original_file_updated ****")
        asyncio.run(self.run_translation("../../server/test/page_0", ".html", scope=[0, 100]))

    def test_02_subtitles_original_file_updated(self):
        LOGGER.info("**** test_02_subtitles_original_file_updated ****")
        asyncio.run(self.run_translation("../../server/test/subtitles.en", ".srt", scope=[1, 100]))

    def test_03_epub_original_file_updated(self):
        LOGGER.info("**** test_03_epub_original_file_updated ****")
        asyncio.run(self.run_translation("../../server/test/ebook_simulated_0", ".epub", scope=[0, 100]))

    def test_04_html_original_file_updated_continuation(self):
        LOGGER.info("**** test_04_html_original_file_updated_continuation ****")
        asyncio.run(self.run_translation("../../server/test/page", ".html", scope=[101, 200]))

    def test_05_subtitles_original_file_updated_continuation(self):
        LOGGER.info("**** test_05_subtitles_original_file_updated_continuation ****")
        asyncio.run(self.run_translation("../../server/test/subtitles", ".srt", scope=[101, 195]))

    def test_06_epub_original_file_updated_continuation(self):
        LOGGER.info("***** test_06_epub_original_file_updated_continuation ****")
        asyncio.run(self.run_translation("../../server/test/ebook_simulated", ".epub", scope=[1001, 1100]))

    def test_07_html_new_file(self):
        LOGGER.info("**** test_07_html_new_file ****")
        asyncio.run(self.run_translation("../../server/test/page_0", ".html", output_file="../../server/test/page_new.html", scope=[0, 100]
                                         , persistent=True
                                         ))

    def test_08_html_new_file_continuation(self):
        LOGGER.info("**** test_08_html_new_file_continuation ****")
        asyncio.run(self.run_translation("../../server/test/page_0", ".html", output_file="../../server/test/page_new.html", scope=[101, 200]))

