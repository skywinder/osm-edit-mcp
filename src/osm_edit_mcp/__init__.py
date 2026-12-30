"""OpenStreetMap editing and review tools for MCP."""

from typing import TYPE_CHECKING, Any

from ._version import __version__

if TYPE_CHECKING:
    from .server import mcp


def __getattr__(name: str) -> Any:
    """Keep the public server import while allowing configuration-free --version."""
    if name == "mcp":
        from .server import mcp

        return mcp
    raise AttributeError(name)


__author__ = "skywinder"
__all__ = ["__version__", "mcp"]
