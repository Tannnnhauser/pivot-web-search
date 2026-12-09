#!/usr/bin/env python3
"""MCP tools exposed by the Pivot Web Search Claude Code plugin."""

import json
from typing import Literal

from fastmcp import FastMCP

from .config_service import ConfigService, ConfigServiceError
from .fetch_service import FetchRequest, FetchService, FetchServiceError
from .logging import log
from .presentation import format_fetch_markdown, format_search_markdown
from .providers import ProviderRegistry
from .routing import CircuitBreaker
from .search_service import SearchRequest, SearchService, SearchServiceError

# Static instructions — kept invariant across reloads/sessions to preserve host KV prompt cache.
SERVER_INSTRUCTIONS = (
    "Multi-provider web search with automatic failover and page extraction. "
    "Use WebSearch for queries (set include_content=true for query-focused page excerpts in one call, "
    "or super_mode=true for parallel multi-provider coverage) and WebFetch to read URLs. "
    "Cite source URLs in your response."
)


def _compact_json(payload) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


_registry = ProviderRegistry()
_registry.load()
_enabled = [provider for provider in _registry.get_ordered() if provider.enabled]
log(
    f"Pivot Web Search loaded: {len(_enabled)} providers enabled "
    f"({', '.join(provider.name for provider in _enabled) if _enabled else 'none'})"
)

mcp = FastMCP("pivot-web-search", instructions=SERVER_INSTRUCTIONS)
_breaker = CircuitBreaker()
_fetch_service = FetchService()
_service = SearchService(_registry, _breaker, fetch_service=_fetch_service)
_config_service = ConfigService(_registry, _breaker)

def _build_failure_suggestions(failures):
    suggestions = []
    error_texts = " ".join(f"{failure.get('error', '')} {failure.get('state', '')}" for failure in failures).lower()
    if "api key" in error_texts or "no tavily" in error_texts or "no brave" in error_texts:
        suggestions.append("Configure API keys via plugin settings (Tavily, Brave, or Gemini)")
    if "timeout" in error_texts or "connection" in error_texts or "tcp_failure" in error_texts:
        suggestions.append("Check network connectivity or configure proxies in config/proxies.yaml")
    if "rate" in error_texts or "429" in error_texts or "quota" in error_texts or "circuit_open" in error_texts:
        suggestions.append("Provider rate-limited or in cooldown — wait and retry, or switch providers")
    if not suggestions:
        suggestions.append("Inspect pivot://config/status or run `pivot-web-search config status`")
    return suggestions


@mcp.tool
async def WebSearch(
    query: str,
    max_results: int = 5,
    timelimit: Literal["d", "w", "m", "y"] | None = None,
    news: bool | None = None,
    allowed_domains: list[str] | None = None,
    blocked_domains: list[str] | None = None,
    super_mode: bool = False,
    include_content: bool = False,
) -> str:
    """Search the web with quota-aware multi-provider failover.

    Args:
        query: Search query
        max_results: Result count (1-10, or 1-20 with super_mode)
        timelimit: Recency filter (d=day, w=week, m=month, y=year)
        news: Search news instead of general web
        allowed_domains: Only include results from these domains
        blocked_domains: Exclude results from these domains
        super_mode: Query all providers in parallel for maximum coverage
        include_content: Return token-budgeted page excerpts with results in one call
    """
    try:
        response = await _service.search(
            SearchRequest(
                query=query,
                allowed_domains=allowed_domains,
                blocked_domains=blocked_domains,
                max_results=max_results,
                mode="super" if super_mode else "normal",
                news=news,
                timelimit=timelimit,
                include_answer=super_mode,
                search_depth="advanced" if super_mode else "basic",
                topic="news" if news else "general",
                include_content=include_content,
            )
        )
        return format_search_markdown(response)
    except SearchServiceError as error:
        if error.code == "INVALID_REQUEST":
            return _compact_json({"error": str(error), "query": query})
        return _compact_json(
            {
                "error": str(error),
                "query": query,
                "provider_errors": error.failures,
                "suggestions": _build_failure_suggestions(error.failures),
            }
        )
    except Exception as error:
        return _compact_json({"error": str(error), "query": query})


@mcp.tool
async def WebFetch(
    url: str | list[str],
    query: str | None = None,
    max_chars: int | None = None,
) -> str:
    """Fetch and extract clean text from one or more URLs.

    Args:
        url: HTTP(S) URL or list of URLs
        query: Focus extraction on sections relevant to this query
        max_chars: Character limit per URL (default 16000)
    """
    urls = url if isinstance(url, list) else [url]
    try:
        response = await _fetch_service.fetch(FetchRequest(urls=urls, query=query, max_chars=max_chars))
        rendered = format_fetch_markdown(response)
        if rendered:
            return rendered
        item = response.items[0]
        return _compact_json({"error": item.error, "url": item.url})
    except FetchServiceError as error:
        return _compact_json({"error": str(error), "url": urls[0] if urls else ""})
    except Exception as error:
        return _compact_json({"error": str(error), "url": urls[0] if urls else ""})


@mcp.resource("pivot://config/status")
async def config_status_resource() -> str:
    """Current provider health, quota usage, proxy chain, and config sources."""
    try:
        return _compact_json(await _config_service.execute("status"))
    except ConfigServiceError as error:
        return _compact_json({"error": str(error), "action": "status"})

if __name__ == "__main__":
    mcp.run(transport="stdio", show_banner=False)
