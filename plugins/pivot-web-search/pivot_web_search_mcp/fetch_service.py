"""URL extraction orchestration shared by every Pivot interface."""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import fetch as _fetch
from .config import load_fetch_config
from .extraction import extract_trafilatura
from .validation import MAX_CONTENT_CHARS, validate_url

_HEADING_RE = re.compile(r"^#{1,3}\s+(.+)$", re.MULTILINE)
_WORD_RE = re.compile(r"[a-z0-9_]{2,}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into", "about", "what",
    "when", "where", "which", "how", "why", "who", "are", "was", "were", "have",
    "has", "had", "not", "but", "you", "your", "can", "will", "all", "any",
})


def _extract_headings(text: str, limit: int = 6) -> tuple[str, ...]:
    seen: list[str] = []
    seen_lower: set[str] = set()
    for match in _HEADING_RE.finditer(text):
        heading = " ".join(match.group(1).strip().split())
        if not heading:
            continue
        if len(heading) > 60:
            heading = heading[:59].rstrip() + "…"
        key = heading.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            seen.append(heading)
            if len(seen) >= limit:
                break
    return tuple(seen)


def _query_terms(query: str) -> list[str]:
    lowered = query.lower()
    terms: list[str] = []
    seen: set[str] = set()
    for word in _WORD_RE.findall(lowered):
        if word not in _STOPWORDS and word not in seen:
            seen.add(word)
            terms.append(word)
    for run in _CJK_RUN_RE.findall(lowered):
        if len(run) == 1:
            if run not in seen:
                seen.add(run)
                terms.append(run)
        else:
            for i in range(len(run) - 1):
                gram = run[i : i + 2]
                if gram not in seen:
                    seen.add(gram)
                    terms.append(gram)
    return terms


def _split_blocks(content: str) -> list[str]:
    raw_blocks = [b.strip() for b in re.split(r"\n{2,}", content) if b.strip()]
    merged: list[str] = []
    i = 0
    while i < len(raw_blocks):
        block = raw_blocks[i]
        if block.startswith("#") and "\n" not in block and i + 1 < len(raw_blocks):
            merged.append(f"{block}\n\n{raw_blocks[i + 1]}")
            i += 2
        else:
            merged.append(block)
            i += 1
    return merged


def _clip_around_match(block: str, terms: list[str], max_chars: int) -> str:
    lowered = block.lower()
    first_pos = len(block)
    for term in terms:
        idx = lowered.find(term)
        if 0 <= idx < first_pos:
            first_pos = idx
    if first_pos == len(block) or first_pos < max_chars // 2:
        return block[:max_chars]
    start = max(0, first_pos - max_chars // 3)
    end = min(len(block), start + max_chars)
    start = max(0, end - max_chars)
    return block[start:end]


def focus_content_for_query(
    content: str,
    query: str | None,
    max_chars: int,
) -> tuple[str, bool, tuple[str, ...]]:
    """Trim content to ``max_chars``, preferring blocks matching ``query`` when provided."""
    if len(content) <= max_chars:
        return content, False, ()

    terms = _query_terms(query) if query and query.strip() else []
    blocks = _split_blocks(content) if terms else []
    if terms and len(blocks) > 1:
        scored: list[tuple[int, int, str]] = []
        for idx, block in enumerate(blocks):
            lowered = block.lower()
            distinct = 0
            hits = 0
            for term in terms:
                count = lowered.count(term)
                if count:
                    distinct += 1
                    hits += min(count, 5)
            if distinct == 0:
                continue
            heading_bonus = 2 if block.startswith("#") else 0
            lead_bonus = 1 if idx == 0 else 0
            score = distinct * 10 + hits + heading_bonus + lead_bonus
            scored.append((score, idx, block))

        if scored:
            scored.sort(key=lambda item: (-item[0], item[1]))
            selected: dict[int, str] = {}
            used = 0
            sep_budget = 7  # "\n\n...\n\n"
            for _, idx, block in scored:
                needed = len(block) + (sep_budget if selected else 0)
                if used + needed <= max_chars:
                    selected[idx] = block
                    used += needed
                elif not selected:
                    selected[idx] = _clip_around_match(block, terms, max_chars)
                    break

            ordered_indices = sorted(selected)
            parts: list[str] = []
            prev_idx: int | None = None
            for idx in ordered_indices:
                if prev_idx is not None:
                    parts.append("\n\n" if idx == prev_idx + 1 else "\n\n...\n\n")
                parts.append(selected[idx])
                prev_idx = idx
            focused = "".join(parts)[:max_chars]
            omitted_text = "\n\n".join(block for i, block in enumerate(blocks) if i not in selected)
            return focused, True, _extract_headings(omitted_text)

    clipped = content[:max_chars]
    remaining = _extract_headings(content[max_chars:])
    return clipped, True, remaining

@dataclass(frozen=True)
class FetchRequest:
    """Complete interface-neutral input for one fetch operation."""

    urls: list[str]
    query: str | None = None
    max_chars: int | None = None


@dataclass(frozen=True)
class FetchItem:
    """Extracted content or a sanitized failure for one requested URL.

    ``url`` is the requested (validated) URL — presentation surfaces (MCP/CLI)
    report it for backward compatibility. ``final_url`` carries the post-redirect
    URL when it differs; the machine bridge reports it per MACHINE_PROTOCOL.md.
    ``invalid`` marks a URL that failed request-time validation (never fetched);
    batch presentation omits these, matching the pre-refactor output contract.
    """

    url: str
    content: str | None = None
    error: str | None = None
    truncated: bool = False
    status_code: int | None = None
    final_url: str | None = None
    invalid: bool = False
    remaining_headings: tuple[str, ...] = ()

@dataclass(frozen=True)
class FetchResponse:
    """Ordered results for one fetch request."""

    items: list[FetchItem]

    @property
    def extracted_count(self) -> int:
        return sum(item.content is not None for item in self.items)


class FetchServiceError(Exception):
    """Stable request or execution failure raised by the shared fetch service."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class FetchService:
    """Validate, extract, fall back, and truncate URL content."""

    async def fetch(self, request: FetchRequest) -> FetchResponse:
        if not request.urls or all(not isinstance(url, str) or not url.strip() for url in request.urls):
            raise FetchServiceError("INVALID_REQUEST", "Empty URL")
        if request.max_chars is not None and request.max_chars <= 0:
            raise FetchServiceError("INVALID_REQUEST", "max_chars must be a positive integer")

        normalized: list[tuple[str, str | None]] = []
        valid_urls: list[str] = []
        for raw_url in request.urls:
            if not isinstance(raw_url, str) or not raw_url.strip():
                normalized.append((str(raw_url), "Empty URL"))
                continue
            try:
                url = validate_url(raw_url)
            except ValueError as error:
                normalized.append((raw_url, str(error)))
                continue
            normalized.append((url, None))
            valid_urls.append(url)

        config = load_fetch_config()
        truncation_limit = request.max_chars or config.get("max_chars", MAX_CONTENT_CHARS)
        empty_threshold = config.get("empty_threshold", 200)
        extraction = await extract_trafilatura(valid_urls) if valid_urls else {"results": [], "failed_results": []}
        extracted = {
            item["url"]: item for item in extraction.get("results", []) if item.get("url") and item.get("raw_content")
        }
        failures = {item["url"]: item for item in extraction.get("failed_results", []) if item.get("url")}

        items: list[FetchItem] = []
        for url, validation_error in normalized:
            if validation_error is not None:
                items.append(FetchItem(url=url, error=validation_error, invalid=True))
                continue

            extracted_item = extracted.get(url, {})
            failed_item = failures.get(url, {})
            content = extracted_item.get("raw_content", "")
            if _fetch.is_empty_content(content, threshold=empty_threshold) or url in failures:
                fallback = await _fetch.render_with_fallback(url, config, query=request.query)
                if fallback:
                    content = fallback

            if not content:
                items.append(
                    FetchItem(
                        url=url,
                        error=failed_item.get("error", "extraction returned empty"),
                        status_code=failed_item.get("status_code"),
                        final_url=failed_item.get("final_url"),
                    )
                )
                continue

            content, truncated, remaining_headings = focus_content_for_query(
                content, request.query, truncation_limit
            )
            items.append(
                FetchItem(
                    url=url,
                    content=content,
                    truncated=truncated,
                    status_code=extracted_item.get("status_code") or 200,
                    final_url=extracted_item.get("final_url"),
                    remaining_headings=remaining_headings,
                )
            )

        return FetchResponse(items=items)
