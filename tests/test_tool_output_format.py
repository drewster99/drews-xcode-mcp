#!/usr/bin/env python3
"""
Tests that tool results are sent once, as text content.

FastMCP gives a tool that returns `str` an output schema and sends the result
twice: as text content and again as `structuredContent`. The server turns the
structured copy off (see `STRUCTURED_TOOL_OUTPUT_ENABLED` in server.py) because
the text copy is the one every client in use reads.

No Xcode is needed. The wire-format tests use a throwaway instance of the
server's own FastMCP class, so no real tool, config file or notification is
involved.
"""

import sys
import unittest
from pathlib import Path

import anyio
from mcp.shared.memory import create_connected_server_and_client_session

sys.path.insert(0, str(Path(__file__).parent.parent))

import drews_xcode_mcp.tools  # noqa: F401,E402  (registers every tool)
from drews_xcode_mcp import server  # noqa: E402

RESULT_TEXT = '{"summary": {"build_failed": false}}'


def _call_probe_tool(structured_output=None):
    """Register one `-> str` tool on a fresh server of the real class, call it
    through a client session, and return (listed tool, call result)."""
    probe_server = type(server.mcp)("probe")

    registration = {} if structured_output is None else {"structured_output": structured_output}

    @probe_server.tool(**registration)
    def probe() -> str:
        """Return a fixed string."""
        return RESULT_TEXT

    async def exchange():
        async with create_connected_server_and_client_session(probe_server._mcp_server) as client:
            listed_tools = (await client.list_tools()).tools
            return listed_tools[0], await client.call_tool("probe", {})

    return anyio.run(exchange)


class ToolOutputFormatTests(unittest.TestCase):

    def test_structured_output_is_switched_off(self):
        self.assertIs(server.STRUCTURED_TOOL_OUTPUT_ENABLED, False)

    def test_no_registered_tool_publishes_an_output_schema(self):
        tools = server.mcp._tool_manager.list_tools()
        self.assertGreater(len(tools), 0)
        with_schema = sorted(tool.name for tool in tools if tool.output_schema is not None)
        self.assertEqual(with_schema, [])

    def test_notification_history_advertises_local_side_effects(self):
        tools = anyio.run(server.mcp.list_tools)
        history = next(tool for tool in tools if tool.name == "debug_list_notification_history")
        self.assertIs(history.annotations.readOnlyHint, False)
        self.assertIs(history.annotations.destructiveHint, True)
        self.assertIs(history.annotations.idempotentHint, False)
        self.assertIs(history.annotations.openWorldHint, False)

    def test_result_is_sent_once_as_text(self):
        listed_tool, result = _call_probe_tool()
        self.assertIsNone(listed_tool.outputSchema)
        self.assertIsNone(result.structuredContent)
        self.assertFalse(result.isError)
        self.assertEqual([item.type for item in result.content], ["text"])
        self.assertEqual(result.content[0].text, RESULT_TEXT)

    def test_a_tool_can_still_ask_for_structured_output(self):
        listed_tool, result = _call_probe_tool(structured_output=True)
        self.assertIsNotNone(listed_tool.outputSchema)
        self.assertEqual(result.structuredContent, {"result": RESULT_TEXT})
        self.assertEqual(result.content[0].text, RESULT_TEXT)

    def test_enabling_the_switch_restores_structured_output(self):
        original = server.STRUCTURED_TOOL_OUTPUT_ENABLED
        server.STRUCTURED_TOOL_OUTPUT_ENABLED = True
        try:
            listed_tool, result = _call_probe_tool()
        finally:
            server.STRUCTURED_TOOL_OUTPUT_ENABLED = original
        self.assertIsNotNone(listed_tool.outputSchema)
        self.assertEqual(result.structuredContent, {"result": RESULT_TEXT})
        self.assertEqual(result.content[0].text, RESULT_TEXT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
