#!/usr/bin/env python3
"""Strictly read-only entry point for the local WeChat MCP server.

This wrapper exists so Codex can register a clearly named, least-privilege
stdio server without exposing the management MCP's sync or export tooling.
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.mcp_server import WeChatMCPServer


if __name__ == "__main__":
    WeChatMCPServer(read_only=True).run_stdio()
