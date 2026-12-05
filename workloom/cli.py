"""Thin JSON CLI adapter for the shared Workspace API."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from . import __version__
from .domain import WorkloomError, require, strict_json
from .service import MAX_SOURCE_BYTES, Workspace

NOTION_WRITES = ("notion-bind", "notion-plan", "notion-maintenance-plan", "notion-attempt", "notion-verify", "notion-reconcile",
                "lumos-bind", "lumos-plan", "lumos-attempt", "lumos-verify", "lumos-repair")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise WorkloomError("usage", message)


def parser():
    root = Parser(prog="workloom", description="Persistent workspace tools for the Lumos role")
    root.add_argument("--workspace", help="Workspace directory; defaults to WORKLOOM_HOME or ~/.workloom/default")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    session = commands.add_parser("session", help="Role, actor and suggested chat title; no workspace writes")
    session.add_argument("--role", required=True, choices=("ops", "lumos"))
    session.add_argument("--objective", required=True)
    session.add_argument("--runtime", default="codex")
    commands.add_parser("lumos-match").add_argument("--file", required=True)
    commands.add_parser("lumos-context").add_argument("page_id")
    for name in NOTION_WRITES:
        command = commands.add_parser(name)
        command.add_argument("--file", required=True)
        command.add_argument("--actor", required=True)
        command.add_argument("--key", required=True)
    operation = commands.add_parser("notion-operation")
    operation.add_argument("--key", required=True)
    operations = commands.add_parser("notion-operations")
    operations.add_argument("--limit", type=int, default=20)
    operations.add_argument("--offset", type=int, default=0)
    for name in ("init", "status"):
        commands.add_parser(name)
    resume = commands.add_parser("resume")
    resume.add_argument("--today", required=True, help="Explicit local YYYY-MM-DD")
    selection = resume.add_mutually_exclusive_group()
    selection.add_argument("--topic", dest="topic_id")
    selection.add_argument("--kind", choices=("mainline", "project", "architecture", "knowledge"))
    resume.add_argument("--limit", type=int, default=20)
    resume.add_argument("--offset", type=int, default=0)
    resume.add_argument("--related-offset", type=int, default=0)
    resume.add_argument("--item-offset", type=int, default=0)
    resume.add_argument("--mainline-offset", type=int, default=0)
    capture = commands.add_parser("capture-document")
    capture.add_argument("--provider", required=True, choices=("notion", "obsidian"))
    capture.add_argument("--file", required=True)
    capture.add_argument("--locator", required=True)
    capture.add_argument("--title", required=True)
    capture.add_argument("--coverage", required=True, help="Exact capture scope, omissions and method")
    capture.add_argument("--actor", required=True)
    capture.add_argument("--key", required=True)
    compare = commands.add_parser("compare-document")
    compare.add_argument("topic_id")
    compare.add_argument("source_id")
    compare.add_argument("--limit", type=int, default=20)
    compare.add_argument("--offset", type=int, default=0)
    for name in ("index", "sources", "history"):
        command = commands.add_parser(name)
        command.add_argument("--limit", type=int, default=20)
        command.add_argument("--offset", type=int, default=0)
        if name == "history":
            command.add_argument("topic_id")
    topic = commands.add_parser("topic")
    topic.add_argument("topic_id")
    topic.add_argument("--version", type=int)
    source = commands.add_parser("source")
    source.add_argument("source_id")
    source.add_argument("--start", type=int, default=0)
    source.add_argument("--end", type=int)
    ingest = commands.add_parser("ingest")
    ingest.add_argument("--file", required=True)
    ingest.add_argument("--title", required=True)
    ingest.add_argument("--kind", required=True, choices=("conversation", "document", "feedback", "agent_note"))
    ingest.add_argument("--origin", required=True, help="Honest description of where this exact captured text came from")
    for name in ("validate", "commit"):
        command = commands.add_parser(name)
        command.add_argument("--file", required=True, help="UTF-8 JSON change request")
        if name == "commit":
            command.add_argument("--key", required=True)
            command.add_argument("--actor", required=True)
    ingest.add_argument("--key", required=True)
    ingest.add_argument("--actor", required=True)
    receipt = commands.add_parser("receipt")
    receipt.add_argument("--key", required=True)
    backup = commands.add_parser("backup")
    backup.add_argument("--to", required=True, help="New backup file path")
    restore = commands.add_parser("restore")
    restore.add_argument("--from", dest="source", required=True, help="Existing SQLite backup; target workspace must be new")
    return root


def read_file(name):
    path = Path(name)
    require(path.stat().st_size <= MAX_SOURCE_BYTES, "Input file is larger than 4 MiB")
    with path.open("rb") as stream:
        body = stream.read(MAX_SOURCE_BYTES + 1)
    require(len(body) <= MAX_SOURCE_BYTES, "Input file is larger than 4 MiB")
    return body


def execute(args):
    workspace = Workspace(args.workspace)
    command = args.command
    if command == "session":
        from .session import session_context
        return session_context(args.role, args.objective, args.runtime)
    if command == "lumos-match":
        return workspace.lumos_match(strict_json(read_file(args.file)))
    if command == "lumos-context":
        return workspace.lumos_context(args.page_id)
    if command in NOTION_WRITES:
        return getattr(workspace, command.replace("-", "_"))(
            strict_json(read_file(args.file)), actor=args.actor, key=args.key)
    if command == "notion-operation":
        return workspace.notion_operation(args.key)
    if command == "notion-operations":
        return workspace.notion_operations(args.limit, args.offset)
    if command == "init":
        return workspace.initialize()
    if command == "status":
        return workspace.status()
    if command == "resume":
        return workspace.resume(today=args.today, topic_id=args.topic_id, kind=args.kind, limit=args.limit,
                                offset=args.offset, related_offset=args.related_offset,
                                item_offset=args.item_offset, mainline_offset=args.mainline_offset)
    if command == "capture-document":
        from .knowledge import capture
        return capture(workspace, provider=args.provider, file=args.file, locator=args.locator, title=args.title,
                       coverage=args.coverage, actor=args.actor, key=args.key)
    if command == "compare-document":
        return workspace.compare_document(args.topic_id, args.source_id, args.limit, args.offset)
    if command in ("index", "sources"):
        return getattr(workspace, command)(args.limit, args.offset)
    if command == "history":
        return workspace.history(args.topic_id, args.limit, args.offset)
    if command == "topic":
        return workspace.topic(args.topic_id, args.version)
    if command == "source":
        return workspace.source(args.source_id, args.start, args.end)
    if command == "ingest":
        return workspace.ingest(read_file(args.file), title=args.title, kind=args.kind, origin=args.origin,
                                actor=args.actor, key=args.key)
    if command in ("validate", "commit"):
        request = strict_json(read_file(args.file))
        if command == "validate":
            return workspace.validate(request)
        return workspace.commit(request, actor=args.actor, key=args.key)
    if command == "receipt":
        return workspace.receipt(args.key)
    if command == "backup":
        return workspace.backup(args.to)
    return workspace.restore(args.source)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        require(sys.version_info >= (3, 12), "Python 3.12 or later is required", "runtime")
        result = execute(parser().parse_args(argv))
        print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
        return 0
    except WorkloomError as exc:
        error = {"code": exc.code, "message": str(exc), **exc.details}
    except (OSError, sqlite3.Error, UnicodeError, ValueError, RecursionError) as exc:
        error = {"code": "input_or_storage", "message": str(exc),
                 "recovery": "If a write was attempted, query receipt --key or retry the exact same request and key"}
    print(json.dumps({"ok": False, "error": error}, ensure_ascii=False), file=sys.stderr)
    return 2
