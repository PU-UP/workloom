"""Fictional end-to-end example; every CLI invocation is a new process."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="workloom-demo-") as directory:
        scratch = Path(directory)
        workspace = scratch / "workspace"

        def cli(*args):
            result = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(workspace), *args],
                                    cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15)
            if result.returncode:
                raise RuntimeError(result.stderr)
            return json.loads(result.stdout)

        def ingest(filename, body, key, kind):
            source_file = scratch / filename
            source_file.write_bytes(body.encode("utf-8"))
            receipt = cli("ingest", "--file", str(source_file), "--title", filename, "--kind", kind,
                          "--origin", "虚构演示，仅包含本文件文字", "--actor", "human:demo", "--key", key)
            assert cli("receipt", "--key", key)["verified"]
            return receipt

        def submit(request, filename, key):
            request_file = scratch / filename
            request_file.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            assert cli("validate", "--file", str(request_file))["persisted"] is False
            receipt = cli("commit", "--file", str(request_file), "--actor", "agent:lumos:demo", "--key", key)
            assert cli("receipt", "--key", key)["sha256"] == receipt["sha256"]
            return receipt

        cli("init")
        first = ingest("first-input.txt", "演示用户：先做 CLI 原型。原约定 2026-12-03；内部计划 12-02；12-01 跟进。预算待决定。\r\n",
                       "input-1", "conversation")
        refs = [first["ref"]]
        initial = submit({"topic_id": "prototype", "title": "虚构原型计划", "expected_version": 0, "operations": [
            {"op": "set_summary", "text": "先做 CLI 原型，预算待决定。", "refs": refs},
            {"op": "add_claim", "id": "cli-first", "kind": "decision", "text": "先做 CLI 原型", "refs": refs},
            {"op": "add_task", "id": "prototype", "title": "完成 CLI 原型", "refs": refs,
             "original_due_on": "2026-12-03", "planned_for": "2026-12-02", "follow_up_on": "2026-12-01"},
            {"op": "add_question", "id": "budget", "text": "预算是多少？", "needs_user_decision": True, "refs": refs}]},
            "first-change.json", "plan-1")
        print("会话一：原文和主题 v1 已保存，回执已独立核验。")

        # No in-memory Workspace is reused. A new runtime recovers via the same public CLI.
        status = cli("status")
        index = cli("index")
        resumed = cli("topic", index["topics"][0]["id"])
        source_ref = resumed["topic"]["summary"]["refs"][0]
        exact = cli("source", source_ref["id"], "--start", str(source_ref["start"]), "--end", str(source_ref["end"]))
        assert exact["sha256"] == first["sha256"]
        assert cli("receipt", "--key", "plan-1")["verified"]
        assert status["open_tasks"] == 1 and status["pending_decisions"] == 1
        print("会话二：通过索引恢复 v1，确认一个未完成任务、一个待决定问题，并读回确切原文。")

        feedback = ingest("feedback.txt", "演示用户：方案调整为先验证持久化，再做 CLI；预算确定为 0 元。\n", "input-2", "feedback")
        assert cli("topic", "prototype")["topic"]["questions"]["budget"]["status"] == "open"
        feedback_refs = [feedback["ref"]]
        submit({"topic_id": "prototype", "expected_version": resumed["version"], "operations": [
            {"op": "supersede_claim", "id": "persistence-first", "supersedes": "cli-first", "kind": "decision",
             "text": "先验证持久化，再做 CLI", "refs": feedback_refs},
            {"op": "add_task", "id": "storage-check", "title": "验证持久化", "refs": feedback_refs},
            {"op": "update_task", "id": "prototype", "changes": {"depends_on": ["storage-check"], "refs": feedback_refs}},
            {"op": "answer_question", "id": "budget", "text": "预算 0 元", "refs": feedback_refs},
            {"op": "set_summary", "text": "先验证持久化，再完成 CLI；预算 0 元。", "refs": feedback_refs}]},
            "second-change.json", "plan-2")
        print("反馈已保存；显式替代旧方案并回答预算问题，新增任务依赖。")

        completion = ingest("acceptance.txt", "演示用户：持久化和 CLI 原型均已验收，实际完成日期为 2026-12-02。\n",
                            "input-3", "feedback")
        completion_refs = [completion["ref"]]
        final = submit({"topic_id": "prototype", "expected_version": 2, "operations": [
            *[{"op": "update_task", "id": tid, "changes": {"status": "done", "completed_on": "2026-12-02",
               "completion": {"reason": "用户明确确认验收", "refs": completion_refs}, "refs": completion_refs}}
              for tid in ("storage-check", "prototype")],
            {"op": "set_summary", "text": "持久化与 CLI 原型已验收，预算问题已回答。", "refs": completion_refs}]},
            "final-change.json", "plan-3")

        current = cli("topic", "prototype")
        old = cli("topic", "prototype", "--version", "1")
        assert old["topic"]["claims"]["cli-first"]["status"] == "active"
        assert current["topic"]["claims"]["cli-first"]["superseded_by"] == "persistence-first"
        assert current["topic"]["tasks"]["prototype"]["original_due_on"] == "2026-12-03"
        assert current["topic"]["tasks"]["prototype"]["completed_on"] == "2026-12-02"
        assert cli("status")["open_tasks"] == 0
        assert cli("status")["open_questions"] == 0

        replay = cli("commit", "--file", str(scratch / "first-change.json"), "--actor", "agent:lumos:demo", "--key", "plan-1")
        assert replay["receipt_id"] == initial["receipt_id"] and replay["current_version"] == 3
        assert replay["version"] == 1 and replay["replayed"]
        print(json.dumps({"demo_passed": True, "final_version": current["version"], "verified": final["verified"],
                          "history_versions": len(cli("history", "prototype")["versions"]),
                          "old_request_replay_target": replay["version"], "current_version": replay["current_version"],
                          "isolation": "TemporaryDirectory; no real workspace accessed"}, ensure_ascii=False, indent=2))
    print("隔离演示结束，临时文件已清理。")


if __name__ == "__main__":
    main()
