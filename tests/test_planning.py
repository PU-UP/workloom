import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from workloom.domain import WorkloomError
from workloom.knowledge import capture
from workloom.service import Workspace


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws = Workspace(Path(self.temp.name) / "work")
        self.ws.initialize()
        self.refs = [self.ws.ingest("虚构用户决定：优先完成产品交付。".encode(), title="fixture", kind="conversation",
                     origin="fictional test", actor="human:test", key="source")["ref"]]

    def save(self, tid, ops, version=0):
        request = {"topic_id": tid, "expected_version": version, "operations": ops}
        if version == 0:
            request["title"] = tid
        self.ws.validate(request)
        return self.ws.commit(request, actor="agent:lumos:test", key=f"{tid}-{version}")

    def profile(self, kind, **extra):
        defaults = {
            "mainline": dict(outcome="交付", acceptance="验收通过", status="active", priority=1,
                             confirmed_on="2026-11-30", decision_id="approved"),
            "project": dict(outcome="交付", acceptance="验收通过", scope="机型 A", status="active", decision_id="approved"),
            "architecture": dict(scope="机型 A", current="现状", target="目标", interfaces=["定位接口"]),
            "knowledge": dict(scope="机型 A", statement="经验", stage="candidate"),
        }
        return {"op": "set_profile", "profile": {"kind": kind, **defaults[kind], **extra}, "refs": self.refs}

    def approved(self, cid="approved", kind="decision"):
        return {"op": "add_claim", "id": cid, "kind": kind, "text": "虚构用户确认交付", "refs": self.refs}

    def mainline(self):
        return self.save("main", [self.approved(), self.profile("mainline")])

    def view(self, tid):
        return self.ws.resume(today="2026-11-30", topic_id=tid)["items"][0]

    def test_new_runtime_recovers_typed_chain_and_checkpoint(self):
        main = self.mainline()
        arch = self.save("arch", [self.profile("architecture")])
        self.save("project", [self.approved(), self.profile("project"),
            {"op": "link_topic", "id": "main", "relation": "supports", "target": main["ref"], "refs": self.refs},
            {"op": "link_topic", "id": "arch", "relation": "affects", "target": arch["ref"], "refs": self.refs},
            {"op": "set_checkpoint", "objective": "交付", "outcome": "完成分析", "remaining": "等待验证",
             "next_step": "评估结果", "artifacts": ["analysis.txt"], "refs": self.refs}])
        reopened = Workspace(self.ws.path)
        result = reopened.resume(today="2026-11-30", topic_id="project")
        self.assertEqual(result["items"][0]["checkpoint"]["next_step"], "评估结果")
        self.assertEqual(len(result["related"]), 2)
        self.assertEqual(reopened.resume(today="2026-11-30", topic_id="main")["related"][0]["direction"], "incoming")
        self.assertTrue(reopened.receipt("project-0")["verified"])

    def test_priority_needs_new_decision_and_suggestion_is_not_decision(self):
        self.mainline()
        with self.assertRaises(WorkloomError):
            self.save("main", [self.profile("mainline", priority=2)], 1)
        with self.assertRaises(WorkloomError):
            self.save("other", [self.approved(kind="suggestion"), self.profile("mainline")])
        self.save("main", [self.approved("new"), self.profile("mainline", priority=2, decision_id="new")], 1)
        self.assertEqual(self.view("main")["profile"]["priority"], 2)

    def test_agent_note_cannot_back_commitment(self):
        self.refs = [self.ws.ingest(b"agent proposal", title="note", kind="agent_note", origin="test", actor="agent:test", key="note")["ref"]]
        with self.assertRaises(WorkloomError):
            self.mainline()

    def test_superseding_decision_requires_updating_profile(self):
        self.mainline()
        with self.assertRaises(WorkloomError):
            self.save("main", [{"op": "supersede_claim", "id": "new", "supersedes": "approved",
                               "kind": "decision", "text": "调整", "refs": self.refs}], 1)

    def test_done_requires_evidence_and_no_automatic_completion(self):
        with self.assertRaises(WorkloomError):
            self.save("p", [self.approved(), self.profile("project", status="done")])
        self.save("p", [self.approved(), self.profile("project"),
            {"op": "add_task", "id": "task", "title": "工作", "refs": self.refs, "status": "done",
             "completed_on": "2026-11-30", "completion": {"reason": "已验证", "refs": self.refs}}])
        self.assertEqual(self.view("p")["profile"]["status"], "active")

    def test_dependency_and_due_reminders_do_not_mutate(self):
        self.save("p", [
            {"op": "add_task", "id": "a", "title": "a", "refs": self.refs, "original_due_on": "2026-11-29"},
            {"op": "add_task", "id": "b", "title": "b", "refs": self.refs, "depends_on": ["a"]}])
        before = self.ws.topic("p")
        view = self.view("p")
        self.assertEqual([x["id"] for x in view["ready"]["items"]], ["a"])
        self.assertEqual(view["blocked"]["items"][0]["unmet_dependencies"], ["a"])
        self.assertEqual(before, self.ws.topic("p"))

    def test_reminder_ack_expiry_and_changed_priority(self):
        self.mainline()
        fp = self.view("main")["reminders"]["items"][0]["fingerprint"]
        self.save("main", [{"op": "ack_reminder", "fingerprint": fp, "until": "2026-12-01",
                           "response": "这轮处理支线", "refs": self.refs}], 1)
        self.assertEqual(self.view("main")["reminders"]["total"], 0)
        self.assertEqual(self.ws.resume(today="2026-12-02", topic_id="main")["items"][0]["reminders"]["total"], 1)
        self.save("main", [self.approved("new"), self.profile("mainline", priority=2, decision_id="new")], 2)
        self.assertEqual(self.view("main")["reminders"]["total"], 1)

    def test_profiles_strict_and_type_immutable(self):
        self.save("a", [self.profile("architecture")])
        for op in [self.profile("knowledge"), self.profile("architecture", bogus="x"), self.profile("architecture", interfaces="bad")]:
            with self.assertRaises(WorkloomError):
                self.save("a", [op], 1)

    def test_pagination_and_filter(self):
        self.save("aaa", [self.profile("knowledge")])
        self.mainline()
        result = self.ws.resume(today="2026-11-30", limit=1)
        self.assertEqual(result["items"][0]["id"], "main")
        self.assertEqual(result["next_offset"], 1)
        self.assertEqual(self.ws.resume(today="2026-11-30", kind="knowledge")["total"], 1)
        for kwargs in ({"today": None}, {"today": "2026-02-30"}, {"today": "2026-11-30", "limit": 101}):
            with self.assertRaises(WorkloomError):
                self.ws.resume(**kwargs)

    def test_link_freshness_preserves_adopted_version(self):
        main = self.mainline()
        self.save("p", [{"op": "link_topic", "id": "l", "relation": "supports", "target": main["ref"], "refs": self.refs}])
        self.save("main", [{"op": "set_summary", "text": "new", "refs": self.refs}], 1)
        link = self.ws.resume(today="2026-11-30", topic_id="p")["related"][0]
        self.assertTrue(link["changed_since_link"])
        self.assertEqual(link["target"]["version"], 1)

    def test_capture_refresh_keeps_old_bytes_and_marks_review(self):
        path = Path(self.temp.name) / "note.md"
        path.write_bytes(b"original\r\n")
        args = dict(provider="obsidian", file=path, locator=str(path.resolve()), title="note", coverage="entire specified note", actor="agent:test")
        first = capture(self.ws, **args, key="capture1")
        self.assertFalse(first["linked"])
        retried = capture(self.ws, **args, key="capture1")
        self.assertTrue(retried["receipt"]["replayed"])
        self.assertEqual(first["document_operation"], retried["document_operation"])
        self.save("k", [self.profile("knowledge", stage="reusable"), first["document_operation"]])
        path.write_bytes(b"changed\n")
        second = capture(self.ws, **args, key="capture2")
        self.save("k", [second["document_operation"]], 1)
        self.assertEqual(self.view("k")["profile"]["stage"], "review")
        self.assertEqual(self.ws.source(first["receipt"]["source_id"])["text"], "original\r\n")
        self.assertEqual(self.ws.topic("k", 1)["topic"]["profile"]["stage"], "reusable")

    def test_notion_capture_rejects_unrelated_url_and_keeps_scope(self):
        path = Path(self.temp.name) / "capture.txt"
        path.write_text("captured excerpt", encoding="utf-8")
        args = dict(provider="notion", file=path, title="note", coverage="host fetch; excerpt only", actor="agent:test", key="notion")
        with self.assertRaises(WorkloomError):
            capture(self.ws, **args, locator="https://example.com")
        result = capture(self.ws, **args, locator="https://www.notion.so/example-page")
        self.assertIn("excerpt only", self.ws.source(result["receipt"]["source_id"])["origin"])

    def test_resume_cli_separate_process(self):
        self.mainline()
        result = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(self.ws.path),
                                 "resume", "--today", "2026-11-30"], timeout=15, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["items"][0]["profile"]["kind"], "mainline")

    def test_waiting_for_feedback_requires_explicit_clear(self):
        self.save("p", [{"op": "add_task", "id": "t", "title": "验证", "refs": self.refs,
                         "waiting_for": "实验结果", "contact": "联系人"}])
        self.assertEqual(self.view("p")["ready"]["total"], 0)
        self.ws.ingest(b"feedback", title="feedback", kind="feedback", origin="fictional", actor="human:test", key="feedback")
        self.assertEqual(self.view("p")["ready"]["total"], 0)
        self.save("p", [{"op": "update_task", "id": "t", "changes": {"waiting_for": None, "refs": self.refs}}], 1)
        self.assertEqual(self.view("p")["ready"]["total"], 1)

    def test_incoming_links_are_pageable(self):
        main = self.mainline()
        for tid in ("a", "b", "c"):
            self.save(tid, [{"op": "link_topic", "id": "main", "relation": "supports",
                             "target": main["ref"], "refs": self.refs}])
        first = self.ws.resume(today="2026-11-30", topic_id="main", limit=2)
        self.assertEqual(first["related_next_offset"], 2)
        second = self.ws.resume(today="2026-11-30", topic_id="main", limit=2, related_offset=2)
        self.assertEqual(second["related"][0]["from"]["id"], "c")
        self.assertIsNone(second["related_next_offset"])

    def test_invalid_link_rolls_back_new_profile(self):
        arch = self.save("arch", [self.profile("architecture")])
        before = self.ws.status()["counts"]
        request = dict(topic_id="bad", title="bad", expected_version=0, operations=[self.profile("knowledge"),
            {"op": "link_topic", "id": "bad", "relation": "supports", "target": arch["ref"], "refs": self.refs}])
        with self.assertRaises(WorkloomError):
            self.ws.commit(request, actor="agent:test", key="bad-link")
        self.assertEqual(before, self.ws.status()["counts"])

    def test_focused_resume_keeps_mainline_and_related_work(self):
        main = self.mainline()
        self.save("p", [{"op": "link_topic", "id": "main", "relation": "supports", "target": main["ref"], "refs": self.refs},
                        {"op": "add_question", "id": "risk", "text": "是否调整交付？", "needs_user_decision": True, "refs": self.refs}])
        focused = self.ws.resume(today="2026-11-30", topic_id="p")
        self.assertEqual(focused["mainlines"]["items"][0]["id"], "main")
        main_view = self.ws.resume(today="2026-11-30", topic_id="main")
        self.assertEqual(main_view["related"][0]["context"]["questions"]["items"][0]["id"], "risk")

    def test_reminders_after_tenth_have_usable_fingerprints(self):
        self.save("p", [{"op": "add_question", "id": f"q{i:02}", "text": f"决定 {i}",
                         "needs_user_decision": True, "refs": self.refs} for i in range(12)])
        first = self.view("p")["reminders"]
        self.assertEqual(first["next_offset"], 10)
        last = self.ws.resume(today="2026-11-30", topic_id="p", item_offset=10)["items"][0]["reminders"]
        self.assertEqual(len(last["items"]), 2)
        self.assertIsNone(last["next_offset"])
        self.save("p", [{"op": "ack_reminder", "fingerprint": last["items"][0]["fingerprint"],
                         "until": "2026-12-01", "response": "稍后处理", "refs": self.refs}], 1)
        self.assertEqual(self.view("p")["reminders"]["total"], 11)

    def test_paused_project_is_not_ready(self):
        self.save("p", [self.approved(), self.profile("project", status="paused"),
                        {"op": "add_task", "id": "t", "title": "任务", "refs": self.refs}])
        self.assertEqual(self.view("p")["ready"]["total"], 0)
        self.assertEqual(self.view("p")["deferred"]["total"], 1)

    def test_latest_checkpoint_uses_checkpoint_event_not_last_edit(self):
        cp = dict(op="set_checkpoint", objective="工作", outcome="分析完成", remaining="实验", next_step="验证", artifacts=[], refs=self.refs)
        self.save("z", [cp])
        self.save("a", [cp])
        self.save("z", [{"op": "set_summary", "text": "更新摘要", "refs": self.refs}], 1)
        self.save("a", [{"op": "set_summary", "text": "另一摘要", "refs": self.refs}], 1)
        result = self.ws.resume(today="2026-11-30", limit=1)["latest_checkpoint"]
        self.assertEqual(result["ref"]["id"], "a")
        self.assertEqual(result["ref"]["version"], 1)
        self.assertTrue(result["changed_since_checkpoint"])

    def test_unknown_or_agent_generated_acknowledgement_rejected(self):
        self.mainline()
        ack = dict(op="ack_reminder", fingerprint="0" * 64, until="2026-12-01", response="稍后", refs=self.refs)
        with self.assertRaises(WorkloomError):
            self.save("main", [ack], 1)
        ack["fingerprint"] = self.view("main")["reminders"]["items"][0]["fingerprint"]
        ack["refs"] = [self.ws.ingest(b"agent response", title="note", kind="agent_note", origin="fixture", actor="agent:test", key="ack-note")["ref"]]
        with self.assertRaises(WorkloomError):
            self.save("main", [ack], 1)

    def test_identical_refresh_is_not_new_knowledge(self):
        path = Path(self.temp.name) / "note.md"
        path.write_bytes(b"unchanged\r\n")
        args = dict(provider="obsidian", file=path, locator=str(path.resolve()), title="note", coverage="whole file", actor="agent:test")
        first = capture(self.ws, **args, key="first")
        self.save("k", [self.profile("knowledge", stage="reusable"), first["document_operation"]])
        second = capture(self.ws, **args, key="second")
        self.save("k", [second["document_operation"]], 1)
        result = self.view("k")
        self.assertEqual(result["profile"]["stage"], "reusable")
        self.assertEqual(result["document"]["source"], second["receipt"]["ref"])

    def test_refresh_cannot_hide_review_by_reordering_operations(self):
        path = Path(self.temp.name) / "note.md"
        path.write_bytes(b"original")
        args = dict(provider="obsidian", file=path, locator=str(path.resolve()), title="note", coverage="whole file", actor="agent:test")
        first = capture(self.ws, **args, key="first")
        self.save("k", [self.profile("knowledge", stage="reusable"), first["document_operation"]])
        path.write_bytes(b"changed")
        second = capture(self.ws, **args, key="second")
        before = self.ws.status()["counts"]
        comparison = self.ws.compare_document("k", second["receipt"]["source_id"], limit=2)
        self.assertTrue(comparison["content_changed"])
        self.assertFalse(comparison["persisted"])
        self.assertEqual(comparison["next_offset"], 2)
        self.assertEqual(self.ws.status()["counts"], before)
        cli = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(self.ws.path),
                              "compare-document", "k", second["receipt"]["source_id"], "--offset", "2"],
                             timeout=15, capture_output=True, encoding="utf-8")
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertTrue(json.loads(cli.stdout)["content_changed"])
        self.save("k", [second["document_operation"], self.profile("knowledge", stage="reusable")], 1)
        self.assertEqual(self.view("k")["profile"]["stage"], "review")
        self.save("k", [self.profile("knowledge", stage="reusable")], 2)
        self.assertEqual(self.view("k")["profile"]["stage"], "reusable")
