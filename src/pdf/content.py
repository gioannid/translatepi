"""A PDF translation job using the existing indexed translator API."""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from decimal import Decimal
import json
from pathlib import Path
import re
import threading

import pandas as pd

import translation_content as base
from translation_content import Content, FileBasedContent

from .checkpoint import Checkpoint, Entry, Paths, PdfCheckpointError, PdfOutputBusyError, fingerprint, output_lease
from .model import PdfBlock
from .parser import parse_pdf
from .protected import InvalidPdfTranslation, prepare, validate
from .renderer import RenderReport, render_pdf


@dataclass(frozen=True, slots=True)
class PdfJobReport:
    outcome: str
    output: Path
    translated: int
    total: int
    failures: tuple[tuple[int, str, str], ...]
    render: RenderReport | None = None

    @property
    def partial(self):
        return self.translated < self.total or (self.render is not None and self.render.painted < self.total)


class PdfContent(FileBasedContent[PdfBlock]):
    PART_INCREMENT = Decimal("0.000001")
    PART_LAST = 1 - PART_INCREMENT
    translation_instructions = (
        "Copy every [[TP-…]] placeholder exactly once in the same entry or entry part. "
        "Keep paired emphasis placeholders around the corresponding translated words."
    )

    def __init__(
        self, content: str | Path, signature=None, read_only=False, restart=False, *,
        source_language="English", target_language="Greek", dry_run=False,
    ):
        if signature is not None:
            raise ValueError("PDF jobs do not use a signature row")
        self.source_language = self._language(source_language)
        self.target_language = self._language(target_language)
        self.dry_run = dry_run
        self.report: PdfJobReport | None = None
        self._job_lock = threading.RLock()
        self._job_lease = None
        self._interrupted = None
        self._expected_parts = {}
        self._received_parts = {}
        self._failures = {}
        super().__init__(str(content), None, read_only or dry_run, restart)

    @staticmethod
    def _language(language):
        name = (language or "English").strip().casefold()
        return {"en": "english", "el": "greek", "ell": "greek"}.get(name, name)

    @property
    def checkpoint_path(self):
        _ = self.content
        return self._paths.checkpoint

    @FileBasedContent.content.setter
    def content(self, frame):
        current = self.content
        with self._job_lock, self._translateLock:
            if self._job_lease is not None:
                raise PdfOutputBusyError("Cannot edit a running PDF translation")
            if (not frame.index.equals(current.index) or list(frame.columns) != list(current.columns)
                    or not frame[self.columnOriginal].equals(current[self.columnOriginal])):
                raise ValueError("PDF edits must preserve the indexed source rows")
            self._content = frame.copy()

    @property
    def _writable(self):
        return not self.read_only and not base.DEBUG_READ_ONLY

    def read_file(self, file, original):
        if not original or file is None:
            return []
        return [block for page in parse_pdf(file) for block in page.blocks if block.entry_index is not None]

    def create_dataframe(self, englishContent, greekContent):
        if greekContent:
            raise ValueError("PDF translations are loaded from the SQLite checkpoint")
        return self._frame({entry.index: entry for entry in map(self._entry, englishContent)})

    @staticmethod
    def _entry(block):
        return Entry(
            block.entry_index, block.id, block.lines[0].glyphs[0].page, block.source_text,
            prepare(block).text, "", Content.ENTRY_NEW, "",
            json.dumps([block.box, block.region, block.kind], separators=(",", ":")),
        )

    def _frame(self, entries):
        frame = pd.DataFrame(
            [(row.english, row.greek) for row in entries.values()],
            index=pd.Index(entries.keys(), dtype="int64"),
            columns=[self.PD_COLUMN_ENGLISH_TEXT, self.PD_COLUMN_GREEK_TEXT],
            dtype=object,
        )
        return frame

    def _read(self, input_file, output_file, scope):
        if self._content_initialized:
            return False
        self._paths = Paths.create(input_file, output_file)
        self.input_file, self.output_file = str(self._paths.source), str(self._paths.output)
        self._source_hash = fingerprint(self._paths.source)
        self._checkpoint = Checkpoint(self._paths.checkpoint, self._source_hash,
                                      self.source_language, self.target_language)
        self._revision, self._entries = self._checkpoint.read()
        if self._revision is None:
            for page in parse_pdf(self._paths.source):
                for block in page.blocks:
                    if block.entry_index is not None:
                        self._entries[block.entry_index] = self._entry(block)
            self._check_source()
        for row in self._entries.values():
            if row.status not in {self.ENTRY_NEW, self.ENTRY_TRANSLATED, self.ENTRY_SKIPPED}:
                raise PdfCheckpointError(f"Invalid PDF checkpoint status at entry {row.index}")
            if row.status == self.ENTRY_TRANSLATED:
                try:
                    validate(row.greek, row.english)
                except InvalidPdfTranslation as error:
                    raise PdfCheckpointError(f"Invalid PDF checkpoint translation at entry {row.index}") from error
        self._scope = scope
        start, end = scope if scope is not None else (None, None)
        scoped = {i: row for i, row in self._entries.items()
                  if (start in (None, -1) or i >= start) and (end in (None, -1) or i <= end)}
        if base.DEBUG_CONTENT_CAP:
            lo = base.DEBUG_CONTENT_CAP_OFFSET
            hi = lo + base.DEBUG_CONTENT_CAP
            scoped = {i: row for i, row in scoped.items() if lo <= i <= hi}
        self._restart_pending = {i: replace(row, greek="", status=self.ENTRY_NEW, reason="")
                                 for i, row in scoped.items()} if self._restart else {}
        active = self._restart_pending if self._restart else scoped
        frame = self._frame(active)
        Content.__init__(self, frame, self.PD_COLUMN_ENGLISH_TEXT, self.PD_COLUMN_GREEK_TEXT)
        if active:
            self.translate["status"] = pd.Series({i: row.status for i, row in active.items()}, dtype="int64")
            self.average_length_per_entry = max(1, sum(len(row.english) for row in active.values()) // len(active))
            self.default_batch_size = base.DEBUG_OVERRIDE_BATCH_SIZE or max(
                min(self.hint_maximum_translation_length() // self.average_length_per_entry, 35), 1
            )
            self.default_repeat = base.DEBUG_OVERRIDE_REPEAT or self.default_batch_size // 10
        self._failures = {i: row.reason for i, row in active.items() if row.reason}
        self._content_initialized = True
        return True

    def open_batch(self, user, count_recurrent, batch_size=None, max_length=None, repeat=None):
        # A context repetition must never consume the last available batch slot.
        return super().open_batch(user, count_recurrent, batch_size, max_length, repeat=0)

    def split_entry(self, index, text, max_length):
        # Use the shared sentence splitter, then wrap oversized sentences at whitespace.
        parts = []
        for sentence in self.split_into_sentences(text, max_length):
            if len(sentence) <= max_length:
                parts.append(sentence)
                continue
            current = []
            length = 0
            for word in re.findall(r"\S+", sentence):
                if current and length + 1 + len(word) > max_length:
                    parts.append(" ".join(current))
                    current, length = [], 0
                current.append(word)
                length += len(word) + bool(length)
            if current:
                parts.append(" ".join(current))
        if len(parts) * self.PART_INCREMENT >= self.PART_LAST:
            raise ValueError(f"PDF entry {index} exceeds the maximum number of translation parts")
        with self._translateLock:
            self._expected_parts[int(index)] = parts
            self._received_parts.pop(int(index), None)
        return parts

    def enter_translation(self, index, text, force=False):
        with self._translateLock:
            entry = int(index)
            if entry not in self.translate.index:
                raise ConnectionAbortedError(entry, f"Unknown PDF translation entry {index}")
            status = int(self.translate.at[entry, "status"])
            if not status & self.ENTRY_TRANSLATING:
                return None
            original = self.original(entry)
            try:
                expected = self._expected_parts.get(entry, [original])
                if len(expected) > 1 or index != entry:
                    if len(expected) < 2 or not isinstance(index, Decimal):
                        raise InvalidPdfTranslation("The PDF translation is missing a part index")
                    decimal = index - entry
                    part = len(expected) - 1 if decimal == self.PART_LAST else int(decimal / self.PART_INCREMENT) - 1
                    if not 0 <= part < len(expected) or (
                        decimal != self.PART_LAST and (part == len(expected) - 1 or decimal != (part + 1) * self.PART_INCREMENT)
                    ):
                        raise InvalidPdfTranslation("Unexpected PDF translation part")
                    validate(text, expected[part], part=True)
                    received = self._received_parts.setdefault(entry, {})
                    if part in received:
                        raise InvalidPdfTranslation("Duplicate PDF translation part")
                    received[part] = text.strip()
                    if len(received) != len(expected):
                        return None
                    text = " ".join(received[i] for i in range(len(expected)))
                    self._received_parts.pop(entry)
                text = text.strip()
                validate(text, original)
                if self._enter_translation(entry, text, force, status | self.ENTRY_TRANSLATED):
                    self._failures.pop(entry, None)
                    return text
                return None
            except (InvalidPdfTranslation, ConnectionAbortedError) as error:
                self._received_parts.pop(entry, None)
                self._failures[entry] = str(error)
                raise ConnectionAbortedError(entry, str(error)) from error

    def offensive_content(self, index):
        if index not in self._failures:
            return super().offensive_content(index)
        with self._translateLock:
            if index in self.translate.index:
                self.translate.at[index, "status"] = self._offensive_entry_status(index)

    def _check_source(self):
        self._paths.check_aliases()
        if fingerprint(self._paths.source) != self._source_hash:
            raise PdfCheckpointError("The PDF source changed after it was loaded")

    @contextmanager
    def _write_session(self):
        if self._job_lease is not None:
            yield
        else:
            with output_lease(self._paths):
                self._check_source()
                yield

    def _commit(self, changed):
        if self._writable:
            self._revision = self._checkpoint.store(self._revision, self._entries, changed)
        self._entries.update(changed)

    def _begin_checkpoint(self):
        if self._revision is None or self._restart_pending:
            self._commit(self._restart_pending)
            self._restart_pending.clear()
        elif self._writable:
            # Check for a newer job before calling a provider, even if this session has no pending rows.
            self._commit({})

    def onStartTranslation(self, source_language, target_language, interrupted=None):
        _ = self.content
        if (self._language(source_language), self._language(target_language)) != (self.source_language, self.target_language):
            raise PdfCheckpointError("The translator's language pair differs from the PDF job")
        with self._job_lock:
            if self._job_lease is not None:
                raise PdfOutputBusyError("This PDF translation is already running")
            lease = output_lease(self._paths) if self._writable else nullcontext()
            lease.__enter__()
            try:
                self._check_source()
                self._begin_checkpoint()
            except BaseException:
                lease.__exit__(None, None, None)
                raise
            self._job_lease = lease
            self._interrupted = interrupted
            self.report = None

    def _changes(self, indices, *, manual=False):
        changes = {}
        statuses = {}
        for index in indices:
            row = self._entries[index]
            translated = self.content.at[index, self.columnTranslated]
            state = int(self.translate.at[index, "status"])
            reason = self._failures.get(index, "")
            if manual and isinstance(translated, str) and translated != row.greek:
                translated = translated.strip()
                if translated:
                    validate(translated, row.english)
                state = self.ENTRY_TRANSLATED if translated else self.ENTRY_NEW
                reason = ""
                statuses[index] = translated, state
            if state & self.ENTRY_TRANSLATED:
                validate(translated, row.english)
                changed = replace(row, greek=translated, status=self.ENTRY_TRANSLATED, reason="")
            elif state & self.ENTRY_SKIPPED:
                changed = replace(row, greek="", status=self.ENTRY_SKIPPED,
                                  reason=reason or "The translator exhausted retries for this block")
            else:
                changed = replace(row, greek="", status=self.ENTRY_NEW, reason=reason)
            if row != changed:
                changes[index] = changed
        return changes, statuses

    def onPersist(self, index):
        _ = self.content
        if not self._writable:
            return
        with self._job_lock, self._write_session():
            if index is None and self._job_lease is not None:
                raise PdfOutputBusyError("Cannot bulk-edit a running PDF translation")
            if self._job_lease is None:
                self._begin_checkpoint()
            changes, statuses = self._changes(self.index if index is None else [int(index)], manual=index is None)
            if changes:
                self._commit(changes)
            for i, (text, status) in statuses.items():
                self.content.at[i, self.columnTranslated] = text
                self.translate.at[i, "status"] = status
                self._failures.pop(i, None)
            if index is None:
                self._publish("rebuild")

    def _publish(self, outcome):
        updates = {i: (row.block_id, row.english, row.greek) for i, row in self._entries.items()
                   if row.status == self.ENTRY_TRANSLATED}
        try:
            self._check_source()
            rendered = render_pdf(
                self._paths.source, self._paths.output, updates,
                validate_source=self._check_source, check_interrupt=self._check_interrupted,
            )
        except InterruptedError:
            self._report("cancelled")
            raise
        except BaseException:
            self._report("failure")
            raise
        return self._report(outcome, rendered)

    def _check_interrupted(self):
        if self._interrupted is not None and self._interrupted():
            raise InterruptedError("Requested PDF render interrupt")

    def _report(self, outcome, render=None):
        failures = tuple((i, row.block_id, row.reason) for i, row in self._entries.items() if row.reason)
        self.report = PdfJobReport(
            outcome, self._paths.output, sum(row.status == self.ENTRY_TRANSLATED for row in self._entries.values()),
            len(self._entries), failures, render,
        )
        return self.report

    def onTranslationResult(self, outcome):
        with self._job_lock:
            if self._job_lease is None:
                return
            try:
                changes, _ = self._changes(self.index)
                if changes:
                    self._commit(changes)
                complete = all(self._entries[i].status == self.ENTRY_TRANSLATED for i in self.index)
                if outcome == "success":
                    outcome = ("scoped_success" if self._scope is not None else "success") if complete else "failure"
                if self._writable and outcome in {"success", "scoped_success"}:
                    self._publish(outcome)
                else:
                    self._report(outcome)
            finally:
                self._job_lease.__exit__(None, None, None)
                self._job_lease = None
                self._interrupted = None
                self._received_parts.clear()
                self._expected_parts.clear()

    def onFinalizeTranslation(self):
        # An outcome-free finalizer cannot authorize publication.
        self.onTranslationResult("failure")

    def rebuild(self):
        """Publish the saved rows without asking a translator for more text."""
        _ = self.content
        if not self._writable:
            raise PermissionError("This PDF content is read-only")
        with self._job_lock, self._write_session():
            if self._job_lease is not None:
                raise PdfOutputBusyError("Cannot rebuild a running PDF translation")
            self._begin_checkpoint()
            return self._publish("rebuild")
