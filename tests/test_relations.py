"""Synthetic reciprocal Notion relations and creation context, through Workspace."""
import unittest
from copy import deepcopy
from uuid import uuid4

from workloom.service import Workspace
from tests import test_lumos as helpers


class RelationTests(unittest.TestCase):
    setUp = helpers.LumosTests.setUp
    capture = helpers.LumosTests.capture
    observation = helpers.LumosTests.observation
    request = helpers.LumosTests.request
    advance = helpers.LumosTests.advance
    fails = helpers.LumosTests.fails
    create_request = helpers.LumosTests.create_request

    def linked(self, kind="Task", obs=None):
        obs = obs or self.observation(kind)
        name, peer, column, reverse = ("note_ids", "Note", "关联笔记", "关联任务") if kind == "Task" else (
            "task_ids", "Task", "关联任务", "关联笔记")
        obs["catalog"]["fields"][name] = {"name": column, "type": "relation",
            "data_source_id": self.scope[peer], "synced_property_name": reverse}
        obs["catalog"]["template"]["values"][name] = []
        for page in obs["pages"]:
            page["values"][name] = []
        obs["related"] = [{"page_id": str(uuid4()), "data_source_id": self.scope[peer], "complete": True,
            "property": {"name": reverse, "type": "relation", "data_source_id": self.scope[kind],
                         "synced_property_name": column}, "ids": [str(uuid4())]} for _ in range(2)]
        return obs, name

    def apply(self, obs, calls, sync=True):
        helpers.apply_calls(obs, calls)
        # Emulate Notion's reciprocal property, never a second client write.
        name = "note_ids" if obs["catalog"]["object_type"] == "Task" else "task_ids"
        column = obs["catalog"]["fields"][name]["name"]
        if sync and any(c["tool"] == "notion_notion_create_pages" or
                        column in c["arguments"].get("properties", {}) for c in calls):
            page = obs["pages"][0]
            for peer in obs["related"]:
                peer["ids"] = [pid for pid in peer["ids"] if pid != page["page_id"]]
                if peer["page_id"] in page["values"][name]:
                    peer["ids"].append(page["page_id"])

    def test_add_remove_from_either_side_only_writes_one_page(self):
        for kind in ("Task", "Note"):
            with self.subTest(kind=kind):
                obs, field = self.linked(kind)
                page = obs["pages"][0]
                old, new = obs["related"]
                page["values"][field] = [old["page_id"]]
                old["ids"].append(page["page_id"])
                unrelated = [p["ids"][0] for p in obs["related"]]
                req = self.request(obs, {field: [new["page_id"]]})
                req["review"]["meaning"] = "substantive"
                self.ws.lumos_plan(req, actor=self.actor, key=kind)
                attempt = self.advance(obs, kind)
                self.assertEqual(len(attempt["calls"]), 1)
                self.assertEqual(attempt["calls"][0]["arguments"]["page_id"], page["page_id"])
                self.apply(obs, attempt["calls"])
                self.assertTrue(self.advance(obs, kind, False)["remote_verified"])
                self.assertNotIn(page["page_id"], old["ids"])
                self.assertIn(page["page_id"], new["ids"])
                self.assertEqual([p["ids"][0] for p in obs["related"]], unrelated)
                if kind == "Note":
                    self.assertEqual(page["values"]["content_version"], 1)

    def test_reverse_delay_unknown_then_readback_without_redispatch(self):
        obs, field = self.linked()
        peer = obs["related"][0]
        self.ws.lumos_plan(self.request(obs, {field: [peer["page_id"]]}), actor=self.actor, key="plan")
        attempt = self.advance(obs)
        self.apply(obs, attempt["calls"], sync=False)
        self.assertEqual(self.advance(obs, attempt=False)["record"]["state"], "unknown")
        self.fails(lambda: self.advance(obs), "conflict")
        self.ws = Workspace(self.ws.path)
        peer["ids"].append(obs["pages"][0]["page_id"])
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])

    def test_removed_reverse_link_must_also_disappear(self):
        obs, field = self.linked()
        page = obs["pages"][0]
        peer = obs["related"][0]
        page["values"][field] = [peer["page_id"]]
        peer["ids"].append(page["page_id"])
        self.ws.lumos_plan(self.request(obs, {field: []}), actor=self.actor, key="plan")
        calls = self.advance(obs)["calls"]
        self.apply(obs, calls, sync=False)
        self.assertFalse(self.advance(obs, attempt=False)["remote_verified"])
        repair = {"operation_key": "plan", "expected_version": self.ws.notion_operation("plan")["record"]["version"],
            "observation_ref": self.capture(obs), "rejection_ref": self.capture("Definite rejection; no pending request"),
            "reason": "Inspect partial outcome without overwriting other links"}
        self.ws.lumos_repair(repair, actor=self.actor, key="repair")
        # Repair must retain original removed targets even when before == after.
        self.fails(lambda: self.advance(obs), "conflict")
        peer["ids"].remove(page["page_id"])
        self.assertTrue(self.advance(obs)["remote_verified"])

    def test_schema_scope_and_complete_reverse_required(self):
        for problem in ("wrong_ds", "one_way", "wrong_reverse", "truncated", "missing", "duplicate"):
            with self.subTest(problem=problem):
                obs, field = self.linked()
                peer = obs["related"][0]
                desired = [peer["page_id"]]
                code = "forbidden"
                if problem == "wrong_ds":
                    obs["catalog"]["fields"][field]["data_source_id"] = self.scope["Project"]
                elif problem == "one_way":
                    del obs["catalog"]["fields"][field]["synced_property_name"]
                    code = "validation"
                elif problem == "wrong_reverse":
                    peer["property"]["synced_property_name"] = "其他关联"
                elif problem == "truncated":
                    peer["complete"] = False
                    code = "validation"
                elif problem == "missing":
                    obs["related"] = []
                    code = "conflict"
                else:
                    desired *= 2
                    code = "validation"
                self.fails(lambda: self.ws.lumos_plan(self.request(obs, {field: desired}), actor=self.actor, key=problem), code)

    def test_concurrent_link_change_stops_but_other_peer_links_survive(self):
        for side in ("forward", "reverse", "unrelated"):
            obs, field = self.linked()
            peer = obs["related"][0]
            self.ws.lumos_plan(self.request(obs, {field: [peer["page_id"]]}), actor=self.actor, key=side)
            if side == "forward":
                obs["pages"][0]["values"][field] = [obs["related"][1]["page_id"]]
            elif side == "reverse":
                peer["ids"].append(obs["pages"][0]["page_id"])
            else:
                peer["ids"].append(str(uuid4()))
            result = self.advance(obs, side)
            self.assertEqual(result["dispatch"], side == "unrelated")
            if side != "unrelated":
                self.assertEqual(result["record"]["state"], "conflict")

    def test_relation_create_with_project_context_and_reverse_readback(self):
        for kind in ("Task", "Note"):
            obs, req = self.create_request(kind)
            obs, field = self.linked(kind, obs)
            del req["changes"]["project_ids"]
            req["project_id"] = self.project
            req["changes"][field] = [obs["related"][0]["page_id"]]
            req["observation_ref"] = self.capture(obs)
            helpers.review_task(obs, req)
            result = self.ws.lumos_plan(req, actor=self.actor, key=kind)
            self.assertEqual(result["record"]["after"]["project_ids"], [self.project])
            obs["marker_search"] = {"marker": result["record"]["marker"], "complete": True, "page_ids": []}
            self.apply(obs, self.advance(obs, kind)["calls"])
            self.assertEqual(self.advance(obs, kind, False)["record"]["state"], "ready")
            self.apply(obs, self.advance(obs, kind)["calls"])
            self.assertTrue(self.advance(obs, kind, False)["remote_verified"])

    def test_global_creation_does_not_inherit_a_stale_template_project(self):
        for kind in ("Task", "Note", "Project"):
            obs, req = self.create_request(kind)
            field = "parent_ids" if kind == "Project" else "project_ids"
            del req["changes"][field]
            obs["catalog"]["template"]["values"][field] = [self.project]
            req["observation_ref"] = self.capture(obs)
            helpers.review_task(obs, req)
            result = self.ws.lumos_plan(req, actor=self.actor, key=kind)
            self.assertEqual(result["record"]["after"][field], [])
            obs["marker_search"] = {"marker": result["record"]["marker"], "complete": True, "page_ids": []}
            helpers.apply_calls(obs, self.advance(obs, kind)["calls"])
            self.advance(obs, kind, False)
            helpers.apply_calls(obs, self.advance(obs, kind)["calls"])
            self.assertTrue(self.advance(obs, kind, False)["remote_verified"])
            self.assertEqual(obs["pages"][0]["values"][field], [])

    def test_creation_context_validated_and_never_moves_existing_object(self):
        for problem in ("missing_project", "conflicting_explicit", "malformed", "edit"):
            obs, req = self.create_request("Task")
            req["project_id"] = self.project
            code = "conflict"
            if problem == "missing_project":
                obs["projects"] = []
                code = "forbidden"
            elif problem == "conflicting_explicit":
                req["changes"]["project_ids"] = []
            elif problem == "malformed":
                req["changes"]["project_ids"] = 1
                code = "validation"
            else:
                obs = self.observation()
                req = self.request(obs)
                req["project_id"] = self.project
                code = "validation"
            req["observation_ref"] = self.capture(obs)
            self.fails(lambda: self.ws.lumos_plan(req, actor=self.actor, key=problem), code)

    def test_unrelated_edit_needs_no_extra_relation_reads(self):
        obs, field = self.linked()
        obs["pages"][0]["values"][field] = [obs["related"][0]["page_id"]]
        obs["related"] = []
        self.ws.lumos_plan(self.request(obs), actor=self.actor, key="plan")
        helpers.apply_calls(obs, self.advance(obs)["calls"])
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])

    def test_task_review_covers_old_and_new_related_objects(self):
        obs, field = self.linked()
        old, new = obs["related"]
        obs["pages"][0]["values"][field] = [old["page_id"]]
        old["ids"].append(obs["pages"][0]["page_id"])
        req = self.request(obs, {field: [new["page_id"]]})
        for kind in ("Project", "Note"):
            broken = deepcopy(req)
            broken["review"]["task"]["related"][kind].pop()
            self.fails(lambda: self.ws.lumos_plan(broken, actor=self.actor, key="missing-" + kind))
        broken = deepcopy(req)
        broken["review"]["task"]["related"]["Note"].append(broken["review"]["task"]["related"]["Note"][0])
        self.fails(lambda: self.ws.lumos_plan(broken, actor=self.actor, key="duplicate"))
        broken = deepcopy(req)
        del broken["review"]["task"][field]
        self.fails(lambda: self.ws.lumos_plan(broken, actor=self.actor, key="missing-note-field"))
        self.ws.lumos_plan(req, actor=self.actor, key="plan")
        self.apply(obs, self.advance(obs)["calls"])
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])

    def test_pending_relation_reserves_both_ends_including_maintenance(self):
        obs, field = self.linked()
        peer = obs["related"][0]
        self.ws.lumos_plan(self.request(obs, {field: [peer["page_id"]]}), actor=self.actor, key="plan")
        calls = self.advance(obs)["calls"]
        other, reverse = self.linked("Note")
        other["pages"][0]["page_id"] = peer["page_id"]
        other["candidates"]["items"][0]["page_id"] = peer["page_id"]
        self.fails(lambda: self.ws.lumos_plan(self.request(other, {reverse: [other["related"][0]["page_id"]]}),
            actor=self.actor, key="opposite"), "conflict")
        maintenance = {"baseline_ref": self.capture({"page_id": peer["page_id"], "kind": "page", "values": {"icon": None}}),
            "changes": {"icon": "📚"}, "refs": [self.user], "reason": "fictional explicit maintenance"}
        self.fails(lambda: self.ws.notion_maintenance_plan(maintenance, actor=self.actor, key="maintenance"), "conflict")
        self.apply(obs, calls)
        self.advance(obs, attempt=False)
        # Closed operations release reservations.
        self.ws.notion_maintenance_plan(maintenance, actor=self.actor, key="maintenance")

    def test_relation_order_does_not_change_membership_or_break_readback(self):
        obs, field = self.linked()
        ids = [p["page_id"] for p in obs["related"]]
        req = self.request(obs, {field: sorted(ids, reverse=True)})
        plan = self.ws.lumos_plan(req, actor=self.actor, key="plan")
        self.assertEqual(plan["record"]["request"], req)
        self.assertTrue(self.ws.lumos_plan(req, actor=self.actor, key="plan")["replayed"])
        self.apply(obs, self.advance(obs)["calls"])
        obs["pages"][0]["values"][field].reverse()
        self.assertTrue(self.advance(obs, attempt=False)["remote_verified"])
        req = self.request(obs, {field: list(reversed(ids)), "body": "文字整理"})
        result = self.ws.lumos_plan(req, actor=self.actor, key="text")
        self.assertEqual(result["record"]["relation_targets"], [])
        self.assertEqual(len(self.advance(obs, "text")["calls"]), 1)

    def test_predispatch_inconsistent_reverse_conflicts_without_unknown_lock(self):
        obs, field = self.linked()
        peer = obs["related"][0]
        self.ws.lumos_plan(self.request(obs, {field: [peer["page_id"]]}), actor=self.actor, key="plan")
        obs["pages"][0]["values"][field] = [peer["page_id"]]
        self.fails(lambda: self.advance(obs), "conflict")
        self.assertEqual(self.ws.notion_operation("plan")["record"]["state"], "planned")
        obs["pages"][0]["values"][field] = []
        self.assertTrue(self.advance(obs)["dispatch"])


if __name__ == "__main__":
    unittest.main()
