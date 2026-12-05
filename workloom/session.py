"""Host-neutral session identity; the host performs the actual chat rename."""

from .domain import require, text


def session_context(role, objective, runtime="codex"):
    require(role in ("ops", "lumos"), "role must be ops or lumos")
    text(objective, "objective", 300)
    text(runtime, "runtime", 80)
    label = "Ops" if role == "ops" else "Lumos"
    objective = " ".join(objective.split())
    return {"role": role, "actor": f"agent:{role}:{runtime}",
            "title": f"{label} · {objective[:60]}", "renamed": False,
            "next": "Use the host's chat-title tool; never claim renamed from this command alone",
            "decision_scope": "repository implementation" if role == "ops" else "work organization",
            "business_commitments": "require user evidence; actor is not authorization"}
