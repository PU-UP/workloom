"""Lumos business plans and host-executed Notion commands; no network or model.

The host supplies captured observations and semantic judgments. These checks
enforce structure and recovery, not the truth of a model's interpretation.
"""

from difflib import SequenceMatcher
import json
import re
import unicodedata

from .domain import fields, integer, references, require, text, calendar_date, strict_json
from .notion import notion_id, _record, _latest, _rows, _decode
from .service import canonical, digest


TYPES = {
    "Task": {"title": "title", "category": "select", "project_ids": "relation",
             "concern_on": "date", "completed": "checkbox", "priority": "select"},
    "Project": {"title": "title", "level": "select", "direction": "select",
                "parent_ids": "relation", "service_ids": "relation"},
    "Note": {"title": "title", "note_type": "select", "content_version": "number",
             "project_ids": "relation"},
}
OPTIONAL = {"marker": "rich_text", "domains": "multi_select"}
OPEN_STATES = ("planned", "ready", "attempted", "unknown")


def bind(ws, request, actor, key):
    request = json.loads(canonical(request))
    fields(request, TYPES)
    for value in request.values():
        notion_id(value)
    require(len(set(request.values())) == 3, "Bind three distinct data sources")

    def action(db):
        require(_rows(db, "lumos_bind").fetchone() is None, "Lumos scope already bound", "already_exists")
        old = _rows(db, "notion_bind").fetchone()
        if old:
            require(_decode(old)["record"]["data_source_id"] == request["Task"], "Task binding differs", "conflict")
        return _record("lumos_bind", request)
    return ws._mutate({"operation": "lumos_bind", "request": request}, actor, key, action)


def _scope(db):
    row = _rows(db, "lumos_bind").fetchone()
    require(row is not None, "Bind the three intended data sources first", "not_found")
    return _decode(row)["record"]


def _ids(values):
    require(isinstance(values, list), "Expected a list of page IDs")
    for value in values:
        notion_id(value)
    require(len(set(values)) == len(values), "Duplicate relation or candidate IDs")


def _refs(ws, db, refs, *, user=False):
    references(refs, lambda ref: ws._check_ref(db, ref))
    if user:
        require(any(ref["type"] == "source" and ws._source_row(db, ref["id"])["kind"] == "conversation"
                    for ref in refs), "Capture user input; host must check its actual meaning")


def _document(ws, db, ref):
    fields(ref, {"type", "id", "start", "end"})
    ws._check_ref(db, ref)
    require(ref["type"] == "source", "Observation must be a document source")
    row = ws._source_row(db, ref["id"])
    require(row["kind"] == "document" and ref["start"] == 0 and ref["end"] == row["characters"],
            "Capture a complete normalized observation, separately from raw fetch text")
    return strict_json(row["body"])


def _values(value, catalog):
    require(isinstance(value, dict), "Page values must be an object")
    require(value.keys() == catalog["fields"].keys() | {"body"}, "Capture every mapped field, including nulls")
    require(isinstance(value["body"], str) and len(value["body"]) <= 200000, "Invalid body")
    for name, spec in catalog["fields"].items():
        item = value[name]
        kind = spec["type"]
        if kind == "title":
            text(item, name, 1000)
        elif kind in ("select", "rich_text"):
            if item is not None:
                text(item, name, 1000)
            if kind == "select":
                require(item is None or item in spec["options"], "Unknown select option: " + name)
        elif kind == "multi_select":
            require(isinstance(item, list) and all(isinstance(x, str) and x in spec["options"] for x in item),
                    "Unknown multi-select option")
        elif kind == "relation":
            _ids(item)
        elif kind == "date":
            calendar_date(item)
        elif kind == "checkbox":
            require(type(item) is bool, "Checkbox must be boolean")
        elif kind == "number" and item is not None:
            integer(item, name, 1)


def _observe(ws, db, ref):
    value = _document(ws, db, ref)
    fields(value, {"catalog", "candidates", "projects", "pages", "marker_search"})
    c = value["catalog"]
    fields(c, {"object_type", "data_source_id", "fields", "template"})
    require(isinstance(c["object_type"], str) and c["object_type"] in TYPES, "Unknown object type")
    scope = _scope(db)
    require(c["data_source_id"] == scope[c["object_type"]], "Unbound data source", "forbidden")
    required = TYPES[c["object_type"]]
    fields(c["fields"], required, OPTIONAL)
    names = []
    for name, spec in c["fields"].items():
        fields(spec, {"name", "type"}, {"options", "data_source_id"})
        text(spec["name"], "property name", 200)
        require(spec["type"] == (required | OPTIONAL)[name], "Property type drift: " + name)
        names.append(spec["name"])
        if spec["type"] in ("select", "multi_select"):
            require(isinstance(spec.get("options"), list) and all(isinstance(x, str) for x in spec["options"]),
                    "Capture current options")
        if spec["type"] == "relation":
            require(spec.get("data_source_id") == scope["Project"], "Relation points outside Projects", "forbidden")
    require(len(set(names)) == len(names), "Property mappings must be distinct")
    if c["template"] is not None:
        fields(c["template"], {"id", "data_source_id", "complete", "values"})
        notion_id(c["template"]["id"])
        require(c["template"]["data_source_id"] == c["data_source_id"], "Default template belongs to another data source", "forbidden")
        require(c["template"]["complete"] is True, "Read the complete default template, including nested content")
        _values(c["template"]["values"], c)
    pool = value["candidates"]
    fields(pool, {"complete", "items"})
    require(type(pool["complete"]) is bool and isinstance(pool["items"], list), "Invalid candidate inventory")
    for item in pool["items"]:
        fields(item, {"page_id", "title", "aliases", "project_ids", "summary"})
        text(item["title"], "candidate title", 1000)
        require(isinstance(item["summary"], str), "Candidate summary must be text")
        require(isinstance(item["aliases"], list), "Aliases must be a list")
        for alias in item["aliases"]:
            text(alias, "alias", 1000)
        _ids(item["project_ids"])
    _ids([item["page_id"] for item in pool["items"]])
    require(isinstance(value["projects"], list) and isinstance(value["pages"], list), "Expected captured page lists")
    for project in value["projects"]:
        fields(project, {"page_id", "level"})
        require(project["level"] in (None, "总览", "工作线"), "Invalid project context")
    _ids([item["page_id"] for item in value["projects"]])
    for page in value["pages"]:
        fields(page, {"page_id", "data_source_id", "complete", "values"}, {"template_settled"})
        require(type(page.get("template_settled", False)) is bool, "Invalid template completion evidence")
        require(page["data_source_id"] == c["data_source_id"], "Page is outside target data source", "forbidden")
        require(page["complete"] is True, "Truncated/unknown blocks cannot be rewritten")
        _values(page["values"], c)
    _ids([item["page_id"] for item in value["pages"]])
    search = value["marker_search"]
    if search is not None:
        fields(search, {"marker", "complete", "page_ids"})
        text(search["marker"], "marker", 200)
        require(type(search["complete"]) is bool, "Invalid marker search coverage")
        _ids(search["page_ids"])
    return value


def _normal(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _match(pool, query):
    fields(query, {"text"}, {"page_id", "project_id"})
    text(query["text"], "query", 4000)
    if "page_id" in query:
        notion_id(query["page_id"])
    if "project_id" in query:
        notion_id(query["project_id"])
    candidates = [x for x in pool["items"] if "project_id" not in query or query["project_id"] in x["project_ids"]]
    if "page_id" in query:
        exact = [x for x in candidates if x["page_id"] == query["page_id"]]
        return {"status": "matched" if exact else "unmatched", "page_id": exact[0]["page_id"] if exact else None,
                "basis": "explicit_id", "candidates": [x["page_id"] for x in exact]}
    needle = _normal(query["text"])
    scored = []
    exact = []
    for item in candidates:
        labels = [_normal(x) for x in [item["title"], *item["aliases"]]]
        if needle and any(label == needle for label in labels):
            exact.append(item["page_id"])
        score = max(SequenceMatcher(None, needle, label).ratio() for label in labels)
        scored.append((score, item["page_id"]))
    ranked = [pid for _, pid in sorted(scored, reverse=True)[:5]]
    # Title similarity alone is discovery, never identity or authorization.
    selected = exact[0] if pool["complete"] and len(exact) == 1 and "project_id" in query else None
    return {"status": "matched" if selected else "incomplete" if not pool["complete"] else
            "ambiguous" if exact else "unmatched", "page_id": selected,
            "basis": "project_and_unique_label" if selected else "candidates_only", "candidates": exact or ranked}


def match(ws, request):
    fields(request, {"observation_ref", "query"})
    with ws._db() as db:
        obs = _observe(ws, db, request["observation_ref"])
    return {**_match(obs["candidates"], request["query"]), "dispatch": False,
            "observation_ref": request["observation_ref"]}


def _headings(body):
    matches, offset, fenced = [], 0, None
    for line in body.splitlines(keepends=True):
        fence = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence:
            if fenced is None:
                fenced = fence[1]
            elif fence[1][0] == fenced[0] and len(fence[1]) >= len(fenced) and not line[fence.end():].strip():
                fenced = None
        elif fenced is None:
            match = re.match(r"^(#{1,6}) +(.+?)[ \t]*(?:\r?\n)?$", line)
            if match:
                matches.append((offset, offset + len(line.rstrip("\r\n")), len(match[1]), match[2]))
        offset += len(line)
    return matches


def _section_span(body, heading):
    matches = _headings(body)
    targets = [m for m in matches if m[3] == heading]
    require(len(targets) == 1, "Default template needs one unambiguous section: " + heading)
    found = targets[0]
    end = next((m[0] for m in matches if m[0] > found[0] and m[2] <= found[2]), len(body))
    return found[1], end


def _section(body, heading, replacement):
    start, end = _section_span(body, heading)
    return body[:start] + "\n" + replacement.strip() + "\n\n" + body[end:]


def _log(body):
    if not any(m[3] == "版本记录" for m in _headings(body)):
        return ""
    start, end = _section_span(body, "版本记录")
    return body[start:end].strip()


def _body_key(body):
    """Compare the connector's paragraph/soft-break rendering, preserving code."""
    lines, fenced, blank = [], None, False
    for line in body.replace("\r\n", "\n").split("\n"):
        fence = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence:
            if fenced is None:
                fenced = fence[1]
            elif fence[1][0] == fenced[0] and len(fence[1]) >= len(fenced) and not line[fence.end():].strip():
                fenced = None
            lines.append(line)
            blank = False
        elif fenced or line.startswith(("    ", "\t")) or "`" in line:
            lines.append(line)
        else:
            for part in line.replace("<br />", "\n").split("\n"):
                if part.strip() in ("", "<p />", "<empty-block/>"):
                    if lines and not blank:
                        lines.append("")
                    blank = True
                else:
                    lines.append(part)
                    blank = False
    return "\n".join(lines).strip("\n")


def _equal(name, left, right):
    return _body_key(left) == _body_key(right) if name == "body" else left == right


def _preserve_blocks(before, after):
    pattern = r'<(?:page|database|synced_block)\b[^>]*>|notion-file-block://[^\s"<>)]+'
    require(set(re.findall(pattern, before)) <= set(re.findall(pattern, after)),
            "Preserve child pages, databases, synced blocks and attachments")


def _version_body(before, after, version, summary):
    heading = "## 版本记录"
    old_log = _log(before)
    if old_log:
        require(old_log in _log(after), "Preserve the existing version history")
    line = f"v{version} · {summary}"
    if not any(m[3] == "版本记录" for m in _headings(after)):
        after = after.rstrip() + "\n\n" + heading + "\n"
    require(not re.search(rf"(?m)^v{version}\s*·", _log(after)), "This version already appears in the body")
    return _section(after, "版本记录", _log(after) + "\n" + line)


def _adopted(ws, db, page_id):
    row = db.execute("SELECT result FROM receipts WHERE json_extract(result, '$.operation')='notion_update' "
        "AND json_extract(result, '$.record.workflow')='lumos' AND json_extract(result, '$.record.page_id')=? "
        "AND json_extract(result, '$.record.state')='verified' ORDER BY rowid DESC LIMIT 1", (page_id,)).fetchone()
    if row is None:
        return None
    result = _decode(row)
    record = result["record"]
    obs = _observe(ws, db, record["observation_ref"])
    page = next(p for p in obs["pages"] if p["page_id"] == page_id)
    return {"values": page["values"], "observation_ref": record["observation_ref"],
            "operation_key": record["operation_key"], "receipt_id": result["receipt_id"]}


def context(ws, page_id):
    notion_id(page_id)
    with ws._db() as db:
        adopted = _adopted(ws, db, page_id)
    return {"page_id": page_id, "adopted": adopted, "current_authority": "Fetch Notion; this is historical evidence", "dispatch": False}


def _relations(value, obs, *, page_id=None):
    kind = obs["catalog"]["object_type"]
    projects = {x["page_id"]: x["level"] for x in obs["projects"]}
    names = ("parent_ids", "service_ids") if kind == "Project" else ("project_ids",)
    for name in names:
        for pid in value[name]:
            require(pid in projects and pid != page_id, "Fetch related Projects; no self-relation", "forbidden")
            if kind == "Project":
                require(projects[pid] == "总览", "Project parent/support must point to an overview")
    if kind == "Project":
        require(value["level"] in (None, "总览", "工作线"), "Invalid level")
        require(len(value["parent_ids"]) <= 1 and (value["level"] != "总览" or not value["parent_ids"]),
                "Only two levels and one primary overview are allowed")
    if kind == "Task":
        require(len(value["project_ids"]) <= 1, "Task has one primary Project; cross-links belong in content")


def _creation_policy(ws, db, policy, obs, desired):
    kind = obs["catalog"]["object_type"]
    if kind != "Project":
        require(policy is None, "Project policy is only for Project creation")
        return
    require(isinstance(policy, dict), "Project creation needs a workline or overview justification")
    if desired["level"] == "总览":
        fields(policy, {"decision_refs", "reason"})
        _refs(ws, db, policy["decision_refs"], user=True)
        text(policy["reason"], "overview decision")
        return
    require(desired["level"] == "工作线", "New Projects need an explicit level")
    fields(policy, {"task_loses_view", "view_loss", "independent_report", "report_reason",
                    "parallel_items", "reuse_review", "boundary"})
    require(policy["task_loses_view"] is True and policy["independent_report"] is True,
            "Prefer a long Task unless a distinct recurring reporting perspective would be lost")
    text(policy["view_loss"], "management perspective lost as Task")
    text(policy["report_reason"], "why report separately")
    require(isinstance(policy["parallel_items"], list) and len(policy["parallel_items"]) >= 2,
            "A workline needs multiple independently advancing matters")
    for item in policy["parallel_items"]:
        text(item, "independent matter")
    require(len({_normal(x) for x in policy["parallel_items"]}) == len(policy["parallel_items"]), "Duplicate matters")
    reviews = policy["reuse_review"]
    require(isinstance(reviews, dict) and set(reviews) == {x["page_id"] for x in obs["candidates"]["items"]},
            "Explain why every captured existing Project cannot reasonably contain this workline")
    for reason in reviews.values():
        text(reason, "why existing Project cannot contain work")
    fields(policy["boundary"], {"goal", "includes", "excludes", "review_at"})
    for value in policy["boundary"].values():
        text(value, "workline boundary")


def _pending(db, page_id):
    rows = db.execute("SELECT r.result FROM receipts r WHERE json_extract(r.result, '$.operation')='notion_update' "
        "AND r.rowid=(SELECT max(s.rowid) FROM receipts s WHERE json_extract(s.result, '$.operation')='notion_update' "
        "AND json_extract(s.result, '$.record.operation_key')=json_extract(r.result, '$.record.operation_key'))")
    for row in rows:
        r = _decode(row)["record"]
        require(not (r["page_id"] == page_id and r["state"] in OPEN_STATES), "Resolve outstanding target operation", "conflict")


def plan(ws, request, actor, key):
    request = json.loads(canonical(request))
    fields(request, {"mode", "observation_ref", "refs", "review", "changes"},
           {"query", "selection", "sections", "policy", "reuse_reason"})
    require(request["mode"] in ("edit", "create"), "Unknown Lumos mode")
    fields(request["review"], {"meaning", "summary"}, {"decision_refs", "observed_meaning", "scope_preserved"})
    require(request["review"]["meaning"] in ("editorial", "substantive"), "Classify semantic change")
    text(request["review"]["summary"], "change summary", 2000)

    def action(db):
        _refs(ws, db, request["refs"], user=True)
        if request["review"].get("decision_refs"):
            _refs(ws, db, request["review"]["decision_refs"], user=True)
        obs = _observe(ws, db, request["observation_ref"])
        c = obs["catalog"]
        kind = c["object_type"]
        changes = request["changes"]
        fields(changes, set(), c["fields"].keys() | {"body"})
        require(not {"marker", "content_version"} & changes.keys(), "Marker and content version are maintained by the workflow")
        create = request["mode"] == "create"
        if create:
            require(c["template"] is not None and "marker" in c["fields"],
                    "Creation requires the current default template and a mapped rich-text marker property")
            require(obs["candidates"]["complete"] is True, "Finish the bound data source inventory before creating")
            require("body" not in changes and "title" in changes, "Fill template sections; do not replace the template")
            before = c["template"]["values"]
            require(before.get("marker") is None, "Default template must not supply an operation marker")
            desired = {**before, **changes}
            _values(desired, c)
            require(_normal(desired["title"]) and _normal(desired["title"]) != _normal(before["title"]), "Replace the template placeholder title")
            require(isinstance(request.get("sections", {}), dict), "Sections must be an object")
            for heading, content in request.get("sections", {}).items():
                text(content, "section content", 100000)
                require(heading != "版本记录", "Version history is maintained automatically")
                desired["body"] = _section(desired["body"], heading, content)
            duplicate = [x for x in obs["candidates"]["items"]
                         if _normal(desired["title"]) in {_normal(s) for s in [x["title"], *x["aliases"]]}]
            require(not duplicate, "Reuse or disambiguate the existing same-title/alias object", "conflict")
            text(request.get("reuse_reason"), "why an existing object should not be reused")
            _creation_policy(ws, db, request.get("policy"), obs, desired)
            if kind == "Project" and desired["level"] == "工作线":
                boundary = request["policy"]["boundary"]
                rendered = "\n".join(f"{label}：{boundary[name]}" for name, label in
                                     (("goal", "目标"), ("includes", "包含"), ("excludes", "不包含"), ("review_at", "结束或复盘节点")))
                desired["body"] = _section(desired["body"], "工作范围", rendered)
            workspace_id = db.execute("SELECT value FROM metadata WHERE key='workspace_id'").fetchone()[0]
            marker = "workloom:" + digest(canonical([workspace_id, key]))[:32]
            desired["marker"] = marker
            if kind == "Note":
                desired["content_version"] = 1
                desired["body"] = _section(desired["body"], "版本记录", "v1 · " + request["review"]["summary"])
            target = c["data_source_id"]
            phase = "create"
            base = {**before, "title": desired["title"], "marker": marker}
        else:
            require(len(obs["pages"]) == 1, "Fetch one explicitly selected page for editing")
            page = obs["pages"][0]
            target = page["page_id"]
            result = _match(obs["candidates"], request.get("query", {}))
            selection = request.get("selection")
            if selection is not None:
                fields(selection, {"page_id", "reason", "refs"})
                notion_id(selection["page_id"])
                text(selection["reason"], "semantic identity reasoning")
                _refs(ws, db, selection["refs"])
                require(selection["page_id"] in {x["page_id"] for x in obs["candidates"]["items"]}, "Select a captured candidate")
                selected = next(x for x in obs["candidates"]["items"] if x["page_id"] == selection["page_id"])
                query = request["query"]
                require(query.get("page_id", selection["page_id"]) == selection["page_id"] and
                        ("project_id" not in query or query["project_id"] in selected["project_ids"]),
                        "Semantic selection cannot override an explicit ID or project scope", "conflict")
                result = {"page_id": selection["page_id"], "basis": "host_semantic_review"}
            require(result["page_id"] == target, "Resolve matching ambiguity before writing", "conflict")
            before = page["values"]
            selected = next(x for x in obs["candidates"]["items"] if x["page_id"] == target)
            require(selected["title"] == before["title"], "Candidate title is stale; rebuild matching evidence", "conflict")
            if "project_ids" in before:
                require(set(selected["project_ids"]) == set(before["project_ids"]),
                        "Candidate project scope is stale; rebuild matching evidence", "conflict")
            desired = {**before, **changes}
            _values(desired, c)
            require(desired != before or kind == "Note", "No effective content change")
            if kind == "Project":
                require(request["review"].get("scope_preserved") is True,
                        "Review Project boundary meaning explicitly; splitting/merging needs a separate proposal")
                require(all(desired[n] == before[n] for n in ("level", "parent_ids", "service_ids", "direction")),
                        "Structural Project changes require a separate concrete maintenance proposal")
            if kind == "Note":
                content_changed = any(desired[n] != before[n] for n in ("title", "body"))
                old = before["content_version"]
                substantive = request["review"]["meaning"] == "substantive" and content_changed
                adopted = _adopted(ws, db, target)
                if adopted is not None:
                    saved = adopted["values"]
                    require(old is not None and old >= saved["content_version"], "Content version regressed; resolve explicitly", "conflict")
                    drift = any(not _equal(n, before[n], saved[n]) for n in ("title", "body"))
                    if drift and old == saved["content_version"]:
                        observed = request["review"].get("observed_meaning")
                        require(observed in ("editorial", "substantive"), "Classify the user's changes since the adopted snapshot")
                        substantive = substantive or observed == "substantive"
                if old is None or substantive:
                    desired["content_version"] = 1 if old is None else old + 1
                    desired["body"] = _version_body(before["body"], desired["body"], desired["content_version"],
                                                     request["review"]["summary"])
                elif _log(before["body"]):
                    require(_log(before["body"]) in _log(desired["body"]), "Preserve version history")
            base = before
            phase = "edit"
            marker = before.get("marker")
        _values(desired, c)
        _relations(desired, obs, page_id=None if create else target)
        _preserve_blocks(before["body"], desired["body"])
        _pending(db, target)
        return _record("notion_update", {"workflow": "lumos", "operation_key": key, "version": 1,
            "state": "planned", "phase": phase, "mode": request["mode"], "page_id": target,
            "data_source_id": c["data_source_id"], "catalog": c, "before": base, "after": desired,
            "marker": marker, "baseline_ref": request["observation_ref"], "observation_ref": None,
            "refs": request["refs"], "review": request["review"], "request": request,
            "inventory": obs["candidates"], "project_context": obs["projects"]})
    return ws._mutate({"operation": "lumos_plan", "request": request}, actor, key, action)


def _encode(values, catalog):
    result = {}
    for name, value in values.items():
        if name == "body":
            continue
        spec = catalog["fields"][name]
        column = spec["name"]
        if spec["type"] == "date":
            result.update({f"date:{column}:start": value, f"date:{column}:end": None,
                           f"date:{column}:is_datetime": 0})
        elif spec["type"] == "checkbox":
            result[column] = "__YES__" if value else "__NO__"
        elif spec["type"] == "relation":
            result[column] = ["https://www.notion.so/" + pid.replace("-", "") for pid in value]
        else:
            result[column] = value
    return result


def _calls(record):
    c = record["catalog"]
    if record["phase"] == "create":
        return [{"tool": "notion_notion_create_pages", "arguments": {"allow_async": False,
            "parent": {"data_source_id": c["data_source_id"]}, "pages": [{
                "template_id": c["template"]["id"], "properties": _encode(
                    {"title": record["after"]["title"], "marker": record["marker"]}, c)}]}}]
    before, after = record["before"], record["after"]
    changes = {k: v for k, v in after.items() if before[k] != v}
    calls = []
    props = _encode(changes, c)
    if props:
        calls.append({"tool": "notion_notion_update_page", "arguments": {
            "page_id": record["page_id"], "command": "update_properties", "properties": props}})
    if "body" in changes:
        args = {"page_id": record["page_id"]}
        if before["body"].strip():
            args.update(command="update_content", content_updates=[{"old_str": before["body"], "new_str": after["body"]}])
        else:
            args.update(command="insert_content", content=after["body"], position={"type": "end"})
        calls.append({"tool": "notion_notion_update_page", "arguments": args})
    return calls


def step(ws, request, actor, key, *, attempt):
    request = json.loads(canonical(request))
    fields(request, {"operation_key", "expected_version", "observation_ref"})
    integer(request["expected_version"], "expected_version", 1)

    def action(db):
        previous = _latest(db, request["operation_key"])
        r = previous["record"]
        require(r.get("workflow") == "lumos", "Use the correct workflow", "forbidden")
        require(r["version"] == request["expected_version"], "Operation changed", "version_conflict")
        require(r["state"] in (("planned", "ready") if attempt else ("attempted", "unknown")), "Invalid phase/state", "conflict")
        obs = _observe(ws, db, request["observation_ref"])
        require(ws._source_row(db, request["observation_ref"]["id"])["created_at"] > previous["created_at"], "Capture a fresh observation")
        c = obs["catalog"]
        require(c["data_source_id"] == r["data_source_id"] and c["object_type"] == r["catalog"]["object_type"], "Observation scope differs", "forbidden")
        state, phase, target, before = "unknown", r["phase"], r["page_id"], r["before"]
        schema_same = c["fields"] == r["catalog"]["fields"]
        if phase == "create":
            search = obs["marker_search"]
            require(search is not None and search["marker"] == r["marker"] and search["complete"] is True,
                    "Complete an exact marker search in the bound data source")
            hits = search["page_ids"]
            if len(hits) > 1:
                state = "conflict"
            elif hits:
                page = next((p for p in obs["pages"] if p["page_id"] == hits[0]), None)
                require(page is not None and page["values"].get("marker") == r["marker"], "Fetch the actual marker hit")
                template_value = {**r["before"], "title": page["values"]["title"]}
                title_ok = page["values"]["title"] in (r["after"]["title"], r["catalog"]["template"]["values"]["title"])
                settled = page.get("template_settled") is True
                if schema_same and settled and all(_equal(k, page["values"][k], v) for k, v in r["after"].items()):
                    state, target = "verified", page["page_id"]
                elif schema_same and settled and title_ok and all(_equal(k, page["values"][k], v) for k, v in template_value.items()):
                    state, phase, target, before = "ready", "fill", page["page_id"], page["values"]
                # Partial/async template observations never trigger re-creation or overwrite.
            elif attempt:
                same = schema_same and c["template"] == r["catalog"]["template"] and obs["candidates"] == r["inventory"]
                state = "attempted" if same and obs["projects"] == r["project_context"] else "conflict"
        else:
            page = next((p for p in obs["pages"] if p["page_id"] == target), None)
            require(page is not None, "Fetch the exact target page")
            changed = {k for k in r["after"] if r["after"][k] != r["before"][k]}
            # Fill checks all mapped fields to preserve edits made while the template was applying.
            context_fields = {"title", "body", "content_version", "project_ids", "parent_ids", "service_ids", "level", "direction"}
            guarded = set(r["before"]) if phase == "fill" else changed | (context_fields & r["before"].keys())
            current = page["values"]
            marker_ok = phase != "fill" or current.get("marker") == r["marker"]
            if schema_same and marker_ok and all(_equal(k, current[k], r["after"][k]) for k in changed):
                state = "verified"
            elif attempt:
                state = "attempted" if schema_same and all(current[k] == r["before"][k] for k in guarded) else "conflict"
            if attempt and state == "attempted":
                _relations(r["after"], obs, page_id=target)
        return _record("notion_update", {**r, "version": r["version"] + 1, "state": state,
            "phase": phase, "page_id": target, "before": before, "observation_ref": request["observation_ref"]})
    result = ws._mutate({"operation": "lumos_attempt" if attempt else "lumos_verify", "request": request}, actor, key, action)
    result["dispatch"] = bool(attempt and not result["replayed"] and result["record"]["state"] == "attempted")
    if result["dispatch"]:
        result["calls"] = _calls(result["record"])
    return result


def repair(ws, request, actor, key):
    """Prepare only remaining fields after a definite host-observed rejection.

    Timeouts are not evidence of rejection. No request is sent by this method.
    Keeping the original after-values prevents a second Note version bump.
    """
    request = json.loads(canonical(request))
    fields(request, {"operation_key", "expected_version", "observation_ref", "rejection_ref", "reason"})
    integer(request["expected_version"], "expected_version", 1)
    text(request["reason"], "definite rejection explanation")

    def action(db):
        previous = _latest(db, request["operation_key"])
        r = previous["record"]
        require(r.get("workflow") == "lumos" and r["state"] == "unknown", "Repair only inspected unknown Lumos writes", "conflict")
        require(r["version"] == request["expected_version"], "Operation changed", "version_conflict")
        ref = request["rejection_ref"]
        ws._check_ref(db, ref)
        require(ref["type"] == "source" and ws._source_row(db, ref["id"])["kind"] == "document",
                "Capture the actual definite rejection; host verifies no pending remote request")
        obs = _observe(ws, db, request["observation_ref"])
        require(ws._source_row(db, request["observation_ref"]["id"])["created_at"] > previous["created_at"], "Capture a fresh observation")
        require(obs["catalog"]["data_source_id"] == r["data_source_id"] and obs["catalog"]["fields"] == r["catalog"]["fields"],
                "Repair scope/schema differs", "forbidden")
        if r["phase"] == "create":
            search = obs["marker_search"]
            require(search is not None and search == {"marker": r["marker"], "complete": True, "page_ids": []},
                    "Creation may exist; continue marker recovery, never recreate")
            return _record("notion_update", {**r, "version": r["version"] + 1, "state": "reconciled",
                "observation_ref": request["observation_ref"], "repair": request})
        page = next((p for p in obs["pages"] if p["page_id"] == r["page_id"]), None)
        require(page is not None, "Read the actual target")
        current = page["values"]
        require(all(current[k] == r["before"][k] or current[k] == r["after"][k] for k in r["before"]),
                "Human changes require comparison; do not repair over them", "conflict")
        return _record("notion_update", {**r, "version": r["version"] + 1, "state": "ready",
            "before": current, "observation_ref": request["observation_ref"], "repair": request})
    return {**ws._mutate({"operation": "lumos_repair", "request": request}, actor, key, action), "dispatch": False}
