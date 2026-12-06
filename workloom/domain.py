"""Shared input validation for evidence and Notion operations."""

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
