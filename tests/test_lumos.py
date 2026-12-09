from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4, UUID

from workloom.domain import WorkloomError
from workloom.service import Workspace
from workloom.lumos import TYPES
from workloom.notion import _record


def fixture(kind, scope, project):
    names = {"title": "任务" if kind == "Task" else "名称", "marker": "Lumos 写入标记",
             "category": "分类", "concern_on": "关心日期", "completed": "完成", "content_version": "内容版本"}
    options = {"category": ["技术推进", "团队建设", "汇报沟通", "个人事务"], "priority": ["高", "中", "低"],
               "status": ["未启动", "推进中", "暂停", "已结束"],
               "note_type": ["会议", "方案", "验证", "汇报", "资料"]}
    specs, values = {}, {}
    for name, typ in {**TYPES[kind], "marker": "rich_text"}.items():
        specs[name] = {"name": names.get(name, name), "type": typ}
        if typ == "select":
            specs[name]["options"] = options[name]
        if typ == "relation":
            specs[name]["data_source_id"] = scope["Project"]
        values[name] = [] if typ == "relation" else False if typ == "checkbox" else None
    values["title"] = "【" + kind + "】"
    values["body"] = {"Task": "## 当前情况\n\n## 进展记录\n", "Project": "## 目标与范围\n目标：\n包含：\n不包含：\n结束或复盘节点：\n\n## 当前进展\n",
                      "Note": "## 要点\n\n## 正文\n\n## 版本记录\nv1 · 初始版本\n"}[kind]
    if kind == "Note":
        values["content_version"] = 1
    return {"catalog": {"object_type": kind, "data_source_id": scope[kind], "fields": specs,
                        "template": {"id": str(uuid4()), "data_source_id": scope[kind], "complete": True, "values": values}},
            "candidates": {"complete": True, "items": []}, "projects": [{"page_id": project, "parent_ids": []}],
            "pages": [], "marker_search": None}


def candidate(page, title, project):
    return {"page_id": page, "title": title, "aliases": [], "project_ids": [project], "summary": "isolated fixture"}


def apply_calls(obs, calls):
    """Small fake connector applies actual emitted arguments, not planned after-values."""
    fields_by_name = {s["name"]: (k, s) for k, s in obs["catalog"]["fields"].items()}
    for call in calls:
        args = call["arguments"]
        if call["tool"] == "notion_notion_create_pages":
            assert args["parent"]["data_source_id"] == obs["catalog"]["data_source_id"]
            data = args["pages"][0]
            assert data["template_id"] == obs["catalog"]["template"]["id"]
            values = deepcopy(obs["catalog"]["template"]["values"])
            page = {"page_id": str(uuid4()), "data_source_id": obs["catalog"]["data_source_id"], "complete": True,
                    "template_settled": True, "values": values}
            obs["pages"] = [page]
            obs["marker_search"]["page_ids"] = [page["page_id"]]
            props = data["properties"]
        else:
            page = next(p for p in obs["pages"] if p["page_id"] == args["page_id"])
            values = page["values"]
            props = args.get("properties", {})
            if args["command"] == "update_content":
                for update in args["content_updates"]:
                    assert values["body"].count(update["old_str"]) == 1
                    values["body"] = values["body"].replace(update["old_str"], update["new_str"], 1)
            if args["command"] == "insert_content":
                values["body"] += args["content"]
        for name, value in props.items():
            if name.startswith("date:"):
                if name.endswith(":start"):
                    values[fields_by_name[name[5:-6]][0]] = value
                continue
            semantic, spec = fields_by_name[name]
            values[semantic] = (value == "__YES__") if spec["type"] == "checkbox" else (
                [str(UUID(x.rsplit("/", 1)[1])) for x in value] if spec["type"] == "relation" else value)


def review_task(obs, req):
    if obs["catalog"]["object_type"] != "Task":
        return
    create = req["mode"] == "create"
    before = obs["catalog"]["template"]["values"] if create else obs["pages"][0]["values"]
    after = {**before, **req["changes"]}
    if create and "project_ids" not in req["changes"]:
        after["project_ids"] = [req["project_id"]] if "project_id" in req else []
    task = {"next_step": "按既有目标继续复核遮挡场景。", "related": {}}
    for name in before.keys() - {"body", "marker"}:
        changed = after[name] != before[name]
        if name == "note_ids":
            changed = set(after[name]) != set(before[name])
        task[name] = {"action": "update" if changed else "keep",
                      "reason": "按虚构用户要求调整。" if changed else "当前值仍适合本次虚构任务。",
                      "refs": [*req["refs"], req["observation_ref"]]}
    for kind, relation in (("Project", "project_ids"), ("Note", "note_ids")):
        ids = set(after.get(relation, [])) | (set() if create else set(before.get(relation, [])))
        task["related"][kind] = [{"page_id": pid, "action": "keep",
            "reason": "本次虚构变更未改变关联对象的结论或目标。", "refs": [req["observation_ref"]]} for pid in sorted(ids)]
    req["review"]["task"] = task


class LumosTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws = Workspace(Path(self.temp.name) / "space")
        self.ws.initialize()
        self.actor = "agent:lumos:test"
        self.scope = {k: str(uuid4()) for k in TYPES}
        self.project = str(uuid4())
        self.ws.lumos_bind(self.scope, actor=self.actor, key="bind")
        self.user = self.capture("Please organize these fictional records.", "conversation")

    def capture(self, value, kind="document"):
        raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return self.ws.ingest(raw.encode(), title="isolated fixture", kind=kind,
            origin="fictional test, never a remote observation", actor=self.actor, key=str(uuid4()))["ref"]

    def observation(self, kind="Task", existing=True):
        obs = fixture(kind, self.scope, self.project)
        if existing:
            values = deepcopy(obs["catalog"]["template"]["values"])
            values.update(title="定位回归验证", body="当前：还可能受遮挡影响，尚未验证。")
            if kind in ("Task", "Note"):
                values["project_ids"] = [self.project]
            if kind == "Project":
                values.update(status="推进中", parent_ids=[self.project])
            pid = str(uuid4())
            obs["pages"] = [{"page_id": pid, "data_source_id": self.scope[kind], "complete": True, "values": values}]
            obs["candidates"]["items"] = [candidate(pid, values["title"], self.project)]
        return obs

    def request(self, obs, changes=None, create=False):
        req = {"mode": "create" if create else "edit", "observation_ref": self.capture(obs), "refs": [self.user],
               "review": {"meaning": "editorial", "summary": "清晰表述，保留尚未验证与可能性"},
               "changes": changes or {"body": "当前情况：可能受遮挡影响；仍待验证。"}}
        if create:
            req.update(reuse_reason="当前绑定库无相同目标记录", sections={}, policy=None)
        else:
            req["query"] = {"text": "定位回归验证", "project_id": self.project}
        review_task(obs, req)
        return req

    def advance(self, obs, operation="plan", attempt=True, event=None):
        version = self.ws.notion_operation(operation)["record"]["version"]
        req = {"operation_key": operation, "expected_version": version, "observation_ref": self.capture(obs)}
        return getattr(self.ws, "lumos_attempt" if attempt else "lumos_verify")(
            req, actor=self.actor, key=event or str(uuid4()))

    def fails(self, call, code="validation"):
        with self.assertRaises(WorkloomError) as caught:
            call()
        self.assertEqual(caught.exception.code, code)

    def test_contextual_matching_and_ambiguity(self):
        obs = self.observation()
        run = lambda query: self.ws.lumos_match({"observation_ref": self.capture(obs), "query": query})
        query = {"text": "定位回归验证", "project_id": self.project}
        self.assertEqual(run(query)["page_id"], obs["pages"][0]["page_id"])
        self.assertEqual(run({"text": "定位回归验证"})["status"], "ambiguous")
        obs["candidates"]["items"].append(candidate(str(uuid4()), "定位回归验证", self.project))
        self.assertEqual(run(query)["status"], "ambiguous")
        obs["candidates"]["complete"] = False
        self.assertEqual(run(query)["status"], "incomplete")
        self.assertEqual(run({"text": "明确对象", "page_id": obs["pages"][0]["page_id"]})["status"], "matched")

    def test_matching_does_not_auto_accept_fuzzy_semantics(self):
        obs = self.observation()
        req = self.request(obs)
        req["query"]["text"] = "遮挡的那个事情"
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="plan"), "conflict")
        req["selection"] = {"page_id": obs["pages"][0]["page_id"], "reason": "项目和读取的遮挡验证正文对应用户输入", "refs": [req["observation_ref"], self.user]}
        self.assertEqual(self.ws.lumos_plan(req, actor=self.actor, key="plan")["record"]["state"], "planned")

    def test_task_edit_connector_payload_and_readback(self):
        obs = self.observation()
        req = self.request(obs, {"body": "仍可能受遮挡影响，尚待验证。", "concern_on": "2026-12-12", "completed": True, "category": "技术推进"})
        self.ws.lumos_plan(req, actor=self.actor, key="plan")
        result = self.advance(obs)
        props = result["calls"][0]["arguments"]["properties"]
        self.assertEqual(props["完成"], "__YES__")
        self.assertEqual(props["date:关心日期:start"], "2026-12-12")
        self.assertNotIn("actual_completion", props)
        apply_calls(obs, result["calls"])
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])
        self.assertTrue(Workspace(self.ws.path).notion_operation("plan")["remote_verified"])

    def test_task_edit_rejects_missing_field_review(self):
        obs = self.observation()
        req = self.request(obs)
        req["review"].pop("task", None)
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="missing-review"))

    def test_plain_bullet_spacing_readback_and_content_boundaries(self):
        from workloom.lumos import _body_key
        loose = "## 当前情况\n\n- 阶段已完成。\n\n- 进入观察。\n"
        tight = "## 当前情况\n\n- 阶段已完成。\n- 进入观察。\n"
        self.assertEqual(_body_key(loose), _body_key(tight))
        for a, b in [("段落一\n\n段落二", "段落一\n段落二"),
                     ("- 事项\n\n后续段落", "- 事项\n后续段落"),
                     ("- 事项\n\n  - 子项", "- 事项\n  - 子项"),
                     ("- 事项\n\n* 另一个列表", "- 事项\n* 另一个列表"),
                     ("```text\n" + loose + "```", "```text\n" + tight + "```"),
                     ("<callout>\n" + loose + "</callout>", "<callout>\n" + tight + "</callout>"),
                     ("<callout>\n`</callout>`\n" + loose + "</callout>",
                      "<callout>\n`</callout>`\n" + tight + "</callout>"),
                     ("<callout>\n</span>\n" + loose + "</callout>",
                      "<callout>\n</span>\n" + tight + "</callout>"),
                     (loose, tight.replace("阶段已完成", "阶段未完成"))]:
            self.assertNotEqual(_body_key(a), _body_key(b))
        obs = self.observation()
        self.ws.lumos_plan(self.request(obs, {"body": loose}), actor=self.actor, key="plan")
        apply_calls(obs, self.advance(obs)["calls"])
        obs["pages"][0]["values"]["body"] = tight
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])

    def test_task_review_requires_all_mapped_properties_and_related_assessment(self):
        obs = self.observation()
        req = self.request(obs)
        for field in ("category", "priority", "completed", "related"):
            broken = deepcopy(req)
            broken["review"]["task"].pop(field, None)
            self.fails(lambda: self.ws.lumos_plan(broken, actor=self.actor, key="missing-" + field))

    def test_task_optional_properties_and_completion_cannot_skip_review(self):
        obs = self.observation()
        for name, spec, value in (("start_on", {"name": "开始日期", "type": "date"}, None),
                ("domains", {"name": "相关方向", "type": "multi_select", "options": ["定位"]}, [])):
            obs["catalog"]["fields"][name] = spec
            obs["catalog"]["template"]["values"][name] = value
            obs["pages"][0]["values"][name] = value
        req = self.request(obs, {"start_on": "2026-12-09", "domains": ["定位"], "completed": True})
        for name in ("start_on", "domains", "completed"):
            broken = deepcopy(req)
            del broken["review"]["task"][name]
            self.fails(lambda: self.ws.lumos_plan(broken, actor=self.actor, key=name))
        self.ws.lumos_plan(req, actor=self.actor, key="plan")
        apply_calls(obs, self.advance(obs)["calls"])
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])

    def test_task_create_requires_review_and_does_not_dispatch_related_updates(self):
        obs, req = self.create_request("Task")
        missing = deepcopy(req)
        del missing["review"]["task"]
        self.fails(lambda: self.ws.lumos_plan(missing, actor=self.actor, key="missing"))
        req["review"]["task"]["related"]["Project"][0]["action"] = "update"
        result = self.ws.lumos_plan(req, actor=self.actor, key="plan")
        obs["marker_search"] = {"marker": result["record"]["marker"], "complete": True, "page_ids": []}
        sent = self.advance(obs)
        self.assertEqual(len(sent["calls"]), 1)
        self.assertEqual(sent["calls"][0]["tool"], "notion_notion_create_pages")

    def test_task_review_must_match_changes_and_have_evidence(self):
        obs = self.observation()
        req = self.request(obs, {"title": "定位回归验证：复核遮挡场景"})
        for field in ("title", "concern_on", "project_ids"):
            broken = deepcopy(req)
            del broken["review"]["task"][field]
            self.fails(lambda: self.ws.lumos_plan(broken, actor=self.actor, key="missing-" + field))
        for action in ("keep", "defer"):
            broken = deepcopy(req)
            broken["review"]["task"]["title"]["action"] = action
            self.fails(lambda: self.ws.lumos_plan(broken, actor=self.actor, key=action))
        broken = deepcopy(req)
        broken["review"]["task"]["project_ids"]["refs"] = []
        self.fails(lambda: self.ws.lumos_plan(broken, actor=self.actor, key="no-evidence"))
        broken = deepcopy(req)
        broken["review"]["task"]["concern_on"]["action"] = "update"
        self.fails(lambda: self.ws.lumos_plan(broken, actor=self.actor, key="fake-update"))
        self.ws.lumos_plan(req, actor=self.actor, key="valid")

    def test_task_unassigned_project_and_title_update_are_verified_together(self):
        obs = self.observation()
        obs["pages"][0]["values"]["project_ids"] = []
        obs["candidates"]["items"][0]["project_ids"] = []
        req = self.request(obs, {"title": "定位回归验证：复核遮挡场景", "project_ids": [self.project]})
        req["query"] = {"text": "定位回归验证", "page_id": obs["pages"][0]["page_id"]}
        self.ws.lumos_plan(req, actor=self.actor, key="plan")
        sent = self.advance(obs)
        after = deepcopy(obs)
        apply_calls(after, sent["calls"])
        partial = deepcopy(after)
        partial["pages"][0]["values"]["project_ids"] = []
        self.assertEqual(self.advance(partial, attempt=False)["record"]["state"], "unknown")
        self.assertTrue(self.advance(after, attempt=False)["remote_verified"])
        self.assertEqual(self.ws.notion_operation("plan")["record"]["review"], req["review"])

    def test_task_old_plan_remains_replayable_and_recoverable(self):
        obs = self.observation()
        req = self.request(obs)
        del req["review"]["task"]
        # Simulate a persisted plan from before the review requirement.
        with patch("workloom.lumos._task_review"):
            self.ws.lumos_plan(req, actor=self.actor, key="plan")
        self.assertFalse(self.ws.lumos_plan(req, actor=self.actor, key="plan")["dispatch"])
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="new-plan"))
        apply_calls(obs, self.advance(obs)["calls"])
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])

    def test_task_deferred_review_preserves_fields_and_questions(self):
        obs = self.observation()
        obs["pages"][0]["values"]["project_ids"] = []
        obs["candidates"]["items"][0]["project_ids"] = []
        req = self.request(obs, {"body": "已确认验证范围。待确认：采用哪个观察周期及项目？"})
        req["query"] = {"text": "定位回归验证", "page_id": obs["pages"][0]["page_id"]}
        for field in ("concern_on", "project_ids"):
            req["review"]["task"][field].update(action="defer", reason="存在两种实际范围，保留问题待用户明确。")
        self.ws.lumos_plan(req, actor=self.actor, key="plan")
        result = self.advance(obs)
        self.assertTrue(all(c["arguments"]["command"] == "update_content" for c in result["calls"]))
        apply_calls(obs, result["calls"])
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])

    def test_task_stage_handoff_requires_full_readback(self):
        obs = self.observation()
        old_body = "## 当前情况\n入口待验证。\n\n## 进展记录\n2026-12-01 · 开始搭建。\n"
        obs["pages"][0]["values"].update(body=old_body, concern_on="2026-12-08")
        changes = {
            "title": "定位回归验证：观察试用反馈",
            "concern_on": "2026-12-15",
            "body": "## 当前情况\n入口已可用，使用效果待观察。\n\n## 进展记录\n"
                    "2026-12-01 · 开始搭建。\n"
                    "2026-12-08 · 入口验证完成；观察使用反馈；下次关心暂定 2026-12-15"
                    "（Lumos 建议：留一周观察窗口）。\n",
        }
        req = self.request(obs, changes)
        req["review"].update(meaning="substantive", summary="阶段完成，转入观察并暂定复查日期")
        self.ws.lumos_plan(req, actor=self.actor, key="plan")
        sent = self.advance(obs, event="dispatch")
        complete = deepcopy(obs)
        apply_calls(complete, sent["calls"])
        for field in changes:
            with self.subTest(missing=field):
                partial = deepcopy(complete)
                partial["pages"][0]["values"][field] = obs["pages"][0]["values"][field]
                self.assertEqual(self.advance(partial, attempt=False)["record"]["state"], "unknown")
        verified = self.advance(complete, attempt=False)
        self.assertTrue(verified["remote_verified"])
        self.assertFalse(complete["pages"][0]["values"]["completed"])
        self.assertEqual(complete["pages"][0]["values"]["body"].count("2026-12-08 ·"), 1)
        saved = Workspace(self.ws.path).notion_operation("plan")["record"]
        self.assertEqual(saved["before"]["body"], old_body)
        self.assertEqual(saved["after"]["title"], changes["title"])

    def test_note_editorial_and_substantive_versions(self):
        for meaning, expected in (("editorial", 1), ("substantive", 2)):
            with self.subTest(meaning=meaning):
                obs = self.observation("Note")
                req = self.request(obs)
                req["review"]["meaning"] = meaning
                result = self.ws.lumos_plan(req, actor=self.actor, key=meaning)
                self.assertEqual(result["record"]["after"]["content_version"], expected)
                if meaning == "substantive":
                    self.assertIn("v2 ·", result["record"]["after"]["body"])
                else:
                    self.assertNotIn("v2 ·", result["record"]["after"]["body"])

    def test_note_metadata_and_initial_baseline(self):
        obs = self.observation("Note")
        req = self.request(obs, {"note_type": "资料"})
        req["review"]["meaning"] = "substantive"
        self.assertEqual(self.ws.lumos_plan(req, actor=self.actor, key="metadata")["record"]["after"]["content_version"], 1)
        obs = self.observation("Note")
        obs["pages"][0]["values"]["content_version"] = None
        result = self.ws.lumos_plan(self.request(obs), actor=self.actor, key="baseline")
        self.assertEqual(result["record"]["after"]["content_version"], 1)
        self.assertIn("v1 ·", result["record"]["after"]["body"])

    def test_prevent_manual_version_and_history_erasure(self):
        obs = self.observation("Note")
        self.fails(lambda: self.ws.lumos_plan(self.request(obs, {"content_version": 99}), actor=self.actor, key="bad"))
        obs["pages"][0]["values"]["body"] += "\n\n## 版本记录\nv1 · 初始版本\n"
        self.fails(lambda: self.ws.lumos_plan(self.request(obs), actor=self.actor, key="erasure"))

    def create_request(self, kind):
        obs = self.observation(kind, False)
        changes = {"title": "独立的新事项"}
        sections = {"Task": {"当前情况": "需要复核场景，尚未承诺完成日期。"},
                    "Note": {"要点": "新的独立资料，结论未验证。"},
                    "Project": {"当前进展": "多个事项分别推进，尚无产品交付承诺。"}}[kind]
        if kind == "Project":
            changes.update(status="未启动", parent_ids=[self.project])
        else:
            changes["project_ids"] = [self.project]
        req = self.request(obs, changes, True)
        req["sections"] = sections
        if kind == "Project":
            req["policy"] = {"task_loses_view": True, "view_loss": "需要持续分开审视通用能力路线与当前交付风险", "independent_report": True,
                "report_reason": "每次阶段汇报分别说明平台能力及其采用情况", "parallel_items": ["建立验证框架", "收敛跨产品接口"],
                "reuse_review": {}, "boundary": {"goal": "稳定共用能力", "includes": "接口和验证框架", "excludes": "单个产品临时交付", "review_at": "首个使用方接入后复盘"}}
        return obs, req

    def test_project_creation_requires_explicit_status_review(self):
        obs, req = self.create_request("Project")
        obs["catalog"]["template"]["values"]["status"] = "已结束"
        req["observation_ref"] = self.capture(obs)
        del req["changes"]["status"]
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="missing-status"))
        req["changes"]["status"] = None
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="unexplained-null"))
        req["review"]["status_reason"] = "只有历史资料，尚不能判断当前状态；向用户说明待明确。"
        result = self.ws.lumos_plan(req, actor=self.actor, key="unknown-status")
        self.assertIsNone(result["record"]["after"]["status"])

    def test_three_types_create_default_template_fill_and_restart(self):
        for kind in TYPES:
            with self.subTest(kind=kind):
                obs, req = self.create_request(kind)
                result = self.ws.lumos_plan(req, actor=self.actor, key=kind)
                obs["marker_search"] = {"marker": result["record"]["marker"], "complete": True, "page_ids": []}
                attempt = self.advance(obs, kind)
                self.assertEqual(attempt["calls"][0]["arguments"]["pages"][0]["template_id"], obs["catalog"]["template"]["id"])
                apply_calls(obs, attempt["calls"])
                ready = self.advance(obs, kind, False)
                self.assertEqual(ready["record"]["state"], "ready")
                self.assertFalse(ready["remote_verified"])
                self.ws = Workspace(self.ws.path)
                fill = self.advance(obs, kind)
                apply_calls(obs, fill["calls"])
                self.assertTrue(self.advance(obs, kind, False)["remote_verified"])
                body = obs["pages"][0]["values"]["body"]
                for heading in req["sections"]:
                    self.assertEqual(body.count("## " + heading), 1)
                if kind == "Project":
                    self.assertIn("结束或复盘节点：首个使用方接入后复盘", body)
                if kind == "Note":
                    self.assertEqual(body.count("v1 ·"), 1)

    def test_creation_loss_and_async_template_never_recreate(self):
        obs, req = self.create_request("Task")
        r = self.ws.lumos_plan(req, actor=self.actor, key="plan")
        obs["marker_search"] = {"marker": r["record"]["marker"], "complete": True, "page_ids": []}
        attempt_req = {"operation_key": "plan", "expected_version": 1, "observation_ref": self.capture(obs)}
        attempted = self.ws.lumos_attempt(attempt_req, actor=self.actor, key="attempt")
        self.assertFalse(self.ws.lumos_attempt(attempt_req, actor=self.actor, key="attempt")["dispatch"])
        self.assertEqual(self.advance(obs, attempt=False)["record"]["state"], "unknown")
        self.fails(lambda: self.advance(obs), "conflict")
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="duplicate"), "conflict")
        apply_calls(obs, attempted["calls"])
        body = obs["pages"][0]["values"]["body"]
        obs["pages"][0]["values"]["body"] = ""
        self.assertEqual(self.advance(obs, attempt=False)["record"]["state"], "unknown")
        obs["pages"][0]["values"]["body"] = body
        self.assertEqual(self.advance(obs, attempt=False)["record"]["state"], "ready")

    def test_marker_collision_and_default_template_drift(self):
        for scenario in ("collision", "template", "inventory"):
            obs, req = self.create_request("Task")
            r = self.ws.lumos_plan(req, actor=self.actor, key=scenario)
            obs["marker_search"] = {"marker": r["record"]["marker"], "complete": True, "page_ids": []}
            if scenario == "collision":
                obs["marker_search"]["page_ids"] = [str(uuid4()), str(uuid4())]
            elif scenario == "template":
                obs["catalog"]["template"]["id"] = str(uuid4())
            else:
                obs["candidates"]["items"] = [candidate(str(uuid4()), "独立的新事项", self.project)]
            result = self.advance(obs, scenario)
            self.assertEqual(result["record"]["state"], "conflict")
            self.assertFalse(result["dispatch"])

    def test_project_granularity_and_hierarchy_are_enforced(self):
        for key, value in (("task_loses_view", False), ("independent_report", False), ("parallel_items", ["持续三个月"]), ("view_loss", "")):
            obs, req = self.create_request("Project")
            req["policy"][key] = value
            self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key=key))
        obs, req = self.create_request("Project")
        obs["projects"][0]["parent_ids"] = [self.project]
        req["observation_ref"] = self.capture(obs)
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="cycle"))
        obs, req = self.create_request("Project")
        obs["candidates"]["items"] = [candidate(str(uuid4()), "已有长期工作线", self.project)]
        req["observation_ref"] = self.capture(obs)
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="unreviewed"))

    def test_reuse_missing_template_and_incomplete_inventory(self):
        for scenario in ("duplicate", "missing_template", "missing_marker", "incomplete"):
            obs, req = self.create_request("Task")
            if scenario == "duplicate":
                obs["candidates"]["items"] = [candidate(str(uuid4()), "独立的新事项", self.project)]
            elif scenario == "missing_template":
                obs["catalog"]["template"] = None
            elif scenario == "missing_marker":
                del obs["catalog"]["fields"]["marker"]
                del obs["catalog"]["template"]["values"]["marker"]
            else:
                obs["candidates"]["complete"] = False
            req["observation_ref"] = self.capture(obs)
            self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key=scenario), "conflict" if scenario == "duplicate" else "validation")

    def test_user_edit_before_fill_and_scope_checks(self):
        obs, req = self.create_request("Task")
        r = self.ws.lumos_plan(req, actor=self.actor, key="plan")
        obs["marker_search"] = {"marker": r["record"]["marker"], "complete": True, "page_ids": []}
        apply_calls(obs, self.advance(obs)["calls"])
        self.advance(obs, attempt=False)
        obs["pages"][0]["values"]["body"] += "用户的新内容"
        self.assertEqual(self.advance(obs)["record"]["state"], "conflict")
        obs = self.observation()
        obs["catalog"]["data_source_id"] = str(uuid4())
        self.fails(lambda: self.ws.lumos_match({"observation_ref": self.capture(obs), "query": {"text": "定位"}}), "forbidden")

    def test_partial_note_repair_keeps_original_version(self):
        obs = self.observation("Note")
        req = self.request(obs)
        req["review"]["meaning"] = "substantive"
        self.ws.lumos_plan(req, actor=self.actor, key="plan")
        calls = self.advance(obs)["calls"]
        apply_calls(obs, calls[:1])
        self.assertEqual(obs["pages"][0]["values"]["content_version"], 2)
        unknown = self.advance(obs, attempt=False)
        repair = {"operation_key": "plan", "expected_version": unknown["record"]["version"],
                  "observation_ref": self.capture(obs), "rejection_ref": self.capture("Definite content validation rejection; no pending request"),
                  "reason": "Properties applied; content rejected before execution"}
        self.assertFalse(self.ws.lumos_repair(repair, actor=self.actor, key="repair")["dispatch"])
        calls = self.advance(obs)["calls"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["arguments"]["command"], "update_content")
        apply_calls(obs, calls)
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])
        self.assertEqual(obs["pages"][0]["values"]["content_version"], 2)

    def test_cli_and_legacy_workflow_cannot_dispatch_lumos(self):
        obs = self.observation()
        self.ws.lumos_plan(self.request(obs), actor=self.actor, key="plan")
        self.fails(lambda: self.ws.notion_attempt({"operation_key": "plan", "expected_version": 1,
            "observation_ref": self.capture(obs)}, actor=self.actor, key="wrong"), "forbidden")
        path = Path(self.temp.name) / "match.json"
        path.write_text(json.dumps({"observation_ref": self.capture(obs), "query": {"text": "定位回归验证", "project_id": self.project}}), encoding="utf-8")
        result = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(self.ws.path), "lumos-match", "--file", str(path)],
                                timeout=15, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "matched")

    def test_negated_reference_is_not_a_unique_identity(self):
        obs = self.observation()
        result = self.ws.lumos_match({"observation_ref": self.capture(obs),
            "query": {"text": "不是定位回归验证，是另一个事项", "project_id": self.project}})
        self.assertIsNone(result["page_id"])
        self.assertIn(obs["pages"][0]["page_id"], result["candidates"])

    def test_semantic_selection_cannot_override_explicit_context(self):
        obs = self.observation()
        req = self.request(obs)
        req["query"]["page_id"] = str(uuid4())
        req["selection"] = {"page_id": obs["pages"][0]["page_id"], "reason": "sounds similar", "refs": [self.user]}
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="override"), "conflict")

    def test_manual_note_changes_are_compared_with_adopted_snapshot(self):
        obs = self.observation("Note")
        self.ws.lumos_plan(self.request(obs), actor=self.actor, key="first")
        apply_calls(obs, self.advance(obs, "first")["calls"])
        self.advance(obs, "first", False)
        pid = obs["pages"][0]["page_id"]
        self.assertEqual(self.ws.lumos_context(pid)["adopted"]["values"]["content_version"], 1)
        obs["pages"][0]["values"]["body"] = "用户直接补充新验证结论：仅遮挡条件下失败。"
        req = self.request(obs)
        req["changes"] = {}
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="second"))
        req["review"]["observed_meaning"] = "substantive"
        result = self.ws.lumos_plan(req, actor=self.actor, key="second")
        self.assertEqual(result["record"]["after"]["content_version"], 2)
        self.assertIn("用户直接补充", result["record"]["after"]["body"])
        apply_calls(obs, self.advance(obs, "second")["calls"])
        self.advance(obs, "second", False)
        self.assertEqual(self.ws.lumos_context(pid)["adopted"]["values"]["content_version"], 2)
        obs["pages"][0]["values"]["content_version"] = 1
        req = self.request(obs)
        req["changes"] = {}
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="regression"), "conflict")

    def test_noop_note_adoption_checks_concurrent_content_and_metadata(self):
        for field, value in (("body", "人工新增结论"), ("title", "人工改名"),
                             ("note_type", "资料"), ("content_version", 2), ("project_ids", [])):
            with self.subTest(field=field):
                obs = self.observation("Note")
                req = self.request(obs)
                req["changes"] = {}
                self.ws.lumos_plan(req, actor=self.actor, key=field)
                obs["pages"][0]["values"][field] = value
                result = self.advance(obs, field)
                self.assertEqual(result["record"]["state"], "conflict")
                self.assertFalse(result["remote_verified"])
                self.assertFalse(result["dispatch"])
                self.assertIsNone(self.ws.lumos_context(obs["pages"][0]["page_id"])["adopted"])

    def test_noop_note_adoption_preserves_baseline_for_version_review(self):
        obs = self.observation("Note")
        req = self.request(obs)
        req["changes"] = {}
        self.ws.lumos_plan(req, actor=self.actor, key="baseline")
        result = self.advance(obs, "baseline")
        self.assertTrue(result["remote_verified"])
        self.assertFalse(result["dispatch"])
        pid = obs["pages"][0]["page_id"]
        adopted = self.ws.lumos_context(pid)["adopted"]
        req = self.request(obs)
        req["changes"] = {}
        self.ws.lumos_plan(req, actor=self.actor, key="stale-adoption")
        obs["pages"][0]["values"]["body"] = "用户新增实质结论，需要复核版本。"
        self.assertEqual(self.advance(obs, "stale-adoption")["record"]["state"], "conflict")
        self.assertEqual(self.ws.lumos_context(pid)["adopted"], adopted)
        req = self.request(obs)
        req["changes"] = {}
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="replan"))
        req["review"]["observed_meaning"] = "substantive"
        result = self.ws.lumos_plan(req, actor=self.actor, key="replan")
        self.assertEqual(result["record"]["after"]["content_version"], 2)

    def test_template_heading_changes_are_used_and_missing_sections_stop(self):
        obs, req = self.create_request("Task")
        obs["catalog"]["template"]["values"]["body"] = "引导说明\n\n## 工作摘要\n\n## 新增检查\n保留此项\n"
        req["observation_ref"] = self.capture(obs)
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="missing"))
        req["sections"] = {"工作摘要": "用新模板整理内容"}
        result = self.ws.lumos_plan(req, actor=self.actor, key="current")
        self.assertIn("新增检查\n保留此项", result["record"]["after"]["body"])
        self.assertIn("引导说明", result["record"]["after"]["body"])

    def test_unrelated_task_properties_survive_and_content_conflicts_stop(self):
        obs = self.observation()
        self.ws.lumos_plan(self.request(obs), actor=self.actor, key="first")
        obs["pages"][0]["values"]["priority"] = "高"
        calls = self.advance(obs, "first")["calls"]
        apply_calls(obs, calls)
        self.assertEqual(obs["pages"][0]["values"]["priority"], "高")
        self.assertTrue(self.advance(obs, "first", False)["remote_verified"])
        req = self.request(obs, {"body": "下一次文字整理"})
        self.ws.lumos_plan(req, actor=self.actor, key="second")
        obs["pages"][0]["values"]["body"] += "新人工编辑"
        result = self.advance(obs, "second")
        self.assertEqual(result["record"]["state"], "conflict")
        self.assertFalse(result["dispatch"])

    def test_partial_repair_rejects_human_changes(self):
        obs = self.observation()
        self.ws.lumos_plan(self.request(obs), actor=self.actor, key="plan")
        self.advance(obs)
        self.advance(obs, attempt=False)
        obs["pages"][0]["values"]["body"] = "用户再次修改，不可覆盖"
        req = {"operation_key": "plan", "expected_version": 3, "observation_ref": self.capture(obs),
               "rejection_ref": self.capture("explicit rejection"), "reason": "known rejection"}
        self.fails(lambda: self.ws.lumos_repair(req, actor=self.actor, key="repair"), "conflict")

    def test_concurrent_attempts_only_one_dispatches(self):
        from concurrent.futures import ThreadPoolExecutor
        obs = self.observation()
        self.ws.lumos_plan(self.request(obs), actor=self.actor, key="plan")
        refs = [self.capture(obs), self.capture(obs)]
        def run(i):
            try:
                return self.ws.lumos_attempt({"operation_key": "plan", "expected_version": 1, "observation_ref": refs[i]},
                    actor=self.actor, key=f"attempt-{i}")["dispatch"]
            except WorkloomError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(run, range(2))), [True, "version_conflict"])

    def test_readback_normalizes_paragraphs_but_not_code(self):
        from workloom.lumos import _equal
        self.assertTrue(_equal("body", "## 要点\n\nA\nB\n", "## 要点\n<p />\n\nA<br />B\n"))
        self.assertFalse(_equal("body", "```\na<br />b\n```", "```\na\nb\n```"))
        self.assertFalse(_equal("body", "字面量 \u0060<br />\u0060", "字面量 \u0060\n\u0060"))

    def test_inline_code_readback_verifies_without_rewriting(self):
        obs = self.observation()
        body = "来源：`docs/backlog.md`；保留 `a  b`。"
        self.ws.lumos_plan(self.request(obs, {"body": body}), actor=self.actor, key="plan")
        apply_calls(obs, self.advance(obs)["calls"])
        obs["pages"][0]["values"]["body"] = "来源：<code>docs/backlog.md</code>；保留 <code>a b</code>。"
        self.assertEqual(self.advance(obs, attempt=False)["record"]["state"], "unknown")
        obs["pages"][0]["values"]["body"] = "来源：<code>docs/backlog.md</code>；保留 <code>a  b</code>。"
        result = self.advance(obs, attempt=False)
        self.assertTrue(result["remote_verified"])
        self.assertFalse(result["dispatch"])

    def test_heading_and_page_mention_readback_recovers_without_dispatch(self):
        obs = self.observation()
        url = "https://app.notion.com/p/" + uuid4().hex
        body = f'## 当前进展\n参见 <mention url="{url}">简称</mention>。\n\n仍待验证。'
        self.ws.lumos_plan(self.request(obs, {"body": body}), actor=self.actor, key="plan")
        apply_calls(obs, self.advance(obs)["calls"])
        observed = body.replace("进展\n", "进展\n\n").replace("简称", "完整任务名称")
        obs["pages"][0]["values"]["body"] = observed.replace(url, "https://app.notion.com/p/" + uuid4().hex)
        self.assertEqual(self.advance(obs, attempt=False)["record"]["state"], "unknown")
        obs["pages"][0]["values"]["body"] = observed
        result = self.advance(obs, attempt=False)
        self.assertTrue(result["remote_verified"])
        self.assertFalse(result["dispatch"])

    def test_render_equivalence_keeps_paragraphs_code_and_nonpage_links(self):
        from workloom.lumos import _equal
        tag = '<mention url="https://app.notion.com/p/' + uuid4().hex + '">'
        for left, right in (
            ("第一段\n\n第二段", "第一段\n第二段"),
            ("```\n## 标题\n文字\n```", "```\n## 标题\n\n文字\n```"),
            ("    ## 标题\n    文字", "    ## 标题\n\n    文字"),
            (f'`{tag}A</mention>`', f'`{tag}B</mention>`'),
            (f'\\{tag}A</mention>', f'\\{tag}B</mention>'),
            (f'{tag}<b>A</b></mention>', f'{tag}<b>B</b></mention>'),
            ('<mention url="https://example.com/p/abc">A</mention>', '<mention url="https://example.com/p/abc">B</mention>'),
            ('<mention url="user://abc">A</mention>', '<mention url="user://abc">B</mention>'),
        ):
            with self.subTest(left=left):
                self.assertFalse(_equal("body", left, right))

    def test_nested_mentions_remain_unknown_when_inner_label_changes(self):
        from workloom.lumos import _equal
        tag = '<mention url="https://app.notion.com/p/' + uuid4().hex + '">'
        for outer in (tag, '<mention url="user://example">'):
            for separator in ('', '\n'):
                body = outer + separator + tag + 'original</mention></mention>'
                changed = body.replace('original', 'changed')
                self.assertFalse(_equal("body", body, changed))
        obs = self.observation()
        self.ws.lumos_plan(self.request(obs, {"body": body}), actor=self.actor, key="nested")
        apply_calls(obs, self.advance(obs, "nested")["calls"])
        obs["pages"][0]["values"]["body"] = changed
        result = self.advance(obs, "nested", attempt=False)
        self.assertEqual(result["record"]["state"], "unknown")
        self.assertFalse(result["remote_verified"])
        self.assertFalse(result["dispatch"])

    def test_inline_code_normalization_preserves_literal_boundaries(self):
        from workloom.lumos import _equal
        for left, right in (
            ("```\n`name`\n```", "```\n<code>name</code>\n```"),
            ("~~~\n`name`\n~~~", "~~~\n<code>name</code>\n~~~"),
            ("    `name`", "    <code>name</code>"),
            ("\\`name`", "<code>name</code>"),
            ("``name``", "<code>name</code>"),
            ("`<br />`", "<code><br /></code>"),
            ("<code><br /></code>", "<code>\n</code>"),
            ("<code>`name`</code>", "<code><code>name</code></code>"),
            ("~~~ `name`\ntext\n~~~", "~~~ <code>name</code>\ntext\n~~~"),
            ("`a & b`", "<code>a &amp; b</code>"),
            ("`name`", "name"),
        ):
            with self.subTest(left=left):
                self.assertFalse(_equal("body", left, right))

    def test_root_and_child_share_creation_policy_without_count_quota(self):
        obs, req = self.create_request("Project")
        req["changes"].update(parent_ids=[])
        policy = req["policy"]
        req["policy"] = None
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="overview"))
        req["policy"] = policy
        self.assertEqual(self.ws.lumos_plan(req, actor=self.actor, key="overview")["record"]["state"], "planned")
        # A separate bound workspace is unnecessary: terminal conflict releases the create scope.
        marker = self.ws.notion_operation("overview")["record"]["marker"]
        obs["marker_search"] = {"marker": marker, "complete": True, "page_ids": [str(uuid4()), str(uuid4())]}
        self.advance(obs, "overview")
        obs, req = self.create_request("Project")
        for i in range(6):
            item = candidate(str(uuid4()), f"既有稳定工作线{i}", self.project)
            obs["candidates"]["items"].append(item)
            req["policy"]["reuse_review"][item["page_id"]] = "目标与汇报视角不同，无法合理容纳新目标"
        req["observation_ref"] = self.capture(obs)
        self.assertEqual(self.ws.lumos_plan(req, actor=self.actor, key="seventh")["record"]["state"], "planned")

    def test_project_rewrite_requires_boundary_review(self):
        obs = self.observation("Project")
        req = self.request(obs)
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="plan"))
        req["review"]["scope_preserved"] = True
        self.assertEqual(self.ws.lumos_plan(req, actor=self.actor, key="plan")["record"]["state"], "planned")

    def test_project_status_and_parent_edit_without_legacy_fields(self):
        obs = self.observation("Project")
        parent = str(uuid4())
        obs["projects"].append({"page_id": parent, "parent_ids": [self.project]})
        req = self.request(obs, {"status": "暂停", "parent_ids": [parent]})
        req["review"]["scope_preserved"] = True
        self.ws.lumos_plan(req, actor=self.actor, key="plan")
        dispatched = self.advance(obs)
        props = dispatched["calls"][0]["arguments"]["properties"]
        self.assertEqual(set(props), {"status", "parent_ids"})
        apply_calls(obs, dispatched["calls"])
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])

    def test_project_parent_cycle_missing_ancestor_and_multiple_parents_rejected(self):
        for case in ("self", "cycle", "missing", "multiple"):
            with self.subTest(case=case):
                obs = self.observation("Project")
                target = obs["pages"][0]["page_id"]
                parent = str(uuid4())
                obs["projects"].append({"page_id": parent, "parent_ids": [self.project]})
                parents = [parent]
                if case == "self":
                    parents = [target]
                elif case == "cycle":
                    obs["projects"][0]["parent_ids"] = [target]
                elif case == "missing":
                    obs["projects"][0]["parent_ids"] = [str(uuid4())]
                else:
                    parents.append(self.project)
                req = self.request(obs, {"parent_ids": parents})
                req["review"]["scope_preserved"] = True
                self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key=case),
                           "forbidden" if case in ("self", "missing") else "validation")

    def test_parent_chain_change_checked_again_before_dispatch(self):
        obs = self.observation("Project")
        req = self.request(obs, {"status": "暂停"})
        req["review"]["scope_preserved"] = True
        self.ws.lumos_plan(req, actor=self.actor, key="plan")
        obs["projects"][0]["parent_ids"] = [obs["pages"][0]["page_id"]]
        self.fails(lambda: self.advance(obs))

    def test_task_start_date_uses_existing_date_encoding(self):
        obs = self.observation()
        obs["catalog"]["fields"]["start_on"] = {"name": "开始日期", "type": "date"}
        obs["catalog"]["template"]["values"]["start_on"] = None
        obs["pages"][0]["values"]["start_on"] = None
        self.ws.lumos_plan(self.request(obs, {"start_on": "2026-12-08"}), actor=self.actor, key="plan")
        dispatched = self.advance(obs)
        props = dispatched["calls"][0]["arguments"]["properties"]
        self.assertEqual(props["date:开始日期:start"], "2026-12-08")
        self.assertNotIn("date:关心日期:start", props)
        apply_calls(obs, dispatched["calls"])
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])

    def test_template_scope_truncation_and_embedded_material_preservation(self):
        obs, req = self.create_request("Task")
        obs["catalog"]["template"]["data_source_id"] = str(uuid4())
        req["observation_ref"] = self.capture(obs)
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="other-template"), "forbidden")
        obs, req = self.create_request("Task")
        obs["catalog"]["template"]["complete"] = False
        req["observation_ref"] = self.capture(obs)
        self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key="truncated"))
        obs = self.observation()
        obs["pages"][0]["values"]["body"] += '\n<page url="https://www.notion.so/child">保留子页</page>'
        self.fails(lambda: self.ws.lumos_plan(self.request(obs), actor=self.actor, key="delete-child"))

    def test_definite_creation_rejection_closes_without_retry(self):
        obs, req = self.create_request("Task")
        result = self.ws.lumos_plan(req, actor=self.actor, key="plan")
        obs["marker_search"] = {"marker": result["record"]["marker"], "complete": True, "page_ids": []}
        self.advance(obs)
        self.advance(obs, attempt=False)
        repair = {"operation_key": "plan", "expected_version": 3, "observation_ref": self.capture(obs),
                  "rejection_ref": self.capture("Connector validation error, no page created"), "reason": "No queued or pending remote execution"}
        result = self.ws.lumos_repair(repair, actor=self.actor, key="rejected")
        self.assertEqual(result["record"]["state"], "reconciled")
        self.assertFalse(result["dispatch"])
        self.assertFalse(result["remote_verified"])
        self.fails(lambda: self.advance(obs), "conflict")

    def test_ready_creation_blocks_legacy_page_writes(self):
        obs, req = self.create_request("Task")
        result = self.ws.lumos_plan(req, actor=self.actor, key="plan")
        obs["marker_search"] = {"marker": result["record"]["marker"], "complete": True, "page_ids": []}
        apply_calls(obs, self.advance(obs)["calls"])
        ready = self.advance(obs, attempt=False)
        snapshot = {"page_id": ready["record"]["page_id"], "kind": "page", "values": {"body": "old"}}
        legacy = {"baseline_ref": self.capture(snapshot), "changes": {"body": "other"}, "refs": [self.user], "reason": "competing host"}
        self.fails(lambda: self.ws.notion_maintenance_plan(legacy, actor=self.actor, key="legacy"), "conflict")

    def test_version_punctuation_is_significant_to_matching(self):
        obs = self.observation()
        obs["candidates"]["items"][0]["title"] = "固件1.2验证"
        result = self.ws.lumos_match({"observation_ref": self.capture(obs),
            "query": {"text": "固件12验证", "project_id": self.project}})
        self.assertIsNone(result["page_id"])

    def test_template_completion_is_required_even_when_content_exists(self):
        obs, req = self.create_request("Note")
        result = self.ws.lumos_plan(req, actor=self.actor, key="plan")
        obs["marker_search"] = {"marker": result["record"]["marker"], "complete": True, "page_ids": []}
        apply_calls(obs, self.advance(obs)["calls"])
        obs["pages"][0]["template_settled"] = False
        self.assertEqual(self.advance(obs, attempt=False)["record"]["state"], "unknown")
        obs["pages"][0]["template_settled"] = True
        self.assertEqual(self.advance(obs, attempt=False)["record"]["state"], "ready")

    def test_code_sample_headings_do_not_become_template_sections(self):
        from workloom.lumos import _section, _version_body
        original = "## 正文\n```md\n## 版本记录\nv2 · 示例\n```\n\n## 版本记录\nv1 · 初始\n\n## 附录\n保留\n"
        revised = _version_body(original, original, 2, "新结论")
        self.assertIn("v1 · 初始\nv2 · 新结论", revised)
        self.assertTrue(revised.endswith("## 附录\n保留\n"))
        self.assertIn("```md\n## 版本记录\nv2 · 示例\n```", revised)
        self.assertIn("## 附录\n新附录", _section(revised, "附录", "新附录"))

    def test_task_moved_to_another_project_conflicts_before_edit(self):
        obs = self.observation()
        self.ws.lumos_plan(self.request(obs), actor=self.actor, key="plan")
        obs["pages"][0]["values"]["project_ids"] = [str(uuid4())]
        result = self.advance(obs)
        self.assertEqual(result["record"]["state"], "conflict")
        self.assertFalse(result["dispatch"])

    def test_lumos_binding_respects_historical_task_scope(self):
        workspace = Workspace(Path(self.temp.name) / "legacy")
        workspace.initialize()
        binding = {"data_source_id": self.scope["Task"], "concern_property": "关心日期", "completed_property": "完成"}
        workspace._mutate({"operation": "notion_bind", "binding": binding}, self.actor, "old-bind",
                          lambda db: _record("notion_bind", binding))
        changed_scope = {**self.scope, "Task": str(uuid4())}
        self.fails(lambda: workspace.lumos_bind(changed_scope, actor=self.actor, key="wrong-scope"), "conflict")
        self.assertEqual(workspace.lumos_bind(self.scope, actor=self.actor, key="bind")["record"], self.scope)
        self.assertEqual(workspace.receipt("old-bind")["record"], binding)

    def test_lumos_edit_respects_a_pending_legacy_task_plan(self):
        obs = self.observation()
        page_id = obs["pages"][0]["page_id"]
        data_source_id = self.scope["Task"]
        baseline = self.capture({"page_id": page_id, "data_source_id": data_source_id,
                                 "concern_on": None, "completed": False, "progress": None})
        old = {"baseline_ref": baseline, "changes": {"completed": True}, "refs": [self.user]}
        record = {"operation_key": "old-plan", "version": 1, "state": "planned", "page_id": page_id,
                  "data_source_id": data_source_id, "baseline_ref": baseline, "refs": [self.user],
                  "before": {"completed": False}, "after": old["changes"], "observation_ref": None}
        self.ws._mutate({"operation": "notion_plan", "request": old}, self.actor, "old-plan",
                        lambda db: _record("notion_update", record))
        request = self.request(obs, {"completed": True})
        self.fails(lambda: self.ws.lumos_plan(request, actor=self.actor, key="new-plan"), "conflict")
        self.assertEqual(self.ws.notion_operation("old-plan")["record"], record)

    def test_stale_candidate_project_context_rejected_before_plan(self):
        for kind in ("Task", "Note", "Project"):
            for semantic in (False, True):
                with self.subTest(kind=kind, semantic=semantic):
                    obs = self.observation(kind)
                    moved_to = str(uuid4())
                    obs["projects"].append({"page_id": moved_to, "parent_ids": []})
                    relation = "parent_ids" if kind == "Project" else "project_ids"
                    obs["pages"][0]["values"][relation] = [moved_to]
                    req = self.request(obs)
                    if kind == "Project":
                        req["review"]["scope_preserved"] = True
                    if semantic:
                        req["selection"] = {"page_id": obs["pages"][0]["page_id"],
                            "reason": "Title matches, but project index is stale", "refs": [self.user]}
                    self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key=f"stale-{kind}-{semantic}"), "conflict")
        self.assertEqual(self.ws.notion_operations()["operations"], [])

    def test_adopted_legacy_observation_remains_readable_after_schema_change(self):
        from unittest.mock import patch
        from workloom.lumos import _document

        obs = self.observation("Note")
        self.ws.lumos_plan(self.request(obs), actor=self.actor, key="plan")
        apply_calls(obs, self.advance(obs)["calls"])
        legacy = deepcopy(obs)
        legacy["projects"] = [{"page_id": self.project, "level": "总览"}]
        # Simulate a previously verified receipt from the old observation contract.
        # Only fixture creation bypasses the new schema validator; persistence is real.
        with patch("workloom.lumos._observe", side_effect=_document):
            result = self.advance(legacy, attempt=False)
        pid = obs["pages"][0]["page_id"]
        adopted = self.ws.lumos_context(pid)["adopted"]
        self.assertEqual(adopted["values"], obs["pages"][0]["values"])
        self.assertEqual(adopted["observation_ref"], result["record"]["observation_ref"])
        req = self.request(obs, {"body": "新结论：已确认需要更多验证。"})
        req["review"]["meaning"] = "substantive"
        planned = self.ws.lumos_plan(req, actor=self.actor, key="new-plan")
        self.assertEqual(planned["record"]["after"]["content_version"], 2)
        # Historical evidence is readable, but it is not accepted as current input.
        self.fails(lambda: self.ws.lumos_match({"observation_ref": adopted["observation_ref"],
            "query": {"text": "定位回归验证"}}))

    def test_project_boundary_heading_uses_real_headings(self):
        for heading, prefix in (("# 目标与范围", ""),
                                ("## 工作范围", "```markdown\n## 目标与范围\n```\n")):
            with self.subTest(heading=heading):
                obs, req = self.create_request("Project")
                body = obs["catalog"]["template"]["values"]["body"]
                obs["catalog"]["template"]["values"]["body"] = prefix + body.replace("## 目标与范围", heading)
                req["observation_ref"] = self.capture(obs)
                result = self.ws.lumos_plan(req, actor=self.actor, key=str(uuid4()))
                self.assertIn("目标：" + req["policy"]["boundary"]["goal"], result["record"]["after"]["body"])
                # Each subcase uses its own data-source target to avoid pending-plan reuse.
                self.ws = Workspace(Path(self.temp.name) / str(uuid4()))
                self.ws.initialize()
                self.ws.lumos_bind(self.scope, actor=self.actor, key="bind")
                self.user = self.capture("Please organize these fictional records.", "conversation")

    def test_malformed_values_rejected_before_string_processing(self):
        for case in ("object_type", "selection", "create_title", "edit_title", "task_body", "note_body"):
            with self.subTest(case=case):
                if case == "create_title":
                    obs, req = self.create_request("Task")
                    req["changes"]["title"] = None
                else:
                    obs = self.observation("Note" if case == "note_body" else "Task")
                    req = self.request(obs)
                if case == "object_type":
                    obs["catalog"]["object_type"] = []
                    req["observation_ref"] = self.capture(obs)
                elif case == "selection":
                    req["selection"] = {"page_id": [], "reason": "invalid selection", "refs": [self.user]}
                elif case == "edit_title":
                    req["changes"]["title"] = []
                elif case.endswith("body"):
                    req["changes"]["body"] = []
                    req["review"]["meaning"] = "substantive"
                self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key=case))
        self.assertEqual(self.ws.notion_operations()["operations"], [])

    def test_malformed_observation_cli_returns_json_error(self):
        obs = self.observation()
        obs["catalog"]["object_type"] = []
        path = Path(self.temp.name) / "invalid.json"
        path.write_text(json.dumps({"observation_ref": self.capture(obs), "query": {"text": "fixture"}}), encoding="utf-8")
        result = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(self.ws.path),
            "lumos-match", "--file", str(path)], timeout=15, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(result.stdout)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "validation")
