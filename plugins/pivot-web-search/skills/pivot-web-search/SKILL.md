---
name: pivot-web-search
description: >
  Search the public web for information, or extract full page content from URLs.
  Use ONLY when the user explicitly asks to search the web, look something up online,
  find recent information, check current events, or extract/fetch content from a URL.
  Never use autonomously. Four providers with automatic failover (DDG -> Tavily -> Brave -> Gemini).
  Super mode queries all providers in parallel for best coverage.
allowed-tools: ""
disable-model-invocation: true
---

# Pivot Web Search — Advanced Reference

The server handles provider selection, failover, quota management, and result quality detection automatically. This guide covers power-user parameter combinations and troubleshooting.

## WebSearch

### Parameter Combinations

- **Time-sensitive queries**: Add `timelimit: "d"` (day), `"w"` (week), `"m"` (month), `"y"` (year). The server auto-detects common time-sensitive patterns, but explicit values always win.
- **News queries**: Set `news: true` (optionally combine with `timelimit: "d"` or `"w"`).
- **Domain-filtered search**: `allowed_domains` / `blocked_domains` — auto-routes through Tavily for native support, post-filtered for other providers.
- **Super mode**: `super_mode: true`, `max_results` caps at 20 (vs 10 in normal mode). Queries all eligible providers in parallel.
- **One-call search + page excerpts**: `include_content: true` — uses Brave LLM Context when available, or automatically fetches and query-focuses the top results locally for any provider.

## WebFetch

Pass `url` as a string or list of strings. Pass `query` to focus extraction on the most relevant sections of long pages, and `max_chars` to override the default 16K character budget. Truncated responses list remaining section headings so you can re-fetch with a targeted `query`.

### Limitations

- trafilatura fetches raw HTML — no JavaScript execution unless `js_renderer` is configured
- **Built-in SPA fallback**: When trafilatura returns empty, automatically tries `__NEXT_DATA__`, React Server Components (RSC), and `__NUXT_DATA__` extraction
- Downloads capped at 10MB; default output budget is 16K chars per URL (override with `max_chars` or focus with `query`)
## References

For provider-specific API details:
- **Tavily parameters**: Read [references/tavily-api.md](${CLAUDE_SKILL_DIR}/references/tavily-api.md)
- **Gemini Search Grounding**: Read [references/gemini-api.md](${CLAUDE_SKILL_DIR}/references/gemini-api.md)

## Common Mistakes

| Mistake | Fix |
|---------|-----|
| Using Tavily for simple queries | Default auto mode tries DDG first — saves quota |
| All providers timeout | Proxy may be down; check network connectivity |
| `ddgs` not installed | `uv sync` (reinstall deps) |
| Tavily missing API key | Set `TAVILY_API_KEY` env var |
| Brave key expired | Falls through to next provider automatically in auto mode |
| Gemini missing API key | Set `GEMINI_SEARCH_API_KEY` or `GOOGLE_STUDIO_API_KEY` env var |
| Gemini slow (~15-20s) | Normal — uses Google Search grounding via Gemini 2.5 Flash |
| Super mode too slow | Gemini is the bottleneck (~15-20s); other providers return in 1-3s |
| Proxy cache stale | Delete `~/.cache/pivot-web-search-proxy-cache.json` or let self-healing fix it |
| `max_results` capped | Normal mode caps at 10, super mode caps at 20 |
| WebFetch returns truncated | Default budget is 16K chars; pass `query` to focus on specific sections or raise `max_chars` |
