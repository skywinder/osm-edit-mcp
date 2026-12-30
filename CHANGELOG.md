# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.9.0] - 2026-12-30

### Added

- Reopen a saved edit with `get_edit_proposal` in the full profile. Inspect
  the target, status, source, exact operations and next steps in a text-only
  client. The HTML view also shows a before/after table for node tags.
- Start a guided POI or directional bus review with `review_poi_edit` or
  `review_bus_route`. Both prompts stop at preview.
- Run `doctor --strict` to check provider URL configuration and, for the full
  profile, verified write access. Use `validate_coordinates` with
  `reverse_geocode=false` for local range checks.

### Changed

- Diagnostics follow the selected profile. Read-only profiles skip OAuth.
  Discovery also skips Valhalla. Public provider checks validate configuration
  without sending a search. The OAuth command now exits with a nonzero status
  on failure. Update scripts that previously assumed it always returned zero.
- Proposal lists reflect expiry before filtering. Host forms summarize the
  proposed changes, and previews describe the actual confirmation policy.
  Production edits still require a human response bound to the exact digest.
- If you pass an existing `changeset_id` for a road or node tag edit, the
  form identifies it and its source and comment must match the proposal.
  Omit the ID to create a dedicated changeset.
- The live development integration script now requires `--allow-dev-writes`.
  It uses one changeset and attempts to close it on failure. The synthetic
  package test runs without contacting OSM. In the full profile, `doctor`
  can read account details and permissions from OSM. It never uploads edits.

### Fixed

- Save the upload mapping before readback. After a cancellation or restart,
  `verify_osm_edit` can reconcile road and node tag edits against the original
  changeset and historical versions when the evidence matches. An uncertain
  upload without sufficient evidence still needs manual inspection. Never
  repeat the upload to check its outcome.
- Return the first verified receipt when another session finishes verification
  during upload readback. Check the original versions of created POIs,
  polygon replacements, transit relations and split ways after later edits.
- Block zero-length road segments after snapping and coordinate rounding.
  Show conditional road node deletions separately from mandatory point
  replacement. Export closed `leisure=pitch` ways as areas unless `area=no`.
- Respect the lifetime supplied by OAuth. Authorization and diagnostics now
  agree on expired records, including when no lifetime was provided.
- Clear old bus and GPX review controls on a new request, error or cancellation.
  Keep map proportions and keyboard access on narrow screens.
- Respect the configured Nominatim service for reverse lookups. Retry an
  Overpass duplicate query once when the time budget allows. Report malformed
  provider data as an upstream failure and count repeated tag values correctly.
- Limit local Valhalla requests to 5,000 observations while retaining both
  endpoints and reporting unmatched spans in the original selection.
- Preserve existing directory permissions when opening the proposal database
  and remove the dependency on a POSIX user ID.
- Include the scripts needed by the bundled tests in the source distribution.
  CI and the release workflow run the tests from the unpacked archive.

### Upgrade

- Restart the MCP host and refresh its tool and prompt lists. Keep the same
  private configuration and proposal database. No database migration is
  required. Discovery and road inspection retain their read-only tool sets.
- If an older installation saved an expired token, run
  `uvx osm-edit-mcp auth --dev --reauthorize` for development or use
  `--prod --reauthorize` with the production configuration. Recheck with
  `uvx osm-edit-mcp doctor --strict`.

## [0.8.1] - 2026-12-15

### Changed

- Use the NextGIS Overpass interpreter by default. `OSM_OVERPASS_URL` still
  supports selecting a different instance.

## [0.8.0] - 2026-12-11

### Added

- Find and review bus platforms mapped as lines or areas, including
  multipolygon relations. Route proposals accept typed boarding members and
  recheck the versions of their geometry dependencies.
- Inspect mapped stop areas and prepare reviewed creation or in-place updates.
- Review and apply tag and ordered direction changes to existing bus route
  masters while retaining their OSM IDs.

## [0.7.1] - 2026-12-03

### Added

- Install the OAuth helper as `osm-edit-mcp auth`. Run `osm-edit-mcp doctor`
  to inspect the selected API, OAuth status and expiration, and local Valhalla.
  `get_edit_capabilities` also reports whether the connected host advertises
  form elicitation.
- Compare GPX traces and review bus surveys in MCP Apps. Inspect ambiguous road
  segments or stops on the map, recalculate versioned road choices and stop
  exclusions, and inspect ordered members and tag changes in a route preview.

### Fixed

- Area exports preserve ways and relations in OSM XML and GeoJSON, identify
  incomplete GeoJSON geometry, and use the actual export time in JSON.

- Road uploads reach `APPLIED` only after every approved operation has a
  matching OSM diff entry and versioned element readback. An incomplete
  response is recorded as `RECONCILE_REQUIRED` and cannot trigger another upload.

## [0.7.0] - 2026-11-23

### Added

- Compare a separately observed return trip with outward stops, including
  different local names, boarding sides, streets, junctions and terminals.
- Review exact tag and ordered member changes to an existing bus direction.
  Keep its relation ID and history, and review boarding restrictions when
  replacing platforms. Record a skipped location even when its OSM ID is unknown.
- Group reviewed directions in a new bus route master. Check for existing
  masters and recheck member versions before upload.

## [0.6.0] - 2026-11-23

### Added

- Inspect nearby road segments for an ambiguous bus survey point in iD,
  select the observed segment and recalculate the path using its OSM version.
- Pass matched road GeoJSON directly to the bus stop search. Stops retain
  their travel order and part number across disconnected sections.
- Inspect Overpass road candidates alongside a GPX survey with the
  read-only `road-inspection` tool profile. Results identify the data
  source and include candidate geometry for review.
- Compare independently selected GPX ranges with `compare_track_selections`.
  The overlay retains each range's source and manual inclusion decision
  alongside pairwise distance estimates.

### Fixed

- Report failed tool operations with MCP's `isError` flag so clients can
  distinguish a failed request from a successful result.
- Limit concurrent downloads from the OSM editing API to two per server
  process, including calls made by different tools.

## [0.5.0] - 2026-11-23

### Added

- Match a bus survey or ordered waypoints to OSM roads and discover mapped
  boarding platforms along one direction of travel. View the proposed geometry
  in iD and inspect gaps, opposite-side stops and ambiguous matches.
- Preview and publish a PTv2 bus route relation with ordered stop and road
  members. Reviewed splits of eligible roads use existing OSM nodes. Uploads
  require digest-bound confirmation, check current objects and return verified
  changeset receipts.
- Provide a Dushanbe field-review example with two downloadable GeoJSON layers.

## [0.4.2] - 2026-11-23

### Changed

- Guide assistants toward specific, evidence-backed POI tags and neutral,
  non-redundant descriptions, including juice availability and cuisine.

## [0.4.1] - 2026-11-15

### Changed

- Clarify the one-confirmation apply UX: an explicit request to publish a
  reviewed proposal should call `apply_osm_edit` immediately, without another
  conversational confirmation. The tool's exact-digest MCP elicitation remains
  the single mandatory approval before an OSM upload.

### Security

- Require `joserfc` 1.7.6 or later to avoid CVE-2026-119284 in the previously
  locked 1.7.5 release.

## [0.4.0] - 2026-10-28

### Added

- `preview_poi_polygon_create` and `review_poi_polygon_duplicates` for four
  explicitly supplied corners, four untagged vertices and one closed POI way.
  Optional isolated-node conversion preserves all tags on the area and removes
  the inspected point atomically; its version and parentage are rechecked.
- Polygon duplicate checks measure distances between complete geometries,
  including crossing edges. Synthetic demo areas are allowed only on the
  official dev API and must be labelled as synthetic evidence.
- Exact polygon readback verifies all four vertices, ordered way refs, closure,
  tags, versions and changeset, plus any source deletion. Ambiguous uploads
  recover only from an exact changeset download and readback, without retrying.

- `review_node_create_duplicates` records evidence-backed, version-bound decisions
  in a new proposal revision, atomically superseding the old preview. Distinct
  objects can be resolved without bypass flags; same/uncertain matches stay blocked.
- Node previews classify context, possible duplicates and likely duplicates using
  explicit POI types, sport lists, geometry distance, names and contacts. Pools and
  resorts no longer block pitches merely because they share `leisure`.
- Duplicate review maps distinguish context, suspicions and resolved matches,
  with reasons, evidence and existing-object OSM links. Responses explicitly
  distinguish the internal MCP preview resource from an unavailable web page.

### Security

- Require patched MCP SDK 1.30.0 and Authlib 1.9.1, and refresh the certificate
  bundle to certifi 2026.10.23. Keep the MCP SDK below 2 for the existing stdio
  and elicitation interfaces.
- Recheck reviewed context and candidate versions before node creation; changes
  and incomplete searches require a fresh review. Final host approval binds the
  revision and duplicate decisions; superseded or expired proposals cannot upload.

## [0.3.0] - 2026-10-10

### Added

- `preview_node_create` for reviewed POI creation in the safe profile, with
  exact point geometry, tags, diffs and bounded nearby duplicate checks.
  Failed or incomplete searches remain unknown; possible duplicates block apply.
- `preview_node_tag_edit` for bounded tag changes to an existing node, preserving
  its coordinates and unmentioned tags and checking its inspected version.
- Capability discovery, MCP registration, owner manifest and workflow guides
  for both reviewed node operations.

### Changed

- `apply_osm_edit` creates a POI in a dedicated changeset only after genuine
  MCP host confirmation of the exact SHA-256 digest, within the proposal TTL.
  Receipts retain the actual node and changeset IDs.
- `verify_osm_edit` re-fetches created nodes and checks their exact coordinates,
  complete tags, identity, version, visibility and changeset.
- Map previews render point geometry alongside existing road-edit geometry.

### Security

- Require PyJWT 2.15.1 or later and update the runtime lock to address the
  known vulnerabilities in the previously locked 2.13.0 dependency.
- Node creation requires separate structured host confirmation in every
  environment; production remains in the safe profile with raw writes disabled.
- Canonical proposal integrity checks and atomic claims prevent altered payloads,
  concurrent writes and repeated creation. Ambiguous uploads require reconciliation
  against the original changeset and node instead of blind retries.

## [0.2.2] - 2026-09-15

### Fixed

- Natural-language keyword matching now respects word boundaries and prefers
  specific overlapping phrases. Added `car park`; negations such as
  `not wheelchair accessible` no longer get overwritten by `accessible`.
- Valhalla transport failures explain how to configure the optional local
  service or skip matching. Added an explicit setup/diagnostics guide.
- Road-edit preview describes its identity-binding OAuth requirement in the
  tool schema and returns actionable authentication guidance without building
  a proposal or sending an OSM edit.

Thanks to @chrisdebian for the hands-on reports (#7–#11). Mixed-target road
evaluation and multi-trace consensus remain separate design proposals; this
release does not implement them or weaken account/API-bound edit safeguards.

### Added

- Added a client-neutral setup skill, a functional stdio connection checker,
  and a separate Hermes guide. Discovery setup needs no OAuth; editing checks
  the expected live API, account, permissions, and safe profile in one session.
- Client-neutral `discovery` tool profile: resolve a location, search nearby,
  and retrieve details bound to the public OSM source, without OAuth/edit tools.
- Typed discovery schemas, language/country/viewbox preferences, exact category
  and tag searches, preference explanations, and timezone-aware opening hours.
- Cached, bounded public-service clients with cooldowns shared across calls and
  machine-readable errors that distinguish failures from empty results.

### Changed

- Text search now requires geographical scope; legacy expert place update/delete
  tools accept the same scope. `smart_geocode` preserves provider ordering and
  exposes prominence as `importance` instead of misleading `confidence`.
- Package smoke tests verify the supported tool names, including discovery.

## [0.2.1] - 2026-09-03

### Changed

- Made the canonical PyPI command, `uvx osm-edit-mcp`, a standalone quick-start
  step in the README while keeping the ready-to-copy MCP host configuration.
- Added live PyPI, CI, Python-version, and license badges plus a regression test
  for the public package-installation contract.

## [0.2.0] - 2026-09-03

### Added

- Review-first GPX road workflow: local track analysis, continuous subsection
  selection, nearby-way suggestions, and current/proposed GeoJSON previews.
- Optional loopback-only Valhalla map matching for diagnostic matched and
  unmatched spans.
- Persistent SQLite proposals with expiry, canonical SHA-256 digests, atomic
  claims, durable receipts, and explicit ambiguous-upload reconciliation.
- Safe capability, map-context, proposal-listing, and post-write verification
  tools.
- A `review_gpx_road_edit` MCP prompt that guides explicit GPX segment and OSM
  target selection, builds a non-writing preview, and stops before apply.
- New-road endpoint planning and partial/multi-way realignment that preserve
  existing way IDs, tags, and topology-critical nodes.
- Focused coverage for OAuth identity and scope checks, proposal concurrency,
  duplicate apply, selection, map matching, topology, and upload failures.

### Changed

- The default `safe` profile exposes reviewed proposal workflows instead of raw
  direct-write tools.
- Production apply now requires MCP host elicitation bound to the exact proposal
  digest. The legacy compatibility path remains development-only and also
  requires both the exact proposal digest and a separate host elicitation.
- Preview and apply bind to the configured API target, verified OSM account and
  permissions, referenced element versions, and the affected map context.
- All approved creates and modifications are reconciled into one transactional
  `osmChange` upload.
- The legacy HTTP wrapper is read-only and loopback-bound by default; its old
  mutation endpoints remain only as disabled HTTP 410 tombstones.
- Documentation and examples now use package-first `uvx` setup and explicitly
  distinguish inspection, preview, confirmation, and apply.

### Security

- OAuth uses PKCE, random validated state, least-privilege scopes, live
  `write_api` verification, and keyring-first token storage.
- Bearer tokens are restricted to allowlisted OSM API origins unless an operator
  explicitly configures a custom target.
- Safety gates classify the normalized API target itself: contradictory
  development/production settings are rejected, and custom targets never enable
  development-only write tools.
- Restricted imagery sources are rejected and permitted imagery requires an
  explicit operator allowlist.
- GPX paths are constrained to the configured import directory with file-size,
  point-count, traversal, and symlink protections.
- Production writes fail closed when the host cannot provide digest-bound
  elicitation.

[Unreleased]: https://github.com/skywinder/osm-edit-mcp/compare/v0.9.0...HEAD
[0.9.0]: https://github.com/skywinder/osm-edit-mcp/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/skywinder/osm-edit-mcp/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/skywinder/osm-edit-mcp/compare/v0.7.1...v0.8.0
[0.7.1]: https://github.com/skywinder/osm-edit-mcp/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/skywinder/osm-edit-mcp/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/skywinder/osm-edit-mcp/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/skywinder/osm-edit-mcp/compare/v0.4.2...v0.5.0
[0.4.2]: https://github.com/skywinder/osm-edit-mcp/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/skywinder/osm-edit-mcp/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/skywinder/osm-edit-mcp/releases/tag/v0.4.0
[0.3.0]: https://github.com/skywinder/osm-edit-mcp/releases/tag/v0.3.0
[0.2.2]: https://github.com/skywinder/osm-edit-mcp/releases/tag/v0.2.2
[0.2.1]: https://github.com/skywinder/osm-edit-mcp/releases/tag/v0.2.1
[0.2.0]: https://github.com/skywinder/osm-edit-mcp/releases/tag/v0.2.0
