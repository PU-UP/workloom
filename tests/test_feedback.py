"""Feedback remains local, durable and separate from business operation state."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from workloom.domain import WorkloomError
from workloom.service import Workspace


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="workloom-feedback-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.ws = Workspace(self.base / "space")
        self.ws.initialize()
        self.actor = "agent:lumos:test"
        self.ref = self.ws.ingest(b"Synthetic readback differed from expected content.", title="Observed mismatch",
            kind="agent_note", origin="synthetic test; not a real incident", actor=self.actor, key="source")["ref"]
        self.report = {"title": "Readback mismatch", "expected": "Independent readback matches",
            "actual": "Operation remains unknown", "impact": "Cannot claim completion",
            "next_step": "Compare captured bodies; do not resend", "refs": [self.ref]}

    def fails(self, code, call):
        with self.assertRaises(WorkloomError) as caught:
            call()
        self.assertEqual(caught.exception.code, code)

    def test_report_replay_update_restart_and_history(self):
        first = self.ws.feedback_report(self.report, actor=self.actor, key="incident")
        self.assertTrue(first["verified"])
        self.assertFalse(first["dispatch"])
        self.assertFalse(first["remote_verified"])
        self.assertTrue(self.ws.feedback_report(self.report, actor=self.actor, key="incident")["replayed"])
        self.fails("idempotency_conflict", lambda: self.ws.feedback_report(
            {**self.report, "actual": "different"}, actor=self.actor, key="incident"))
        update = {"feedback_key": "incident", "expected_version": 1, "state": "resolved",
                  "note": "Synthetic regression passed; no remote operation was changed", "refs": [self.ref]}
        self.ws.feedback_update(update, actor="agent:ops:test", key="resolved")
        reopened = Workspace(self.ws.path)
        current = reopened.feedback("incident")
        self.assertEqual(current["record"]["version"], 2)
        self.assertEqual(current["record"]["report"], self.report)
        self.assertEqual(current["event_keys"], ["incident", "resolved"])
        self.assertEqual(reopened.receipt("incident")["record"]["state"], "open")
        self.assertEqual(reopened.feedback_report(self.report, actor=self.actor, key="incident")["record"]["state"], "open")
        self.assertTrue(reopened.feedback_update(update, actor="agent:ops:test", key="resolved")["replayed"])
        self.fails("version_conflict", lambda: reopened.feedback_update(update, actor=self.actor, key="stale"))
        update.update(expected_version=2, state="open", note="New evidence requires reopening")
        reopened.feedback_update(update, actor=self.actor, key="reopen")
        self.assertEqual(reopened.feedback("incident")["record"]["state"], "open")
        self.assertEqual(reopened.notion_operations()["operations"], [])

    def test_validation_and_state_pagination_use_latest_event(self):
        for report in ({**self.report, "refs": []}, {**self.report, "title": ""},
                       {**self.report, "refs": [{**self.ref, "end": 9999}]}):
            self.fails("validation", lambda: self.ws.feedback_report(report, actor=self.actor, key="bad"))
        self.fails("not_found", lambda: self.ws.feedback_report(
            {**self.report, "operation_key": "missing-operation"}, actor=self.actor, key="bad"))
        for key in ("a", "b", "c"):
            self.ws.feedback_report(self.report, actor=self.actor, key=key)
        self.ws.feedback_update({"feedback_key": "a", "expected_version": 1, "state": "deferred",
            "note": "Await captured raw response", "refs": [self.ref]}, actor=self.actor, key="defer-a")
        page = self.ws.feedbacks(limit=1, state="open")
        self.assertEqual(page["feedbacks"][0]["feedback_key"], "c")
        page = self.ws.feedbacks(limit=1, offset=page["next_offset"], state="open")
        self.assertEqual(page["feedbacks"][0]["feedback_key"], "b")
        self.assertIsNone(page["next_offset"])
        self.assertEqual(len(self.ws.feedbacks()["feedbacks"]), 3)
        self.assertEqual(self.ws.feedbacks(state="deferred")["feedbacks"][0]["feedback_key"], "a")
        self.fails("validation", lambda: self.ws.feedbacks(state="typo"))

    def test_cli_and_backup_restore(self):
        path = self.base / "report.json"
        path.write_text(json.dumps(self.report), encoding="utf-8")

        def cli(*args):
            result = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(self.ws.path), *args],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8", timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        cli("feedback-report", "--file", str(path), "--actor", self.actor, "--key", "cli-report")
        self.assertEqual(cli("feedbacks", "--state", "open")["feedbacks"][0]["feedback_key"], "cli-report")
        self.assertEqual(cli("feedback", "--key", "cli-report")["record"]["state"], "open")
        path.write_text(json.dumps({"feedback_key": "cli-report", "expected_version": 1,
            "state": "in_progress", "note": "Ops is investigating", "refs": [self.ref]}), encoding="utf-8")
        cli("feedback-update", "--file", str(path), "--actor", "agent:ops:test", "--key", "cli-update")
        self.ws.backup(self.base / "backup.sqlite3")
        restored = Workspace(self.base / "restored")
        restored.restore(self.base / "backup.sqlite3")
        self.assertEqual(restored.feedback("cli-report")["record"]["state"], "in_progress")

    def test_feedback_closure_cannot_unlock_an_unknown_business_operation(self):
        from tests.test_lumos import LumosTests
        harness = LumosTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        obs = harness.observation()
        harness.ws.lumos_plan(harness.request(obs), actor=harness.actor, key="business")
        harness.advance(obs, "business")
        harness.advance(obs, "business", attempt=False)
        before = harness.ws.notion_operation("business")["record"]
        self.assertEqual(before["state"], "unknown")
        report = {**self.report, "refs": [harness.user], "operation_key": "business"}
        harness.ws.feedback_report(report, actor=harness.actor, key="problem")
        harness.ws.feedback_update({"feedback_key": "problem", "expected_version": 1, "state": "resolved",
            "note": "Even an incorrect closure cannot bypass business verification", "refs": [harness.user]},
            actor="agent:ops:test", key="close")
        self.assertEqual(harness.ws.notion_operation("business")["record"], before)
        harness.fails(lambda: harness.advance(obs, "business"), "conflict")


if __name__ == "__main__":
    unittest.main()
