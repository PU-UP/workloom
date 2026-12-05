"""Isolated host simulation via separate CLI processes; never contacts Notion."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="workloom-notion-demo-") as directory:
        base = Path(directory)
        space = base / "space"

        def cli(*args):
            result = subprocess.run([sys.executable, "-m", "workloom", "--workspace", str(space), *args],
                                    cwd=ROOT, timeout=15, capture_output=True, encoding="utf-8")
            if result.returncode:
                raise RuntimeError(result.stderr)
            return json.loads(result.stdout)

        def mutate(command, body, key):
            path = base / f"{key}.json"
            path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
            return cli(command, "--file", str(path), "--actor", "agent:lumos:demo", "--key", key)

        def capture(body, key, kind="document"):
            path = base / f"{key}.txt"
            path.write_text(body, encoding="utf-8")
            return cli("ingest", "--file", str(path), "--title", key, "--kind", kind,
                       "--origin", "fictional host simulation, no network", "--actor", "agent:lumos:demo",
                       "--key", key)["ref"]

        cli("init")
        ds, page = str(uuid4()), str(uuid4())
        mutate("notion-bind", {"data_source_id": ds, "concern_property": "关心日期", "completed_property": "完成"}, "bind")
        remote = {"page_id": page, "data_source_id": ds, "concern_on": "2026-12-04", "completed": False, "progress": None}
        user = capture("Please review next Friday.", "user", "conversation")
        baseline = capture(json.dumps(remote), "baseline")
        mutate("notion-plan", {"baseline_ref": baseline, "changes": {"concern_on": "2026-12-11"}, "refs": [user]}, "plan")
        before = capture(json.dumps(remote), "before")
        request = {"operation_key": "plan", "expected_version": 1, "observation_ref": before}
        attempted = mutate("notion-attempt", request, "attempt")
        assert attempted["dispatch"] is True
        # Fake host applies only the semantic patch; this is not a Notion API adapter.
        remote["concern_on"] = attempted["patch"]["properties"]["关心日期"]
        assert mutate("notion-attempt", request, "attempt")["dispatch"] is False
        after = capture(json.dumps(remote), "after")
        result = mutate("notion-verify", {"operation_key": "plan", "expected_version": 2, "observation_ref": after}, "verify")
        assert result["remote_verified"]
        assert cli("notion-operation", "--key", "plan")["record"]["state"] == "verified"
        print(json.dumps({"demo_passed": True, "remote": "simulated", "duplicate_dispatch": False,
                          "separate_cli_processes": True, "isolation": "TemporaryDirectory"}))


if __name__ == "__main__":
    main()
