"""Lumos business plans and host-executed Notion commands; no network or model.

The host supplies captured observations and semantic judgments. These checks
enforce structure and recovery, not the truth of a model's interpretation.
"""

from difflib import SequenceMatcher
import json
import re
import unicodedata

from .domain import fields, integer, references, require, text, calendar_date, strict_json
from .notion import notion_id, _record, _latest, _rows, _decode, _pending
from .service import canonical, digest


TYPES = {
    "Task": {"title": "title", "category": "select", "project_ids": "relation",
             "concern_on": "date", "completed": "checkbox", "priority": "select"},
    "Project": {"title": "title", "status": "select", "parent_ids": "relation"},
    "Note": {"title": "title", "note_type": "select", "content_version": "number",
             "project_ids": "relation"},
}
OPTIONAL = {"marker": "rich_text", "domains": "multi_select"}
LINKS = {"Task": ("note_ids", "Note"), "Note": ("task_ids", "Task")}
CAPTURE = {"title": "title", "processing_status": "status"}
CAPTURE_STATUSES = {"待整理", "待澄清", "已整理"}


def bind(ws, request, actor, key):
    request = json.loads(canonical(request))
    fields(request, TYPES, {"Capture"})
    for value in request.values():
        notion_id(value)
    require(len(set(request.values())) == len(request), "Bind distinct data sources")

    def action(db):
        existing = _rows(db, "lumos_bind").fetchone()
        if existing:
            old_scope = _decode(existing)["record"]
            require("Capture" not in old_scope and "Capture" in request and
                    all(request[k] == v for k, v in old_scope.items()),
                    "Only adding Capture to an unchanged three-source binding is allowed", "already_exists")
        old = _rows(db, "notion_bind").fetchone()
        if old:
            require(_decode(old)["record"]["data_source_id"] == request["Task"], "Task binding differs", "conflict")
        return _record("lumos_bind", request)
    return ws._mutate({"operation": "lumos_bind", "request": request}, actor, key, action)


def _scope(db):
    row = _rows(db, "lumos_bind").fetchone()
    require(row is not None, "Bind the intended data sources first", "not_found")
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
            if catalog["object_type"] == "Capture":
                require(isinstance(item, str) and len(item) <= 1000, "Invalid Capture title")
            else:
                text(item, name, 1000)
        elif kind in ("select", "status", "rich_text"):
            if item is not None:
                text(item, name, 1000)
            if kind in ("select", "status"):
                require(item is None or item in spec["options"], "Unknown select option: " + name)
        elif kind == "multi_select":
            require(isinstance(item, list) and all(isinstance(x, str) and x in spec["options"] for x in item),
                    "Unknown multi-select option")
        elif kind == "relation":
            _ids(item)
            if name in ("note_ids", "task_ids"):
                value[name] = sorted(item)
        elif kind == "date":
            calendar_date(item)
        elif kind == "checkbox":
            require(type(item) is bool, "Checkbox must be boolean")
        elif kind == "number" and item is not None:
            integer(item, name, 1)


def _observe(ws, db, ref):
    value = _document(ws, db, ref)
    fields(value, {"catalog", "candidates", "projects", "pages", "marker_search"}, {"related"})
    c = value["catalog"]
    fields(c, {"object_type", "data_source_id", "fields", "template"})
    require(isinstance(c["object_type"], str) and c["object_type"] in TYPES.keys() | {"Capture"}, "Unknown object type")
    scope = _scope(db)
    require(c["object_type"] in scope and c["data_source_id"] == scope[c["object_type"]],
            "Unbound data source", "forbidden")
    is_capture = c["object_type"] == "Capture"
    required = CAPTURE if is_capture else TYPES[c["object_type"]]
    optional = {} if is_capture else OPTIONAL | ({"start_on": "date"} if c["object_type"] == "Task" else {})
    link, peer = LINKS.get(c["object_type"], (None, None))
    if link:
        optional = optional | {link: "relation"}
    fields(c["fields"], required, optional)
    names = []
    for name, spec in c["fields"].items():
        fields(spec, {"name", "type"}, {"options", "data_source_id", "synced_property_name"})
        text(spec["name"], "property name", 200)
        require(spec["type"] == (required | optional)[name], "Property type drift: " + name)
        names.append(spec["name"])
        if spec["type"] in ("select", "multi_select", "status"):
            require(isinstance(spec.get("options"), list) and all(isinstance(x, str) for x in spec["options"]),
                    "Capture current options")
        if spec["type"] == "relation":
            require(spec.get("data_source_id") == scope[peer if name == link else "Project"],
                    "Relation points outside the intended bound data source", "forbidden")
            if name == link:
                text(spec.get("synced_property_name"), "actual reciprocal property name", 200)
    require(len(set(names)) == len(names), "Property mappings must be distinct")
    if is_capture:
        require(set(c["fields"]["processing_status"]["options"]) == CAPTURE_STATUSES,
                "Capture requires the three existing processing statuses")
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
        fields(project, {"page_id", "parent_ids"})
        _ids(project["parent_ids"])
        require(len(project["parent_ids"]) <= 1, "Project has at most one parent")
    _ids([item["page_id"] for item in value["projects"]])
    for page in value["pages"]:
        fields(page, {"page_id", "data_source_id", "complete", "values"}, {"template_settled"})
        require(type(page.get("template_settled", False)) is bool, "Invalid template completion evidence")
        require(page["data_source_id"] == c["data_source_id"], "Page is outside target data source", "forbidden")
        require(page["complete"] is True, "Read all blocks and mapped properties, including relation pagination")
        _values(page["values"], c)
        if is_capture:
            require(page["values"]["processing_status"] in CAPTURE_STATUSES, "Capture status cannot be empty")
    _ids([item["page_id"] for item in value["pages"]])
    related = value.get("related", [])
    require(isinstance(related, list), "Related pages must be a list")
    for page in related:
        fields(page, {"page_id", "data_source_id", "complete", "property", "ids"})
        require(link in c["fields"] and page["data_source_id"] == scope[peer],
                "Related page is outside the reciprocal data source", "forbidden")
        require(page["complete"] is True, "Read the entire reciprocal relation, including pagination")
        spec = c["fields"][link]
        require(page["property"] == {"name": spec["synced_property_name"], "type": "relation",
                "data_source_id": c["data_source_id"], "synced_property_name": spec["name"]},
                "Read the actual reciprocal schema; independent one-way properties are not a pair", "forbidden")
        _ids(page["ids"])
    _ids([page["page_id"] for page in related])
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
    plain_mentions = not re.search(r'<mention\b[^>]*>[^<]*<(?!/mention>)', body)
    # Limit list compatibility to bodies without raw blocks. Do not parse block
    # nesting: literal or mismatched closing tags can falsely end a container.
    plain_lists = not re.search(r'</?[A-Za-z]', body)
    for line in body.replace("\r\n", "\n").split("\n"):
        fence = re.match(r"^\s*(`{3,}|~{3,})", line)
        # Notion fetch renders simple inline code as <code>; keep literals exact.
        # shortcut: ambiguous delimiters/entities stay unequal until evidenced.
        if (not fenced and not fence and not line.startswith(("    ", "\t"))
                and "``" not in line and "\\`" not in line and "<code" not in line):
            line = re.sub(r"`([^`<>&\n]+)`", r"<code>\1</code>", line)
        if fence:
            if fenced is None:
                fenced = fence[1]
            elif fence[1][0] == fenced[0] and len(fence[1]) >= len(fenced) and not line[fence.end():].strip():
                fenced = None
            lines.append(line)
            blank = False
        elif fenced or line.startswith(("    ", "\t")) or "`" in line or "<code>" in line:
            lines.append(line)
        else:
            # Notion resolves plain page-mention labels from the target title.
            # shortcut: other URLs, attributes and nested labels remain strict.
            if plain_mentions:
                line = re.sub(
                    r'(?<!\\)(<mention url="https://app\.notion\.com/p/[0-9a-f]{32}">)[^<>\n]*</mention>',
                    r'\1</mention>', line)
            for part in line.replace("<br />", "\n").split("\n"):
                if part.strip() in ("", "<p />", "<empty-block/>"):
                    # A blank after an ATX heading does not introduce a paragraph.
                    if lines and re.match(r"^#{1,6} ", lines[-1]):
                        continue
                    if lines and not blank:
                        lines.append("")
                    blank = True
                else:
                    # Only the evidenced blank between plain top-level '-' items.
                    if (plain_lists and len(lines) >= 2 and lines[-1] == ""
                            and re.fullmatch(r"- [^<>`]+", lines[-2])
                            and re.fullmatch(r"- [^<>`]+", part)):
                        lines.pop()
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
    # Verified historical evidence keeps its original schema. Validating it as
    # a new write observation would break context after a field-model change.
    obs = _document(ws, db, record["observation_ref"])
    page = next(p for p in obs["pages"] if p["page_id"] == page_id)
    return {"values": page["values"], "observation_ref": record["observation_ref"],
            "operation_key": record["operation_key"], "receipt_id": result["receipt_id"]}


def context(ws, page_id):
    notion_id(page_id)
    with ws._db() as db:
        adopted = _adopted(ws, db, page_id)
        linked = {}
        for row in db.execute("SELECT result FROM receipts WHERE json_extract(result, '$.operation')='notion_update' "
                              "AND json_extract(result, '$.record.capture.page_id')=? ORDER BY rowid DESC", (page_id,)):
            r = _decode(row)["record"]
            origin = r.get("capture")
            if origin and origin["page_id"] == page_id and r["operation_key"] not in linked:
                linked[r["operation_key"]] = {k: r[k] for k in
                    ("operation_key", "version", "state", "page_id", "capture")}
    return {"page_id": page_id, "adopted": adopted, "capture_operations": list(linked.values()),
            "current_authority": "Fetch Notion; this is historical evidence", "dispatch": False}


def _relations(value, obs, *, page_id=None):
    kind = obs["catalog"]["object_type"]
    if kind == "Capture":
        return
    projects = {x["page_id"]: x["parent_ids"] for x in obs["projects"]}
    names = ("parent_ids",) if kind == "Project" else ("project_ids",)
    for name in names:
        for pid in value[name]:
            require(pid in projects and pid != page_id, "Fetch related Projects; no self-relation", "forbidden")
    if kind == "Project":
        require(len(value["parent_ids"]) <= 1, "Project has at most one parent")
        ancestors = value["parent_ids"]
        seen = {page_id} if page_id else set()
        while ancestors:
            parent = ancestors[0]
            require(parent not in seen, "Project hierarchy cannot contain a cycle")
            require(parent in projects, "Fetch the complete parent chain", "forbidden")
            seen.add(parent)
            ancestors = projects[parent]
    if kind == "Task":
        require(len(value["project_ids"]) <= 1, "Task has one primary Project; cross-links belong in content")


def _links_match(targets, values, obs, page_id):
    """Only check membership of this page; never overwrite a peer's other links."""
    link, _ = LINKS.get(obs["catalog"]["object_type"], (None, None))
    peers = {p["page_id"]: p for p in obs.get("related", [])}
    return all(pid != page_id and pid in peers and (page_id is None or
               ((page_id in peers[pid]["ids"]) == (pid in values[link]))) for pid in targets)


def _creation_policy(ws, db, policy, obs, desired):
    kind = obs["catalog"]["object_type"]
    if kind != "Project":
        require(policy is None, "Project policy is only for Project creation")
        return
    require(isinstance(policy, dict), "Project creation needs a management perspective justification")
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


def _capture_page(ws, db, ref):
    obs = _observe(ws, db, ref)
    require(obs["catalog"]["object_type"] == "Capture" and len(obs["pages"]) == 1,
            "Read one complete bound Capture")
    return obs, obs["pages"][0]


def _capture_text(page):
    return page["values"]["title"] + "\n" + page["values"]["body"]


def _capture_origin(ws, db, value):
    fields(value, {"source_ref", "start", "end"})
    _, page = _capture_page(ws, db, value["source_ref"])
    integer(value["start"], "Capture start", 0)
    integer(value["end"], "Capture end", 1)
    content = _capture_text(page)
    require(content.strip() and value["start"] < value["end"] <= len(content), "Invalid Capture character range")
    return {**value, "page_id": page["page_id"]}


def _capture_targets(ws, db, origin, parts):
    """Check receipts, not host assertions of successful distribution."""
    require(isinstance(parts, list) and parts, "Account for every part of the Capture text")
    cursor, destinations, questions = 0, [], []
    for part in parts:
        fields(part, {"start", "end", "targets", "question"})
        integer(part["start"], "part start", 0)
        integer(part["end"], "part end", 1)
        require(part["start"] == cursor and cursor < part["end"] <= origin["end"],
                "Parts must cover the text in order without gaps or overlaps")
        cursor = part["end"]
        require(isinstance(part["targets"], list) and all(isinstance(k, str) for k in part["targets"]),
                "Targets must be operation keys")
        require(len(set(part["targets"])) == len(part["targets"]), "Duplicate target operation")
        if part["question"] is not None:
            text(part["question"], "unresolved question", 2000)
            questions.append(part["question"])
        require(part["targets"] or part["question"] is not None, "Do not silently discard a Capture part")
        for operation_key in part["targets"]:
            event = _latest(db, operation_key)
            r = event["record"]
            require(r.get("workflow") == "lumos" and r["state"] == "verified" and
                    r["catalog"]["object_type"] in TYPES, "Verify every target before updating Capture status", "conflict")
            expected = {**origin, "start": part["start"], "end": part["end"]}
            require(r.get("capture") == expected, "Target is not linked to this exact Capture part", "forbidden")
            destinations.append({"operation_key": operation_key, "version": r["version"],
                "page_id": r["page_id"], "object_type": r["catalog"]["object_type"],
                "url": "https://www.notion.so/" + r["page_id"].replace("-", ""),
                "observation_ref": r["observation_ref"]})
    require(cursor == origin["end"], "Account for the complete Capture text")
    return destinations, questions


def _capture_plan(ws, request, actor, key):
    fields(request, {"mode", "source_ref", "observation_ref", "refs", "parts"})

    def action(db):
        _refs(ws, db, request["refs"], user=True)
        _, source = _capture_page(ws, db, request["source_ref"])
        obs, page = _capture_page(ws, db, request["observation_ref"])
        require(page["page_id"] == source["page_id"] and
                all(page["values"][k] == source["values"][k] for k in ("title", "body")),
                "Capture changed; review the new input before closing it", "conflict")
        origin = _capture_origin(ws, db, {"source_ref": request["source_ref"], "start": 0,
                                          "end": len(_capture_text(source))})
        destinations, questions = _capture_targets(ws, db, origin, request["parts"])
        _pending(db, page["page_id"])
        before = page["values"]
        return _record("notion_update", {"workflow": "lumos", "operation_key": key, "version": 1,
            "state": "planned", "phase": "edit", "mode": "capture", "page_id": page["page_id"],
            "data_source_id": obs["catalog"]["data_source_id"], "catalog": obs["catalog"],
            "before": before, "after": {**before, "processing_status": "待澄清" if questions else "已整理"},
            "marker": None, "baseline_ref": request["observation_ref"], "observation_ref": None,
            "refs": request["refs"], "request": request, "capture": origin,
            "destinations": destinations, "questions": questions})
    return ws._mutate({"operation": "lumos_plan", "request": request}, actor, key, action)


def _task_review(ws, db, review, before, desired, *, create=False):
    task = review.get("task")
    require(isinstance(task, dict),
            "Task plans require review.task: next_step, all mapped business properties and related assessments; "
            "see docs/lumos-workflow.md#task-编辑审阅")
    properties = desired.keys() - {"body", "marker"}
    fields(task, properties | {"next_step", "related"})
    text(task["next_step"], "Task next step or completion basis", 2000)
    for name in properties:
        assessment = task[name]
        fields(assessment, {"action", "reason", "refs"})
        require(assessment["action"] in ("update", "keep", "defer"),
                f"Review Task {name}: update, keep or defer")
        text(assessment["reason"], f"Task {name} reasoning", 2000)
        _refs(ws, db, assessment["refs"])
        changed = not _equal(name, before[name], desired[name])
        require(changed == (assessment["action"] == "update"),
                f"Task {name} review must match the actual change")
    fields(task["related"], {"Project", "Note"})
    for kind, relation in (("Project", "project_ids"), ("Note", "note_ids")):
        items = task["related"][kind]
        require(isinstance(items, list), f"Review related {kind} objects as a list")
        ids = []
        for item in items:
            fields(item, {"page_id", "action", "reason", "refs"})
            notion_id(item["page_id"])
            ids.append(item["page_id"])
            require(item["action"] in ("update", "keep", "defer"), f"Review related {kind} impact")
            text(item["reason"], f"Related {kind} reasoning", 2000)
            _refs(ws, db, item["refs"])
        expected = set(desired.get(relation, [])) | (set() if create else set(before.get(relation, [])))
        require(len(ids) == len(set(ids)) and set(ids) == expected,
                f"Review every retained, added and removed {kind} object exactly once")


def plan(ws, request, actor, key):
    request = json.loads(canonical(request))
    if isinstance(request, dict) and request.get("mode") == "capture":
        return _capture_plan(ws, request, actor, key)
    fields(request, {"mode", "observation_ref", "refs", "review", "changes"},
           {"query", "selection", "sections", "policy", "reuse_reason", "capture", "project_id"})
    require(request["mode"] in ("edit", "create"), "Unknown Lumos mode")
    fields(request["review"], {"meaning", "summary"}, {"decision_refs", "observed_meaning", "scope_preserved", "status_reason", "task"})
    require(request["review"]["meaning"] in ("editorial", "substantive"), "Classify semantic change")
    text(request["review"]["summary"], "change summary", 2000)

    def action(db):
        _refs(ws, db, request["refs"], user=True)
        if request["review"].get("decision_refs"):
            _refs(ws, db, request["review"]["decision_refs"], user=True)
        obs = _observe(ws, db, request["observation_ref"])
        c = obs["catalog"]
        kind = c["object_type"]
        require(kind in TYPES, "Use mode=capture to process Captures", "forbidden")
        origin = _capture_origin(ws, db, request["capture"]) if "capture" in request else None
        changes = request["changes"]
        fields(changes, set(), c["fields"].keys() | {"body"})
        require(not {"marker", "content_version"} & changes.keys(), "Marker and content version are maintained by the workflow")
        create = request["mode"] == "create"
        require(create or "project_id" not in request, "Creation context must not silently move an existing object")
        if create:
            if kind == "Project":
                require("status" in changes, "Choose Project status explicitly; do not inherit a template status")
                if changes["status"] is None:
                    text(request["review"].get("status_reason"), "why Project status is not yet known", 2000)
            require(c["template"] is not None and "marker" in c["fields"],
                    "Creation requires the current default template and a mapped rich-text marker property")
            require(obs["candidates"]["complete"] is True, "Finish the bound data source inventory before creating")
            require("body" not in changes and "title" in changes, "Fill template sections; do not replace the template")
            before = c["template"]["values"]
            require(before.get("marker") is None, "Default template must not supply an operation marker")
            desired = {**before, **changes}
            _values(desired, c)
            relation = "parent_ids" if kind == "Project" else "project_ids"
            if "project_id" in request:
                notion_id(request["project_id"])
                require(relation not in changes or request["project_id"] in changes[relation],
                        "Explicit project assignment conflicts with the creation context", "conflict")
                if relation not in changes:
                    desired[relation] = [request["project_id"]]
            elif relation not in changes:
                desired[relation] = []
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
            if kind == "Project":
                boundary = request["policy"]["boundary"]
                rendered = "\n".join(f"{label}：{boundary[name]}" for name, label in
                                     (("goal", "目标"), ("includes", "包含"), ("excludes", "不包含"), ("review_at", "结束或复盘节点")))
                heading = "目标与范围" if any(m[3] == "目标与范围" for m in _headings(desired["body"])) else "工作范围"
                desired["body"] = _section(desired["body"], heading, rendered)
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
            relation = "parent_ids" if kind == "Project" else "project_ids"
            require(set(selected["project_ids"]) == set(before[relation]),
                    "Candidate project scope is stale; rebuild matching evidence", "conflict")
            desired = {**before, **changes}
            _values(desired, c)
            require(desired != before or kind == "Note" or origin is not None, "No effective content change")
            if kind == "Project":
                require(request["review"].get("scope_preserved") is True,
                        "Review Project boundary meaning explicitly; splitting/merging needs a separate proposal")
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
        if kind == "Task":
            _task_review(ws, db, request["review"], before, desired, create=create)
        link, _ = LINKS.get(kind, (None, None))
        link_targets = sorted(set(before[link]) | set(desired[link])) if link in desired and (
            create or before[link] != desired[link] or (origin is not None and desired == before)) else []
        require(_links_match(link_targets, before, obs, None if create else target),
                "Read consistent reciprocal relations for every added, retained and removed target", "conflict")
        for pid in link_targets:
            _pending(db, pid)
        _preserve_blocks(before["body"], desired["body"])
        _pending(db, target)
        return _record("notion_update", {"workflow": "lumos", "operation_key": key, "version": 1,
            "state": "planned", "phase": phase, "mode": request["mode"], "page_id": target,
            "data_source_id": c["data_source_id"], "catalog": c, "before": base, "after": desired,
            "marker": marker, "baseline_ref": request["observation_ref"], "observation_ref": None,
            "refs": request["refs"], "review": request["review"], "request": request,
            "capture": origin,
            "relation_targets": link_targets,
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
        if r["mode"] == "capture":
            if attempt:
                destinations, _ = _capture_targets(ws, db, r["capture"], r["request"]["parts"])
                require(destinations == r["destinations"], "Capture target evidence changed; replan", "conflict")
                for destination in destinations:
                    _pending(db, destination["page_id"])
            page = next((p for p in obs["pages"] if p["page_id"] == target), None)
            require(page is not None, "Fetch the exact Capture page")
            current = page["values"]
            # Status alone cannot close new or concurrently edited input.
            if schema_same and current == r["after"]:
                state = "verified"
            elif attempt:
                state = "attempted" if schema_same and current == r["before"] else "conflict"
        elif phase == "create":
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
            context_fields = {"title", "body", "content_version", "project_ids", "parent_ids", "status"}
            adoption = not changed
            guarded = set(r["before"]) if phase == "fill" or adoption else changed | (context_fields & r["before"].keys())
            current = page["values"]
            marker_ok = phase != "fill" or current.get("marker") == r["marker"]
            verified_fields = guarded if adoption else changed
            if schema_same and marker_ok and all(_equal(k, current[k], r["after"][k]) for k in verified_fields):
                state = "verified"
            elif attempt:
                state = "attempted" if schema_same and all(current[k] == r["before"][k] for k in guarded) else "conflict"
            if attempt and state == "attempted":
                _relations(r["after"], obs, page_id=target)
        link_targets = r.get("relation_targets", [])
        if state == "verified" and not _links_match(link_targets, r["after"], obs, target):
            require(not attempt, "Read consistent reciprocal evidence before adopting an already applied change", "conflict")
            state = "unknown"
        if attempt and state == "attempted" and link_targets:
            if not _links_match(link_targets, before, obs, None if phase == "create" else target):
                state = "conflict"
            else:
                for pid in link_targets:
                    _pending(db, pid, exclude=r["operation_key"])
        return _record("notion_update", {**r, "version": r["version"] + 1, "state": state,
            "phase": phase, "page_id": target, "before": before, "observation_ref": request["observation_ref"]})
    result = ws._mutate({"operation": "lumos_attempt" if attempt else "lumos_verify", "request": request}, actor, key, action)
    result["dispatch"] = bool(attempt and not result["replayed"] and result["record"]["state"] == "attempted")
    if result["dispatch"]:
        result["calls"] = _calls(result["record"])
    return result


def repair(ws, request, actor, key):
    """Prepare remaining fields after a definite host-observed rejection.

    Timeouts are not evidence of rejection. No request is sent by this method.
    Keeping the original after-values prevents a second Note version bump.
    Capture input drift can reconcile a definitively completed status write.
    """
    request = json.loads(canonical(request))
    fields(request, {"operation_key", "expected_version", "observation_ref", "reason"}, {"rejection_ref", "completion_ref"})
    require(("rejection_ref" in request) != ("completion_ref" in request), "Supply one definite terminal result")
    integer(request["expected_version"], "expected_version", 1)
    text(request["reason"], "terminal result explanation")

    def action(db):
        previous = _latest(db, request["operation_key"])
        r = previous["record"]
        require(r.get("workflow") == "lumos" and r["state"] == "unknown", "Repair only inspected unknown Lumos writes", "conflict")
        require(r["version"] == request["expected_version"], "Operation changed", "version_conflict")
        completed = "completion_ref" in request
        require(not completed or r["mode"] == "capture", "Completion reconciliation is only for Capture", "forbidden")
        ref = request["completion_ref"] if completed else request["rejection_ref"]
        ws._check_ref(db, ref)
        require(ref["type"] == "source" and ws._source_row(db, ref["id"])["kind"] == "document",
                "Capture the actual terminal result; host verifies no pending remote request")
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
        if r["mode"] == "capture":
            # A single status write has no partial fields to repair. Preserve
            # any human edits and replan only after a definite terminal result.
            return _record("notion_update", {**r, "version": r["version"] + 1, "state": "reconciled",
                "observation_ref": request["observation_ref"], "repair": request})
        require(all(current[k] == r["before"][k] or current[k] == r["after"][k] for k in r["before"]),
                "Human changes require comparison; do not repair over them", "conflict")
        return _record("notion_update", {**r, "version": r["version"] + 1, "state": "ready",
            "before": current, "observation_ref": request["observation_ref"], "repair": request})
    return {**ws._mutate({"operation": "lumos_repair", "request": request}, actor, key, action), "dispatch": False}
