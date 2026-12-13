"""MCP protocol integration test verifying stdio JSON-RPC handshake and all 9 tools."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_TOOLS = {
    "win_list_windows",
    "win_focus_window",
    "win_ui_tree",
    "win_ocr_scan",
    "win_click",
    "win_type",
    "win_hotkey",
    "win_scroll",
    "win_batch",
    "win_screenshot",
}


def test_mcp_stdio_handshake_and_tool_listing() -> None:
    async def _run() -> None:
        repo_root = Path(__file__).resolve().parents[1]
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "win_uia_mcp", "--transport", "stdio"],
            cwd=str(repo_root),
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await asyncio.wait_for(session.initialize(), timeout=10.0)
                tools_result = await asyncio.wait_for(session.list_tools(), timeout=10.0)
                names = {t.name for t in tools_result.tools}
                assert EXPECTED_TOOLS.issubset(names), (
                    f"Missing tools: {EXPECTED_TOOLS - names}"
                )

                # Call win_list_windows over live stdio MCP transport
                call_res = await asyncio.wait_for(
                    session.call_tool("win_list_windows", {"only_visible": True}),
                    timeout=10.0,
                )
                is_err = getattr(call_res, "is_error", getattr(call_res, "isError", False))
                assert not is_err
                assert call_res.content and hasattr(call_res.content[0], "text")

    asyncio.run(_run())
