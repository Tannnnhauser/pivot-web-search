"""Shared fetch service behavior independent of MCP and CLI adapters."""

from unittest.mock import AsyncMock, patch

import pytest

from pivot_web_search_mcp.fetch_service import FetchRequest, FetchService, FetchServiceError


async def test_fetch_preserves_order_fallback_errors_and_truncation():
    extraction = {
        "results": [
            {
                "url": "https://a.test",
                "final_url": "https://a.test/final",
                "status_code": 200,
                "raw_content": "abcdef",
            }
        ],
        "failed_results": [{"url": "https://b.test", "error": "timeout"}],
    }
    with (
        patch("pivot_web_search_mcp.fetch_service.validate_url", side_effect=lambda url: url),
        patch(
            "pivot_web_search_mcp.fetch_service.load_fetch_config",
            return_value={"max_chars": 100, "empty_threshold": 2},
        ),
        patch(
            "pivot_web_search_mcp.fetch_service.extract_trafilatura",
            new_callable=AsyncMock,
            return_value=extraction,
        ),
        patch(
            "pivot_web_search_mcp.fetch_service._fetch.render_with_fallback",
            new_callable=AsyncMock,
            return_value="fallback content",
        ) as fallback,
    ):
        response = await FetchService().fetch(
            FetchRequest(urls=["https://a.test", "https://b.test"], query="focus", max_chars=5)
        )

    assert response.extracted_count == 2
    assert response.items[0].content == "abcde"
    assert response.items[0].url == "https://a.test"
    assert response.items[0].final_url == "https://a.test/final"
    assert response.items[0].status_code == 200
    assert response.items[0].truncated is True
    assert response.items[1].content == "fallb"
    assert response.items[1].truncated is True
    assert fallback.await_args.kwargs["query"] == "focus"


async def test_fetch_keeps_validation_failure_in_batch_result():
    def validate(url):
        if url == "bad":
            raise ValueError("unsupported URL")
        return url

    with (
        patch("pivot_web_search_mcp.fetch_service.validate_url", side_effect=validate),
        patch(
            "pivot_web_search_mcp.fetch_service.load_fetch_config",
            return_value={"max_chars": 100, "empty_threshold": 2},
        ),
        patch(
            "pivot_web_search_mcp.fetch_service.extract_trafilatura",
            new_callable=AsyncMock,
            return_value={"results": [{"url": "https://ok.test", "raw_content": "content"}], "failed_results": []},
        ),
    ):
        response = await FetchService().fetch(FetchRequest(urls=["bad", "https://ok.test"]))

    assert response.items[0].error == "unsupported URL"
    assert response.items[1].content == "content"


async def test_fetch_failure_reports_input_url_and_carries_final_url_and_status():
    """A failed fetch reports the input URL (back-compat) but carries final_url + status_code."""
    with (
        patch("pivot_web_search_mcp.fetch_service.validate_url", side_effect=lambda url: url),
        patch(
            "pivot_web_search_mcp.fetch_service.load_fetch_config",
            return_value={"max_chars": 100, "empty_threshold": 2},
        ),
        patch(
            "pivot_web_search_mcp.fetch_service.extract_trafilatura",
            new_callable=AsyncMock,
            return_value={
                "results": [],
                "failed_results": [
                    {
                        "url": "https://x.test",
                        "final_url": "https://x.test/moved",
                        "status_code": 404,
                        "error": "HTTP 404",
                    }
                ],
            },
        ),
        patch(
            "pivot_web_search_mcp.fetch_service._fetch.render_with_fallback",
            new_callable=AsyncMock,
            return_value=None,
        ),
    ):
        response = await FetchService().fetch(FetchRequest(urls=["https://x.test"]))

    assert response.items[0].content is None
    assert response.items[0].error == "HTTP 404"
    assert response.items[0].url == "https://x.test"
    assert response.items[0].final_url == "https://x.test/moved"
    assert response.items[0].status_code == 404


async def test_fetch_success_reports_input_url_not_final_url():
    """Successful fetch reports the requested URL; final_url is carried separately."""
    with (
        patch("pivot_web_search_mcp.fetch_service.validate_url", side_effect=lambda url: url),
        patch(
            "pivot_web_search_mcp.fetch_service.load_fetch_config",
            return_value={"max_chars": 100, "empty_threshold": 2},
        ),
        patch(
            "pivot_web_search_mcp.fetch_service.extract_trafilatura",
            new_callable=AsyncMock,
            return_value={
                "results": [
                    {
                        "url": "https://x.test",
                        "final_url": "https://x.test/final",
                        "status_code": 200,
                        "raw_content": "hello world",
                    }
                ],
                "failed_results": [],
            },
        ),
    ):
        response = await FetchService().fetch(FetchRequest(urls=["https://x.test"]))

    assert response.items[0].url == "https://x.test"
    assert response.items[0].final_url == "https://x.test/final"
    assert response.items[0].content == "hello world"


@pytest.mark.parametrize(
    ("fetch_request", "message"),
    [
        (FetchRequest(urls=[]), "Empty URL"),
        (FetchRequest(urls=[""], max_chars=10), "Empty URL"),
        (FetchRequest(urls=["https://a.test"], max_chars=0), "max_chars must be a positive integer"),
    ],
)
async def test_fetch_rejects_invalid_request(fetch_request, message):
    with pytest.raises(FetchServiceError, match=message):
        await FetchService().fetch(fetch_request)


def test_focus_content_for_query_extracts_relevant_sections_and_remaining_headings():
    from pivot_web_search_mcp.fetch_service import focus_content_for_query

    doc = (
        "# Overview\n\n"
        + ("Intro boilerplate text. " * 25)
        + "\n\n## Authentication\n\n"
        + ("OAuth setup details. " * 25)
        + "\n\n## Rate Limits\n\n"
        + "The API returns X-RateLimit-Remaining and Retry-After headers on 429 responses."
        + "\n\n## Changelog\n\n"
        + ("Old release notes. " * 25)
    )
    focused, truncated, remaining = focus_content_for_query(doc, "RateLimit Retry-After headers", max_chars=260)
    assert truncated is True
    assert len(focused) <= 260
    assert "X-RateLimit-Remaining" in focused
    assert "Rate Limits" in focused
    assert any("Overview" in h or "Authentication" in h or "Changelog" in h for h in remaining)


def test_focus_content_for_query_supports_cjk_queries():
    from pivot_web_search_mcp.fetch_service import focus_content_for_query

    doc = (
        "# 简介\n\n"
        + ("这是无关的介绍内容。" * 30)
        + "\n\n## 代理配置\n\n"
        + "支持多代理故障转移和自动回退直连。"
    )
    focused, truncated, _ = focus_content_for_query(doc, "代理故障转移", max_chars=120)
    assert truncated is True
    assert "故障转移" in focused


def test_focus_content_without_query_lists_remaining_headings():
    from pivot_web_search_mcp.fetch_service import focus_content_for_query

    doc = "# Intro\n\n" + ("hello " * 40) + "\n\n## Pricing\n\nCost details.\n\n## FAQ\n\nQuestions."
    clipped, truncated, remaining = focus_content_for_query(doc, None, max_chars=100)
    assert truncated is True
    assert len(clipped) == 100
    assert remaining == ("Pricing", "FAQ")
