"""Capture distribution uses the real journal and a synthetic Notion connector."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from uuid import uuid4

from workloom.service import Workspace
from tests import test_lumos as helpers


class CaptureTests(unittest.TestCase):
    capture = helpers.LumosTests.capture
    observation = helpers.LumosTests.observation
    request = helpers.LumosTests.request
    advance = helpers.LumosTests.advance
    fails = helpers.LumosTests.fails
    create_request = helpers.LumosTests.create_request

    def setUp(self):
        helpers.LumosTests.setUp(self)
        self.scope["Capture"] = str(uuid4())
        self.ws.lumos_bind(self.scope, actor=self.actor, key="add-capture")
        self.obs = {"catalog": {"object_type": "Capture", "data_source_id": self.scope["Capture"],
            "fields": {"title": {"name": "名称", "type": "title"},
                "processing_status": {"name": "整理状态", "type": "status",
                    "options": ["待整理", "待澄清", "已整理"]}}, "template": None},
            "candidates": {"complete": False, "items": []}, "projects": [], "marker_search": None,
            "pages": [{"page_id": str(uuid4()), "data_source_id": self.scope["Capture"], "complete": True,
                "values": {"title": "会议草记", "body": "确认验证范围。\n交付节点待明确。", "processing_status": "待整理"}}]}
        self.ref = self.capture(self.obs)
        self.end = len(self.obs["pages"][0]["values"]["title"] + "\n" + self.obs["pages"][0]["values"]["body"])

    def target(self, key="target", kind="Task", start=0, end=None, verified=True):
        obs = self.observation(kind)
        req = self.request(obs)
        req["review"].update(scope_preserved=True)
        req["capture"] = {"source_ref": self.ref, "start": start, "end": end or self.end}
        self.ws.lumos_plan(req, actor=self.actor, key=key)
        if verified:
            helpers.apply_calls(obs, self.advance(obs, key)["calls"])
            self.advance(obs, key, False)
        return obs

    def closing(self, parts=None):
        return {"mode": "capture", "source_ref": self.ref, "observation_ref": self.capture(self.obs),
            "refs": [self.user], "parts": parts if parts is not None else [
                {"start": 0, "end": self.end, "targets": ["target"], "question": None}]}

    def close(self, parts=None, key="close"):
        return self.ws.lumos_plan(self.closing(parts), actor=self.actor, key=key)

    def test_distribution_to_each_type_then_only_status_write(self):
        for kind in ("Task", "Project", "Note"):
            self.target(kind, kind)
        result = self.close([{ "start": 0, "end": self.end,
            "targets": ["Task", "Project", "Note"], "question": None}])
        self.assertEqual(len(result["record"]["destinations"]), 3)
        attempt = self.advance(self.obs, "close")
        self.assertEqual(attempt["calls"], [{"tool": "notion_notion_update_page", "arguments": {
            "page_id": self.obs["pages"][0]["page_id"], "command": "update_properties",
            "properties": {"整理状态": "已整理"}}}])
        before = deepcopy(self.obs["pages"][0]["values"])
        helpers.apply_calls(self.obs, attempt["calls"])
        self.assertTrue(self.advance(self.obs, "close", False)["remote_verified"])
        self.assertEqual(self.obs["pages"][0]["values"]["body"], before["body"])
        self.assertEqual(self.obs["pages"][0]["values"]["title"], before["title"])
        context = Workspace(self.ws.path).lumos_context(self.obs["pages"][0]["page_id"])
        self.assertEqual(len(context["capture_operations"]), 4)
        self.assertEqual(context["adopted"]["values"]["processing_status"], "已整理")

    def test_partial_clarification_then_finish_without_repeating_target(self):
        values = self.obs["pages"][0]["values"]
        split = len(values["title"]) + 1 + values["body"].index("\n") + 1
        self.target(end=split)
        parts = [{"start": 0, "end": split, "targets": ["target"], "question": None},
                 {"start": split, "end": self.end, "targets": [], "question": "交付节点是哪一天？"}]
        self.assertEqual(self.close(parts)["record"]["after"]["processing_status"], "待澄清")
        helpers.apply_calls(self.obs, self.advance(self.obs, "close")["calls"])
        self.advance(self.obs, "close", False)
        self.ws = Workspace(self.ws.path)
        self.target("answer", start=split)
        parts[1].update(targets=["answer"], question=None)
        self.close(parts, "finish")
        helpers.apply_calls(self.obs, self.advance(self.obs, "finish")["calls"])
        self.assertTrue(self.advance(self.obs, "finish", False)["remote_verified"])

    def test_unverified_or_unrelated_target_cannot_close(self):
        self.target(verified=False)
        self.fails(lambda: self.close(), "conflict")
        self.assertEqual(self.obs["pages"][0]["values"]["processing_status"], "待整理")
        obs = self.observation()
        self.ws.lumos_plan(self.request(obs), actor=self.actor, key="unrelated")
        helpers.apply_calls(obs, self.advance(obs, "unrelated")["calls"])
        self.advance(obs, "unrelated", False)
        parts = [{"start": 0, "end": self.end, "targets": ["unrelated"], "question": None}]
        self.fails(lambda: self.close(parts), "forbidden")

    def test_part_coverage_and_types(self):
        self.target()
        for parts in ([], [{"start": 1, "end": self.end, "targets": ["target"], "question": None}],
                      [{"start": 0, "end": self.end - 1, "targets": [], "question": "确认？"}],
                      [{"start": 0, "end": self.end, "targets": [], "question": None}],
                      [{"start": False, "end": self.end, "targets": ["target"], "question": None}]):
            with self.subTest(parts=parts):
                self.fails(lambda: self.close(parts))

    def test_capture_changed_before_plan_or_attempt(self):
        self.target()
        self.obs["pages"][0]["values"]["body"] += "新输入"
        self.fails(lambda: self.close(), "conflict")
        self.obs["pages"][0]["values"]["body"] = self.obs["pages"][0]["values"]["body"][:-3]
        self.close()
        self.obs["pages"][0]["values"]["title"] += "新标题"
        result = self.advance(self.obs, "close")
        self.assertFalse(result["dispatch"])
        self.assertEqual(result["record"]["state"], "conflict")

    def test_changed_body_with_matching_status_does_not_verify(self):
        self.target()
        self.close()
        helpers.apply_calls(self.obs, self.advance(self.obs, "close")["calls"])
        self.obs["pages"][0]["values"]["body"] += "不能漏掉的新输入"
        self.assertFalse(self.advance(self.obs, "close", False)["remote_verified"])

    def test_lost_reply_replay_and_independent_status_readback(self):
        self.target()
        self.close()
        request = {"operation_key": "close", "expected_version": 1, "observation_ref": self.capture(self.obs)}
        attempt = self.ws.lumos_attempt(request, actor=self.actor, key="dispatch")
        replay = Workspace(self.ws.path).lumos_attempt(request, actor=self.actor, key="dispatch")
        self.assertFalse(replay["dispatch"])
        self.assertNotIn("calls", replay)
        self.assertFalse(self.advance(self.obs, "close", False)["remote_verified"])
        self.fails(lambda: self.advance(self.obs, "close"), "conflict")
        helpers.apply_calls(self.obs, attempt["calls"])
        self.assertTrue(self.advance(self.obs, "close", False)["remote_verified"])

    def test_source_binding_and_bypass_rejected(self):
        self.fails(lambda: self.ws.lumos_bind({**self.scope, "Task": str(uuid4())},
            actor=self.actor, key="rebind"), "already_exists")
        req = self.request(self.obs, {"processing_status": "已整理"})
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="bypass"), "forbidden")
        self.obs["catalog"]["data_source_id"] = str(uuid4())
        self.fails(lambda: self.close(), "forbidden")

    def test_current_target_operation_blocks_stale_completion(self):
        target = self.target()
        self.close()
        self.ws.lumos_plan(self.request(target, {"body": "新的进展"}), actor=self.actor, key="newer")
        self.fails(lambda: self.advance(self.obs, "close"), "conflict")

    def test_later_target_work_does_not_block_dispatched_status_recovery(self):
        target = self.target()
        self.close()
        attempt = self.advance(self.obs, "close")
        self.ws.lumos_plan(self.request(target, {"body": "后续进展"}), actor=self.actor, key="later")
        helpers.apply_calls(self.obs, attempt["calls"])
        self.assertTrue(self.advance(self.obs, "close", False)["remote_verified"])

    def test_two_parts_can_update_the_same_target(self):
        split = 4
        target = self.target(end=split)
        req = self.request(target, {"body": target["pages"][0]["values"]["body"] + "\n补充第二段"})
        req["capture"] = {"source_ref": self.ref, "start": split, "end": self.end}
        self.ws.lumos_plan(req, actor=self.actor, key="second")
        helpers.apply_calls(target, self.advance(target, "second")["calls"])
        self.advance(target, "second", False)
        self.close([{"start": 0, "end": split, "targets": ["target"], "question": None},
                    {"start": split, "end": self.end, "targets": ["second"], "question": None}])
        self.assertTrue(self.advance(self.obs, "close")["dispatch"])

    def test_new_target_loss_and_template_fill_are_reused(self):
        for kind in ("Task", "Project", "Note"):
            with self.subTest(kind=kind):
                obs, req = self.create_request(kind)
                req["capture"] = {"source_ref": self.ref, "start": 0, "end": self.end}
                plan = self.ws.lumos_plan(req, actor=self.actor, key=kind)
                obs["marker_search"] = {"marker": plan["record"]["marker"], "complete": True, "page_ids": []}
                attempt = self.advance(obs, kind)
                self.assertFalse(self.advance(obs, kind, False)["remote_verified"])
                self.fails(lambda: self.advance(obs, kind), "conflict")
                helpers.apply_calls(obs, attempt["calls"])
                self.assertEqual(self.advance(obs, kind, False)["record"]["state"], "ready")
                parts = [{"start": 0, "end": self.end, "targets": [kind], "question": None}]
                self.fails(lambda: self.close(parts, "close-" + kind), "conflict")
                helpers.apply_calls(obs, self.advance(obs, kind)["calls"])
                self.assertTrue(self.advance(obs, kind, False)["remote_verified"])
        self.close([{"start": 0, "end": self.end, "targets": ["Task", "Project", "Note"], "question": None}])
        self.assertTrue(self.advance(self.obs, "close")["dispatch"])

    def test_null_capture_scope_cannot_bypass_three_source_binding(self):
        self.ws = Workspace(Path(self.temp.name) / "only-three")
        self.ws.initialize()
        self.ws.lumos_bind({k: v for k, v in self.scope.items() if k != "Capture"}, actor=self.actor, key="bind")
        self.user = self.capture("Please organize.", "conversation")
        self.obs["catalog"]["data_source_id"] = None
        self.obs["pages"][0]["data_source_id"] = None
        self.ref = self.capture(self.obs)
        self.fails(lambda: self.close(), "forbidden")

    def test_existing_content_can_be_adopted_without_fake_edit(self):
        target = self.target()
        self.obs["pages"][0]["values"]["body"] += "（补充说明）"
        self.ref = self.capture(self.obs)
        self.end += len("（补充说明）")
        req = self.request(target)
        req["changes"] = {}
        req["capture"] = {"source_ref": self.ref, "start": 0, "end": self.end}
        self.ws.lumos_plan(req, actor=self.actor, key="adopt")
        result = self.advance(target, "adopt")
        self.assertTrue(result["remote_verified"])
        self.assertFalse(result["dispatch"])
        self.close([{"start": 0, "end": self.end, "targets": ["adopt"], "question": None}])
        self.assertTrue(self.advance(self.obs, "close")["dispatch"])

    def test_noop_adoption_still_checks_actual_target_content(self):
        for field, value in (("body", "人工完全改写"), ("concern_on", "2026-12-20"), ("priority", "高"), ("completed", True)):
            with self.subTest(field=field):
                target = self.observation()
                req = self.request(target)
                req["changes"] = {}
                req["capture"] = {"source_ref": self.ref, "start": 0, "end": self.end}
                self.ws.lumos_plan(req, actor=self.actor, key=field)
                target["pages"][0]["values"][field] = value
                result = self.advance(target, field)
                self.assertEqual(result["record"]["state"], "conflict")
                self.assertFalse(result["remote_verified"])
                self.assertFalse(result["dispatch"])

    def test_title_only_and_untitled_capture_need_no_extra_input(self):
        for title, body in (("记得验证", ""), ("", "记得验证🙂")):
            with self.subTest(title=title):
                self.obs["pages"][0]["page_id"] = str(uuid4())
                self.obs["pages"][0]["values"].update(title=title, body=body)
                self.ref = self.capture(self.obs)
                self.end = len(title + "\n" + body)
                parts = [{"start": 0, "end": self.end, "targets": [], "question": "验证哪个事项？"}]
                self.assertEqual(self.close(parts, str(uuid4()))["record"]["after"]["processing_status"], "待澄清")

    def test_definite_rejection_with_new_input_reconciles_without_overwrite(self):
        self.target()
        self.close()
        self.advance(self.obs, "close")
        self.obs["pages"][0]["values"]["body"] += "新信息"
        unknown = self.advance(self.obs, "close", False)
        self.assertEqual(unknown["record"]["state"], "unknown")
        result = self.ws.lumos_repair({"operation_key": "close", "expected_version": unknown["record"]["version"],
            "observation_ref": self.capture(self.obs), "rejection_ref": self.capture("Definite rejection; no pending write"),
            "reason": "状态调用已明确拒绝，原文另有新增"}, actor=self.actor, key="repair")
        self.assertEqual(result["record"]["state"], "reconciled")
        self.assertFalse(result["dispatch"])
        self.assertFalse(result["remote_verified"])
        self.ref = self.capture(self.obs)
        values = self.obs["pages"][0]["values"]
        self.end = len(values["title"] + "\n" + values["body"])
        self.close([{"start": 0, "end": self.end, "targets": [], "question": "确认新信息"}], "replan")

    def test_capture_cli_plan_and_legacy_dispatch_guard(self):
        parts = [{"start": 0, "end": self.end, "targets": [], "question": "需要哪些行动？"}]
        path = Path(self.temp.name) / "capture-plan.json"
        path.write_text(json.dumps(self.closing(parts)), encoding="utf-8")
        run = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(self.ws.path),
            "lumos-plan", "--file", str(path), "--actor", self.actor, "--key", "close"],
            timeout=15, capture_output=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)["record"]["after"]["processing_status"], "待澄清")
        self.fails(lambda: self.ws.notion_attempt({"operation_key": "close", "expected_version": 1,
            "observation_ref": self.capture(self.obs)}, actor=self.actor, key="wrong"), "forbidden")

    def test_completed_status_with_concurrent_input_reconciles_then_reopens(self):
        self.target()
        self.close()
        attempt = self.advance(self.obs, "close")
        helpers.apply_calls(self.obs, attempt["calls"])
        self.obs["pages"][0]["values"]["body"] += "并发新增"
        self.obs["pages"][0]["values"]["processing_status"] = "待澄清"
        unknown = self.advance(self.obs, "close", False)
        repair = {"operation_key": "close", "expected_version": unknown["record"]["version"],
            "observation_ref": self.capture(self.obs), "completion_ref": self.capture("Completed terminal success, no pending request"),
            "reason": "明确完成，但原文随后新增；仅结案旧写入"}
        result = self.ws.lumos_repair(repair, actor=self.actor, key="repair")
        self.assertEqual(result["record"]["state"], "reconciled")
        self.assertFalse(result["dispatch"])
        self.assertFalse(result["remote_verified"])
        self.ref = self.capture(self.obs)
        self.end += len("并发新增")
        self.close([{"start": 0, "end": self.end, "targets": [], "question": "需要核对新增内容"}], "reopen")
        self.assertTrue(self.advance(self.obs, "reopen")["remote_verified"])
        self.assertEqual(self.obs["pages"][0]["values"]["processing_status"], "待澄清")

    def test_definite_rejection_preserves_a_third_manual_status(self):
        self.target()
        self.close()
        self.advance(self.obs, "close")
        self.obs["pages"][0]["values"]["processing_status"] = "待澄清"
        unknown = self.advance(self.obs, "close", False)
        result = self.ws.lumos_repair({"operation_key": "close", "expected_version": unknown["record"]["version"],
            "observation_ref": self.capture(self.obs), "rejection_ref": self.capture("Definite rejection; no pending write"),
            "reason": "调用已拒绝，用户另改状态"}, actor=self.actor, key="repair")
        self.assertEqual(result["record"]["state"], "reconciled")
        self.assertFalse(result["dispatch"])
        self.assertEqual(self.obs["pages"][0]["values"]["processing_status"], "待澄清")


if __name__ == "__main__":
    unittest.main()
