"""Present a stored edit consistently to text-only clients and HTML readers."""

import json
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any

from .config import config
from .proposal_store import TRANSIT_ACTIONS, StoredProposal, canonical_digest

Record = dict[str, Any]
POI_CREATE_ACTIONS = frozenset({"node_create", "polygon_create"})
OPERATION_KEYS = (
    "create_nodes",
    "create_ways",
    "modify_ways",
    "modify_nodes",
    "delete_nodes",
)
ACTIVE = {"PREVIEWED", "AWAITING_APPROVAL"}


def conditional_deletions(payload: Record) -> list[int]:
    """Replacing a point with an area requires deletion in the same upload."""
    if payload.get("action") == "polygon_create":
        return []
    return [node["id"] for node in payload.get("delete_nodes", [])]


def requires_host_confirmation(action: str) -> bool:
    return (
        config.osm_require_host_confirmation
        or not config.is_development_api
        or action in POI_CREATE_ACTIONS
        or action in TRANSIT_ACTIONS
    )


def validate_review(proposal: StoredProposal) -> None:
    if proposal.api_target != config.current_api_base_url:
        raise ValueError(
            "Proposal belongs to a different API target. Open it on the original server."
        )
    if (
        canonical_digest(proposal.payload, proposal.api_target, proposal.osm_uid)
        != proposal.digest
    ):
        raise ValueError("Stored proposal digest mismatch. Do not apply this proposal.")


def _next_step(proposal: StoredProposal) -> str:
    if proposal.api_target != config.current_api_base_url:
        return "Use the original API target and account to inspect this proposal."
    if proposal.status == "SUPERSEDED":
        return "Review the replacement proposal and its own digest."
    if proposal.status == "RECONCILE_REQUIRED":
        return "Do not upload again. Run verify_osm_edit and inspect the original changeset."
    if proposal.status == "APPLYING":
        return "Wait for the uploader. If interrupted, run verify_osm_edit. Do not upload again."
    if proposal.status == "APPLIED":
        return "Use verify_osm_edit to check the saved receipt. Do not upload again."
    if proposal.status not in ACTIVE:
        return "This proposal cannot be applied. Review the current map and prepare a new preview."
    if proposal.payload.get("blocking_issues"):
        return "Resolve the blocking issues before reviewing a new revision."
    return "Check the changes, source and full digest. Publish only if the user explicitly requests it."


def overview(proposal: StoredProposal) -> Record:
    same_target = proposal.api_target == config.current_api_base_url
    return {
        "proposal_id": proposal.proposal_id,
        "status": proposal.status,
        "proposal_digest": proposal.digest,
        "created_at_unix": proposal.created_at,
        "expires_at_unix": proposal.expires_at,
        "api_target": proposal.api_target,
        "osm_uid": proposal.osm_uid,
        "changeset_id": proposal.changeset_id,
        "changeset_url": (
            f"{config.current_web_base_url}/changeset/{proposal.changeset_id}"
            if same_target and proposal.changeset_id
            else None
        ),
        "action": proposal.payload.get("action"),
        "summary": proposal.payload.get("summary"),
        "preview_uri": (
            f"ui://osm-edit/proposal/{proposal.proposal_id}"
            if same_target and proposal.status != "EXPIRED"
            else None
        ),
        "superseded_by": proposal.payload.get("_superseded_by"),
        "blocking_issue_count": len(proposal.payload.get("blocking_issues", [])),
        "next_steps": [_next_step(proposal)],
    }


def node_tag_diff(payload: Record) -> list[Record]:
    """Compare the actual snapshots so a no-op alongside a change stays out."""
    if payload.get("action") != "node_tag_update":
        return []
    node = payload["modify_nodes"][0]
    before = payload["snapshot_nodes"][str(node["id"])]["tags"]
    after = node["tags"]
    return [
        {"key": key, "before": before.get(key), "after": after.get(key)}
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    ]


def review_details(proposal: StoredProposal) -> Record:
    """Return approved operations, omitting raw survey context and transport errors."""
    validate_review(proposal)
    payload = proposal.payload
    fields = (
        "changeset_comment",
        "changeset_source",
        "evidence",
        "warnings",
        "blocking_issues",
        "duplicate_search",
        "duplicate_decisions",
        "revision",
        "replacement",
        "relation_before",
        "relation_tags",
        "members",
        "omitted_stops",
        "source_basis",
        "directions",
        "split_node_ids",
        "preserved_nodes",
        "endpoint_snaps",
        "endpoint_way_connections",
        "dangling_endpoints",
    )
    return {
        **overview(proposal),
        **{key: payload[key] for key in fields if key in payload},
        "operations": {key: payload[key] for key in OPERATION_KEYS if key in payload},
        "conditional_deletions": conditional_deletions(payload),
        "tag_diff": node_tag_diff(payload),
        "confirmation_required": requires_host_confirmation(payload["action"]),
    }


def _tag_table(changes: list[Record]) -> str:
    rows = []
    for change in changes:
        before, after = change["before"], change["after"]
        kind = "Added" if before is None else "Removed" if after is None else "Changed"
        cells = "".join(
            "<td><em>Absent</em></td>" if value is None else f"<td>{escape(value)}</td>"
            for value in (before, after)
        )
        rows.append(
            f'<tr><th scope="row"><code>{escape(change["key"]).replace("_", "_<wbr>")}</code>'
            f'<small class="{kind.lower()}">{kind}</small></th>{cells}</tr>'
        )
    return (
        '<table><caption>Tag changes</caption><thead><tr><th scope="col">Tag</th>'
        '<th scope="col">Before</th><th scope="col">After</th></tr></thead><tbody>'
        + "".join(rows)
        + "</tbody></table>"
    )


def review_intro(proposal: StoredProposal) -> str:
    data = review_details(proposal)
    blocks = data.get("blocking_issues", [])
    status = escape(proposal.status)
    urgent = blocks or proposal.status in {
        "RECONCILE_REQUIRED",
        "FAILED",
        "STALE",
        "EXPIRED",
    }
    environment = config.api_environment
    target = {
        "development": "Development sandbox",
        "production": "Production · live map",
        "custom": "Custom API",
    }[environment]
    parts = [
        f'<p class="state{" attention" if environment != "development" else ""}">{target}</p> ',
        f'<p class="state{" attention" if urgent else ""}">{status}</p>',
        f'<p class="next">{escape(data["next_steps"][0])}</p>',
    ]
    if blocks:
        parts.append(
            '<section class="alert"><h2>Blocking issues</h2><ul>'
            + "".join(f"<li>{escape(str(item))}</li>" for item in blocks)
            + "</ul></section>"
        )
    if data["tag_diff"]:
        node = proposal.payload["modify_nodes"][0]
        parts.append(
            f'<p>Node {escape(str(node["id"]))} · Version {escape(str(node["version"]))} · Coordinates unchanged '
            f'({escape(str(node["lat"]))}, {escape(str(node["lon"]))})</p>'
            + _tag_table(data["tag_diff"])
        )
    elif data["operations"]:
        labels = {
            "create_nodes": "Create",
            "create_ways": "Create",
            "modify_nodes": "Update",
            "modify_ways": "Update",
            "delete_nodes": "Delete",
        }
        counts = []
        for key, items in data["operations"].items():
            if items:
                kind = key.split("_")[1].removesuffix("s")
                operation = f'{labels[key]} {len(items)} {kind}{"s" if len(items) != 1 else ""}'
                if key == "delete_nodes":
                    operation += (
                        " only if unused"
                        if data["conditional_deletions"]
                        else " (required for replacement)"
                    )
                counts.append(operation)
        if counts:
            parts.append("<p><strong>" + " · ".join(counts) + "</strong></p>")
    fields = [
        ("Proposal source", data.get("changeset_source")),
        ("Proposal comment", data.get("changeset_comment")),
        ("API target", proposal.api_target),
        ("OSM user ID", proposal.osm_uid),
        ("Proposal ID", proposal.proposal_id),
        ("Replaced by", data["superseded_by"]),
        ("Changeset", data["changeset_url"]),
    ]
    if proposal.status in ACTIVE:
        fields.append(
            (
                "Expires",
                datetime.fromtimestamp(proposal.expires_at, timezone.utc).strftime(
                    "%Y-%m-%d %H:%M:%S UTC"
                ),
            )
        )
        if not data["confirmation_required"]:
            parts.append(
                '<p class="alert">Host confirmation is disabled for this development edit.</p>'
            )
    parts.append(
        "<dl>"
        + "".join(
            f"<dt>{label}</dt><dd>{escape(str(value))}</dd>"
            for label, value in fields
            if value is not None
        )
        + f"<dt>SHA-256</dt><dd><code>{escape(proposal.digest)}</code></dd></dl>"
    )
    if data.get("warnings"):
        parts.append(
            '<section class="warning"><h2>Review notes</h2><ul>'
            + "".join(f"<li>{escape(str(item))}</li>" for item in data["warnings"])
            + "</ul></section>"
        )
    if any(data["operations"].values()):
        operations = {key: value for key, value in data["operations"].items() if value}
        if data.get("evidence"):
            operations["evidence"] = data["evidence"]
        parts.append(
            "<details><summary>Exact element operations</summary><pre>"
            + escape(json.dumps(operations, ensure_ascii=False, indent=2))
            + "</pre></details>"
        )
    return "".join(parts)


def review_page(title: str, content: str) -> str:
    style = Path(__file__).with_name("review.css").read_text(encoding="utf-8")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)}</title><style>{style}</style></head><body>"
        "<main><header><span>OSM Edit MCP</span>"
        f"<h1>{escape(title)}</h1></header>{content}</main></body></html>"
    )
