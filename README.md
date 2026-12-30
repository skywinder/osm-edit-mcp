# OSM Edit MCP

[![MCP Badge](https://lobehub.com/badge/mcp/pk-osm-edit-mcp)](https://lobehub.com/mcp/pk-osm-edit-mcp)
[![PyPI](https://img.shields.io/pypi/v/osm-edit-mcp.svg)](https://pypi.org/project/osm-edit-mcp/)
[![CI](https://github.com/skywinder/osm-edit-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/skywinder/osm-edit-mcp/actions/workflows/ci.yml)
[![Python](https://img.shields.io/pypi/pyversions/osm-edit-mcp.svg)](https://pypi.org/project/osm-edit-mcp/)
[![License](https://img.shields.io/pypi/l/osm-edit-mcp.svg)](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/LICENSE)

Use an MCP assistant to find places in OpenStreetMap, compare GPX surveys
and review edits to points of interest, roads and bus routes.

**Alpha.** The default editing workflow saves a proposal for review. Before
publication, check its API, account, source and exact changes. Production
requires a human confirmation in the MCP host bound to the full proposal digest.

## Choose a profile

| Task | `OSM_TOOL_PROFILE` | Getting started |
| --- | --- | --- |
| Find nearby places | `discovery` | Three search tools. No account required. |
| Compare GPX surveys and inspect public roads | `road-inspection` | Five read-only tools. Keep tracks local and send only a search bounding box to Overpass. [GPX comparison guide](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/README.md#read-only-road-inspection) |
| Review POIs, roads or transit | `full` (default) | Start with the development sandbox. Saving an uploadable proposal requires OAuth. [Editing setup](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/MCP_CLIENT_SETUP.md#editing-authentication) |

## Review an edit

The full profile offers guided prompts for POIs, GPX roads and directional
bus routes. Each prompt stops at a preview. Try asking your assistant to
review the opening hours of an existing café using an on-site observation.

Reopen a saved edit with `get_edit_proposal(proposal_id=...)`. You can
inspect the before/after tag table, blocking issues and exact operations
even when your host has no map viewer. Use `verify_osm_edit` if a connection
drops during publication. Never upload again to check what happened.
[Proposal states and recovery](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/README.md#reopen-a-saved-proposal)

- [POI nodes](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/reviewed-node-creation.md), [tag updates](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/reviewed-node-tag-edits.md) and [four-sided polygons](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/reviewed-poi-polygons.md) support exact readback. Resolve potential duplicates using independent evidence and review each new revision.
- Compare up to ten GPX selections, inspect their separation and record which traces to exclude.
- Review ordered bus stops, roads, return journeys, stop areas and route masters. [Bus mapping guide](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/bus-routes.md) · [Dushanbe example](https://github.com/skywinder/osm-edit-mcp/tree/v0.9.0/examples/dushanbe-bus-1)

For POI edits, the server guides assistants to use specific, verifiable OSM tags
instead of promotional or redundant descriptions. For example, juice
availability can be recorded as `drink:juice=yes`; this does not encode fresh
preparation or the fruit. `cuisine=juice` is appropriate when supported by the
place's cuisine, not simply because juice is offered. Inspect and preserve
existing values. See [drink tags](https://wiki.openstreetmap.org/wiki/Key:drink:*)
and [description guidance](https://wiki.openstreetmap.org/wiki/Key:description).

## Fastest start

You need **Python 3.10+**, [uv](https://docs.astral.sh/uv/), and an MCP client
that supports local stdio servers. No repository clone, Docker, API key or
Valhalla installation is needed for place search.

Add this server to your client's MCP configuration (merge it with any existing
servers), then reconnect:

```json
{
  "mcpServers": {
    "osm-edit": {
      "command": "uvx",
      "args": ["osm-edit-mcp"],
      "env": {
        "OSM_TOOL_PROFILE": "discovery"
      }
    }
  }
}
```

The client downloads the [released package](https://pypi.org/project/osm-edit-mcp/)
on first launch and starts it for you. This profile exposes **only three
read-only place-search tools** and needs no OAuth. Searches use public OSM
services and send the search area/query to them.

Try asking your assistant:

> Find museums and parks within 1 km of Matenadaran in Yerevan. Show OSM links.

Clients with a configuration form: command **`uvx`**, argument
**`osm-edit-mcp`**, environment **`OSM_TOOL_PROFILE=discovery`**.
If the client cannot find `uvx`, use its absolute path. See
[client setup](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/MCP_CLIENT_SETUP.md) or [Hermes setup](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/HERMES_SETUP.md).

You can also start the server from a terminal:

```bash
uvx osm-edit-mcp
```

It waits for an MCP client; it is **not an interactive terminal app or website**.
The bare command uses the default full profile, unlike the discovery-only
configuration above.

For a one-shot check, run `uvx osm-edit-mcp doctor` with your client's
environment. The report lists relevant tools, services and next steps.
In `full`, a valid OAuth token lets `doctor` read account details and
permissions from OSM. Both `full` and `road-inspection` check local Valhalla
availability. The check never uploads edits or sends a search. Add
`--strict` to require valid provider URLs and, in `full`, verified write access.

## GPX and editing setup

Keep the same command and args; replace the server's `env` above with:

```json
{
  "OSM_TOOL_PROFILE": "full",
  "OSM_USE_DEV_API": "true",
  "OSM_WRITE_PROFILE": "safe",
  "OSM_REQUIRE_HOST_CONFIRMATION": "true"
}
```

Reconnect, then call `get_edit_capabilities` to check the selected API and
authentication status. This enables GPX tools and the review-first workflow on
the **development sandbox**; it does not log you in or authorize an edit.

To make edits, register a development OSM OAuth app and authenticate it with
the packaged `uvx osm-edit-mcp auth --dev` command, following the
[authentication guide](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/MCP_CLIENT_SETUP.md#editing-authentication).
Keep credentials in a private file, not in this JSON or chat. Once the guide's
private file contains the profile/API settings, replace `env` with only
`OSM_EDIT_MCP_ENV_FILE` pointing to that file; do not leave conflicting settings
in both places. Preview the proposal, review it, and confirm its exact digest.
Real-map edits need a **separate production app/configuration**, development
acceptance first, and an MCP host that supports confirmation (elicitation).

| What you want to do | What to configure, and why |
| --- | --- |
| Inspect a GPX and preview a selected section | No OAuth. Set `OSM_TRACK_IMPORT_DIR` to your private GPX folder, or supply inline GPX XML. |
| Compare GPX surveys with roads on the real map | Choose the read-only `road-inspection` profile. It returns candidate geometry from production without OAuth. [Road inspection setup](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/README.md#read-only-road-inspection) |
| Find candidate roads while editing | The `full` profile uses the configured editing API. The development sandbox has its own map and object IDs. |
| Preview a road-edit diff | Set up OSM OAuth: the proposal is bound to your account and API target even before any write. |
| Apply an edit | After an explicit publish request, call `apply_osm_edit` immediately. Production always requires one final confirmation in the host. Keep the same default on development. |
| Optionally match a track to a routing graph | Run local Valhalla with regional routing tiles. Skip this if you do not need matching; nothing installs it automatically. |

A selected-track preview is **not** an OSM edit proposal. Start with the
[working GPX example](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/README.md#try-a-local-preview-without-oauth-or-valhalla).
Before editing, follow the [OAuth and production guide](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/MCP_CLIENT_SETUP.md#editing-authentication).
Never treat one GPS trace as ground truth.

## Detailed guides

[Use cases and MCP call examples](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/use-cases.md) ·
[Full guide and examples](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/README.md) ·
[Nearby search](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/NEARBY_SEARCH.md) ·
[Optional Valhalla](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/VALHALLA.md) ·
[Troubleshooting](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/docs/MCP_TROUBLESHOOTING.md) ·
[Changelog](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/CHANGELOG.md)

## Contributing and license

[Contributing](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/CONTRIBUTING.md) · [Security](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/SECURITY.md) · [MIT license](https://github.com/skywinder/osm-edit-mcp/blob/v0.9.0/LICENSE).
OSM edits must also follow community guidelines and source-licensing requirements.
