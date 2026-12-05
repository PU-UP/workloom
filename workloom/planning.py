"""Typed work records and deterministic, evidence-linked recovery views."""

from copy import deepcopy
import hashlib
import json
import re
from urllib.parse import urlparse

from .domain import fields, text, identifier, integer, calendar_date, references, require


PROFILE_FIELDS = {
    "mainline": {"outcome", "acceptance", "status", "priority", "confirmed_on", "decision_id"},
    "project": {"outcome", "acceptance", "scope", "status", "decision_id"},
    "architecture": {"scope", "current", "target", "interfaces"},
    "knowledge": {"scope", "statement", "stage"},
}
RELATIONS = {"supports", "affects", "uses", "validates", "derived_from"}


def strings(values, label):
    require(isinstance(values, list) and len(values) <= 100, f"{label} must be a list of at most 100 strings")
    for value in values:
        text(value, label, 2000)


def decision(state, claim_id):
    identifier(claim_id)
    claim = state["claims"].get(claim_id)
    require(claim is not None and claim["kind"] == "decision" and claim["status"] == "active",
            "Mainline and project commitments require an active decision claim")
    return claim


def apply_planning(state, op, check_ref):
    kind = op["op"]
    if kind == "set_profile":
        fields(op, {"op", "profile", "refs"})
        profile = op["profile"]
        require(isinstance(profile, dict) and isinstance(profile.get("kind"), str), "Profile requires kind")
        category = profile["kind"]
        require(category in PROFILE_FIELDS, "Unknown profile kind")
        fields(profile, {"kind"} | PROFILE_FIELDS[category], {"completion"} if category in ("mainline", "project") else ())
        old = state.get("profile")
        require(old is None or old["kind"] == category, "Profile kind cannot be changed")
        for name in PROFILE_FIELDS[category] - {"priority", "interfaces"}:
            text(profile[name], name)
        if category in ("mainline", "project"):
            require(profile["status"] in ("planned", "active", "paused", "done"), "Invalid work status")
            decision(state, profile["decision_id"])
            if old is not None and old != {**profile, "refs": op["refs"]}:
                require(profile["decision_id"] != old["decision_id"], "Changed commitments require a new decision claim")
            if profile["status"] == "done":
                completion = profile.get("completion")
                fields(completion, {"reason", "completed_on", "refs"})
                text(completion["reason"], "completion reason")
                require(completion["completed_on"] is not None, "Actual completion date is required")
                calendar_date(completion["completed_on"])
                references(completion["refs"], check_ref)
            else:
                require(profile.get("completion") is None, "Only done work can have completion evidence")
        if category == "mainline":
            integer(profile["priority"], "priority", 1)
            calendar_date(profile["confirmed_on"])
        if category == "architecture":
            strings(profile["interfaces"], "interfaces")
        if category == "knowledge":
            require(profile["stage"] in ("candidate", "reusable", "review"), "Invalid knowledge stage")
        state["profile"] = {**deepcopy(profile), "refs": deepcopy(op["refs"])}
    elif kind == "link_topic":
        fields(op, {"op", "id", "relation", "target", "refs"})
        lid = identifier(op["id"])
        require(isinstance(op["relation"], str) and op["relation"] in RELATIONS, "Unknown relation")
        check_ref(op["target"])
        require(op["target"]["type"] == "topic" and op["target"]["id"] != state["id"],
                "Links must target another exact topic version")
        links = state.setdefault("links", {})
        if lid in links:
            require(links[lid]["target"]["id"] == op["target"]["id"] and links[lid]["relation"] == op["relation"],
                    "A link ID cannot be repurposed; use a new ID")
        links[lid] = {k: deepcopy(v) for k, v in op.items() if k != "op"}
    elif kind == "set_checkpoint":
        fields(op, {"op", "objective", "outcome", "remaining", "next_step", "artifacts", "refs"})
        for name in ("objective", "outcome", "remaining", "next_step"):
            text(op[name], name)
        strings(op["artifacts"], "artifacts")
        state["checkpoint"] = {k: deepcopy(v) for k, v in op.items() if k != "op"}
    elif kind == "set_document":
        fields(op, {"op", "provider", "locator", "source", "captured_at", "coverage", "refs"})
        require(op["provider"] in ("notion", "obsidian"), "Unknown knowledge provider")
        text(op["locator"], "document locator", 2000)
        if op["provider"] == "notion":
            url = urlparse(op["locator"])
            require(url.scheme == "https" and url.hostname in ("notion.so", "www.notion.so", "notion.site", "www.notion.site")
                    and url.username is None and url.password is None, "Use a canonical HTTPS Notion page URL")
        text(op["captured_at"], "capture timestamp", 100)
        from datetime import datetime
        try:
            parsed = datetime.fromisoformat(op["captured_at"])
        except ValueError:
            require(False, "Capture timestamp must be ISO 8601")
        require(parsed.tzinfo is not None, "Capture timestamp must include timezone")
        text(op["coverage"], "capture coverage", 2000)
        check_ref(op["source"])
        require(op["source"]["type"] == "source", "Document snapshot must reference a source")
        require(state.get("profile", {}).get("kind") == "knowledge", "Documents belong to knowledge records")
        state["document"] = {k: deepcopy(v) for k, v in op.items() if k != "op"}
    else:
        fields(op, {"op", "fingerprint", "until", "response", "refs"})
        require(isinstance(op["fingerprint"], str) and re.fullmatch(r"[0-9a-f]{64}", op["fingerprint"]),
                "Invalid reminder fingerprint")
        require(op["until"] is not None, "Reminder acknowledgement requires an expiry date")
        calendar_date(op["until"])
        text(op["response"], "user response")
        state.setdefault("reminder_acknowledgements", {})[op["fingerprint"]] = {
            k: deepcopy(v) for k, v in op.items() if k != "op"}
    references(op["refs"], check_ref)


def recovery_view(state, version, today, item_limit=10, item_offset=0):
    """No wall-clock inference, automatic completion, or mutation on reads."""
    tasks = state["tasks"]
    ready, blocked, reminders, deferred = [], [], [], []

    def remind(kind, item_id, payload):
        encoded = json.dumps([state["id"], kind, item_id, payload], sort_keys=True, ensure_ascii=False)
        fingerprint = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        ack = state.get("reminder_acknowledgements", {}).get(fingerprint)
        if not ack or ack["until"] < today:
            reminders.append({"kind": kind, "item_id": item_id, "details": payload, "fingerprint": fingerprint})

    profile = state.get("profile")
    inactive = profile and profile.get("status") in ("planned", "paused", "done")
    if profile and profile["kind"] == "mainline" and profile["status"] == "active":
        remind("mainline", state["id"], profile)
    if profile and profile["kind"] == "knowledge" and profile["stage"] == "review":
        remind("knowledge_review", state["id"], {"profile": profile, "document": state.get("document")})
    for task in tasks.values():
        if task["status"] == "done":
            continue
        unmet = [dep for dep in task["depends_on"] if tasks[dep]["status"] != "done"]
        short = {"id": task["id"], "title": task["title"], "status": task["status"], "unmet_dependencies": unmet,
                 "contact": task.get("contact"), "waiting_for": task.get("waiting_for"), "blocker": task.get("blocker")}
        if task["status"] == "blocked" or unmet or task.get("waiting_for") or task.get("blocker"):
            blocked.append(short)
            remind("blocked", task["id"], short)
        elif inactive:
            deferred.append(short)
        else:
            ready.append(short)
        for field in ("original_due_on", "follow_up_on"):
            if task[field] and task[field] <= today:
                remind(field, task["id"], {**short, "date": task[field]})
    questions = [q for q in state["questions"].values() if q["status"] == "open"]
    for question in questions:
        if question["needs_user_decision"]:
            remind("decision", question["id"], question)
    def bounded(items):
        if item_limit is None:
            return {"items": items, "total": len(items), "offset": 0, "truncated": False, "next_offset": None}
        return {"items": items[item_offset:item_offset + item_limit], "total": len(items),
                "offset": item_offset, "truncated": len(items) > item_offset + item_limit,
                "next_offset": item_offset + item_limit if item_offset + item_limit < len(items) else None}
    return {"id": state["id"], "title": state["title"], "version": version,
            "ref": {"type": "topic", "id": state["id"], "version": version},
            "summary": state["summary"], "profile": profile, "checkpoint": state.get("checkpoint"),
            "document": state.get("document"),
            "ready": bounded(ready), "deferred": bounded(deferred), "blocked": bounded(blocked), "questions": bounded(questions),
            "reminders": bounded(reminders)}
