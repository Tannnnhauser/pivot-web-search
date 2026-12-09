"""Shared structured search orchestration tests."""

import asyncio

import httpx
import pytest

from pivot_web_search_mcp import quota
from pivot_web_search_mcp.providers import SearchProvider, SearchResult
from pivot_web_search_mcp.providers.adapters import BraveProvider
from pivot_web_search_mcp.search_service import (
    SearchRequest,
    SearchService,
    SearchServiceError,
)


class FakeProvider(SearchProvider):
    provider_type = "fake"

    def __init__(self, name="fake", *, results=None, enabled=True, error=None, delay=0):
        super().__init__(name, 10, enabled, {"timeout": 1})
        self.results = results
        self.error = error
        self.delay = delay
        self.calls = []

    async def health_check(self):
        return True, None

    async def search(self, query, max_results=5, **kwargs):
        self.calls.append((query, max_results, kwargs))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return SearchResult(results=list(self.results or []), provider=self.name)


class FakeRegistry:
    def __init__(self, providers):
        self.providers = providers

    def get_ordered(self):
        return [provider for provider in self.providers if provider.enabled]

    def get_by_name(self, name):
        return next((provider for provider in self.providers if provider.name == name), None)

    def get_all(self):
        return list(self.providers)


def result(url="https://example.com", title="Example"):
    return {"title": title, "url": url, "snippet": "snippet"}


async def test_returns_structured_response_and_smart_defaults():
    provider = FakeProvider(results=[result(), result("https://two.example")])
    service = SearchService(FakeRegistry([provider]))
    response = await service.search(SearchRequest(query="latest product news"))
    assert response.provider == "fake"
    assert response.results[0]["url"] == "https://example.com"
    assert provider.calls[0][2]["timelimit"] == "m"
    assert provider.calls[0][2]["news"] is True
    assert not hasattr(response, "markdown")


@pytest.mark.parametrize("query", ["", "   "])
async def test_rejects_empty_query(query):
    service = SearchService(FakeRegistry([]))
    with pytest.raises(SearchServiceError, match="Empty query") as raised:
        await service.search(SearchRequest(query=query))
    assert raised.value.code == "INVALID_REQUEST"


async def test_explicit_unknown_and_disabled_provider_are_structured_failures():
    disabled = FakeProvider(name="off", enabled=False)
    service = SearchService(FakeRegistry([disabled]))
    with pytest.raises(SearchServiceError) as unknown:
        await service.search(SearchRequest(query="q", provider="missing"))
    assert unknown.value.failures[0]["provider"] == "missing"
    with pytest.raises(SearchServiceError) as off:
        await service.search(SearchRequest(query="q", provider="off"))
    assert off.value.failures[0]["error"] == "provider is disabled"


async def test_normal_and_super_clamp_result_limits():
    normal = FakeProvider(results=[result(), result("https://two.example")])
    service = SearchService(FakeRegistry([normal]))
    await service.search(SearchRequest(query="q", max_results=999))
    assert normal.calls[0][1] == 10

    first = FakeProvider("first", results=[result("https://one.example"), result("https://one2.example")])
    second = FakeProvider("second", results=[result("https://two.example"), result("https://two2.example")])
    service = SearchService(FakeRegistry([first, second]))
    response = await service.search(SearchRequest(query="q", max_results=999, mode="super"))
    assert first.calls[0][1] == 20
    assert second.calls[0][1] == 20
    assert response.provider == "first,second"


async def test_domain_filter_forces_tavily_and_maps_native_filters():
    tavily = FakeProvider("tavily", results=[result("https://good.example/a")])
    other = FakeProvider("other", results=[result("https://bad.example/a")])
    service = SearchService(FakeRegistry([other, tavily]))
    response = await service.search(SearchRequest(query="q", allowed_domains=["good.example"]))
    assert response.provider == "tavily"
    assert not other.calls
    assert tavily.calls[0][2]["include_domains"] == ["good.example"]


async def test_all_providers_failed_is_business_error():
    provider = FakeProvider(error=RuntimeError("boom"))
    service = SearchService(FakeRegistry([provider]))
    with pytest.raises(SearchServiceError) as raised:
        await service.search(SearchRequest(query="q"))
    assert raised.value.code == "SEARCH_FAILED"
    assert raised.value.failures


async def test_cancellation_propagates():
    provider = FakeProvider(results=[result()], delay=1)
    service = SearchService(FakeRegistry([provider]))
    task = asyncio.create_task(service.search(SearchRequest(query="q")))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


class _EmptyFetchService:
    async def fetch(self, request):
        from pivot_web_search_mcp.fetch_service import FetchItem, FetchResponse

        return FetchResponse([FetchItem(url=u, error="empty") for u in request.urls])


class _StubFetchService:
    def __init__(self, contents: dict[str, str]):
        self.contents = contents
        self.requests = []

    async def fetch(self, request):
        from pivot_web_search_mcp.fetch_service import FetchItem, FetchResponse

        self.requests.append(request)
        return FetchResponse([
            FetchItem(url=u, content=self.contents[u]) if u in self.contents else FetchItem(url=u, error="miss")
            for u in request.urls
        ])


async def test_include_content_success_local_fallback_and_downgrade(monkeypatch):
    async def content_success(*args, **kwargs):
        return ([{"title": "Page", "url": "https://page.example", "snippets": ["full chunk"]}], {})

    monkeypatch.setattr("pivot_web_search_mcp.search_service.search_brave_llm_context", content_success)
    service = SearchService(FakeRegistry([]), fetch_service=_EmptyFetchService())
    response = await service.search(SearchRequest(query="q", include_content=True))
    assert response.content_included is True
    assert response.provider == "brave-llm-context"
    assert response.results[0]["snippets"] == ["full chunk"]

    async def unavailable(*args, **kwargs):
        return None

    fallback = FakeProvider(results=[result("https://one.example"), result("https://two.example")])
    monkeypatch.setattr("pivot_web_search_mcp.search_service.search_brave_llm_context", unavailable)

    # Provider-agnostic local fetch fallback when Brave LLM Context is unavailable
    stub_fetch = _StubFetchService({"https://one.example": "focused page excerpt"})
    service = SearchService(FakeRegistry([fallback]), fetch_service=stub_fetch)
    response = await service.search(SearchRequest(query="q", include_content=True, max_content_tokens=1000))
    assert response.content_included is True
    assert response.provider == "fake+fetch"
    assert response.results[0]["snippets"] == ["focused page excerpt"]
    assert stub_fetch.requests[0].query == "q"
    assert stub_fetch.requests[0].max_chars <= 2000

    # Downgrades cleanly to snippets-only when local fetch also returns nothing
    service = SearchService(FakeRegistry([fallback]), fetch_service=_EmptyFetchService())
    response = await service.search(SearchRequest(query="q", include_content=True))
    assert response.content_included is False
    assert response.content_downgrade_reason == "Brave LLM Context unavailable"
@pytest.mark.parametrize("mode", ["normal", "super"])
@pytest.mark.parametrize("name", ["brave", "brave-custom"])
@pytest.mark.parametrize("with_headers", [False, True])
async def test_brave_web_accounts_once_from_real_http_headers(monkeypatch, mode, name, with_headers):
    monkeypatch.setenv("BRAVE_API_KEY", "test-key")
    headers = {
        "X-RateLimit-Limit": "1, 2000",
        "X-RateLimit-Remaining": "0, 1500",
        "X-RateLimit-Reset": "1, 3600",
    } if with_headers else {}

    async def response(*args, **kwargs):
        return httpx.Response(200, headers=headers, json={
            "web": {"results": [
                {"url": "https://one.example", "description": "routing test"},
                {"url": "https://two.example", "description": "routing test"},
            ]},
        })

    monkeypatch.setattr("pivot_web_search_mcp.backends._open_with_fallback", response)
    service = SearchService(FakeRegistry([BraveProvider(name)]))
    await service.search(SearchRequest(query="routing test", mode=mode))
    usage = quota.load_quota()[name]
    assert usage["used"] == (500 if with_headers else 1)
    if with_headers:
        assert usage["limit"] == 2000
        assert usage["remaining"] == 1500
        assert usage["reset_at"] is not None
        assert usage["source"] == "header"
    if name != "brave":
        assert "brave" not in quota.load_quota()


@pytest.mark.parametrize("with_headers", [False, True])
@pytest.mark.parametrize("filtered_out", [False, True])
async def test_brave_content_accounts_once_even_when_filtered(monkeypatch, with_headers, filtered_out):
    monkeypatch.setenv("BRAVE_API_KEY", "test-key")
    headers = {
        "X-RateLimit-Limit": "1, 2000",
        "X-RateLimit-Remaining": "0, 1500",
    } if with_headers else {}

    async def response(*args, **kwargs):
        return httpx.Response(200, headers=headers, json={
            "grounding": {"generic": [
                {"url": "https://page.example", "title": "Page", "snippets": ["content"]},
            ]},
        })

    monkeypatch.setattr("pivot_web_search_mcp.backends._open_with_fallback", response)
    fallback = FakeProvider("tavily", results=[result("https://allowed.example")])
    service = SearchService(FakeRegistry([fallback]), fetch_service=_EmptyFetchService())
    response = await service.search(SearchRequest(
        query="routing test", include_content=True,
        allowed_domains=["allowed.example"] if filtered_out else None,
    ))
    assert response.content_included is not filtered_out
    assert quota.load_quota()["brave"]["used"] == (500 if with_headers else 1)


async def test_failed_brave_content_does_not_increment_usage(monkeypatch):
    async def unavailable(*args, **kwargs):
        return None

    monkeypatch.setattr("pivot_web_search_mcp.search_service.search_brave_llm_context", unavailable)
    fallback = FakeProvider(results=[result(), result("https://two.example")])
    service = SearchService(FakeRegistry([fallback]), fetch_service=_EmptyFetchService())
    await service.search(SearchRequest(query="q", include_content=True))
    assert "brave" not in quota.load_quota()


@pytest.mark.parametrize("include_content", [False, True])
async def test_brave_payment_error_syncs_quota_and_skips_repeated_requests(monkeypatch, include_content):
    monkeypatch.setenv("BRAVE_API_KEY", "test-key")
    calls = []

    async def payment_required(method, url, **kwargs):
        calls.append(url)
        response = httpx.Response(402, request=httpx.Request(method, url), headers={
            "X-RateLimit-Limit": "50, 0",
            "X-RateLimit-Remaining": "49, 0",
            "X-RateLimit-Reset": "1, 3600",
        }, json={"error": {"code": "USAGE_LIMIT_EXCEEDED"}})
        response.raise_for_status()

    monkeypatch.setattr("pivot_web_search_mcp.backends._open_with_fallback", payment_required)
    providers = [] if include_content else [BraveProvider("brave")]
    if include_content:
        providers.append(FakeProvider(results=[result(), result("https://two.example")]))
    service = SearchService(FakeRegistry(providers), fetch_service=_EmptyFetchService())
    for _ in range(2):
        request = SearchRequest(query="routing test", include_content=include_content)
        if include_content:
            response = await service.search(request)
            assert response.provider == "fake"
        else:
            with pytest.raises(SearchServiceError):
                await service.search(request)
    assert len(calls) == 1
    assert quota.is_exhausted("brave")
    assert quota.would_exhaust_on_next_use("brave")
    assert quota.retry_after_seconds("brave") > 3500
