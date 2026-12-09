"""Text and JSON-ready projections for shared application responses."""

from __future__ import annotations

from .fetch_service import FetchResponse
from .results import to_markdown
from .search_service import SearchResponse


def format_search_markdown(response: SearchResponse) -> str:
    if not response.content_included:
        return to_markdown(
            response.results,
            response.query,
            response.answer,
            response.provider,
            response.content_downgrade_reason,
        )

    parts = [f"*Source: {response.provider}*\n"]
    if response.answer:
        parts.append(f"{response.answer.strip()}\n")
    for index, result in enumerate(response.results, 1):
        title = result.get("title", "Untitled")
        url = result.get("url", "")
        snippets = result.get("snippets", [])
        content = "\n\n".join(snippets) if snippets else result.get("snippet", "")
        parts.append(f"{index}. **{title}**\n   {url}\n\n{content}\n")
    return "\n".join(parts).strip() + "\n"


def fetch_response_dict(response: FetchResponse) -> dict:
    return {
        "results": [
            {
                "url": item.url,
                **({"content": item.content} if item.content is not None else {}),
                **({"error": item.error} if item.error is not None else {}),
                "truncated": item.truncated,
            }
            for item in response.items
        ],
        "extracted": response.extracted_count,
        "requested": len(response.items),
    }


def _truncation_suffix(item) -> str:
    if not item.truncated:
        return ""
    headings = getattr(item, "remaining_headings", ()) or ()
    if headings:
        listing = " | ".join(headings)
        return f'\n\n[Content truncated — other sections: {listing}. Re-fetch with query="..." to focus.]'
    return '\n\n[Content truncated — pass query="..." or larger max_chars to read more.]'


def format_fetch_markdown(response: FetchResponse) -> str:
    if len(response.items) == 1:
        item = response.items[0]
        if item.error is not None:
            return ""
        return f"Source: {item.url}\n\n---\n\n{item.content}{_truncation_suffix(item)}"

    # Batch mode: URLs that failed request-time validation are omitted entirely
    # (and excluded from the denominator), matching the pre-refactor contract.
    fetched = [item for item in response.items if not item.invalid]
    parts = []
    for item in fetched:
        if item.error is not None:
            parts.append(f"## {item.url}\n\n[Error: {item.error}]")
        else:
            parts.append(f"## {item.url}\n\n{item.content}{_truncation_suffix(item)}")
    extracted = sum(item.content is not None for item in fetched)
    header = f"URLs extracted: {extracted}/{len(fetched)}"
    return f"{header}\n\n---\n\n" + "\n\n---\n\n".join(parts)
