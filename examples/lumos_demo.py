"""Separate-process Lumos creation/edit demo with a fake connector, no Notion access."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="workloom-lumos-") as directory:
        base = Path(directory)
        actor = "agent:lumos:demo"

        def cli(*args):
            result = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(base / "space"), *args],
                                    cwd=ROOT, timeout=15, capture_output=True, encoding="utf-8")
            if result.returncode:
                raise RuntimeError(result.stderr)
            return json.loads(result.stdout)

        def file(value):
            path = base / (str(uuid4()) + ".json")
            path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            return str(path)

        def capture(value, kind="document"):
            path = base / (str(uuid4()) + ".txt")
            path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding="utf-8")
            return cli("ingest", "--file", str(path), "--title", "fictional demo", "--kind", kind,
                       "--origin", "isolated fake connector, not real work", "--actor", actor, "--key", str(uuid4()))["ref"]

        def write(command, request, key):
            return cli(command, "--file", file(request), "--actor", actor, "--key", key)

        cli("init")
        scope = {name: str(uuid4()) for name in ("Task", "Project", "Note")}
        project = str(uuid4())
        write("lumos-bind", scope, "bind")
        user = capture("创建一篇独立资料笔记，后续补充验证结论。", "conversation")
        fields = {"title": {"name": "名称", "type": "title"}, "note_type": {"name": "类型", "type": "select", "options": ["资料", "验证"]},
                  "content_version": {"name": "内容版本", "type": "number"},
                  "project_ids": {"name": "Workloom Projects", "type": "relation", "data_source_id": scope["Project"]},
                  "marker": {"name": "Lumos 写入标记", "type": "rich_text"}}
        default = {"title": "【Note】", "note_type": None, "content_version": 1, "project_ids": [], "marker": None,
                   "body": "## 要点\n\n## 正文\n\n## 版本记录\nv1 · 初始版本\n"}
        template = {"id": str(uuid4()), "data_source_id": scope["Note"], "complete": True, "values": default}
        obs = {"catalog": {"object_type": "Note", "data_source_id": scope["Note"], "fields": fields, "template": template},
               "candidates": {"complete": True, "items": []}, "projects": [{"page_id": project, "parent_ids": []}],
               "pages": [], "marker_search": None}

        def step(key, attempt):
            current = cli("notion-operation", "--key", key)["record"]
            return write("lumos-attempt" if attempt else "lumos-verify", {"operation_key": key,
                "expected_version": current["version"], "observation_ref": capture(obs)}, str(uuid4()))

        def fake_execute(calls):
            for call in calls:
                args = call["arguments"]
                if call["tool"] == "notion_notion_create_pages":
                    data = args["pages"][0]
                    assert data["template_id"] == template["id"]
                    obs["pages"] = [{"page_id": str(uuid4()), "data_source_id": scope["Note"], "complete": True,
                                     "template_settled": True, "values": deepcopy(default)}]
                    obs["marker_search"]["page_ids"] = [obs["pages"][0]["page_id"]]
                    properties = data["properties"]
                else:
                    assert args["page_id"] == obs["pages"][0]["page_id"]
                    properties = args.get("properties", {})
                    if args["command"] == "update_content":
                        for update in args["content_updates"]:
                            current = obs["pages"][0]["values"]["body"]
                            assert current.count(update["old_str"]) == 1
                            obs["pages"][0]["values"]["body"] = current.replace(update["old_str"], update["new_str"], 1)
                for name, spec in fields.items():
                    if spec["name"] in properties:
                        value = properties[spec["name"]]
                        if spec["type"] == "relation":
                            value = [str(UUID(url.rsplit("/", 1)[1])) for url in value]
                        obs["pages"][0]["values"][name] = value

        created = write("lumos-plan", {"mode": "create", "observation_ref": capture(obs), "refs": [user],
            "review": {"meaning": "substantive", "summary": "建立当前资料基线"}, "reuse_reason": "完整候选中没有该独立资料",
            "changes": {"title": "虚构验证资料", "note_type": "资料", "project_ids": [project]},
            "sections": {"要点": "尚未验证", "正文": "保留适用范围和未决问题。"}}, "create")
        obs["marker_search"] = {"marker": created["record"]["marker"], "complete": True, "page_ids": []}
        fake_execute(step("create", True)["calls"])
        assert step("create", False)["record"]["state"] == "ready"
        fake_execute(step("create", True)["calls"])
        assert step("create", False)["remote_verified"]

        page = obs["pages"][0]
        obs["candidates"]["items"] = [{"page_id": page["page_id"], "title": page["values"]["title"],
            "aliases": [], "project_ids": [project], "summary": "虚构的独立验证资料"}]
        query = {"text": "虚构验证资料", "project_id": project}
        assert cli("lumos-match", "--file", file({"observation_ref": capture(obs), "query": query}))["status"] == "matched"
        update = capture("已获得部分验证结果，但不适用于遮挡场景。", "conversation")
        write("lumos-plan", {"mode": "edit", "observation_ref": capture(obs), "refs": [update], "query": query,
            "review": {"meaning": "substantive", "summary": "增加部分验证结果及适用范围限制"},
            "changes": {"body": page["values"]["body"].replace("尚未验证", "部分验证通过，不适用于遮挡场景")}}, "edit")
        fake_execute(step("edit", True)["calls"])
        assert step("edit", False)["remote_verified"]
        adopted = cli("lumos-context", page["page_id"])["adopted"]
        assert adopted["values"]["content_version"] == 2
        assert page["values"]["body"].count("## 版本记录") == 1
        print(json.dumps({"demo_passed": True, "default_template": "reused", "semantic_version": 2,
                          "separate_cli_processes": True, "remote": "fake connector", "isolation": "TemporaryDirectory"}))


if __name__ == "__main__":
    main()
