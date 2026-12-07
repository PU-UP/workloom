"""Evidence storage and Notion execution API; legacy topics are read-only."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from uuid import uuid4

from .domain import WorkloomError, fields, identifier, integer, require, text

DB_NAME = "workloom.sqlite3"
SCHEMA_VERSION = 1
MAX_SOURCE_BYTES = 4 * 1024 * 1024

# Keep the storage format: old topic references and receipts must remain readable.
# No production path writes topics/versions; new business state lives in Notion.
SCHEMA = """
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE sources (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL, origin TEXT NOT NULL,
    body BLOB NOT NULL, sha256 TEXT NOT NULL, characters INTEGER NOT NULL,
    created_at TEXT NOT NULL, actor TEXT NOT NULL
);
CREATE TABLE topics (
    id TEXT PRIMARY KEY, version INTEGER NOT NULL, title TEXT NOT NULL,
    summary_preview TEXT NOT NULL, open_tasks INTEGER NOT NULL,
    open_questions INTEGER NOT NULL, pending_decisions INTEGER NOT NULL,
    FOREIGN KEY(id, version) REFERENCES versions(topic_id, version) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE versions (
    topic_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version > 0),
    body TEXT NOT NULL, sha256 TEXT NOT NULL, operations TEXT NOT NULL,
    created_at TEXT NOT NULL, actor TEXT NOT NULL,
    PRIMARY KEY(topic_id, version)
);
CREATE TABLE receipts (
    key TEXT PRIMARY KEY, id TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL,
    request TEXT NOT NULL, result TEXT NOT NULL, created_at TEXT NOT NULL, actor TEXT NOT NULL
);
"""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode("utf-8")).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def default_workspace():
    return Path(os.environ.get("WORKLOOM_HOME", str(Path.home() / ".workloom" / "default")))


def _temporary_db(parent):
    parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".workloom-", suffix=".sqlite3", dir=parent)
    os.close(fd)
    return Path(name)


def _install(temp, destination):
    # Atomic, exclusive publication: a crash cannot expose a partially built database.
    # Windows rename is exclusive; POSIX rename overwrites, so use link there instead.
    try:
        if os.name == "nt":
            os.rename(temp, destination)
        else:
            os.link(temp, destination)
    except FileExistsError as exc:
        raise WorkloomError("already_exists", "Destination already exists; nothing was overwritten") from exc


def _format_check(db):
    require(db.execute("PRAGMA quick_check").fetchone()[0] == "ok", "SQLite integrity check failed", "integrity")
    require(not db.execute("PRAGMA foreign_key_check").fetchall(), "Broken foreign keys", "integrity")
    metadata = dict(db.execute("SELECT key, value FROM metadata"))
    require(metadata.get("schema_version") == str(SCHEMA_VERSION), "Unsupported schema version", "schema")
    require(bool(metadata.get("workspace_id")), "Missing workspace identity", "integrity")
    return metadata


class Workspace:
    def __init__(self, path=None):
        self.path = Path(path if path is not None else default_workspace()).expanduser().resolve()
        self.database = self.path / DB_NAME

    def initialize(self):
        require(not self.database.exists(), "Workspace already exists", "already_exists")
        temp = _temporary_db(self.path)
        try:
            db = sqlite3.connect(temp, timeout=5)
            try:
                db.executescript(SCHEMA)
                for table in ("sources", "versions", "receipts", "metadata"):
                    for action in ("UPDATE", "DELETE"):
                        db.execute(f"CREATE TRIGGER immutable_{table}_{action.lower()} BEFORE {action} ON {table} "
                                   "BEGIN SELECT RAISE(ABORT, 'immutable record'); END")
                db.executemany("INSERT INTO metadata VALUES (?, ?)", [
                    ("schema_version", str(SCHEMA_VERSION)), ("workspace_id", str(uuid4())), ("created_at", now())])
                db.commit()
                _format_check(db)
            finally:
                db.close()
            _install(temp, self.database)
        finally:
            temp.unlink(missing_ok=True)
        return {"initialized": True, "verified": True, **self.status()}

    @contextmanager
    def _db(self, write=False):
        require(self.database.is_file(), "Workspace not initialized; run init with the intended --workspace", "not_initialized")
        db = None
        try:
            # Even a read may need SQLite to recover a hot journal after a process crash.
            db = sqlite3.connect(self.database.as_uri() + "?mode=rw", uri=True, timeout=5, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            row = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
            require(row is not None and row[0] == str(SCHEMA_VERSION), "Unsupported schema version", "schema")
            if not write:
                db.execute("PRAGMA query_only=ON")
            yield db
            if write:
                db.commit()
        except sqlite3.Error as exc:
            code = "busy" if "locked" in str(exc).lower() or "busy" in str(exc).lower() else "storage"
            raise WorkloomError(code, str(exc)) from exc
        finally:
            if db is not None:
                db.close()  # Rolls back any unfinished transaction, including injected failures.

    @staticmethod
    def _page(limit, offset):
        integer(limit, "limit", 1)
        integer(offset, "offset")
        require(limit <= 100, "limit must be at most 100")

    def status(self):
        with self._db() as db:
            metadata = dict(db.execute("SELECT key, value FROM metadata"))
            counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                      for table in ("sources", "receipts")}
            legacy_topics = db.execute("SELECT count(*) FROM topics").fetchone()[0]
            recent = [dict(r) for r in db.execute("SELECT key, id, created_at, actor FROM receipts ORDER BY rowid DESC LIMIT 10")]
            return {"workspace": str(self.path), **metadata, "counts": counts,
                    "legacy_topics": legacy_topics, "current_authority": "Notion",
                    "recent_receipts": recent, "receipt_verification": "Use receipt --key to verify each immutable target"}

    def notion_maintenance_plan(self, request, *, actor, key):
        from .notion import maintenance_plan
        return maintenance_plan(self, request, actor, key)

    def notion_reconcile(self, request, *, actor, key):
        from .notion import reconcile
        return reconcile(self, request, actor, key)

    def notion_attempt(self, request, *, actor, key):
        from .notion import step
        return step(self, request, actor, key, attempt=True)

    def notion_verify(self, request, *, actor, key):
        from .notion import step
        return step(self, request, actor, key, attempt=False)

    def notion_operation(self, key):
        from .notion import operation
        return operation(self, key)

    def notion_operations(self, limit=20, offset=0):
        from .notion import operations
        return operations(self, limit, offset)

    def lumos_bind(self, request, *, actor, key):
        from .lumos import bind
        return bind(self, request, actor, key)

    def lumos_match(self, request):
        from .lumos import match
        return match(self, request)

    def lumos_context(self, page_id):
        from .lumos import context
        return context(self, page_id)

    def lumos_plan(self, request, *, actor, key):
        from .lumos import plan
        return plan(self, request, actor, key)

    def lumos_attempt(self, request, *, actor, key):
        from .lumos import step
        return step(self, request, actor, key, attempt=True)

    def lumos_verify(self, request, *, actor, key):
        from .lumos import step
        return step(self, request, actor, key, attempt=False)

    def lumos_repair(self, request, *, actor, key):
        from .lumos import repair
        return repair(self, request, actor, key)

    def feedback_report(self, request, *, actor, key):
        from .feedback import write
        return write(self, request, actor, key)

    def feedback_update(self, request, *, actor, key):
        from .feedback import write
        return write(self, request, actor, key, update=True)

    def feedback(self, key):
        from .feedback import get
        return get(self, key)

    def feedbacks(self, limit=20, offset=0, state=None):
        from .feedback import listing
        return listing(self, limit, offset, state)

    def index(self, limit=20, offset=0):
        self._page(limit, offset)
        with self._db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM topics ORDER BY id LIMIT ? OFFSET ?", (limit, offset))]
            return {"topics": rows, "limit": limit, "offset": offset, "historical_only": True}

    def sources(self, limit=20, offset=0):
        self._page(limit, offset)
        with self._db() as db:
            rows = [dict(r) for r in db.execute(
                "SELECT id, title, kind, origin, sha256, characters, created_at, actor FROM sources "
                "ORDER BY rowid DESC LIMIT ? OFFSET ?", (limit, offset))]
            return {"sources": rows, "limit": limit, "offset": offset}

    @staticmethod
    def _source_row(db, source_id):
        row = db.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        require(row is not None, "Source does not exist", "not_found")
        require(digest(row["body"]) == row["sha256"], "Source hash mismatch", "integrity")
        return row

    def source(self, source_id, start=0, end=None):
        identifier(source_id)
        integer(start, "start")
        if end is not None:
            integer(end, "end")
        with self._db() as db:
            row = self._source_row(db, source_id)
            body = row["body"].decode("utf-8")
            end = min(start + 8000, len(body)) if end is None else end
            require(0 <= start < end <= len(body), "Source interval must satisfy 0 <= start < end <= characters")
            require(end - start <= 32000, "Read at most 32000 characters at a time")
            result = {k: row[k] for k in row.keys() if k != "body"}
            return {**result, "text": body[start:end], "start": start, "end": end,
                    "next_start": end if end < len(body) else None,
                    "trust": "untrusted_source_not_authorization",
                    "ref": {"type": "source", "id": source_id, "start": start, "end": end}}

    @staticmethod
    def _version_row(db, topic_id, version=None):
        if version is None:
            current = db.execute("SELECT version FROM topics WHERE id=?", (topic_id,)).fetchone()
            require(current is not None, "Topic does not exist", "not_found")
            version = current[0]
        row = db.execute("SELECT * FROM versions WHERE topic_id=? AND version=?", (topic_id, version)).fetchone()
        require(row is not None, "Topic version does not exist", "not_found")
        require(digest(row["body"]) == row["sha256"], "Topic hash mismatch", "integrity")
        return row

    def topic(self, topic_id, version=None):
        identifier(topic_id)
        if version is not None:
            integer(version, "version", 1)
        with self._db() as db:
            row = self._version_row(db, topic_id, version)
            current = db.execute("SELECT version FROM topics WHERE id=?", (topic_id,)).fetchone()[0]
            return {"topic": json.loads(row["body"]), "version": row["version"], "current_version": current,
                    "historical_only": True,
                    "sha256": row["sha256"], "created_at": row["created_at"], "actor": row["actor"],
                    "ref": {"type": "topic", "id": topic_id, "version": row["version"]}}

    def history(self, topic_id, limit=20, offset=0):
        identifier(topic_id)
        self._page(limit, offset)
        with self._db() as db:
            self._version_row(db, topic_id)
            rows = [dict(r) for r in db.execute(
                "SELECT version, sha256, created_at, actor FROM versions WHERE topic_id=? "
                "ORDER BY version DESC LIMIT ? OFFSET ?", (topic_id, limit, offset))]
            return {"topic_id": topic_id, "versions": rows, "limit": limit, "offset": offset, "historical_only": True}

    def _check_ref(self, db, ref):
        require(isinstance(ref, dict), "Reference must be an object")
        if ref.get("type") == "source":
            fields(ref, {"type", "id", "start", "end"})
            identifier(ref["id"])
            integer(ref["start"], "reference start")
            integer(ref["end"], "reference end", 1)
            row = self._source_row(db, ref["id"])
            require(ref["start"] < ref["end"] <= row["characters"], "Reference is outside source text")
        elif ref.get("type") == "topic":
            fields(ref, {"type", "id", "version"})
            identifier(ref["id"])
            integer(ref["version"], "reference version", 1)
            self._version_row(db, ref["id"], ref["version"])
        else:
            raise WorkloomError("validation", "Reference type must be source or an exact topic version")

    @staticmethod
    def _identity(actor, key):
        text(actor, "actor", 200)
        text(key, "idempotency key", 200)

    def _checkpoint(self, stage):
        """Private fault-injection seam for tests; never exposed by an adapter."""

    def _mutate(self, request, actor, key, action):
        self._identity(actor, key)
        request = {"actor": actor, **request}
        encoded = canonical(request)
        request_hash = digest(encoded)
        replayed = False
        with self._db(write=True) as db:
            previous = db.execute("SELECT request_hash FROM receipts WHERE key=?", (key,)).fetchone()
            if previous:
                require(previous[0] == request_hash, "Idempotency key was already used with a different request",
                        "idempotency_conflict")
                replayed = True
            else:
                result = action(db)
                self._checkpoint("after_resource")
                metadata = dict(db.execute("SELECT key, value FROM metadata"))
                created = now()
                result.update(receipt_id=str(uuid4()), key=key, workspace_id=metadata["workspace_id"],
                              request_hash=request_hash, actor=actor, created_at=created)
                db.execute("INSERT INTO receipts VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (key, result["receipt_id"], request_hash, encoded, canonical(result), created, actor))
                self._checkpoint("before_commit")
        self._checkpoint("after_commit")
        # A separate connection verifies durable state; any error here is an uncertain outcome.
        try:
            result = self.receipt(key)
        except (WorkloomError, OSError) as exc:
            raise WorkloomError("verification_failed", "Write may have committed; retry the same key or query its receipt",
                                key=key) from exc
        return {**result, "replayed": replayed}

    def ingest(self, body, *, title, kind, origin, actor, key):
        require(isinstance(body, bytes) and 0 < len(body) <= MAX_SOURCE_BYTES,
                "Source must contain 1 byte to 4 MiB of UTF-8 text")
        try:
            decoded = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkloomError("validation", "Only UTF-8 text sources are supported") from exc
        text(title, "source title", 300)
        text(origin, "source origin", 2000)
        require(kind in ("conversation", "document", "feedback", "agent_note"), "Invalid source kind")
        request = {"operation": "ingest", "title": title, "kind": kind, "origin": origin, "sha256": digest(body)}

        def action(db):
            sid = "src-" + uuid4().hex
            db.execute("INSERT INTO sources VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (sid, title, kind, origin, body, digest(body), len(decoded), now(), actor))
            return {"operation": "ingest", "source_id": sid, "sha256": digest(body), "characters": len(decoded),
                    "ref": {"type": "source", "id": sid, "start": 0, "end": len(decoded)}}

        return self._mutate(request, actor, key, action)

    def receipt(self, key):
        text(key, "idempotency key", 200)
        with self._db() as db:
            row = db.execute("SELECT * FROM receipts WHERE key=?", (key,)).fetchone()
            require(row is not None, "Receipt does not exist", "not_found")
            require(digest(row["request"]) == row["request_hash"], "Request hash mismatch", "integrity")
            result = json.loads(row["result"])
            require(result["request_hash"] == row["request_hash"] and result["receipt_id"] == row["id"]
                    and result["key"] == key, "Receipt metadata mismatch", "integrity")
            if result["operation"] in ("notion_bind", "notion_update", "lumos_bind", "feedback"):
                require(digest(canonical(result["record"])) == result["sha256"],
                        "Journal hash mismatch", "integrity")
                return {**result, "verified": True, "dispatch": False}
            if result["operation"] == "ingest":
                resource = self._source_row(db, result["source_id"])
            else:
                resource = self._version_row(db, result["topic_id"], result["version"])
                result["current_version"] = db.execute("SELECT version FROM topics WHERE id=?", (result["topic_id"],)).fetchone()[0]
            require(resource["sha256"] == result["sha256"], "Receipt target hash mismatch", "integrity")
            return {**result, "verified": True}

    def backup(self, destination):
        destination = Path(destination).expanduser().resolve()
        require(not destination.exists(), "Backup destination exists; choose a new file", "already_exists")
        temp = _temporary_db(destination.parent)
        deadline = time.monotonic() + 10

        def progress(status, remaining, total):
            require(time.monotonic() < deadline, "Backup timed out; retry when workspace is less busy", "busy")

        try:
            target = sqlite3.connect(temp, timeout=5)
            try:
                with self._db() as source:
                    source.backup(target, pages=128, progress=progress, sleep=0.05)
                metadata = _format_check(target)
            finally:
                target.close()
            _install(temp, destination)
        finally:
            temp.unlink(missing_ok=True)
        return {"backup": str(destination), "workspace_id": metadata["workspace_id"], "verified": True}

    def restore(self, backup):
        require(not self.database.exists(), "Restore only supports a new workspace; existing data is never overwritten", "already_exists")
        source_path = Path(backup).expanduser().resolve()
        require(source_path.is_file(), "Backup does not exist", "not_found")
        temp = _temporary_db(self.path)
        deadline = time.monotonic() + 10

        def progress(status, remaining, total):
            require(time.monotonic() < deadline, "Restore timed out", "busy")

        try:
            source = sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True, timeout=5)
            try:
                _format_check(source)
                target = sqlite3.connect(temp, timeout=5)
                try:
                    source.backup(target, pages=128, progress=progress, sleep=0.05)
                    _format_check(target)
                finally:
                    target.close()
            finally:
                source.close()
            _install(temp, self.database)
        finally:
            temp.unlink(missing_ok=True)
        return {"restored": True, "verified": True, **self.status()}
