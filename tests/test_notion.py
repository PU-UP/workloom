import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

from workloom.domain import WorkloomError
from workloom.notion import _record
from workloom.service import Workspace
from workloom.session import session_context


class NotionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws = Workspace(Path(self.temp.name) / "space")
        self.ws.initialize()
        self.actor = "agent:lumos:test"
        self.ds, self.page, self.block = (str(uuid4()) for _ in range(3))
        self.value = {"page_id": self.page, "data_source_id": self.ds, "concern_on": "2026-12-04",
                      "completed": False, "progress": {"block_id": self.block, "text": "Waiting for results"}}
        self.user = self.ws.ingest(b"Review next Friday; record initial results.", title="user", kind="conversation",
            origin="fictional isolated fixture", actor="human:test", key="user")["ref"]

    def snapshot(self, value=None):
        return self.ws.ingest(json.dumps(self.value if value is None else value).encode(), title="snapshot",
            kind="document", origin="fictional host-normalized snapshot; no remote connection",
            actor=self.actor, key=str(uuid4()))["ref"]

    def seed_legacy_plan(self, changes=None):
        # Simulate receipts written before the Task-only planning commands were retired.
        binding = {"data_source_id": self.ds, "concern_property": "关心日期", "completed_property": "完成"}
        self.ws._mutate({"operation": "notion_bind", "binding": binding}, self.actor, "bind",
                        lambda db: _record("notion_bind", binding))
        changes = changes or {"concern_on": "2026-12-11"}
        request = {"baseline_ref": self.snapshot(), "changes": changes, "refs": [self.user]}
        before = {name: self.value[name] for name in changes}
        after = changes.copy()
        if "progress" in changes:
            after["progress"] = {"block_id": self.block, "text": changes["progress"]}
        record = {"operation_key": "plan", "version": 1, "state": "planned", "page_id": self.page,
                  "data_source_id": self.ds, "baseline_ref": request["baseline_ref"], "refs": request["refs"],
                  "before": before, "after": after, "observation_ref": None}
        return self.ws._mutate({"operation": "notion_plan", "request": request}, self.actor, "plan",
                               lambda db: _record("notion_update", record))

    def step(self, attempt=True, version=1, value=None, key=None):
        request = {"operation_key": "plan", "expected_version": version, "observation_ref": self.snapshot(value)}
        return getattr(self.ws, "notion_attempt" if attempt else "notion_verify")(
            request, actor=self.actor, key=key or str(uuid4()))

    def assert_code(self, code, call):
        with self.assertRaises(WorkloomError) as error:
            call()
        self.assertEqual(error.exception.code, code)

    def test_legacy_update_readback_and_restart(self):
        result = self.seed_legacy_plan({"concern_on": "2026-12-11", "progress": "Initial results; continue next week"})
        self.assertTrue(result["verified"])
        self.assertFalse(result["remote_verified"])
        attempted = self.step()
        self.assertTrue(attempted["dispatch"])
        self.assertEqual(attempted["patch"]["progress"]["block_id"], self.block)
        actual = {**self.value, **result["record"]["after"]}
        verified = self.step(False, 2, actual)
        self.assertTrue(verified["remote_verified"])
        reopened = Workspace(self.ws.path)
        self.assertEqual(reopened.notion_operation("plan")["record"]["state"], "verified")
        self.assertFalse(reopened.notion_operation("plan")["dispatch"])
        self.assertEqual(reopened.notion_operations()["operations"][0]["version"], 3)
        self.assertFalse(reopened.receipt("plan")["remote_verified"])

    def test_human_changes_conflict_without_dispatch(self):
        self.seed_legacy_plan()
        actual = {**self.value, "concern_on": "2026-12-20"}
        result = self.step(value=actual)
        self.assertEqual(result["record"]["state"], "conflict")
        self.assertFalse(result["dispatch"])

    def test_unrelated_edits_preserved(self):
        self.seed_legacy_plan()
        actual = {**self.value, "completed": True, "progress": {"block_id": self.block, "text": "Human text"}}
        result = self.step(value=actual)
        self.assertTrue(result["dispatch"])
        self.assertEqual(result["patch"]["properties"], {"关心日期": "2026-12-11"})
        self.assertIsNone(result["patch"]["progress"])

    def test_replayed_attempt_never_dispatches(self):
        self.seed_legacy_plan()
        request = {"operation_key": "plan", "expected_version": 1, "observation_ref": self.snapshot()}
        first = self.ws.notion_attempt(request, actor=self.actor, key="attempt")
        replay = self.ws.notion_attempt(request, actor=self.actor, key="attempt")
        self.assertTrue(first["dispatch"])
        self.assertFalse(replay["dispatch"])
        self.assertNotIn("patch", replay)
        self.assertTrue(replay["replayed"])
        self.assert_code("version_conflict", lambda: self.step(version=1))

    def test_unknown_readback_can_recover_without_resending(self):
        self.seed_legacy_plan()
        self.step()
        unknown = self.step(False, 2)
        self.assertEqual(unknown["record"]["state"], "unknown")
        self.assertFalse(unknown["remote_verified"])
        self.assert_code("conflict", lambda: self.step(True, 3))
        recovered = self.step(False, 3, {**self.value, "concern_on": "2026-12-11"})
        self.assertTrue(recovered["remote_verified"])

    def test_fresh_capture_and_correct_target_required(self):
        result = self.seed_legacy_plan()
        req = {"operation_key": "plan", "expected_version": 1,
               "observation_ref": result["record"]["baseline_ref"]}
        self.assert_code("validation", lambda: self.ws.notion_attempt(req, actor=self.actor, key="old"))
        self.assert_code("forbidden", lambda: self.step(value={**self.value, "page_id": str(uuid4())}))
        self.assert_code("forbidden", lambda: self.step(value={**self.value, "data_source_id": str(uuid4())}))

    def test_pending_legacy_plan_excludes_maintenance_until_verified(self):
        self.seed_legacy_plan()
        before = {"page_id": self.page, "kind": "page", "values": {"layout": "old"}}
        request = {"baseline_ref": self.snapshot(before), "changes": {"layout": "new"},
                   "refs": [self.user], "reason": "Explicit maintenance fixture"}
        def plan():
            return self.ws.notion_maintenance_plan(request, actor=self.actor, key="maintenance")

        self.assert_code("conflict", plan)
        self.assertTrue(self.step()["dispatch"])
        self.assertEqual(self.step(False, 2)["record"]["state"], "unknown")
        self.assert_code("conflict", plan)
        self.assertTrue(self.step(False, 3, {**self.value, "concern_on": "2026-12-11"})["remote_verified"])
        self.assertEqual(plan()["record"]["state"], "planned")
        self.assertTrue(plan()["replayed"])
        request["changes"] = {"layout": "different"}
        self.assert_code("idempotency_conflict", plan)

    def test_manual_completion_does_not_invent_completion_date(self):
        self.seed_legacy_plan({"completed": True})
        result = self.step(value={**self.value, "completed": True})
        self.assertFalse(result["dispatch"])
        self.assertTrue(result["remote_verified"])
        self.assertNotIn("completed_on", result["record"]["after"])

    def test_progress_block_edit_conflicts(self):
        self.seed_legacy_plan({"progress": "agent update"})
        actual = {**self.value, "progress": {"block_id": self.block, "text": "human edit"}}
        self.assertEqual(self.step(value=actual)["record"]["state"], "conflict")

    def test_backup_preserves_journal(self):
        self.seed_legacy_plan()
        backup = Path(self.temp.name) / "backup.sqlite3"
        self.ws.backup(backup)
        restored = Workspace(Path(self.temp.name) / "restored")
        restored.restore(backup)
        original = self.ws.notion_operation("plan")
        self.assertEqual(restored.notion_operation("plan"), original)
        self.assertEqual(restored.receipt("bind"), self.ws.receipt("bind"))
        self.assertEqual(restored.source(original["record"]["baseline_ref"]["id"]),
                         self.ws.source(original["record"]["baseline_ref"]["id"]))
        self.ws = restored
        self.assertTrue(self.step()["dispatch"])
        self.assertTrue(self.step(False, 2, {**self.value, "concern_on": "2026-12-11"})["remote_verified"])

    def test_cli_session_and_journal(self):
        root = Path(__file__).resolve().parents[1]
        for args in (["session", "--role", "ops", "--objective", "工作线规则"],
                     ["--workspace", str(self.ws.path), "notion-operations"]):
            result = subprocess.run([sys.executable, "-m", "workloom", *args], cwd=root,
                                    timeout=15, capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["ok"])
        self.assertEqual(session_context("lumos", "  项目\n进展 ")["title"], "Lumos · 项目 进展")
        self.assertFalse(session_context("ops", "开发")["renamed"])

    def test_retired_entry_points_are_unavailable(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("notion-bind", "notion-plan"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(self.ws, name.replace("-", "_")))
                result = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(self.ws.path), name],
                                        cwd=root, timeout=15, capture_output=True, encoding="utf-8")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(json.loads(result.stderr)["error"]["code"], "usage")

    def test_concurrent_attempt_only_one_dispatches(self):
        from concurrent.futures import ThreadPoolExecutor
        self.seed_legacy_plan()
        refs = [self.snapshot(), self.snapshot()]
        def run(i):
            try:
                return self.ws.notion_attempt({"operation_key": "plan", "expected_version": 1,
                    "observation_ref": refs[i]}, actor=self.actor, key=f"attempt-{i}")["dispatch"]
            except WorkloomError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, range(2)))
        self.assertCountEqual(results, [True, "version_conflict"])

    def test_lost_attempt_response_is_not_dispatched_again(self):
        self.seed_legacy_plan()
        request = {"operation_key": "plan", "expected_version": 1, "observation_ref": self.snapshot()}
        class Interrupted(Workspace):
            def _checkpoint(self, stage):
                if stage == "after_commit":
                    raise OSError("simulated response loss")
        with self.assertRaises(OSError):
            Interrupted(self.ws.path).notion_attempt(request, actor=self.actor, key="lost")
        replay = self.ws.notion_attempt(request, actor=self.actor, key="lost")
        self.assertFalse(replay["dispatch"])
        self.assertEqual(self.ws.notion_operation("plan")["record"]["state"], "attempted")

    def test_failed_attempt_commit_rolls_back_event(self):
        self.seed_legacy_plan()
        request = {"operation_key": "plan", "expected_version": 1, "observation_ref": self.snapshot()}
        class Interrupted(Workspace):
            def _checkpoint(self, stage):
                if stage == "before_commit":
                    raise OSError("simulated transaction failure")
        with self.assertRaises(OSError):
            Interrupted(self.ws.path).notion_attempt(request, actor=self.actor, key="failed")
        self.assertEqual(self.ws.notion_operation("plan")["record"]["state"], "planned")
        self.assert_code("not_found", lambda: self.ws.receipt("failed"))
        self.assertTrue(self.ws.notion_attempt(request, actor=self.actor, key="failed")["dispatch"])

    def test_maintenance_readback_and_no_repeat_dispatch(self):
        before = {"page_id": self.page, "kind": "schema", "values": {"category": None}}
        request = {"baseline_ref": self.snapshot(before), "changes": {"category": {"type": "select"}},
                   "refs": [self.user], "reason": "Explicitly authorized fixture migration"}
        self.ws.notion_maintenance_plan(request, actor=self.actor, key="plan")
        attempt = {"operation_key": "plan", "expected_version": 1, "observation_ref": self.snapshot(before)}
        self.assertTrue(self.ws.notion_attempt(attempt, actor=self.actor, key="attempt")["dispatch"])
        self.assertFalse(self.ws.notion_attempt(attempt, actor=self.actor, key="attempt")["dispatch"])
        after = {**before, "values": request["changes"]}
        result = self.step(False, 2, after)
        self.assertTrue(result["remote_verified"])
        self.assertTrue(Workspace(self.ws.path).notion_operation("plan")["remote_verified"])

    def test_maintenance_requires_user_evidence_and_matching_scope(self):
        before = {"page_id": self.page, "kind": "template", "values": {"body": "old"}}
        request = {"baseline_ref": self.snapshot(before), "changes": {"body": "new"},
                   "refs": [self.snapshot()], "reason": "fixture"}
        self.assert_code("validation", lambda: self.ws.notion_maintenance_plan(request, actor=self.actor, key="plan"))
        request["refs"] = [self.user]
        self.ws.notion_maintenance_plan(request, actor=self.actor, key="plan")
        self.assert_code("forbidden", lambda: self.step(value={**before, "kind": "page"}))
        self.assert_code("validation", lambda: self.step(value={**before, "values": {}}))
        self.assertEqual(self.step(value={**before, "values": {"body": "human change"}})["record"]["state"], "conflict")

    def test_partial_maintenance_reconciliation_only_allows_new_plan(self):
        before = {"page_id": self.page, "kind": "template", "values": {"body": "old", "default": "personal"}}
        req = {"baseline_ref": self.snapshot(before), "changes": {"body": "new", "default": None},
               "refs": [self.user], "reason": "fixture"}
        self.ws.notion_maintenance_plan(req, actor=self.actor, key="plan")
        self.step(value=before)
        partial = {**before, "values": {"body": "old", "default": None}}
        self.step(False, 2, partial)
        request = {"operation_key": "plan", "expected_version": 3, "observation_ref": self.snapshot(partial),
                   "refs": [self.snapshot({"error": "body request rejected before execution"})],
                   "reason": "Default changed; body request explicitly rejected, no pending remote request"}
        result = self.ws.notion_reconcile(request, actor=self.actor, key="reconcile")
        self.assertFalse(result["dispatch"])
        self.assertFalse(result["remote_verified"])
        self.assertEqual(result["record"]["state"], "reconciled")
        self.assert_code("conflict", lambda: self.step(False, 4, partial))
        req.update(baseline_ref=self.snapshot(partial), changes={"body": "new"})
        self.assertEqual(self.ws.notion_maintenance_plan(req, actor=self.actor, key="remaining")["record"]["before"], {"body": "old"})
