# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import importlib.util
import tempfile
from os.path import expanduser, join
from pathlib import Path
from types import SimpleNamespace

import pytest

from thumbor.config import Config

DOCS = Path(__file__).parent.parent / "docs"

REGISTRY = SimpleNamespace(
    class_groups=["Imaging", "Errors - Sentry"],
    class_group_items={
        "Imaging": ["MAX_WIDTH", "FILTERS", "ROOT_PATH"],
        "Errors - Sentry": ["DSN"],
    },
    class_defaults={
        "MAX_WIDTH": 0,
        "FILTERS": ["thumbor.filters." + "a" * 30, "thumbor.filters.blur"],
        "ROOT_PATH": expanduser("~"),
        "DSN": None,
    },
    class_descriptions={
        "MAX_WIDTH": "Max width, as in '400x200'. Use `0`\n   for *any*",
        "FILTERS": "Filters to load",
        "ROOT_PATH": "Where images are",
        "DSN": "",
    },
    class_aliases={"MAX_WIDTH": ["WIDTH", "OLD_WIDTH"]},
)

REFERENCE = r"""## Imaging

````{confval} MAX_WIDTH
Max width\, as in \'400x200\'\. Use `0` for \*any\*

Default: `0`

Aliases: `WIDTH`, `OLD_WIDTH`
````

````{confval} FILTERS
Filters to load

Default:

```python
['thumbor.filters.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
 'thumbor.filters.blur']
```
````

````{confval} ROOT_PATH
Where images are

Default: the home directory of the user running thumbor
````

## Errors \- Sentry

````{confval} DSN
Default: `None`
````
"""


@pytest.fixture(name="extension", scope="module")
def fixture_extension():
    path = DOCS / "_ext" / "thumbor_settings.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


def test_every_builtin_setting_has_an_entry(extension):
    reference = extension.reference()

    missing = [
        name
        for name in Config.class_defaults
        if f"{{confval}} {name}\n" not in reference
    ]

    assert not missing


def test_reference_has_a_section_per_group_and_an_entry_per_setting(
    extension,
):
    assert extension.reference(REGISTRY) == REFERENCE


@pytest.mark.parametrize(
    "text,expected",
    [
        ("plain words", "plain words"),
        ("two\n    lines\tand   runs ", "two lines and runs"),
        (
            "*a* _b_ [c](d) <e> {f}`g`",
            r"\*a\* \_b\_ \[c\]\(d\) \<e\> \{f\}`g`",
        ),
        ("costs $5 or $6", r"costs \$5 or \$6"),
        ("# title", r"\# title"),
        ("use `keep` or `4:4:4`", "use `keep` or `4:4:4`"),
        ("one ` tick", r"one \` tick"),
        ("``double`` ticks", r"\`\`double\`\` ticks"),
    ],
)
def test_a_description_is_shown_as_written(extension, text, expected):
    assert extension.escape(text) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, "Default: `None`"),
        (True, "Default: `True`"),
        (75e6, "Default: `75000000.0`"),
        ("it's", """Default: `"it's"`"""),
        ("a `b` c", "Default: `` 'a `b` c' ``"),
        ([], "Default: `[]`"),
        (["webp", "png"], "Default: `['webp', 'png']`"),
        (
            {
                "b": "thumbor.loaders.http_loader",
                "a": "thumbor.loaders.file_loader_http_fallback",
            },
            "Default:\n\n```python\n"
            "{'a': 'thumbor.loaders.file_loader_http_fallback',\n"
            " 'b': 'thumbor.loaders.http_loader'}\n```",
        ),
        (
            ("```", "x" * 70),
            f"Default:\n\n````python\n('```',\n '{'x' * 70}')\n````",
        ),
        ({"c", "a", "b"}, "Default:\n\n```python\n{'a',\n 'b',\n 'c'}\n```"),
    ],
)
def test_a_default_is_shown_as_python_source(extension, value, expected):
    assert extension.default(value) == expected


def test_an_entry_closes_after_a_default_that_holds_a_fence(extension):
    registry = SimpleNamespace(
        class_defaults={"NAME": ["```", "x" * 70]},
        class_descriptions={},
        class_aliases={},
    )

    assert extension.setting("NAME", registry) == (
        "`````{confval} NAME\nDefault:\n\n"
        f"````python\n['```',\n '{'x' * 70}']\n````\n"
        "`````"
    )


def test_a_default_under_the_temporary_directory_does_not_name_it(extension):
    path = join(tempfile.gettempdir(), "thumbor", "storage")

    assert extension.default(path) == (
        f"Default: `{join('thumbor', 'storage')}` under the system temporary"
        " directory"
    )


def test_a_default_outside_the_home_directory_is_kept(extension, monkeypatch):
    monkeypatch.setenv("HOME", "/")

    assert (
        extension.default("/usr/bin/ffmpeg") == "Default: `'/usr/bin/ffmpeg'`"
    )


def test_the_page_that_gets_the_entries_exists(extension):
    assert (DOCS / f"{extension.DOCNAME}.md").is_file()


def test_the_entries_go_after_the_text_of_the_settings_page(extension):
    dependencies = []
    app = SimpleNamespace(
        env=SimpleNamespace(note_dependency=dependencies.append)
    )
    source = ["# Settings reference\n\nSome words.\n"]

    extension.append_reference(app, extension.DOCNAME, source)

    assert source == [
        "# Settings reference\n\nSome words.\n\n" + extension.reference()
    ]
    assert dependencies == [extension.config.__file__, extension.__file__]


def test_the_other_pages_get_no_entries(extension):
    source = ["# Configuration\n"]

    extension.append_reference(SimpleNamespace(), "configuration", source)

    assert source == ["# Configuration\n"]


@pytest.mark.parametrize(
    "docname,objtype,expected",
    [
        ("settings", "confval", {"support_smartquotes": False}),
        ("settings", "option", {}),
        ("configuration", "confval", {}),
    ],
)
def test_quotes_stay_straight_only_in_the_entries(
    extension, docname, objtype, expected
):
    app = SimpleNamespace(env=SimpleNamespace(docname=docname))
    content = {}

    extension.keep_quotes(app, "std", objtype, content)

    assert content == expected


def test_setup_hooks_the_page_and_the_quotes(extension):
    connected = {}

    extension.setup(
        SimpleNamespace(
            connect=connected.__setitem__, require_sphinx=lambda version: None
        )
    )

    assert connected == {
        "source-read": extension.append_reference,
        "object-description-transform": extension.keep_quotes,
    }


def test_setup_asks_for_the_sphinx_that_has_the_confval_directive(extension):
    required = []

    extension.setup(
        SimpleNamespace(
            connect=lambda event, hook: None, require_sphinx=required.append
        )
    )

    assert required == ["7.4"]
