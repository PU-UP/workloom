"""Host-mediated update journal. No network calls or private credentials.

Append-only receipts hold the small execution journal, not a second task store.
Snapshots are captured document sources; the host must fetch them independently.
"""

import json
from uuid import UUID

from .domain import calendar_date, fields, integer, references, require, text, strict_json
from .service import canonical, digest


def notion_id(value):
    text(value, "Notion ID", 36)
    try:
        parsed = UUID(value)
    except ValueError:
        require(False, "Notion ID must be a UUID")
    require(value == str(parsed), "Use canonical hyphenated Notion UUIDs")
    return value


def _record(kind, record):
    return {"operation": kind, "record": record, "sha256": digest(canonical(record)),
            "verification_scope": "local_journal", "remote_verified": record.get("state") == "verified"}


def _rows(db, kind):
    return db.execute("SELECT result FROM receipts WHERE json_extract(result, '$.operation')=? ORDER BY rowid DESC",
                      (kind,))


def _decode(row):
    value = json.loads(row["result"])
    require(digest(canonical(value["record"])) == value["sha256"], "Notion journal hash mismatch", "integrity")
    return value


def _legacy_binding(db):
    row = _rows(db, "notion_bind").fetchone()
    require(row is not None, "Historical Task binding is missing", "not_found")
    return _decode(row)["record"]


def _legacy_task_snapshot(ws, db, ref, binding):
    fields(ref, {"type", "id", "start", "end"})
    require(ref["type"] == "source", "Snapshot must reference a captured document")
    ws._check_ref(db, ref)
    row = ws._source_row(db, ref["id"])
    require(row["kind"] == "document" and ref["start"] == 0 and ref["end"] == row["characters"],
            "Snapshot must reference the whole document source")
    value = strict_json(row["body"])
    fields(value, {"page_id", "data_source_id", "concern_on", "completed", "progress"})
    notion_id(value["page_id"])
    require(value["data_source_id"] == binding["data_source_id"], "Page is outside bound data source", "forbidden")
    calendar_date(value["concern_on"])
    require(type(value["completed"]) is bool, "completed must be boolean")
    if value["progress"] is not None:
        fields(value["progress"], {"block_id", "text"})
        notion_id(value["progress"]["block_id"])
        require(isinstance(value["progress"]["text"], str) and len(value["progress"]["text"]) <= 20000,
                "Progress text must be at most 20000 characters")
    return value


def _latest(db, operation_key):
    text(operation_key, "operation_key", 200)
    row = db.execute("SELECT result FROM receipts WHERE json_extract(result, '$.operation')='notion_update' "
                     "AND json_extract(result, '$.record.operation_key')=? ORDER BY rowid DESC LIMIT 1",
                     (operation_key,)).fetchone()
    require(row is not None, "Notion operation does not exist", "not_found")
    return _decode(row)


def _pending(db, page_id, *, exclude=None):
    rows = db.execute("SELECT r.result FROM receipts r WHERE json_extract(r.result, '$.operation')='notion_update' "
        "AND r.rowid=(SELECT max(s.rowid) FROM receipts s WHERE json_extract(s.result, '$.operation')='notion_update' "
        "AND json_extract(s.result, '$.record.operation_key')=json_extract(r.result, '$.record.operation_key'))")
    for row in rows:
        r = _decode(row)["record"]
        require(not (r["operation_key"] != exclude and r["state"] in ("planned", "ready", "attempted", "unknown") and
                     page_id in [r["page_id"], *r.get("relation_targets", [])]),
                "Resolve outstanding operation on either end of the relation", "conflict")


def _maintenance_snapshot(ws, db, ref):
    ws._check_ref(db, ref)
    require(ref["type"] == "source", "Maintenance requires a source snapshot")
    row = ws._source_row(db, ref["id"])
    require(row["kind"] == "document" and ref["start"] == 0 and ref["end"] == row["characters"],
            "Maintenance observation must cover a full document source")
    value = strict_json(row["body"])
    fields(value, {"page_id", "kind", "values"})
    notion_id(value["page_id"])
    require(value["kind"] in ("schema", "view", "template", "page"), "Unknown maintenance target")
    require(isinstance(value["values"], dict), "Maintenance values must be an object")
    return value


def maintenance_plan(ws, request, actor, key):
    """Explicitly scoped host maintenance; stored request is not executable code."""
    request = json.loads(canonical(request))
    fields(request, {"baseline_ref", "changes", "refs", "reason"})
    text(request["reason"], "maintenance reason", 2000)
    require(isinstance(request["changes"], dict) and bool(request["changes"]), "Changes must be a nonempty object")
    require(len(canonical(request)) <= 1000000, "Maintenance plan is too large")

    def action(db):
        value = _maintenance_snapshot(ws, db, request["baseline_ref"])
        references(request["refs"], lambda ref: ws._check_ref(db, ref))
        require(any(ref["type"] == "source" and ws._source_row(db, ref["id"])["kind"] == "conversation"
                    for ref in request["refs"]), "Maintenance needs a captured user request; host verifies semantics")
        require(request["changes"].keys() <= value["values"].keys(), "Capture every changed key, using null for absent keys")
        before = {k: value["values"][k] for k in request["changes"]}
        require(before != request["changes"], "No effective maintenance change")
        _pending(db, value["page_id"])
        return _record("notion_update", {"operation_key": key, "version": 1, "state": "planned",
            "page_id": value["page_id"], "maintenance_kind": value["kind"], "reason": request["reason"],
            "baseline_ref": request["baseline_ref"], "refs": request["refs"], "before": before,
            "after": request["changes"], "observation_ref": None})
    return ws._mutate({"operation": "notion_maintenance_plan", "request": request}, actor, key, action)


def step(ws, request, actor, key, *, attempt):
    request = json.loads(canonical(request))
    fields(request, {"operation_key", "expected_version", "observation_ref"})
    integer(request["expected_version"], "expected_version", 1)

    def action(db):
        previous_result = _latest(db, request["operation_key"])
        previous = previous_result["record"]
        require(previous.get("workflow") != "lumos", "Use lumos-attempt/verify for this workflow", "forbidden")
        require(previous["version"] == request["expected_version"], "Operation changed; read it again",
                "version_conflict", actual_version=previous["version"])
        allowed = ("planned",) if attempt else ("attempted", "unknown")
        require(previous["state"] in allowed, "This state cannot dispatch or verify again", "conflict")
        ref = request["observation_ref"]
        require(ref != previous["baseline_ref"] and ref != previous["observation_ref"],
                "Capture a fresh observation; do not reuse the baseline or previous readback")
        if "maintenance_kind" in previous:
            snapshot = _maintenance_snapshot(ws, db, ref)
            require(snapshot["kind"] == previous["maintenance_kind"], "Observation kind differs", "forbidden")
            require(previous["after"].keys() <= snapshot["values"].keys(), "Observation is incomplete")
            observed_values = snapshot["values"]
        else:
            snapshot = _legacy_task_snapshot(ws, db, ref, _legacy_binding(db))
            observed_values = snapshot
        require(ws._source_row(db, ref["id"])["created_at"] > previous_result["created_at"],
                "Observation must be captured after the previous operation event")
        require(snapshot["page_id"] == previous["page_id"], "Observation targets a different page", "forbidden")
        current = {k: observed_values[k] for k in previous["after"]}
        if current == previous["after"]:
            state = "verified"
        elif attempt:
            state = "attempted" if current == previous["before"] else "conflict"
        else:
            state = "unknown"
        return _record("notion_update", {**previous, "version": previous["version"] + 1,
            "state": state, "observation_ref": ref})

    result = ws._mutate({"operation": "notion_attempt" if attempt else "notion_verify", "request": request},
                        actor, key, action)
    # A lost response must never cause a second remote write from a replayed attempt.
    result["dispatch"] = bool(attempt and not result["replayed"] and result["record"]["state"] == "attempted")
    if result["dispatch"]:
        if "maintenance_kind" in result["record"]:
            result["patch"] = {"target_id": result["record"]["page_id"],
                               "kind": result["record"]["maintenance_kind"], "values": result["record"]["after"]}
            result["patch_format"] = "maintenance expectations; host applies authorized tool requests and captures readback"
            return result
        with ws._db() as db:
            binding = _legacy_binding(db)
        record = result["record"]
        properties = {}
        if "concern_on" in record["after"]:
            properties[binding["concern_property"]] = record["after"]["concern_on"]
        if "completed" in record["after"]:
            properties[binding["completed_property"]] = record["after"]["completed"]
        result["patch"] = {"page_id": record["page_id"], "properties": properties,
                           "progress": record["after"].get("progress")}
        result["patch_format"] = "semantic values; host encodes date/checkbox and edits only the selected block"
    return result


def reconcile(ws, request, actor, key):
    """Close inspected partial maintenance without dispatching or claiming success.

    The host must establish a definite outcome (e.g. a rejected request), not
    merely a stale read or timeout. Evidence existence is not authentication.
    """
    request = json.loads(canonical(request))
    fields(request, {"operation_key", "expected_version", "observation_ref", "refs", "reason"})
    integer(request["expected_version"], "expected_version", 1)
    text(request["reason"], "reconciliation reason", 2000)

    def action(db):
        result = _latest(db, request["operation_key"])
        previous = result["record"]
        require(previous["version"] == request["expected_version"], "Operation changed", "version_conflict")
        require("maintenance_kind" in previous and previous["state"] == "unknown",
                "Only inspected unknown maintenance can be reconciled", "conflict")
        references(request["refs"], lambda ref: ws._check_ref(db, ref))
        require(any(ref["type"] == "source" and ws._source_row(db, ref["id"])["kind"] == "document"
                    for ref in request["refs"]), "Capture the definite remote outcome as evidence")
        ref = request["observation_ref"]
        value = _maintenance_snapshot(ws, db, ref)
        require(ws._source_row(db, ref["id"])["created_at"] > result["created_at"], "Capture a fresh observation")
        require(value["page_id"] == previous["page_id"] and value["kind"] == previous["maintenance_kind"],
                "Observation scope differs", "forbidden")
        require(previous["after"].keys() <= value["values"].keys(), "Observation is incomplete")
        return _record("notion_update", {**previous, "version": previous["version"] + 1,
            "state": "reconciled", "observation_ref": ref, "observed": value["values"],
            "reconciliation_refs": request["refs"], "reconciliation_reason": request["reason"]})
    return {**ws._mutate({"operation": "notion_reconcile", "request": request}, actor, key, action), "dispatch": False}


def operation(ws, key):
    with ws._db() as db:
        result = _latest(db, key)
    return {**ws.receipt(result["key"]), "dispatch": False}


def operations(ws, limit=20, offset=0):
    ws._page(limit, offset)
    with ws._db() as db:
        rows = db.execute("SELECT r.result FROM receipts r WHERE json_extract(r.result, '$.operation')='notion_update' "
            "AND r.rowid=(SELECT max(s.rowid) FROM receipts s "
            "WHERE json_extract(s.result, '$.operation')='notion_update' AND "
            "json_extract(s.result, '$.record.operation_key')=json_extract(r.result, '$.record.operation_key')) "
            "ORDER BY r.rowid DESC LIMIT ? OFFSET ?", (limit + 1, offset)).fetchall()
        items = [{k: _decode(row)["record"][k] for k in ("operation_key", "version", "state", "page_id")}
                 for row in rows[:limit]]
        return {"operations": items, "next_offset": offset + limit if len(rows) > limit else None,
                "dispatch": False}
