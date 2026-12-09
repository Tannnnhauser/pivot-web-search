"""Compatibility contract for the model-visible MCP tools and config resource."""

import inspect
import json

from fastmcp import Client

from pivot_web_search_mcp import server


async def test_raw_tool_names_and_webfetch_schema():
    tools = {tool.name: tool for tool in await server.mcp.list_tools()}
    assert set(tools) == {"WebSearch", "WebFetch"}

    schema = tools["WebFetch"].parameters
    assert schema["required"] == ["url"]
    assert list(schema["properties"]) == ["url", "query", "max_chars"]
    assert "prompt" not in schema["properties"]
    assert schema["properties"]["query"]["default"] is None
    assert schema["properties"]["max_chars"]["default"] is None


async def test_websearch_schema_is_streamlined_and_cache_safe():
    tools = {tool.name: tool for tool in await server.mcp.list_tools()}
    schema = tools["WebSearch"].parameters
    assert schema["required"] == ["query"]
    assert list(schema["properties"]) == [
        "query",
        "max_results",
        "timelimit",
        "news",
        "allowed_domains",
        "blocked_domains",
        "super_mode",
        "include_content",
    ]
    assert schema["properties"]["max_results"]["default"] == 5
    assert schema["properties"]["super_mode"]["default"] is False
    assert schema["properties"]["news"]["default"] is None
    assert schema["properties"]["include_content"]["default"] is False
    assert inspect.signature(server.WebSearch).return_annotation is str
    assert isinstance(await server.WebSearch(" "), str)
    # Instructions must be static (no dynamic provider list that busts prompt cache)
    assert server.mcp.instructions == server.SERVER_INSTRUCTIONS
    assert "→" not in server.mcp.instructions


async def test_config_status_exposed_as_mcp_resource():
    async with Client(server.mcp) as client:
        resources = await client.list_resources()
        uris = {str(r.uri) for r in resources}
        assert "pivot://config/status" in uris
        contents = await client.read_resource("pivot://config/status")
    payload = json.loads(contents[0].text)
    assert payload["action"] == "status"
    assert "providers" in payload
    assert "\n" not in contents[0].text


async def test_fastmcp_wraps_python_string_as_text_content():
    async with Client(server.mcp) as client:
        result = await client.call_tool("WebSearch", {"query": " "})
    assert len(result.content) == 1
    assert result.content[0].type == "text"
    assert isinstance(result.content[0].text, str)
