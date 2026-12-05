"""Fictional product loop; independent CLI processes and temporary data only."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="workloom-planning-") as directory:
        root = Path(directory)
        workspace = root / "workspace"

        def cli(*args):
            result = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(workspace), *args],
                                    cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15)
            if result.returncode:
                raise RuntimeError(result.stderr)
            return json.loads(result.stdout)

        def save(tid, operations, version=0):
            request = dict(topic_id=tid, expected_version=version, operations=operations)
            if version == 0:
                request["title"] = tid
            path = root / f"{tid}-{version}.json"
            path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            cli("validate", "--file", str(path))
            key = f"{tid}-{version}"
            receipt = cli("commit", "--file", str(path), "--actor", "agent:lumos:demo", "--key", key)
            assert cli("receipt", "--key", key)["verified"]
            assert cli("topic", tid)["version"] == version + 1
            return receipt["ref"]

        cli("init")
        source = root / "conversation.txt"
        source.write_bytes("虚构用户：优先完成 A 产品阶段交付，完成指定验收。\r\n".encode())
        receipt = cli("ingest", "--file", str(source), "--title", "虚构决定", "--kind", "conversation",
                      "--origin", "隔离演示中的完整虚构文本", "--actor", "human:demo", "--key", "source")
        assert cli("receipt", "--key", "source")["verified"]
        refs = [receipt["ref"]]
        approval = dict(op="add_claim", id="approved", kind="decision", text="虚构用户确认交付", refs=refs)

        def profile(kind, **values):
            return dict(op="set_profile", profile=dict(kind=kind, **values), refs=refs)

        def link(lid, relation, target):
            return dict(op="link_topic", id=lid, relation=relation, target=target, refs=refs)

        main_ref = save("delivery", [approval, profile("mainline", outcome="完成 A 产品阶段交付", acceptance="验收项通过",
            status="active", priority=1, confirmed_on="2026-11-30", decision_id="approved")])
        arch_ref = save("localization", [profile("architecture", scope="A 产品实验版本", current="基线算法",
            target="改善复杂场景定位稳定性", interfaces=["位姿输出", "质量状态"]), link("supports", "supports", main_ref)])
        save("product-a", [approval, profile("project", outcome="交付 A 产品算法", acceptance="指定场景验证通过",
            scope="实验版本", status="active", decision_id="approved"), link("main", "supports", main_ref),
            link("arch", "affects", arch_ref),
            dict(op="add_task", id="verify", title="验证场景", refs=refs, waiting_for="实验反馈", contact="验证联系人"),
            dict(op="set_checkpoint", objective="验证定位问题", outcome="完成方案分析", remaining="尚待实验反馈",
                 next_step="收到结果后核对验收条件", artifacts=[], refs=refs)])
        note = root / "method.md"
        note.write_bytes("# 虚构排查方法\r\n适用于 A 产品实验版本。\r\n".encode())
        captured = cli("capture-document", "--provider", "obsidian", "--file", str(note), "--locator", str(note.resolve()),
                       "--title", "排查方法", "--coverage", "完整指定笔记；无附件", "--actor", "agent:lumos:demo", "--key", "note1")
        assert cli("receipt", "--key", "note1")["verified"]
        save("method", [profile("knowledge", scope="A 产品实验版本", statement="待验证的排查方法", stage="candidate"),
                        captured["document_operation"], link("origin", "derived_from", arch_ref)])
        resume = cli("resume", "--today", "2026-11-30")
        assert resume["items"][0]["id"] == "delivery"
        project = cli("resume", "--today", "2026-11-30", "--topic", "product-a")["items"][0]
        assert project["ready"]["total"] == 0 and project["blocked"]["total"] == 1
        print("新会话恢复：主线是阶段交付，项目等待实验反馈，下次核对验收条件。")
        fp = resume["items"][0]["reminders"]["items"][0]["fingerprint"]
        save("delivery", [dict(op="ack_reminder", fingerprint=fp, until="2026-11-30",
                               response="演示用户：本轮先查看排查知识", refs=refs)], 1)
        assert cli("resume", "--today", "2026-11-30", "--topic", "delivery")["items"][0]["reminders"]["total"] == 0
        old_source = captured["receipt"]["source_id"]
        note.write_bytes("# 虚构排查方法\n新反馈要求复核适用条件。\n".encode())
        refreshed = cli("capture-document", "--provider", "obsidian", "--file", str(note), "--locator", str(note.resolve()),
                        "--title", "排查方法", "--coverage", "完整指定笔记；无附件", "--actor", "agent:lumos:demo", "--key", "note2")
        save("method", [refreshed["document_operation"]], 1)
        assert cli("topic", "method")["topic"]["profile"]["stage"] == "review"
        assert "实验版本" in cli("source", old_source)["text"]
        print("提醒暂缓已保存；知识刷新进入待复核，旧证据仍可读。全部数据位于临时目录。")


if __name__ == "__main__":
    main()
