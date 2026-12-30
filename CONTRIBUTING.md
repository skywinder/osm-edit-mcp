# Contributing to OSM Edit MCP Server

Thank you for your interest in contributing to OSM Edit MCP Server! This document provides guidelines and instructions for contributing to the project.

## 🤝 Code of Conduct

By participating in this project, you agree to abide by our code of conduct:
- Be respectful and inclusive
- Welcome newcomers and help them get started
- Focus on constructive criticism
- Respect differing viewpoints and experiences

## 🚀 Getting Started

1. **Fork the repository** on GitHub
2. **Clone your fork** locally:
   ```bash
   git clone https://github.com/YOUR_USERNAME/osm-edit-mcp.git
   cd osm-edit-mcp
   ```

### Install the locked development environment

```bash
# Install the dependencies declared by pyproject.toml exactly as locked
uv sync --locked --extra dev
```

## 🔧 Development Setup

### Environment Configuration

1. Copy the example environment file:
   ```bash
   install -m 600 .env.example .env
   export OSM_EDIT_MCP_ENV_FILE="$PWD/.env"
   ```
2. Configure for development (keep `OSM_USE_DEV_API=true`)
3. Set up OAuth credentials following the README instructions

### Running Tests

```bash
# Run all tests
uv run pytest

# Run with coverage
uv run pytest --cov=src/osm_edit_mcp

# Run specific test file
uv run pytest tests/test_config.py

# Check the MCP command, profiles and a synthetic preview without writing to OSM
uv run --locked python scripts/smoke_test_mcp_package.py --command osm-edit-mcp

# Run the bundled tests from a fresh source distribution with Python 3.11
out=$(mktemp -d)
uv build --no-build-isolation --sdist --out-dir "$out"
bash scripts/check_sdist_tests.sh "$out"/*.tar.gz
```

### Live development checks

**This optional command creates real test nodes on the official OSM development
API.** Use a dedicated development account with write access only when you
intend to create the test data. Use the synthetic package test above to
check the installation without contacting OSM.

```bash
uv run --locked python test_comprehensive.py --allow-dev-writes
```

The suite uses a single changeset and attempts to close it even after an
error. If interrupted, inspect the development account before running it again.

### Browser checks for interactive reviews

The self-contained host fixture exercises the bus and trace resources with
synthetic data. From the repository root, serve only the fixture and its two
resources on loopback.

```sh
preview_dir="$(mktemp -d)"
mkdir -p "$preview_dir/tests/browser" "$preview_dir/src/osm_edit_mcp"
cp tests/browser/review.html "$preview_dir/tests/browser/"
cp src/osm_edit_mcp/bus_review.html src/osm_edit_mcp/trace_view.html "$preview_dir/src/osm_edit_mcp/"
python3 -m http.server 8765 --bind 127.0.0.1 --directory "$preview_dir"
```

Open <http://127.0.0.1:8765/tests/browser/review.html> and check for a
passing result. This covers narrow layouts, keyboard selection, stale results
and cancellation. Stop the temporary server with Ctrl+C when finished.

### Code Quality Tools

```bash
# Format code with black
uv run black src/ tests/

# Sort imports
uv run isort src/ tests/

# Type checking
uv run mypy src/osm_edit_mcp

# Linting
uv run flake8 src/ tests/

# Security checks
uv run bandit -r src/
```

## 📝 Making Changes

### Branch Naming

- `feature/description` - New features
- `fix/description` - Bug fixes
- `docs/description` - Documentation updates
- `refactor/description` - Code refactoring
- `test/description` - Test improvements

### Commit Messages

Follow the [Conventional Commits](https://www.conventionalcommits.org/) specification:

```
type(scope): description

[optional body]

[optional footer(s)]
```

Examples:
- `feat(tools): add bulk node update functionality`
- `fix(auth): handle expired OAuth tokens`
- `docs(readme): update installation instructions`
- `test(config): add unit tests for configuration`

## 🧪 Testing Guidelines

### Writing Tests

1. **Unit Tests**: Test individual functions and classes
   - Place in `tests/test_*.py`
   - Use pytest fixtures for common setup
   - Mock external API calls

2. **Integration Tests**: Test complete workflows
   - Use the development OSM API
   - Clean up test data after tests

3. **Test Coverage**: Keep the repository gate at or above 60%
   - Add focused tests for changed safety-critical paths
   - Document why an important branch cannot be exercised

### Example Test

```python
import pytest

from osm_edit_mcp.server import validate_coordinates


@pytest.mark.asyncio
async def test_validate_coordinates_rejects_invalid_latitude():
    """Invalid coordinates are rejected locally without a network lookup."""
    result = await validate_coordinates(91.0, 0.0)
    assert result["success"] is True
    assert result["data"]["is_valid"] is False
```

## 📦 Submitting Changes

1. **Ensure all tests pass**:
   ```bash
   uv sync --locked --extra dev
   uv run pytest
   uv run mypy src/osm_edit_mcp
   uv run flake8 src/ tests/
   ```

2. **Update documentation** if needed:
   - Update README.md for new features
   - Add docstrings to new functions
   - Update CHANGELOG.md

3. **Create a Pull Request**:
   - Use a clear, descriptive title
   - Reference any related issues
   - Include a description of changes
   - Add screenshots for UI changes

### Pull Request Template

```markdown
## Description
Brief description of changes

## Type of Change
- [ ] Bug fix
- [ ] New feature
- [ ] Breaking change
- [ ] Documentation update

## Testing
- [ ] Unit tests pass
- [ ] Integration tests pass
- [ ] Manual testing completed

## Checklist
- [ ] Code follows project style guidelines
- [ ] Self-review completed
- [ ] Documentation updated
- [ ] Tests added/updated
```

## 🏗️ Architecture Guidelines

### Adding New Tools

1. Register a tool in its domain module through `profile_tool` or the
   existing discovery or raw-write decorator. Keep the read-only profiles'
   allowlists explicit. Use `profile_resource` and `profile_prompt` for
   resources and prompts.
2. Describe the inputs, return value and side effects. Set tool annotations
   to match the implementation. Enforce write permissions and human approval
   in code. Clients treat annotations as hints.
3. Validate inputs before contacting an external service. Return actionable
   errors. Exercise both success and failure through an MCP client and check
   `isError`, the text content and the declared structured output schema.
   See the [tools specification for the supported protocol](https://modelcontextprotocol.io/specification/2025-11-25/server/tools).
4. When a public capability changes, update the corresponding entry in
   `lhm.plugin.json` and the affected profile checks. CI compares the
   manifest with the running server and exercises installed packages over
   stdio in `scripts/smoke_test_mcp_package.py`.

For tools that suggest OSM changes, show the mapper the source and the
specific objects or geometry under review. When planning systematic edits,
consult the community's [Automated Edits code of conduct](https://wiki.openstreetmap.org/wiki/Automated_Edits_code_of_conduct).

`server.py` is a compatibility facade and entry point. Keep implementation
logic in the focused modules:

- `config.py`: environment-backed configuration and logging
- `token_store.py`: OAuth token persistence and identity metadata
- `http_client.py`: authenticated/public HTTP client factories
- `xml_models.py`: OSM XML serialization and parsing
- `natural_language.py`: pure parsing and tag mappings
- `read_tools.py`: read-only, discovery, export, and validation tools
- `write_tools.py`: changesets, mutations, and higher-level write workflows

### Error Handling

- Use try-except blocks for all external calls
- Log errors appropriately
- Return user-friendly error messages
- Never expose sensitive information

## 📚 Documentation

### Docstring Format

Use Google-style docstrings:

```python
def get_osm_node(node_id: int) -> Dict[str, Any]:
    """Get an OSM node by ID.
    
    Args:
        node_id: The ID of the node to retrieve
        
    Returns:
        Dictionary containing node data including coordinates and tags
        
    Raises:
        HTTPError: If the API request fails
    """
```

### README Updates

When adding features, update:
- Feature list
- Tool documentation
- Usage examples
- Configuration options

## 🐛 Reporting Issues

### Bug Reports

Include:
- OSM Edit MCP Server version
- Python version
- Operating system
- Steps to reproduce
- Expected vs actual behavior
- Error messages/logs

### Feature Requests

Include:
- Use case description
- Proposed implementation
- API design suggestions
- Potential impacts

## 💬 Getting Help

- **GitHub Issues**: For bugs and features
- **Discussions**: For questions and ideas
- **Stack Overflow**: Tag with `osm-edit-mcp`

## 🎉 Recognition

Contributors will be:
- Listed in CONTRIBUTORS.md
- Mentioned in release notes
- Given credit in commit messages

Thank you for contributing to OSM Edit MCP Server!
