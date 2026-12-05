"""Pure topic operations. No model, UI, filesystem, or database dependencies."""

from copy import deepcopy
from datetime import date
import json
import re


class WorkloomError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def require(condition, message, code="validation", **details):
    if not condition:
        raise WorkloomError(code, message, **details)


def strict_json(body):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "Duplicate JSON object key")
            result[key] = value
        return result

    def constant(value):
        raise WorkloomError("validation", f"Invalid JSON number: {value}")

    return json.loads(body.decode("utf-8-sig"), object_pairs_hook=pairs, parse_constant=constant)


def fields(value, required, optional=()):
    require(isinstance(value, dict), "Expected a JSON object")
    require(set(required) <= value.keys(), f"Required fields: {sorted(required)}")
    require(value.keys() <= set(required) | set(optional), "Unknown fields are not allowed")


def text(value, label, limit=20000):
    require(isinstance(value, str) and bool(value.strip()) and len(value) <= limit,
            f"{label} must be nonempty text, at most {limit} characters")
    return value


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", value),
            "IDs must be 1-80 ASCII letters, digits, underscores, dots or hyphens")
    return value


def integer(value, label, minimum=0):
    require(type(value) is int and value >= minimum, f"{label} must be an integer >= {minimum}")


def calendar_date(value):
    if value is None:
        return
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value),
            "Dates must be YYYY-MM-DD or null")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise WorkloomError("validation", "Invalid calendar date") from exc


def references(refs, check_ref):
    require(isinstance(refs, list) and 0 < len(refs) <= 100, "1-100 exact references are required")
    for ref in refs:
        check_ref(ref)


def empty_topic(topic_id, title):
    return {"id": identifier(topic_id), "title": text(title, "title", 300),
            "summary": {"text": "", "refs": []}, "claims": {}, "tasks": {}, "questions": {}}


DATE_FIELDS = {"original_due_on", "planned_for", "follow_up_on", "completed_on"}
TASK_FIELDS = {"title", "status", "depends_on", "refs", "completion", "contact", "waiting_for", "blocker"} | DATE_FIELDS


def validate_task(task, check_ref):
    text(task["title"], "task title", 1000)
    require(task["status"] in ("todo", "doing", "blocked", "done"), "Invalid task status")
    references(task["refs"], check_ref)
    for name in ("contact", "waiting_for", "blocker"):
        if task.get(name) is not None:
            text(task[name], name, 2000)
    deps = task["depends_on"]
    require(isinstance(deps, list) and len(deps) <= 100, "depends_on must be a list of at most 100 IDs")
    for dep in deps:
        identifier(dep)
    require(len(set(deps)) == len(deps), "Duplicate dependencies")
    for name in DATE_FIELDS:
        calendar_date(task[name])
    if task["status"] == "done":
        require(task["completed_on"] is not None, "Completion requires an actual completion date")
        fields(task["completion"], {"reason", "refs"})
        text(task["completion"]["reason"], "completion reason")
        references(task["completion"]["refs"], check_ref)
    else:
        require(task["completed_on"] is None and task["completion"] is None,
                "Only a done task can have completion evidence or a completion date")


def apply_operations(state, operations, check_ref):
    require(isinstance(operations, list) and 0 < len(operations) <= 200,
            "A commit requires 1-200 explicit operations")
    state = deepcopy(state)
    for op in operations:
        require(isinstance(op, dict) and isinstance(op.get("op"), str), "Operation must have an op")
        kind = op["op"]
        if kind in ("set_profile", "link_topic", "set_checkpoint", "set_document", "ack_reminder"):
            from .planning import apply_planning
            apply_planning(state, op, check_ref)
        elif kind == "set_summary":
            fields(op, {"op", "text", "refs"})
            text(op["text"], "summary")
            references(op["refs"], check_ref)
            state["summary"] = {"text": op["text"], "refs": deepcopy(op["refs"])}
        elif kind in ("add_claim", "supersede_claim"):
            fields(op, {"op", "id", "kind", "text", "refs"}, {"supersedes"} if kind == "supersede_claim" else ())
            cid = identifier(op["id"])
            require(cid not in state["claims"], "Claim ID already exists")
            require(op["kind"] in ("fact", "paraphrase", "inference", "suggestion", "decision"),
                    "Invalid claim kind")
            text(op["text"], "claim text")
            references(op["refs"], check_ref)
            if kind == "supersede_claim":
                old_id = op.get("supersedes")
                identifier(old_id)
                old = state["claims"].get(old_id)
                require(old is not None and old["status"] == "active", "Only an active claim can be superseded")
                old.update(status="superseded", superseded_by=cid)
            state["claims"][cid] = {"id": cid, "kind": op["kind"], "text": op["text"],
                                     "refs": deepcopy(op["refs"]), "status": "active",
                                     "supersedes": op.get("supersedes"), "superseded_by": None}
        elif kind == "add_task":
            fields(op, {"op", "id", "title", "refs"}, TASK_FIELDS - {"title", "refs"})
            tid = identifier(op["id"])
            require(tid not in state["tasks"], "Task ID already exists")
            task = {"id": tid, "title": op["title"], "refs": op["refs"], "status": "todo",
                    "depends_on": [], "completion": None, **dict.fromkeys(DATE_FIELDS)}
            task.update({k: deepcopy(v) for k, v in op.items() if k in TASK_FIELDS})
            validate_task(task, check_ref)
            state["tasks"][tid] = task
        elif kind == "update_task":
            fields(op, {"op", "id", "changes"})
            tid = identifier(op["id"])
            require(tid in state["tasks"], "Task does not exist")
            fields(op["changes"], {"refs"}, TASK_FIELDS - {"refs", "original_due_on"})
            references(op["changes"]["refs"], check_ref)
            state["tasks"][tid].update(deepcopy(op["changes"]))
            validate_task(state["tasks"][tid], check_ref)
        elif kind == "add_question":
            fields(op, {"op", "id", "text", "refs"}, {"needs_user_decision"})
            qid = identifier(op["id"])
            require(qid not in state["questions"], "Question ID already exists")
            text(op["text"], "question text")
            references(op["refs"], check_ref)
            decision = op.get("needs_user_decision", False)
            require(type(decision) is bool, "needs_user_decision must be boolean")
            state["questions"][qid] = {"id": qid, "text": op["text"], "refs": deepcopy(op["refs"]),
                                        "needs_user_decision": decision, "status": "open", "answer": None}
        elif kind == "answer_question":
            fields(op, {"op", "id", "text", "refs"})
            qid = identifier(op["id"])
            question = state["questions"].get(qid)
            require(question is not None and question["status"] == "open", "Question must exist and be open")
            text(op["text"], "answer")
            references(op["refs"], check_ref)
            question.update(status="answered", answer={"text": op["text"], "refs": deepcopy(op["refs"])})
        elif kind == "reopen_question":
            fields(op, {"op", "id", "reason", "refs"})
            qid = identifier(op["id"])
            question = state["questions"].get(qid)
            require(question is not None and question["status"] == "answered", "Question must be answered")
            text(op["reason"], "reopen reason")
            references(op["refs"], check_ref)
            question.update(status="open", answer=None,
                            reopened={"reason": op["reason"], "refs": deepcopy(op["refs"])})
        else:
            raise WorkloomError("forbidden", f"Unsupported operation: {kind}; deletion, archiving and sending are unavailable")

    # Validate the final graph, allowing new dependencies in the same atomic commit.
    tasks = state["tasks"]
    for tid, task in tasks.items():
        require(all(dep in tasks and dep != tid for dep in task["depends_on"]),
                "Dependencies must refer to other tasks in this topic")
    # Iterative topological check avoids recursion depth surprises for long-lived topics.
    pending = {tid: set(t["depends_on"]) for tid, t in tasks.items()}
    ready = [tid for tid, deps in pending.items() if not deps]
    while ready:
        tid = ready.pop()
        del pending[tid]
        for other, deps in pending.items():
            if tid in deps:
                deps.remove(tid)
                if not deps:
                    ready.append(other)
    require(not pending, "Task dependencies contain a cycle")
    return state
