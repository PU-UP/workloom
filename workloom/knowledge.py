"""Explicit single-document capture, never vault discovery or external writes.

Notion content is supplied by the host's connected fetch tool (or an export).
The capture description records that boundary instead of claiming a direct sync.
"""

from pathlib import Path
from urllib.parse import urlparse

from .domain import require, text
from .service import MAX_SOURCE_BYTES


def capture(workspace, *, provider, file, locator, title, coverage, actor, key):
    require(provider in ("notion", "obsidian"), "Unknown knowledge provider")
    text(coverage, "capture coverage", 1000)
    path = Path(file).expanduser().resolve(strict=True)
    if provider == "obsidian":
        require(path.suffix.lower() == ".md", "Select one Markdown note")
        require(locator == str(path), "Obsidian locator must be the resolved note path")
    else:
        url = urlparse(locator)
        require(url.scheme == "https" and url.hostname in ("notion.so", "www.notion.so", "notion.site", "www.notion.site")
                and url.username is None and url.password is None, "Use a canonical HTTPS Notion page URL")
    require(not path.is_relative_to(Path(__file__).resolve().parents[1]), "Knowledge input must be outside the source repository")
    with path.open("rb") as stream:
        body = stream.read(MAX_SOURCE_BYTES + 1)
    # Capture and linking are separate transactions. Keep the verified source if linking fails.
    receipt = workspace.ingest(body, title=title, kind="document",
        origin=f"{provider}; locator={locator}; coverage={coverage}", actor=actor, key=key)
    return {"receipt": receipt, "document_operation": {
        "op": "set_document", "provider": provider, "locator": locator,
        "source": receipt["ref"], "refs": [receipt["ref"]],
        "captured_at": receipt["created_at"], "coverage": coverage},
        "linked": False, "next": "Read knowledge topic, validate and commit document_operation with a separate stable key"}
