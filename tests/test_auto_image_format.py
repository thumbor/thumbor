# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from collections import Counter
from types import SimpleNamespace
from unittest import mock

import pytest

from tests.handlers.test_base_handler_with_auto_image_format_reads import (
    counting_config,
)
from thumbor.auto_image_format import (
    get_auto_image_format_cache_key,
    get_auto_image_formats,
    get_legacy_auto_image_format_cache_key,
)
from thumbor.config import Config
from thumbor.context import Context, RequestParameters

SETTINGS = [
    pytest.param({}, id="nothing"),
    pytest.param({"AUTO_WEBP": True, "AUTO_AVIF": True}, id="flags"),
    pytest.param({"AUTO_PNG_TO_JPG": True}, id="png-to-jpg"),
    pytest.param(
        {"AUTO_IMAGE_FORMAT_PREFERENCE": ["avif", "webp"]}, id="preference"
    ),
]


@pytest.mark.parametrize("settings", SETTINGS)
def test_cache_key_reads_no_option_twice(settings):
    reads = Counter()
    config = counting_config(reads, **settings)

    get_auto_image_format_cache_key(
        config, RequestParameters(accepts_webp=True)
    )

    assert max(reads.values()) == 1


@pytest.mark.parametrize("settings", SETTINGS)
def test_context_reads_the_options_once(settings):
    reads = Counter()
    context = Context(config=counting_config(reads, **settings))

    first = get_auto_image_formats(context)
    second = get_auto_image_formats(context)

    assert second is first
    assert max(reads.values()) == 1


def test_another_context_follows_the_configuration():
    config = Config(AUTO_WEBP=True)
    before = get_auto_image_formats(Context(config=config))
    config.AUTO_AVIF = True
    after = get_auto_image_formats(Context(config=config))

    assert before.active_formats == ("webp",)
    assert after.active_formats == ("webp", "avif")


@pytest.mark.parametrize(
    "context",
    [
        pytest.param(
            SimpleNamespace(config=Config(AUTO_WEBP=True)), id="bare"
        ),
        pytest.param(mock.Mock(config=Config(AUTO_WEBP=True)), id="mock"),
    ],
)
def test_any_object_with_a_configuration_is_a_context(context):
    formats = get_auto_image_formats(context)

    assert formats.active_formats == ("webp",)
    assert get_auto_image_formats(context) is formats


def test_flags_are_the_active_formats_without_a_preference():
    config = Config(AUTO_WEBP=True, AUTO_AVIF=True)

    formats = get_auto_image_formats(Context(config=config))

    assert formats.active_formats == ("webp", "avif")
    assert formats.flags == ("webp", "avif")


def test_flags_are_read_beside_a_preference():
    config = Config(
        AUTO_IMAGE_FORMAT_PREFERENCE=["avif"], AUTO_WEBP=True, AUTO_PNG=True
    )

    formats = get_auto_image_formats(Context(config=config))

    assert formats.active_formats == ("avif",)
    assert formats.flags == ("webp", "png")


def test_cache_key_of_a_context_is_the_one_of_its_configuration():
    config = Config(AUTO_WEBP=True, AUTO_PNG_TO_JPG=True)
    request = RequestParameters(accepts_webp=True)

    formats = get_auto_image_formats(Context(config=config))

    assert formats.cache_key(request) == get_auto_image_format_cache_key(
        config, request
    )


class TakesNoNewAttribute:
    __slots__ = ("config", "request")

    def __init__(self, config, request=None):
        self.config = config
        self.request = request


def context_of_a_request(config, **accepts):
    context = Context(config=config)
    context.request = RequestParameters(**accepts)
    return context


def test_helpers_read_another_configuration_they_are_given():
    context = context_of_a_request(Config(AUTO_WEBP=True), accepts_webp=True)
    get_auto_image_formats(context)
    another = Config()

    assert get_auto_image_format_cache_key(another, context.request) is None
    assert (
        get_legacy_auto_image_format_cache_key(another, context.request)
        is None
    )


def test_context_reads_another_configuration_it_is_given():
    context = context_of_a_request(Config(AUTO_WEBP=True), accepts_webp=True)
    get_auto_image_formats(context)
    context.config = Config(AUTO_AVIF=True)

    assert get_auto_image_formats(context).flags == ("avif",)


def test_request_goes_by_the_configuration_its_context_read_last():
    context = context_of_a_request(Config(), accepts_webp=True)
    get_auto_image_formats(context)
    another = Config(AUTO_WEBP=True)
    context.config = another
    get_auto_image_formats(context)
    another.AUTO_WEBP = False

    assert (
        get_auto_image_format_cache_key(another, context.request)
        == "auto_webp"
    )


@pytest.mark.parametrize("kept", [(), ("one",), ("one", "two", "three")])
def test_helper_reads_the_configuration_beside_a_value_of_another_shape(kept):
    request = RequestParameters(accepts_webp=True)
    setattr(request, "_auto_image_formats", kept)

    assert (
        get_auto_image_format_cache_key(Config(AUTO_WEBP=True), request)
        == "auto_webp"
    )


def test_legacy_helper_says_nothing_of_a_request_that_refuses_webp():
    config = Config(AUTO_WEBP=True)
    context = context_of_a_request(config, accepts_webp=False)
    get_auto_image_formats(context)

    assert (
        get_legacy_auto_image_format_cache_key(config, context.request) is None
    )
    assert (
        get_legacy_auto_image_format_cache_key(config, RequestParameters())
        is None
    )


def test_documented_helper_goes_by_the_options_the_request_read():
    config = Config(AUTO_WEBP=True, AUTO_AVIF=True)
    context = context_of_a_request(
        config, accepts_webp=True, accepts_avif=True
    )
    key = get_auto_image_formats(context).cache_key(context.request)
    config.AUTO_AVIF = False

    assert key == "auto_format_v1_flags_preserve_webp-avif"
    assert get_auto_image_format_cache_key(config, context.request) == key


def test_documented_helper_reads_the_configuration_for_any_other_request():
    config = Config(AUTO_WEBP=True, AUTO_AVIF=True)
    context = context_of_a_request(
        config, accepts_webp=True, accepts_avif=True
    )
    get_auto_image_formats(context)
    config.AUTO_AVIF = False
    another = RequestParameters(accepts_webp=True, accepts_avif=True)

    assert get_auto_image_format_cache_key(config, another) == "auto_webp"


def test_legacy_helper_goes_by_the_options_the_request_read():
    config = Config(AUTO_WEBP=True)
    context = context_of_a_request(config, accepts_webp=True)
    get_auto_image_formats(context)
    config.AUTO_WEBP = False
    another = RequestParameters(accepts_webp=True)

    assert (
        get_legacy_auto_image_format_cache_key(config, context.request)
        == "auto_webp"
    )
    assert get_legacy_auto_image_format_cache_key(config, another) is None


@pytest.mark.parametrize("settings", SETTINGS)
@pytest.mark.parametrize("auto_webp", [True, False])
def test_legacy_helper_says_the_same_of_a_request_that_read(
    auto_webp, settings
):
    config = Config(**{**settings, "AUTO_WEBP": auto_webp})
    context = context_of_a_request(config, accepts_webp=True)
    get_auto_image_formats(context)
    another = RequestParameters(accepts_webp=True)

    assert get_legacy_auto_image_format_cache_key(
        config, context.request
    ) == get_legacy_auto_image_format_cache_key(config, another)


def test_legacy_helper_keeps_webp_off_for_a_request_that_read_it_off():
    config = Config()
    context = context_of_a_request(config, accepts_webp=True)
    get_auto_image_formats(context)
    config.AUTO_WEBP = True

    assert (
        get_legacy_auto_image_format_cache_key(config, context.request) is None
    )


@pytest.mark.parametrize(
    "context",
    [
        pytest.param(
            TakesNoNewAttribute(Config(AUTO_WEBP=True)), id="context"
        ),
        pytest.param(
            mock.Mock(
                spec_set=TakesNoNewAttribute(Config(AUTO_WEBP=True)),
            ),
            id="mock",
        ),
    ],
)
def test_context_that_takes_no_new_attribute_is_read_at_each_call(context):
    context.config = Config(AUTO_WEBP=True)
    before = get_auto_image_formats(context)
    context.config.AUTO_AVIF = True

    assert before.active_formats == ("webp",)
    assert get_auto_image_formats(context).active_formats == ("webp", "avif")


def test_context_keeps_its_single_read_beside_a_request_that_takes_none():
    config = Config(AUTO_WEBP=True)
    context = Context(config=config)
    context.request = TakesNoNewAttribute(config)
    before = get_auto_image_formats(context)
    config.AUTO_AVIF = True

    assert get_auto_image_formats(context) is before
    assert get_auto_image_format_cache_key(config, context.request) == (
        "auto_format_v1_flags_preserve_default"
    )
