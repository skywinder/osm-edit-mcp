"""Compatibility entry point for the packaged OAuth command."""

import sys

from osm_edit_mcp import oauth_cli

if __name__ == "__main__":
    oauth_cli.run()
else:
    sys.modules[__name__] = oauth_cli
