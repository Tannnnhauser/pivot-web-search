"""Expand reserved ``{{$name}}`` markers without changing literal JSON or keys."""

import re

_TOKEN = re.compile(r"\{\{\s*\$([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def render_template(value, context):
    """Substitute reserved ``{{$name}}`` markers in dictionary and list values.

    Inner whitespace is optional, as in ``{{ $query }}``. Ordinary braces such as
    ``{{query}}`` and dictionary keys are literal. Whole-value markers preserve
    the context value's type; embedded markers stringify it, with ``None`` rendered
    as empty text. Inserted values are never expanded recursively. Unknown reserved
    names raise ``ValueError`` naming only the variable, never template or context
    values.
    """
    if isinstance(value, str):
        if "{{" not in value:
            return value

        def resolve(match):
            variable = match.group(1)
            if variable not in context:
                raise ValueError(f"Unknown template variable: {variable}")
            return context[variable]

        whole_token = _TOKEN.fullmatch(value)
        if whole_token is not None:
            return resolve(whole_token)

        def replace(match):
            resolved = resolve(match)
            return str(resolved) if resolved is not None else ""

        return _TOKEN.sub(replace, value)
    if isinstance(value, dict):
        return {key: render_template(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [render_template(item, context) for item in value]
    return value
