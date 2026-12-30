# OSM Edit MCP - Quick Reference Card

## 🚀 Installation & Setup

### Released package

Configure the MCP client to launch the package directly:

```bash
uvx osm-edit-mcp
```

Start a terminal check with `uvx osm-edit-mcp doctor`. Set
`OSM_TOOL_PROFILE=discovery` for place search, `road-inspection` for GPX
inspection, or `full` for the review and editing workflow. The package
defaults to `full` on the development API. In `full`, `doctor` can contact
OSM to verify your account and permissions. It never uploads edits.

### Local development checkout

```bash
# 1. Clone and install
git clone https://github.com/skywinder/osm-edit-mcp
cd osm-edit-mcp
uv sync --locked --extra dev

# 2. Configure
install -m 600 .env.example .env
export OSM_EDIT_MCP_ENV_FILE="$PWD/.env"

# 3. Test setup
uv run python status_check.py

# 4. Configure in MCP client (see docs/MCP_CLIENT_SETUP.md)
# Check the packaged command locally with synthetic data
uv run --locked python scripts/smoke_test_mcp_package.py --command osm-edit-mcp
```

## 🔐 OAuth Setup (for write operations)

1. Create account at https://api06.dev.openstreetmap.org
2. Go to Settings → OAuth 2 Applications → Register new
3. Add to `.env`:
   ```
   OSM_DEV_CLIENT_ID=your_id
   OSM_DEV_CLIENT_SECRET=your_secret
   ```
4. Export `OSM_EDIT_MCP_ENV_FILE="$PWD/.env"` and run
   `uvx osm-edit-mcp auth --dev` in a visible local terminal. After approving
   in the browser, copy the address from the localhost callback into that
   terminal's hidden prompt. A connection error at localhost is expected.
   Keep the URL private. Use a separate app and file for `auth --prod`.

## 🛠️ Common Commands

| Command | Purpose |
|---------|---------|
| Configure in MCP client | Server runs via client (see setup below) |
| `uvx osm-edit-mcp` | Run the released MCP package over stdio |
| `uv run python status_check.py` | Check configuration |
| `uvx osm-edit-mcp auth --dev` | Authenticate with the development API |
| `uvx osm-edit-mcp doctor --strict` | Require valid provider addresses and verified write access in the full profile |
| `uv run --locked pytest` | Run offline tests from a development checkout |

### Understanding MCP Servers
```bash
# ⚠️ MCP servers communicate via stdin/stdout
# They are started by MCP clients, not run directly!

# Check MCP startup, profiles and a synthetic GPX preview from a checkout
uv run --locked python scripts/smoke_test_mcp_package.py --command osm-edit-mcp

# To use the server:
# 1. Configure in your MCP client (Cursor, Claude Desktop, etc.)
# 2. The client will start/stop the server automatically
```

## 📍 Most Used Tools

### Search for Places
```python
find_nearby_amenities(lat, lon, radius, type)
# Example: Find cafes within 500m
find_nearby_amenities(51.5074, -0.1278, 500, "cafe")
```

### Get Place Information
```python
get_place_info("Central Park, New York")
```

### Validate Coordinates
```python
validate_coordinates(51.5074, -0.1278, reverse_geocode=False)
```

### Search by Text
```python
search_osm_elements("coffee", "node", lat=51.5074, lon=-0.1278, radius_meters=500)
```

### Add or Realign a Road from GPX
```python
# GPX paths are relative to OSM_TRACK_IMPORT_DIR (default: ./tracks)
analyze_gpx_track(gpx_path="survey-road.gpx")
create_track_selection(
    track_id="<track_id>",
    segment_id="trk-0-seg-0",
    start_point_index=1240,
    end_point_index=1395,
)
suggest_track_road_candidates(
    selection_id="<selection_id>"
)
preview_track_road_edit(
    action="create",
    selection_id="<selection_id>",
    tags={"highway": "track", "surface": "gravel"},
    changeset_comment="Add surveyed track",
    changeset_source="survey",
)
# Review GeoJSON, warnings, element counts and the complete digest.
get_edit_proposal(proposal_id="<proposal_id>")
```

For existing roads use `action="update"`, omit `tags`, and provide the explicitly
selected ordered `target_way_ids`. One segment is handled per preview. After an
explicit request to publish the reviewed proposal, call `apply_osm_edit`
with the exact ID and full digest. The default host form is mandatory in
production. On development, check the preview's `confirmation_required`.

### Recover after a disconnect

Use `list_edit_proposals()`, `get_edit_proposal(proposal_id=...)` and
`verify_osm_edit(proposal_id=...)` on the original API. Never repeat an
uncertain upload. [Status guide](docs/README.md#reopen-a-saved-proposal)

Crop a long history export to the one surveyed path first. On macOS, use JOSM to
compare the GPX with OSM, gpx.studio to crop/split, GPXSee for quick GPX/KML
viewing, or Google Earth Pro for KMZ. Save the selected result under `tracks/`;
that directory's contents are intentionally ignored by Git.

## 🔍 Amenity Types

- **Food**: restaurant, cafe, bar, pub, fast_food
- **Health**: hospital, pharmacy, clinic, doctors
- **Education**: school, university, library, college
- **Services**: bank, atm, post_office, police
- **Transport**: bus_station, fuel, parking, bicycle_parking
- **Shopping**: supermarket, convenience, marketplace
- **Tourism**: hotel, museum, tourist_attraction

## 📊 Test Results

- `uv run pytest` — unit tests, no network, no writes
- The optional [live development suite](CONTRIBUTING.md#live-development-checks)
  creates real test nodes. Skip it when checking an installation.

Coverage by category:
- Read operations: work without auth
- Write operations: require OAuth; changesets, nodes, and ways are supported
- GPX road edits: preview plus explicit confirmed transactional apply
- Relation edits and deletes: not implemented, not exposed as tools
- Natural-language parsing and search work without auth; the safe profile does
  not expose natural-language write shortcuts

## 🆘 Quick Fixes

| Problem | Solution |
|---------|----------|
| 401 Error | Check the target with `doctor`, then run `uvx osm-edit-mcp auth --dev` or `--prod` for that account |
| Import Error | `uv sync --locked --extra dev` |
| No dotenv configuration | `install -m 600 .env.example .env && export OSM_EDIT_MCP_ENV_FILE="$PWD/.env"` |
| Tests fail | Check internet connection |

## 🌐 Important URLs

- **Dev Server**: https://api06.dev.openstreetmap.org
- **Your Edits**: https://api06.dev.openstreetmap.org/user/YOUR_USERNAME/history
- **OAuth Apps**: https://api06.dev.openstreetmap.org/oauth2/applications

## 🖥️ MCP Client Setup

### Cursor
```json
{
  "mcpServers": {
    "osm-edit": {
      "command": "uvx",
      "args": ["osm-edit-mcp"]
    }
  }
}
```

### Claude Desktop
- Mac: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

### VS Code (Cline)

Open Cline → MCP Servers → Configure MCP Servers and add the top-level
`mcpServers` object from `examples/cline_settings.json`. This is Cline's MCP
settings file, not `.vscode/settings.json`.

## 📝 Example Requests (Any MCP Client)

- "Find Italian restaurants near the Colosseum"
- "What's at coordinates 40.7580, -73.9855?"
- "Search for hospitals in downtown Seattle"
- "Validate these coordinates: 51.5074, -0.1278"
- "Analyze this local GPX and show a selected-segment preview"
