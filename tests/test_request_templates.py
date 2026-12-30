"""Consumer-relevant placeholder semantics shared by JSON search providers."""

from copy import deepcopy

import pytest

from pivot_web_search_mcp.request_templates import render_template


@pytest.mark.parametrize("value", [7, "雪", True, None])
@pytest.mark.parametrize("template", ["{{$value}}", "{{ $value }}"])
def test_whole_placeholder_preserves_context_type(value, template):
    rendered = render_template(template, {"value": value})
    assert rendered == value
    assert type(rendered) is type(value)


def test_embedded_placeholders_stringify_and_preserve_query_text():
    query = 'quotes "雪" & café \\ path\nnext line'
    rendered = render_template(
        "{{$model}}: {{ $query }} (top {{$max_results}}) / {{$optional}}",
        {"model": "grounded", "query": query, "max_results": 3, "optional": None},
    )
    assert rendered == f"grounded: {query} (top 3) / "


def test_nested_template_preserves_literals_and_is_not_mutated():
    template = {
        "requests": [{
            "text": "{{$query}}", "limit": "{{$max_results}}",
            "details": ["{{$model}}", {"label": "query={{$query}}"}],
        }],
        "literals": [42, 1.5, True, False, None, "ordinary text", "single {brace}"],
    }
    original = deepcopy(template)
    first = render_template(template, {"query": "first 雪", "model": "m1", "max_results": 2})
    second = render_template(template, {"query": "second", "model": "m2", "max_results": 4})

    assert first == {
        "requests": [{"text": "first 雪", "limit": 2, "details": ["m1", {"label": "query=first 雪"}]}],
        "literals": [42, 1.5, True, False, None, "ordinary text", "single {brace}"],
    }
    assert second == {
        "requests": [{"text": "second", "limit": 4, "details": ["m2", {"label": "query=second"}]}],
        "literals": [42, 1.5, True, False, None, "ordinary text", "single {brace}"],
    }
    assert template == original
    first["requests"][0]["details"][1]["label"] = "changed by caller"
    assert template == original
    assert second["requests"][0]["details"][1]["label"] == "query=second"


def test_ordinary_json_and_dictionary_keys_remain_literal():
    template = {
        "query": "query",
        "model": "model",
        "{{$query}}": "{{query}}",
        "{{query}}": "{{ model }}",
        "literals": ["cost $12.50", "{{unknown_name}}", "{{ $9invalid }}", "{{ query | filter }}"],
    }

    assert render_template(template, {"query": "expanded query", "model": "expanded model"}) == template


@pytest.mark.parametrize("template,expected_prefix", [("{{$query}}", ""), ("query: {{ $query }}", "query: ")])
def test_inserted_query_markers_are_never_expanded_recursively(template, expected_prefix):
    query = 'quotes "雪"\n{{$model}} {{$unknown_name}} {{query}}'

    assert render_template(template, {"query": query, "model": "do not insert"}) == expected_prefix + query


@pytest.mark.parametrize("template", [
    "{{$unknown_name}}",
    {"items": ["private-template-secret {{ $unknown_name }} {{$query}}"]},
])
def test_unknown_variable_names_only_variable_in_error(template):
    context = {"query": "sensitive-user-query", "api_key": "dummy-sensitive-key"}
    with pytest.raises(ValueError) as exc_info:
        render_template(template, context)

    message = str(exc_info.value)
    assert "unknown_name" in message
    assert "private-template-secret" not in message
    assert "sensitive-user-query" not in message
    assert "dummy-sensitive-key" not in message
    assert "{{" not in message
