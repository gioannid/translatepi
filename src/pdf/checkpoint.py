"""SQLite checkpoints and a process-wide lease for each output path."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import quote

SCHEMA_VERSION = 1
LAYOUT_VERSION = 2


class PdfCheckpointError(ValueError):
    """The PDF checkpoint is incompatible, inconsistent, or stale."""


class PdfOutputBusyError(PermissionError):
    """Another process owns this PDF output."""


def _aliases(first, second):
    return first.resolve() == second.resolve() or (
        first.exists() and second.exists() and first.samefile(second)
    )


@dataclass(frozen=True, slots=True)
class Paths:
    source: Path
    output: Path
    checkpoint: Path
    lease: Path

    @classmethod
    def create(cls, source, output=None):
        source = Path(source)
        if output is None:
            output = source.with_name(f"{source.stem}.translated.pdf")
        source, output = source.resolve(strict=True), Path(output).resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        checkpoint = output.with_name(output.name + ".translatepi.sqlite")
        paths = cls(source, output, checkpoint, checkpoint.with_name(checkpoint.name + ".lock"))
        paths.check_aliases()
        return paths

    def check_aliases(self):
        if self.output.resolve() != self.output or self.source.resolve() != self.source:
            raise PdfCheckpointError("A PDF path was redirected during the session")
        if self.checkpoint.is_symlink() or self.lease.is_symlink():
            raise PdfCheckpointError("The PDF checkpoint or its lock is a symbolic link")
        candidates = (self.source, self.output, self.checkpoint, self.lease)
        for i, first in enumerate(candidates):
            if any(_aliases(first, second) for second in candidates[i + 1:]):
                raise PdfCheckpointError("The source, output and checkpoint paths must be distinct files")


def fingerprint(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@contextmanager
def output_lease(paths: Paths):
    paths.check_aliases()
    paths.output.parent.mkdir(parents=True, exist_ok=True)
    # Keep the lock file at a stable path so all processes lock the same file.
    # The operating system releases the lock when a process exits.
    with paths.lease.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            def lock():
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

            def unlock():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def lock():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def unlock():
                fcntl.flock(handle, fcntl.LOCK_UN)
        try:
            lock()
        except OSError as error:
            raise PdfOutputBusyError(f"PDF output is already in use: {paths.output}") from error
        try:
            paths.check_aliases()
            yield
        finally:
            unlock()


@dataclass(frozen=True, slots=True)
class Entry:
    index: int
    block_id: str
    page: int
    source: str
    english: str
    greek: str
    status: int
    reason: str
    geometry: str


class Checkpoint:
    def __init__(self, path, source_hash, source_language, target_language):
        self.path = path
        self.signature = json.dumps({
            "schema": SCHEMA_VERSION, "layout": LAYOUT_VERSION, "source_sha256": source_hash,
            "source_language": source_language, "target_language": target_language,
        }, sort_keys=True)

    def _revision(self, db):
        header = db.execute("SELECT signature, revision FROM metadata WHERE id = 1").fetchone()
        if header is None or header[0] != self.signature:
            raise PdfCheckpointError("PDF checkpoint source, layout version or language pair differs")
        return header[1]

    def read(self):
        if not self.path.exists() or self.path.stat().st_size == 0:
            return None, {}
        # Escaping the leading slashes also keeps UNC paths out of the URI authority.
        uri = "file:" + quote(self.path.as_posix(), safe=":") + "?mode=ro"
        try:
            with closing(sqlite3.connect(uri, uri=True)) as db:
                db.execute("BEGIN")
                revision = self._revision(db)
                entries = {row[0]: Entry(*row) for row in db.execute(
                    "SELECT idx, block_id, page, source, english, greek, status, reason, geometry FROM entries ORDER BY idx"
                )}
                return revision, entries
        except sqlite3.Error as error:
            raise PdfCheckpointError(f"Cannot read PDF checkpoint: {error}") from error

    def store(self, revision, original, changed):
        try:
            with closing(sqlite3.connect(self.path, timeout=0)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if revision is None:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table'").fetchone() is not None:
                        raise PdfCheckpointError("PDF checkpoint changed after loading. Reload before writing.")
                    db.execute("CREATE TABLE metadata (id INTEGER PRIMARY KEY, signature TEXT NOT NULL, revision INTEGER NOT NULL)")
                    db.execute("CREATE TABLE entries (idx INTEGER PRIMARY KEY, block_id TEXT NOT NULL UNIQUE, "
                               "page INTEGER NOT NULL, source TEXT NOT NULL, english TEXT NOT NULL, greek TEXT NOT NULL, "
                               "status INTEGER NOT NULL, reason TEXT NOT NULL, geometry TEXT NOT NULL)")
                    db.execute("INSERT INTO metadata VALUES (1, ?, 0)", (self.signature,))
                    db.executemany("INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                        (row.index, row.block_id, row.page, row.source, row.english, row.greek, row.status,
                         row.reason, row.geometry) for row in original.values()
                    ))
                    revision = 0
                elif self._revision(db) != revision:
                    raise PdfCheckpointError("PDF checkpoint changed after loading. Reload before writing.")
                if changed:
                    db.executemany("UPDATE entries SET greek = ?, status = ?, reason = ? WHERE idx = ?", (
                        (row.greek, row.status, row.reason, row.index) for row in changed.values()
                    ))
                    revision += 1
                    db.execute("UPDATE metadata SET revision = ? WHERE id = 1", (revision,))
                return revision
        except sqlite3.Error as error:
            raise PdfCheckpointError(f"Cannot update PDF checkpoint: {error}") from error
