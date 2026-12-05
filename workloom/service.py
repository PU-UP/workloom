"""Validated local business API. All adapters must use Workspace, never SQL writes."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import difflib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from uuid import uuid4

from .domain import (WorkloomError, apply_operations, empty_topic, fields, identifier,
                     integer, require, text, calendar_date)
from .planning import PROFILE_FIELDS, recovery_view

DB_NAME = "workloom.sqlite3"
SCHEMA_VERSION = 1
MAX_SOURCE_BYTES = 4 * 1024 * 1024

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
                      for table in ("topics", "sources", "receipts")}
            pending = db.execute("SELECT coalesce(sum(open_tasks),0), coalesce(sum(open_questions),0), "
                                 "coalesce(sum(pending_decisions),0) FROM topics").fetchone()
            recent = [dict(r) for r in db.execute("SELECT key, id, created_at, actor FROM receipts ORDER BY rowid DESC LIMIT 10")]
            return {"workspace": str(self.path), **metadata, "counts": counts,
                    "open_tasks": pending[0], "open_questions": pending[1], "pending_decisions": pending[2],
                    "recent_receipts": recent, "receipt_verification": "Use receipt --key to verify each immutable target"}

    def notion_bind(self, request, *, actor, key):
        from .notion import bind
        return bind(self, request, actor, key)

    def notion_plan(self, request, *, actor, key):
        from .notion import plan
        return plan(self, request, actor, key)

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

    def index(self, limit=20, offset=0):
        self._page(limit, offset)
        with self._db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM topics ORDER BY id LIMIT ? OFFSET ?", (limit, offset))]
            return {"topics": rows, "limit": limit, "offset": offset}

    def sources(self, limit=20, offset=0):
        self._page(limit, offset)
        with self._db() as db:
            rows = [dict(r) for r in db.execute(
                "SELECT id, title, kind, origin, sha256, characters, created_at, actor FROM sources "
                "ORDER BY rowid DESC LIMIT ? OFFSET ?", (limit, offset))]
            return {"sources": rows, "limit": limit, "offset": offset}

    def resume(self, *, today, topic_id=None, kind=None, limit=20, offset=0, related_offset=0,
               item_offset=0, mainline_offset=0):
        """Bounded current-state recovery; dates are supplied by the caller's timezone."""
        require(today is not None, "Explicit local date is required")
        calendar_date(today)
        self._page(limit, offset)
        integer(related_offset, "related_offset")
        integer(item_offset, "item_offset")
        integer(mainline_offset, "mainline_offset")
        require(kind is None or (isinstance(kind, str) and kind in PROFILE_FIELDS), "Unknown profile kind")
        require(topic_id is None or kind is None, "Choose a topic or a kind filter")
        with self._db() as db:
            def view(row):
                require(digest(row["body"]) == row["sha256"], "Topic hash mismatch", "integrity")
                result = recovery_view(json.loads(row["body"]), row["version"], today, item_offset=item_offset)
                result["updated_at"] = row["created_at"]
                return result

            base = " FROM topics t JOIN versions v ON v.topic_id=t.id AND v.version=t.version"
            active = " WHERE json_extract(v.body, '$.profile.kind')='mainline' AND json_extract(v.body, '$.profile.status')='active'"
            mainline_total = db.execute("SELECT count(*)" + base + active).fetchone()[0]
            mainlines = [view(r) for r in db.execute("SELECT v.*" + base + active +
                " ORDER BY json_extract(v.body, '$.profile.priority'), t.id LIMIT ? OFFSET ?", (limit, mainline_offset))]
            checkpoint_row = db.execute("SELECT v.* FROM versions v WHERE EXISTS "
                "(SELECT 1 FROM json_each(v.operations) op WHERE json_extract(op.value, '$.op')='set_checkpoint') "
                "ORDER BY v.created_at DESC, v.rowid DESC LIMIT 1").fetchone()
            latest_checkpoint = None
            if checkpoint_row:
                saved = view(checkpoint_row)
                current = self._version_row(db, saved["id"])
                latest_checkpoint = {"ref": saved["ref"], "recorded_at": checkpoint_row["created_at"],
                                     "checkpoint": saved["checkpoint"], "current_version": current["version"],
                                     "changed_since_checkpoint": current["version"] != checkpoint_row["version"]}
            related = []
            if topic_id is not None:
                identifier(topic_id)
                row = self._version_row(db, topic_id)
                rows = [row] if offset == 0 else []
                total = 1
                # Links preserve the adopted version; current versions are navigation only.
                state = json.loads(row["body"])
                for link in state.get("links", {}).values():
                    target = self._version_row(db, link["target"]["id"])
                    related.append({**link, "direction": "outgoing", "current_version": target["version"],
                                    "changed_since_link": target["version"] != link["target"]["version"]})
                incoming = db.execute(
                    "SELECT t.id, t.version, j.value FROM topics t JOIN versions v ON v.topic_id=t.id AND v.version=t.version "
                    "JOIN json_each(v.body, '$.links') j WHERE json_extract(j.value, '$.target.id')=? ORDER BY t.id, j.key",
                    (topic_id,))
                for source in incoming:
                    link = json.loads(source["value"])
                    related.append({"direction": "incoming", "relation": link["relation"],
                                    "from": {"type": "topic", "id": source["id"], "version": source["version"]},
                                    "target": link["target"], "changed_since_link": link["target"]["version"] != row["version"]})
            else:
                where = " WHERE json_extract(v.body, '$.profile.kind')=?" if kind else ""
                params = (kind,) if kind else ()
                base = " FROM topics t JOIN versions v ON v.topic_id=t.id AND v.version=t.version"
                total = db.execute("SELECT count(*)" + base + where, params).fetchone()[0]
                rows = db.execute("SELECT v.*" + base + where +
                    " ORDER BY CASE WHEN json_extract(v.body, '$.profile.kind')='mainline' AND "
                    "json_extract(v.body, '$.profile.status')='active' THEN 0 ELSE 1 END, "
                    "coalesce(json_extract(v.body, '$.profile.priority'), 2147483647), t.id LIMIT ? OFFSET ?",
                    (*params, limit, offset)).fetchall()
            views = [view(row) for row in rows]
            related_page = related[related_offset:related_offset + limit]
            for link in related_page:
                ref = link["target"] if link["direction"] == "outgoing" else link["from"]
                link["context"] = view(self._version_row(db, ref["id"]))
            return {"today": today, "workspace": str(self.path), "items": views, "total": total,
                    "mainlines": {"items": mainlines, "total": mainline_total,
                                  "next_offset": mainline_offset + limit if mainline_offset + limit < mainline_total else None},
                    "latest_checkpoint": latest_checkpoint,
                    "limit": limit, "offset": offset, "next_offset": offset + limit if offset + limit < total else None,
                    "related": related_page, "related_total": len(related),
                    "related_next_offset": related_offset + limit if related_offset + limit < len(related) else None,
                    "guidance": "Read topic for full items and exact source refs; reminders are suggestions, not changed commitments"}

    @staticmethod
    def _source_row(db, source_id):
        row = db.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        require(row is not None, "Source does not exist", "not_found")
        require(digest(row["body"]) == row["sha256"], "Source hash mismatch", "integrity")
        return row

    def compare_document(self, topic_id, source_id, limit=20, offset=0):
        """Compare captured text only; this never fetches or approves external content."""
        identifier(topic_id)
        identifier(source_id)
        self._page(limit, offset)
        with self._db() as db:
            topic_row = self._version_row(db, topic_id)
            state = json.loads(topic_row["body"])
            document = state.get("document")
            require(document is not None, "Topic has no adopted document", "not_found")
            previous = self._source_row(db, document["source"]["id"])
            proposed = self._source_row(db, source_id)
            require(proposed["kind"] == "document", "Comparison requires a document source")
            old_text = previous["body"].decode("utf-8")[document["source"]["start"]:document["source"]["end"]]
            new_text = proposed["body"].decode("utf-8")
            lines = []
            total = 0
            for line in difflib.unified_diff(old_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                            fromfile="adopted", tofile="proposed"):
                if offset <= total < offset + limit:
                    lines.append({"text": line[:500], "truncated": len(line) > 500})
                total += 1
            return {"topic_ref": {"type": "topic", "id": topic_id, "version": topic_row["version"]},
                    "adopted": {"ref": document["source"], "sha256": digest(old_text)},
                    "proposed": {"ref": {"type": "source", "id": source_id, "start": 0, "end": proposed["characters"]},
                                 "sha256": proposed["sha256"], "origin": proposed["origin"]},
                    "content_changed": old_text != new_text, "lines": lines, "total_lines": total,
                    "next_offset": offset + limit if offset + limit < total else None,
                    "persisted": False, "trust": "untrusted_source_not_authorization"}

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
            return {"topic_id": topic_id, "versions": rows, "limit": limit, "offset": offset}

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

    def _prepare(self, db, request):
        fields(request, {"topic_id", "expected_version", "operations"}, {"title"})
        tid = identifier(request["topic_id"])
        integer(request["expected_version"], "expected_version")
        row = db.execute("SELECT version FROM topics WHERE id=?", (tid,)).fetchone()
        actual = row[0] if row else 0
        require(actual == request["expected_version"], "Topic changed; read it again before preparing a new request",
                "version_conflict", expected_version=request["expected_version"], actual_version=actual)
        if actual == 0:
            state = empty_topic(tid, request.get("title"))
        else:
            require("title" not in request, "title is only accepted when creating a topic")
            state = json.loads(self._version_row(db, tid, actual)["body"])
        previous_document = state.get("document")
        state = apply_operations(state, request["operations"], lambda ref: self._check_ref(db, ref))
        document = state.get("document")
        if document:
            source = self._source_row(db, document["source"]["id"])
            require(source["kind"] == "document", "Knowledge snapshots must use document sources")
            if previous_document:
                old = self._source_row(db, previous_document["source"]["id"])
                def content(row, ref):
                    return row["body"].decode("utf-8")[ref["start"]:ref["end"]]
                changed = (content(old, previous_document["source"]) != content(source, document["source"]) or
                           any(previous_document[k] != document[k] for k in ("provider", "locator", "coverage")))
                if changed:
                    # Final-state validation prevents operation order from hiding a refresh.
                    state["profile"]["stage"] = "review"
        for op in request["operations"]:
            if op["op"] == "ack_reminder":
                require(any(ref["type"] == "source" and self._source_row(db, ref["id"])["kind"] == "conversation"
                            for ref in op["refs"]), "Reminder acknowledgement requires a captured user response")
                candidates = recovery_view({**state, "reminder_acknowledgements": {}}, actual + 1,
                                           op["until"], item_limit=None)["reminders"]["items"]
                require(any(r["fingerprint"] == op["fingerprint"] for r in candidates),
                        "Reminder fingerprint does not match this topic's current content")
        profile = state.get("profile", {})
        if profile.get("kind") in ("mainline", "project"):
            from .planning import decision
            claim = decision(state, profile["decision_id"])
            # Structural evidence is not authentication: Lumos must still verify semantics.
            require(any(ref["type"] == "source" and self._source_row(db, ref["id"])["kind"] == "conversation"
                        for ref in claim["refs"]), "Commitment decisions require a captured user conversation reference")
        for link in state.get("links", {}).values():
            target = json.loads(self._version_row(db, link["target"]["id"], link["target"]["version"])["body"])
            if link["relation"] == "supports":
                require(target.get("profile", {}).get("kind") == "mainline", "supports must target a mainline")
        return state, actual + 1

    def validate(self, request):
        with self._db() as db:
            state, version = self._prepare(db, request)
            return {"valid": True, "persisted": False, "proposed_version": version,
                    "sha256": digest(canonical(state)), "topic": state}

    def commit(self, request, *, actor, key):
        # Freeze caller-owned objects before validation and hashing.
        request = json.loads(canonical(request))

        def action(db):
            state, version = self._prepare(db, request)
            encoded = canonical(state)
            sha = digest(encoded)
            db.execute("INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (state["id"], version, encoded, sha, canonical(request["operations"]), now(), actor))
            open_tasks = sum(t["status"] != "done" for t in state["tasks"].values())
            questions = [q for q in state["questions"].values() if q["status"] == "open"]
            db.execute("INSERT INTO topics VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                       "version=excluded.version, title=excluded.title, summary_preview=excluded.summary_preview, "
                       "open_tasks=excluded.open_tasks, open_questions=excluded.open_questions, "
                       "pending_decisions=excluded.pending_decisions",
                       (state["id"], version, state["title"], state["summary"]["text"][:240], open_tasks,
                        len(questions), sum(q["needs_user_decision"] for q in questions)))
            return {"operation": "commit", "topic_id": state["id"], "version": version, "sha256": sha,
                    "ref": {"type": "topic", "id": state["id"], "version": version}}

        return self._mutate({"operation": "commit", "change": request}, actor, key, action)

    def receipt(self, key):
        text(key, "idempotency key", 200)
        with self._db() as db:
            row = db.execute("SELECT * FROM receipts WHERE key=?", (key,)).fetchone()
            require(row is not None, "Receipt does not exist", "not_found")
            require(digest(row["request"]) == row["request_hash"], "Request hash mismatch", "integrity")
            result = json.loads(row["result"])
            require(result["request_hash"] == row["request_hash"] and result["receipt_id"] == row["id"]
                    and result["key"] == key, "Receipt metadata mismatch", "integrity")
            if result["operation"] in ("notion_bind", "notion_update", "lumos_bind"):
                require(digest(canonical(result["record"])) == result["sha256"],
                        "Notion journal hash mismatch", "integrity")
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
