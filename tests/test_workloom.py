from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from uuid import uuid4

from workloom.domain import WorkloomError
from workloom.service import Workspace, canonical, digest

ROOT = Path(__file__).resolve().parents[1]


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="workloom-test-")
        self.addCleanup(self.temp.cleanup)
        self.scratch = Path(self.temp.name)
        self.path = self.scratch / "workspace"
        self.ws = Workspace(self.path)
        self.ws.initialize()
        self.raw = "\ufeff会议原文\r\n保留 Unicode 🧵 与换行。\n".encode("utf-8")
        self.source = self.ingest("source-1", body=self.raw)

    def ingest(self, key, *, body=b"captured text", workspace=None, actor="human:test"):
        return (workspace or self.ws).ingest(body, title="Evidence", kind="conversation",
            origin="isolated test fixture", actor=actor, key=key)

    def legacy_records(self):
        # Synthetic rows in the old wire/storage format. Production has no v1 writer.
        actor = "agent:lumos:test"
        created_at = "2026-12-01T00:00:00.000000+00:00"
        workspace_id = self.ws.status()["workspace_id"]
        first_ref = {"type": "topic", "id": "launch", "version": 1}
        with closing(sqlite3.connect(self.ws.database)) as db:
            for version, summary, refs in (
                (1, "初版", [self.source["ref"]]),
                (2, "历史更新", [first_ref]),
            ):
                key = f"legacy-{version}"
                operations = [{"op": "set_summary", "text": summary, "refs": refs}]
                snapshot = canonical({"id": "launch", "title": "旧主题",
                    "summary": {"text": summary, "refs": refs}, "claims": {}, "tasks": {}, "questions": {}})
                change = {"topic_id": "launch", "expected_version": version - 1, "operations": operations}
                if version == 1:
                    change["title"] = "旧主题"
                request = canonical({"actor": actor, "operation": "commit", "change": change})
                request_hash = digest(request)
                receipt_id = str(uuid4())
                ref = {**first_ref, "version": version}
                result = {"operation": "commit", "topic_id": "launch", "version": version, "ref": ref,
                    "sha256": digest(snapshot), "receipt_id": receipt_id, "key": key,
                    "workspace_id": workspace_id, "request_hash": request_hash,
                    "actor": actor, "created_at": created_at}
                db.execute("INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?)",
                           ("launch", version, snapshot, result["sha256"], canonical(operations), created_at, actor))
                db.execute("INSERT INTO receipts VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (key, receipt_id, request_hash, request, canonical(result), created_at, actor))
            db.execute("INSERT INTO topics VALUES (?, ?, ?, ?, ?, ?, ?)",
                       ("launch", 2, "旧主题", "历史更新", 0, 0, 0))
            db.commit()
        return first_ref

    def assert_code(self, code, call):
        with self.assertRaises(WorkloomError) as result:
            call()
        self.assertEqual(result.exception.code, code)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(self.path), *args],
                              cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15)

    def test_init_is_exclusive_and_status_does_not_create(self):
        self.assert_code("already_exists", self.ws.initialize)
        other = Workspace(self.scratch / "missing")
        self.assert_code("not_initialized", other.status)
        self.assertFalse(other.path.exists())

    def test_persistence_readback_and_exact_bytes(self):
        reopened = Workspace(self.path)
        receipt = reopened.receipt("source-1")
        source = reopened.source(receipt["source_id"])
        self.assertTrue(receipt["verified"])
        self.assertEqual(receipt["receipt_id"], self.source["receipt_id"])
        self.assertEqual(receipt["sha256"], source["sha256"])
        self.assertEqual(source["sha256"], digest(self.raw))
        self.assertEqual(source["text"].encode("utf-8"), self.raw)

    def test_unicode_source_ranges_and_paging(self):
        source_id = self.source["source_id"]
        source = self.ws.source(source_id, 1, 5)
        self.assertEqual(source["text"], "会议原文")
        self.assertEqual(source["next_start"], 5)
        emoji = self.raw.decode("utf-8").index("🧵")
        self.assertEqual(self.ws.source(source_id, emoji, emoji + 1)["text"], "🧵")
        self.assert_code("validation", lambda: self.ws.source(source_id, 10, 99999))
        self.assert_code("validation", lambda: self.ws.sources(101))
        self.assertNotIn("text", self.ws.sources()["sources"][0])

    def test_ingest_idempotency_includes_payload_and_actor(self):
        same = self.ingest("source-1", body=self.raw)
        self.assertTrue(same["replayed"])
        self.assertEqual(same["receipt_id"], self.source["receipt_id"])
        self.assertEqual(self.ws.status()["counts"]["sources"], 1)
        self.assert_code("idempotency_conflict", lambda: self.ingest("source-1"))
        self.assert_code("idempotency_conflict", lambda: self.ingest("source-1", body=self.raw, actor="human:other"))

    def test_invalid_ingest_fails_without_receipt(self):
        for body in (b"", b"\xff"):
            with self.subTest(body=body):
                self.assert_code("validation", lambda: self.ingest("invalid", body=body))
        self.assert_code("not_found", lambda: self.ws.receipt("invalid"))
        self.assertEqual(self.ws.status()["counts"]["sources"], 1)

    def test_concurrent_same_key_creates_one_source(self):
        barrier = threading.Barrier(2, timeout=10)

        def writer():
            barrier.wait()
            return self.ingest("same", workspace=Workspace(self.path))

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(writer) for _ in range(2)]
            results = [future.result(timeout=15) for future in futures]
        self.assertEqual(results[0]["receipt_id"], results[1]["receipt_id"])
        self.assertEqual(sorted(result["replayed"] for result in results), [False, True])
        self.assertEqual(self.ws.status()["counts"]["sources"], 2)

    def test_failed_transaction_rolls_back_source_and_receipt(self):
        for stage in ("after_resource", "before_commit"):
            with self.subTest(stage=stage):
                def fail(actual):
                    if actual == stage:
                        raise RuntimeError("injected failure")

                self.ws._checkpoint = fail
                with self.assertRaises(RuntimeError):
                    self.ingest("new")
                self.assertEqual(self.ws.status()["counts"]["sources"], 1)
                self.assert_code("not_found", lambda: self.ws.receipt("new"))
        self.assertTrue(self.ingest("new", workspace=Workspace(self.path))["verified"])

    def test_process_death_before_and_after_commit(self):
        script = """
import os, sys
from workloom.service import Workspace
workspace = Workspace(sys.argv[1])
stage = sys.argv[2]
def crash(actual):
    if actual == stage:
        os._exit(71)
workspace._checkpoint = crash
workspace.ingest(b'captured text', title='Evidence', kind='conversation',
    origin='isolated test fixture', actor='human:test', key=stage)
"""
        for stage, count in (("before_commit", 1), ("after_commit", 3)):
            with self.subTest(stage=stage):
                process = subprocess.run([sys.executable, "-c", script, str(self.path), stage],
                                         cwd=ROOT, capture_output=True, timeout=15)
                self.assertEqual(process.returncode, 71, process.stderr)
                reopened = Workspace(self.path)
                self.assertEqual(reopened.status()["counts"]["sources"], count)
                if stage == "before_commit":
                    self.assert_code("not_found", lambda: reopened.receipt(stage))
                else:
                    self.assertTrue(reopened.receipt(stage)["verified"])
                retry = self.ingest(stage, workspace=reopened)
                self.assertEqual(retry["replayed"], stage == "after_commit")
                self.assertTrue(retry["verified"])
        self.assertEqual(self.ws.status()["counts"], {"sources": 3, "receipts": 3})

    def test_concurrent_initialization_never_overwrites(self):
        path = self.scratch / "concurrent-init"
        barrier = threading.Barrier(2, timeout=10)

        def initialize():
            barrier.wait()
            try:
                return Workspace(path).initialize()
            except WorkloomError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(initialize) for _ in range(2)]
            results = [future.result(timeout=15) for future in futures]
        self.assertEqual(sum(isinstance(result, dict) for result in results), 1)
        self.assertIn("already_exists", results)
        winner = next(result for result in results if isinstance(result, dict))
        self.assertEqual(Workspace(path).status()["workspace_id"], winner["workspace_id"])

    def test_failed_readback_never_reports_success(self):
        def unavailable(key):
            raise WorkloomError("busy", "readback unavailable")

        self.ws.receipt = unavailable
        self.assert_code("verification_failed", lambda: self.ingest("new"))
        self.assertTrue(Workspace(self.path).receipt("new")["verified"])

    def test_legacy_versions_receipts_and_source_refs_remain_readable(self):
        first_ref = self.legacy_records()
        reopened = Workspace(self.path)
        self.assertEqual(reopened.status()["legacy_topics"], 1)
        index = reopened.index()
        history = reopened.history("launch")
        self.assertTrue(index["historical_only"])
        self.assertTrue(history["historical_only"])
        self.assertEqual(index["topics"][0]["id"], "launch")
        self.assertEqual([row["version"] for row in history["versions"]], [2, 1])
        first = reopened.topic("launch", 1)
        latest = reopened.topic("launch")
        self.assertTrue(first["historical_only"])
        self.assertEqual(first["ref"], first_ref)
        self.assertEqual(first["topic"]["summary"]["refs"], [self.source["ref"]])
        self.assertEqual(latest["topic"]["summary"]["refs"], [first_ref])
        receipt = reopened.receipt("legacy-1")
        self.assertTrue(receipt["verified"])
        self.assertEqual(receipt["sha256"], first["sha256"])
        self.assertEqual((receipt["version"], receipt["current_version"]), (1, 2))
        self.assert_code("idempotency_conflict", lambda: self.ingest("legacy-1"))

    def test_notion_evidence_still_accepts_exact_legacy_version_refs(self):
        first_ref = self.legacy_records()
        document = {"page_id": str(uuid4()), "kind": "template", "values": {"name": "before"}}
        baseline = self.ws.ingest(canonical(document).encode("utf-8"), title="Baseline",
            kind="document", origin="isolated mock readback", actor="human:test", key="baseline")
        request = {"baseline_ref": baseline["ref"], "changes": {"name": "after"}, "reason": "Fixture",
                   "refs": [self.source["ref"], first_ref]}
        for bad_ref in ({**first_ref, "version": "latest"}, {**first_ref, "version": 3},
                        {**self.source["ref"], "end": self.source["characters"] + 1}):
            with self.subTest(bad_ref=bad_ref):
                with self.assertRaises(WorkloomError):
                    self.ws.notion_maintenance_plan({**request, "refs": [self.source["ref"], bad_ref]},
                                                    actor="human:test", key="plan")
                self.assert_code("not_found", lambda: self.ws.receipt("plan"))
        record = self.ws.notion_maintenance_plan(request, actor="human:test", key="plan")["record"]
        self.assertEqual(record["refs"], request["refs"])

    def test_database_guards_immutable_rows(self):
        self.legacy_records()
        with closing(sqlite3.connect(self.ws.database)) as db:
            for statement in ("UPDATE sources SET title='changed'", "DELETE FROM versions", "DELETE FROM receipts"):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

    def test_backup_restore_and_no_overwrite(self):
        self.legacy_records()
        backup = self.scratch / "backups" / "copy.sqlite3"
        result = self.ws.backup(backup)
        self.assertTrue(result["verified"])
        self.assert_code("already_exists", lambda: self.ws.backup(backup))
        restored = Workspace(self.scratch / "restored")
        self.assertEqual(restored.restore(backup)["workspace_id"], result["workspace_id"])
        self.assertEqual(restored.source(self.source["source_id"]), self.ws.source(self.source["source_id"]))
        self.assertEqual(restored.topic("launch"), self.ws.topic("launch"))
        self.assertEqual(restored.receipt("legacy-1"), self.ws.receipt("legacy-1"))
        self.assert_code("already_exists", lambda: restored.restore(backup))

    def test_cli_reads_evidence_and_returns_json_errors(self):
        self.legacy_records()
        status = self.cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(json.loads(status.stdout)["counts"]["sources"], 1)
        old = self.cli("topic", "launch", "--version", "1")
        self.assertEqual(old.returncode, 0, old.stderr)
        self.assertEqual(json.loads(old.stdout)["version"], 1)
        bad = self.cli("topic", "missing")
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(json.loads(bad.stderr)["error"]["code"], "not_found")
        malformed = self.scratch / "malformed.json"
        malformed.write_text('{"text":"x","text":"y"}', encoding="utf-8")
        bad = self.cli("lumos-match", "--file", str(malformed))
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(json.loads(bad.stderr)["error"]["code"], "validation")

    def test_retired_v1_endpoints_cannot_write_or_resume_local_business(self):
        before = self.ws.status()["counts"]
        for command in ("validate", "commit", "resume", "capture-document", "compare-document"):
            with self.subTest(command=command):
                self.assertFalse(hasattr(self.ws, command.replace("-", "_")))
                result = self.cli(command)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(json.loads(result.stderr)["error"]["code"], "usage")
        self.assertEqual(self.ws.status()["counts"], before)


if __name__ == "__main__":
    unittest.main()
