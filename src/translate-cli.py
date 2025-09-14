import argparse
import asyncio
import logging
import sys
from pathlib import Path
import shutil
from tqdm import tqdm
from typing import Dict, Any, Type, List
from datetime import timedelta
import importlib
import os
import warnings
warnings.simplefilter(action='ignore', category=FutureWarning)
# project dependencies
import translators
import translation_content
# requirements
import srt
import pandas as pd

SRT_SIGNATURE = srt.Subtitle(0, timedelta(seconds=0), timedelta(seconds=2), "Υπότιτλοι μεταγλωττισμένοι από το TranslatePi")
HTML_SIGNATURE = translation_content.HtmlParagraph(original="Σελιδα μεταγλωττισμένη από το TranslatePi")
EBOOK_SIGNATURE = translation_content.HtmlParagraph(original="Ebook μεταγλωττισμένο από το TranslatePi")
SCRIPT_LOG_DIR = "scripts.log"
SCRIPT_LOG_FILE_INFO = "_%Y%m%d-%H%M%S.log"

TRANSLATORS_MODULE = importlib.import_module("translators")

AVAILABLE_TRANSLATORS = [(x[:-10] if x.endswith("Translator") else x) for x in translators.DEFAULT_CONFIGURATION_OPTIONS.keys()]

AVAILABLE_CONTENT_HANDLERS: Dict[str, tuple[Type[translation_content.FileBasedContent], Any]] = {
    ".srt": (translation_content.Subtitles, SRT_SIGNATURE),
    ".epub": (translation_content.Ebook, EBOOK_SIGNATURE),
    ".mobi": (translation_content.Ebook, EBOOK_SIGNATURE),
    ".html": (translation_content.HtmlPage, HTML_SIGNATURE),
    ".htm": (translation_content.HtmlPage, HTML_SIGNATURE)
}

LOGGER = logging.getLogger("translate-cli")

def get_content_handler(filename: Path) -> tuple[Type[translation_content.FileBasedContent], Any]:
    """Determine the content handler class based on the file extension."""
    suffix = filename.suffix.lower()
    handler = AVAILABLE_CONTENT_HANDLERS.get(suffix)
    if not handler:
        LOGGER.error(f"Error: Unsupported file type '{suffix}'. Supported types are: {', '.join(AVAILABLE_CONTENT_HANDLERS.keys())}")
        sys.exit(1)
    if suffix == '.mobi':
        if shutil.which('ebook-convert') is None:
            LOGGER.error("Error: To translate .mobi files, Calibre must be installed and 'ebook-convert' must be in your system's PATH.")
            sys.exit(1)
    return handler

def parse_config_args(config_list: List[str]) -> Dict[str, Any]:
    """Parse key-value configuration arguments."""
    params: Dict[str, Any] = {}
    if not config_list:
        return params
    for item in config_list:
        try:
            key, value = item.split('=', 1)
            key = key.strip()
            # Handle list parsing
            if value.startswith('[') and value.endswith(']'):
                try:
                    value = value[1:-1].split(',')
                    parsed_list = []
                    for element in value:
                        element = element.strip()
                        if element.isdigit():
                            parsed_list.append(int(element))
                        elif '.' in element:
                            try:
                                parsed_list.append(float(element))
                            except ValueError:
                                parsed_list.append(element)
                        else:
                            parsed_list.append(element)
                    value = parsed_list
                except:
                    LOGGER.warning(f"Could not parse list for config argument '{item}'. Treating as string.")
            else:
                # Attempt to convert to number if possible
                if value.isdigit():
                    value = int(value)
                elif '.' in value:
                    try:
                        value = float(value)
                    except ValueError:
                        pass
            params[key] = value
        except ValueError:
            LOGGER.warning(f"Ignoring invalid config argument '{item}'. Expected format is 'key=value'.")
    return params

async def monitor_progress(translator: translators.Translator, pbar: tqdm):
    """Monitors the translation progress and updates the tqdm progress bar."""
    try:
        while not translator.running or (translator.completion or {}).get('translated', 0) == 0:
            await asyncio.sleep(0.2)
        
        while translator.running:
            completion_stats = translator.completion
            if completion_stats:
                translated = completion_stats.get("translated", 0)
                skipped = completion_stats.get("skipped", 0)
                processed = translated + skipped
                if pbar.n != processed:
                    pbar.update(processed - pbar.n)
                    pbar.set_description(f"Translating (Translated: {translated}, Skipped: {skipped})")
            await asyncio.sleep(0.5)
        
        # Final update
        completion_stats = translator.completion
        if completion_stats:
             processed = completion_stats.get("translated", 0) + completion_stats.get("skipped", 0)
             pbar.update(processed - pbar.n)

    except asyncio.CancelledError:
        pass # Task was cancelled, which is expected
    finally:
        if (completion := translator.completion):
            pbar.update(completion["total"] - pbar.n)
        pbar.set_description("Finalizing")

def setup_logging(logger, log_level, log_file):
    translator_logger = logging.getLogger(translation_content.LOG_NAME)
    translator_logger.setLevel(log_level)
    logger.setLevel(log_level)
    sh = logging.StreamHandler()
    formatter = logging.Formatter('[%(name)s] %(message)s')
    sh.setFormatter(formatter)
    logger.addHandler(sh)
    translator_logger.addHandler(sh)
    if log_file:
        fh = logging.FileHandler(log_file, mode='w', encoding='utf-8')
        fh.setLevel(log_level)
        formatter = logging.Formatter('%(asctime)s|%(name)s|%(levelname)s|%(message)s')
        fh.setFormatter(formatter)
        logger.addHandler(fh)
        translator_logger.addHandler(fh)
    translation_content.initLogger(translator_logger, debug_console=log_level <= logging.DEBUG)

async def main():
    """Main function to run the CLI."""
    parser = argparse.ArgumentParser(description="A tool for translating documents using online or local translation providers.")
    parser.add_argument("input_file", type=Path, help="Path to the input file (.srt, .epub, .mobi, .html).")
    parser.add_argument("translator", choices=AVAILABLE_TRANSLATORS, help="The translation provider to use.")
    parser.add_argument("language", help="Target language.")
    parser.add_argument("-s", "--source-lang", help="Source language. If this parameter is not used, translation provider will try to autodetect it.")
    parser.add_argument("-c", "--config", action="append", help="Configuration for the translator, in 'key=value' format. Can be specified multiple times (e.g., -c model=gpt-4o -c api_key=YOUR_KEY).")
    parser.add_argument("-o", "--output-file", type=Path, help="Path to the output file. If not specified, the input file will be overwritten (with .en. suffix for original).")
    parser.add_argument('--scope', type=int, nargs=2, help="Limit the translation scope within two indices (-1 for unbounded)")
    parser.add_argument("--restart", action="store_true", help="Ignore any existing partial translation and start from scratch.")
    parser.add_argument("--log-file", type=Path, help="Path to a file for detailed logging.")
    parser.add_argument("--debug", action="store_true", help="Enable debug output to the console.")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose debug output to the console.")
    parser.add_argument("--dry-run", action="store_true", help="Dry run, do not persist any changes.")

    if len(sys.argv) < 4:
        parser.print_help()
        sys.exit(1)
    args = parser.parse_args()

    if args.dry_run:
        translation_content.DEBUG_READ_ONLY = True

    if args.translator == "StdIO":
        args.debug = True
        
    setup_logging(LOGGER,
                  5 if args.verbose else logging.DEBUG if args.debug else logging.INFO,
                  args.log_file)

    # --- Prepare files ---
    if not args.input_file.exists():
        LOGGER.error(f"Input file not found at '{args.input_file}'")
        sys.exit(1)

    # --- Initialize Content and Translator ---
    ContentHandler, signature = get_content_handler(args.input_file)
    translator_params = parse_config_args(args.config)
    
    LOGGER.info(f"Loading content from '{args.input_file}'...")
    content = ContentHandler(
        str(args.input_file), 
        signature,
        read_only=False, 
        restart=args.restart
    )

    if args.scope or args.output_file:
        content.read(str(args.input_file), output_file=str(args.output_file) if args.output_file else None, scope=args.scope)
    total_items = len(content.content)
    LOGGER.info(f"Found {total_items} items to process.")

    try:
        TranslatorClass = getattr(TRANSLATORS_MODULE, args.translator)
    except AttributeError:
        translator_class_name = args.translator + "Translator"
        try:
            TranslatorClass = getattr(TRANSLATORS_MODULE, translator_class_name)
        except AttributeError:
            LOGGER.error(f"Translator class '{args.translator}' or '{translator_class_name}' not known")
            sys.exit(1)
    translator = TranslatorClass(
        source_language=args.source_lang,
        target_language=args.language,
        content=content,
        **translator_params
    )

    # --- Run Translation with Progress Bar ---
    LOGGER.info(f"Starting translation with '{TranslatorClass.__name__}'...")
    if args.log_file:
        script_log_dir = args.log_file.parent / SCRIPT_LOG_DIR
        script_log_dir.mkdir(parents=True, exist_ok=True)
        script_log = str(script_log_dir / (args.log_file.stem + SCRIPT_LOG_FILE_INFO))
        LOGGER.info(f"Storing translation log in {args.log_file}, scripts as {script_log}")
    else:
        script_log = None
    try:
        with tqdm(total=total_items, unit="item", bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt} [{elapsed}]\n") as pbar:
            # Start the translation in a background task
            translation_task = asyncio.create_task(
                translator.start(log_file=script_log)
            )
            
            # Start the progress monitor
            monitor_task = asyncio.create_task(monitor_progress(translator, pbar))
            
            # Wait for the translation to complete
            await translation_task
            
            # Stop the monitor
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass # Expected
            
            # Finalize progress bar
            pbar.set_description("Translation complete", refresh=False)

        completion_stats = translator.completion
        if completion_stats:
            LOGGER.info("\n--- Translation Summary ---\n" \
                f"Total items: {completion_stats.get('total', 0)}\n" \
                f"Translated:  {completion_stats.get('translated', 0)}\n" \
                f"Skipped:     {completion_stats.get('skipped', 0)}")

    except (translators.ConnectionRejectedError, translators.CookiesRejectedError) as e:
        LOGGER.error(f"\nError: A connection error occurred, please check your API key, network connection, or service status: {e}")
        sys.exit(1)
    except Exception as e:
        LOGGER.exception("An unexpected error occurred during translation.")
        sys.exit(1)
    finally:
        translator.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        LOGGER.warning("\nTranslation interrupted by user.")
        sys.exit(1)