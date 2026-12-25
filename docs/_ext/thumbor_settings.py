#!/usr/bin/python
# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

"""Sphinx extension that lists thumbor's built-in settings.

When the documentation is built, the settings page gets one entry for each
setting in the registry ``thumbor-config`` prints, so the page follows
``thumbor/config.py`` and holds no copy of it.
"""

import re
import string
import tempfile
from os.path import expanduser, sep
from pprint import pformat

from thumbor import config

DOCNAME = "settings"

BACKTICKS = re.compile(r"`+")
CODE_SPAN = re.compile(r"(?<!`)(`[^`\n]+`)(?!`)")
ESCAPED = str.maketrans({char: "\\" + char for char in string.punctuation})


def escape(text):
    """Markdown that shows the text as it is, keeping its `code spans`."""
    parts = CODE_SPAN.split(" ".join(text.split()))

    return "".join(
        part if index % 2 else part.translate(ESCAPED)
        for index, part in enumerate(parts)
    )


def longest_backtick_run(text):
    return max((len(run) for run in BACKTICKS.findall(text)), default=0)


def code_span(text):
    fence = "`" * (longest_backtick_run(text) + 1)

    return f"{fence} {text} {fence}" if "`" in text else f"`{text}`"


def code_block(text):
    fence = "`" * max(3, longest_backtick_run(text) + 1)

    return f"{fence}python\n{text}\n{fence}"


def machine_path(value):
    """Words for a default that follows the machine the docs are built on."""
    if value == expanduser("~"):
        return "the home directory of the user running thumbor"

    temporary = tempfile.gettempdir().rstrip(sep) + sep

    if isinstance(value, str) and value.startswith(temporary):
        below = code_span(value[len(temporary) :])

        return f"{below} under the system temporary directory"

    return None


def python_literal(value):
    if isinstance(value, (frozenset, set)):
        # pprint sorts a set only when it does not fit in the width
        return pformat(value, width=1)

    if isinstance(value, (dict, list, tuple)):
        return pformat(value, width=72)

    return repr(value)


def default(value):
    """Markdown for the default of a setting."""
    words = machine_path(value)

    if words:
        return f"Default: {words}"

    text = python_literal(value)

    if "\n" in text:
        return f"Default:\n\n{code_block(text)}"

    return f"Default: {code_span(text)}"


def setting(name, registry):
    lines = [
        escape(registry.class_descriptions.get(name) or ""),
        default(registry.class_defaults[name]),
    ]
    aliases = registry.class_aliases.get(name)

    if aliases:
        lines.append("Aliases: " + ", ".join(map(code_span, aliases)))

    body = "\n\n".join(line for line in lines if line)
    fence = "`" * (max(3, longest_backtick_run(body)) + 1)

    return f"{fence}{{confval}} {name}\n{body}\n{fence}"


def reference(registry=config.Config):
    """The settings of the registry as MyST Markdown, a section per group."""
    blocks = []

    for group in registry.class_groups:
        blocks.append(f"## {escape(group)}")
        blocks.extend(
            setting(name, registry)
            for name in registry.class_group_items[group]
        )

    return "\n\n".join(blocks) + "\n"


def append_reference(app, docname, source):
    if docname != DOCNAME:
        return

    app.env.note_dependency(config.__file__)
    app.env.note_dependency(__file__)
    source[0] = source[0].rstrip("\n") + "\n\n" + reference()


def keep_quotes(app, _domain, objtype, content):
    """Stop Sphinx from curling the quotes in the text of a setting."""
    if app.env.docname == DOCNAME and objtype == "confval":
        content["support_smartquotes"] = False


def setup(app):
    # the confval directive is new in Sphinx 7.4
    app.require_sphinx("7.4")
    app.connect("source-read", append_reference)
    app.connect("object-description-transform", keep_quotes)

    return {"parallel_read_safe": True, "parallel_write_safe": True}
