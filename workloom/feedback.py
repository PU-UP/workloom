"""Local product feedback, recorded in immutable receipts; never dispatches work."""

import json

from .domain import fields, integer, references, require, text
from .service import canonical, digest

STATES = ("open", "in_progress", "resolved", "deferred")


def _latest(db, key):
    text(key, "feedback key", 200)
    row = db.execute("SELECT result FROM receipts WHERE json_extract(result, '$.operation')='feedback' "
                     "AND json_extract(result, '$.record.feedback_key')=? ORDER BY rowid DESC LIMIT 1",
                     (key,)).fetchone()
    require(row is not None, "Feedback does not exist", "not_found")
    value = json.loads(row["result"])
    require(digest(canonical(value["record"])) == value["sha256"], "Feedback hash mismatch", "integrity")
    return value


def write(ws, request, actor, key, *, update=False):
    request = json.loads(canonical(request))
    if update:
        fields(request, {"feedback_key", "expected_version", "state", "note", "refs"})
        integer(request["expected_version"], "expected_version", 1)
        require(request["state"] in STATES, "Unknown feedback state")
        text(request["note"], "handling note")
    else:
        fields(request, {"title", "expected", "actual", "impact", "next_step", "refs"}, {"operation_key"})
        for name in ("title", "expected", "actual", "impact", "next_step"):
            text(request[name], name, 300 if name == "title" else 20000)

    def action(db):
        references(request["refs"], lambda ref: ws._check_ref(db, ref))
        if update:
            old = _latest(db, request["feedback_key"])["record"]
            require(old["version"] == request["expected_version"], "Feedback changed; reread before updating",
                    "version_conflict")
            record = {**old, "version": old["version"] + 1, "state": request["state"],
                      "note": request["note"], "refs": request["refs"]}
        else:
            if "operation_key" in request:
                from .notion import _latest as operation
                operation(db, request["operation_key"])
            record = {"feedback_key": key, "version": 1, "state": "open", "report": request,
                      "note": "", "refs": request["refs"]}
        return {"operation": "feedback", "record": record, "sha256": digest(canonical(record)),
                "verification_scope": "local_feedback", "dispatch": False, "remote_verified": False}

    return ws._mutate({"operation": "feedback_update" if update else "feedback_report", "request": request},
                      actor, key, action)


def get(ws, key):
    with ws._db() as db:
        latest = _latest(db, key)
        events = [row["key"] for row in db.execute(
            "SELECT key FROM receipts WHERE json_extract(result, '$.operation')='feedback' "
            "AND json_extract(result, '$.record.feedback_key')=? ORDER BY rowid", (key,))]
    return {**ws.receipt(latest["key"]), "event_keys": events}


def listing(ws, limit=20, offset=0, state=None):
    ws._page(limit, offset)
    require(state is None or state in STATES, "Unknown feedback state")
    with ws._db() as db:
        rows = db.execute(
            "SELECT key FROM receipts r WHERE json_extract(r.result, '$.operation')='feedback' "
            "AND r.rowid=(SELECT max(s.rowid) FROM receipts s "
            "WHERE json_extract(s.result, '$.operation')='feedback' "
            "AND json_extract(s.result, '$.record.feedback_key')=json_extract(r.result, '$.record.feedback_key')) "
            "AND (? IS NULL OR json_extract(r.result, '$.record.state')=?) "
            "ORDER BY r.rowid DESC LIMIT ? OFFSET ?", (state, state, limit + 1, offset)).fetchall()
    items = []
    for row in rows[:limit]:
        event = ws.receipt(row["key"])
        r = event["record"]
        items.append({"feedback_key": r["feedback_key"], "version": r["version"], "state": r["state"],
                      "title": r["report"]["title"], "event_key": event["key"], "updated_at": event["created_at"]})
    return {"feedbacks": items, "limit": limit, "offset": offset,
            "next_offset": offset + limit if len(rows) > limit else None, "dispatch": False}
