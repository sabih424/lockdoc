from __future__ import annotations

import pytest

from lockdoc.extract.deprecations import (
    clean,
    from_decorators,
    from_docstring,
    from_function_source,
    parse_hints,
)


@pytest.mark.parametrize(
    "decorator",
    [
        "typing_extensions.deprecated('Use model_dump instead.')",
        'deprecated("Use model_dump instead.")',
        "warnings.deprecated('Use model_dump instead.', category=None)",
    ],
)
def test_pep702_decorators(decorator: str) -> None:
    d = from_decorators([decorator])
    assert d is not None
    assert d.source == "pep702"
    assert d.replacement == "model_dump"


def test_unrelated_decorators_are_ignored() -> None:
    assert from_decorators(["property", "functools.cache", "app.route('/deprecated')"]) is None


def test_sphinx_directive() -> None:
    d = from_docstring("Connect.\n\n.. deprecated:: 2.0\n   Use :func:`acme.connect` instead.\n")
    assert d is not None
    assert d.since == "2.0"
    assert "acme.connect" in d.message


def test_google_section_and_leading_word() -> None:
    d = from_docstring("Do it.\n\nDeprecated:\n    Use new_thing instead.\n")
    assert d is not None and d.replacement == "new_thing"
    assert from_docstring("DEPRECATED: old API.") is not None


def test_parameter_docs_named_deprecated_are_not_markers() -> None:
    doc = "Create a field.\n\nArgs:\n    deprecated: A deprecation message, an instance of `warnings.deprecated`.\n"
    assert from_docstring(doc) is None


def test_warnings_warn_first_statement() -> None:
    src = 'def f(x):\n    """Doc."""\n    warnings.warn("f is deprecated; use `g`", DeprecationWarning, stacklevel=2)\n    return x\n'
    d = from_function_source(src)
    assert d is not None and d.source == "warnings_warn" and d.replacement == "g"


def test_warn_with_custom_category_and_fstring() -> None:
    src = "def f():\n    warn(f'{name} is deprecated', category=PydanticDeprecatedSince20)\n"
    d = from_function_source(src)
    assert d is not None and "deprecated" in d.message


def test_warn_later_in_body_or_other_category_is_not_a_marker() -> None:
    assert from_function_source("def f():\n    x = 1\n    warnings.warn('dep', DeprecationWarning)\n") is None
    assert from_function_source("def f():\n    warnings.warn('careful', UserWarning)\n") is None


def test_hints() -> None:
    assert parse_hints("Deprecated since version 1.4; use `Session.execute` instead") == (
        "1.4",
        "Session.execute",
    )
    assert parse_hints("This is deprecated. Use the new client.") == (None, None)


def test_clean_strips_control_chars_and_caps_length() -> None:
    assert clean("a\x1b[31mb\nc") == "a [31mb c"
    assert len(clean("x" * 1000)) == 240


def test_parameter_level_sphinx_directive_is_not_a_function_deprecation() -> None:
    # attrs.define: ".. deprecated:: 24.1.0 *hash* is deprecated in favor of *unsafe_hash*."
    assert (
        from_docstring(
            "Define a class.\n\n.. deprecated:: 24.1.0 *hash* is deprecated in favor of *unsafe_hash*.\n"
        )
        is None
    )
    assert from_docstring("f.\n\n.. deprecated:: 3.0\n   The ``timeout`` argument is deprecated.\n") is None
