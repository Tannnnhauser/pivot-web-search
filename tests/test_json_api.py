"""Offline request-template and mapped-result tests for JsonApiProvider."""

import json
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from pivot_web_search_mcp.providers import JsonApiProvider

_FETCH_PATH = "pivot_web_search_mcp.providers.adapters._open_with_fallback"
_MAPPING = {"results_path": "data.organic", "title": "heading", "url": "link", "snippet": "excerpt"}
_RESPONSE = {
    "data": {"organic": [
        {"heading": "Primary", "link": "https://primary.example", "excerpt": "Primary support"},
        {"heading": "Other", "link": "https://other.example", "excerpt": "Other support"},
    ]},
}
_EXPECTED = [{"title": "Primary", "url": "https://primary.example", "snippet": "Primary support"}]


@pytest.mark.asyncio
async def test_post_template_sends_numeric_limit_and_returns_mapped_results():
    query = 'quoted "雪" & café \\ path\nnext line'
    provider = JsonApiProvider("json-post", config={
        "endpoint": "https://json.example/search",
        "method": "POST",
        "api_key_env": "TEST_JSON_API_KEY",
        "request_body": {
            "q": "{{ $query }}", "num": "{{$max_results}}",
            "credentials": {"key": "{{$api_key}}"},
        },
        "response_mapping": _MAPPING,
    })
    with patch.dict("os.environ", {"TEST_JSON_API_KEY": "dummy-json-token"}):
        with patch(_FETCH_PATH, new_callable=AsyncMock, return_value=httpx.Response(200, json=_RESPONSE)) as mock_fetch:
            result = await provider.search(query, max_results=1)

    assert result is not None
    assert result.provider == "json-post"
    assert result.results == _EXPECTED
    mock_fetch.assert_awaited_once()
    request = mock_fetch.call_args
    assert request.args == ("POST", "https://json.example/search")
    assert request.kwargs["headers"] == {
        "Content-Type": "application/json", "Authorization": "Bearer dummy-json-token",
    }
    assert json.loads(request.kwargs["data"]) == {
        "q": query, "num": 1, "credentials": {"key": "dummy-json-token"},
    }
    assert type(json.loads(request.kwargs["data"])["num"]) is int


@pytest.mark.asyncio
async def test_get_template_encodes_query_and_returns_mapped_results():
    query = 'quotes "雪" & café + #? /'
    provider = JsonApiProvider("json-get", config={
        "endpoint": "https://json.example/search",
        "method": "GET",
        "api_key_env": "TEST_JSON_API_KEY",
        "request_params": {
            "q": "{{$query}}", "num": "{{ $max_results }}", "key": "{{$api_key}}",
            "label": "top {{$max_results}}: {{$query}}",
        },
        "response_mapping": _MAPPING,
    })
    with patch.dict("os.environ", {"TEST_JSON_API_KEY": "dummy+token&value"}):
        with patch(_FETCH_PATH, new_callable=AsyncMock, return_value=httpx.Response(200, json=_RESPONSE)) as mock_fetch:
            result = await provider.search(query, max_results=1)

    assert result is not None
    assert result.provider == "json-get"
    assert result.results == _EXPECTED
    mock_fetch.assert_awaited_once()
    request = mock_fetch.call_args
    assert request.args[0] == "GET"
    url = urlsplit(request.args[1])
    assert (url.scheme, url.netloc, url.path, url.fragment) == ("https", "json.example", "/search", "")
    assert parse_qs(url.query) == {
        "q": [query], "num": ["1"], "key": ["dummy+token&value"], "label": [f"top 1: {query}"],
    }
    assert request.kwargs["data"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_default_template_encodes_query_and_returns_mapped_results(method):
    query = 'quotes "雪" & café + #? /\nnext line'
    endpoint = "https://json.example/search"
    provider = JsonApiProvider("json-default", config={
        "endpoint": endpoint,
        "method": method,
        "response_mapping": _MAPPING,
    })
    with patch(_FETCH_PATH, new_callable=AsyncMock, return_value=httpx.Response(200, json=_RESPONSE)) as mock_fetch:
        result = await provider.search(query, max_results=1)

    assert result is not None
    assert result.provider == "json-default"
    assert result.results == _EXPECTED
    mock_fetch.assert_awaited_once()
    request = mock_fetch.call_args
    assert request.args[0] == method
    if method == "POST":
        assert request.args[1] == endpoint
        assert json.loads(request.kwargs["data"]) == {"q": query}
        assert request.kwargs["headers"] == {"Content-Type": "application/json"}
    else:
        url = urlsplit(request.args[1])
        assert (url.scheme, url.netloc, url.path, url.fragment) == ("https", "json.example", "/search", "")
        assert parse_qs(url.query) == {"q": [query], "num": ["1"]}
        assert request.kwargs["data"] is None
        assert request.kwargs["headers"] == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("method,template_key", [("POST", "request_body"), ("GET", "request_params")])
async def test_unknown_variable_returns_no_result_without_http(method, template_key):
    provider = JsonApiProvider("json-invalid", config={
        "endpoint": "https://json.example/search",
        "method": method,
        template_key: {"q": "private-template-secret {{$unknown_variable}}"},
        "response_mapping": _MAPPING,
    })
    with patch(_FETCH_PATH, new_callable=AsyncMock) as mock_fetch:
        with patch("pivot_web_search_mcp.providers.adapters.log") as mock_log:
            result = await provider.search("sensitive-user-query")

    assert result is None
    mock_fetch.assert_not_awaited()
    messages = "\n".join(str(call.args[0]) for call in mock_log.call_args_list)
    assert "unknown_variable" in messages
    assert "private-template-secret" not in messages
    assert "sensitive-user-query" not in messages
