# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

from os.path import abspath, dirname, join
from unittest.mock import MagicMock

import pytest
from tornado.testing import gen_test
from tornado.web import HTTPError

from tests.base import FilterTestCase
from thumbor.filters.format import get_allowed_conversions, normalize_format

ANIMATED_GIF = abspath(
    join(dirname(__file__), "../fixtures/images/animated.gif")
)


def allowed_conversions(conversions, extension=".jpg"):
    def config_context(context):
        context.config.FORMAT_FILTER_ALLOWED_CONVERSIONS = conversions
        if extension is not None:
            context.request.extension = extension

    return config_context


class FormatFilterTestCase(FilterTestCase):
    @gen_test
    async def test_invalid_format_should_be_null(self):
        await self.get_filtered(
            "source.jpg", "thumbor.filters.format", "format(invalid)"
        )
        assert self.context.request.format is None

    @gen_test
    async def test_can_set_proper_format(self):
        await self.get_filtered(
            "source.jpg", "thumbor.filters.format", "format(webp)"
        )
        assert self.context.request.format == "webp"

    @gen_test
    async def test_jpeg_is_ignored_for_a_gif_the_engine_keeps_whole(self):
        instance = self.get_filter("thumbor.filters.format", "format(jpeg)")
        self.context.request.engine = MagicMock(
            extension=".gif", is_multiple=lambda: True, multiple_engine=None
        )

        await instance.run()

        assert self.context.request.format is None

    @gen_test
    async def test_can_set_jxl_format(self):
        await self.get_filtered(
            "source.jpg", "thumbor.filters.format", "format(jxl)"
        )
        assert self.context.request.format == "jxl"

    @gen_test
    async def test_multiple_frames_cannot_become_jxl(self):
        fltr = self.get_filter("thumbor.filters.format", "format(jxl)")
        with open(ANIMATED_GIF, "rb") as animated_gif:
            self.context.request.engine.load(animated_gif.read(), ".gif")

        await fltr.run()

        assert self.context.request.engine.is_multiple()
        assert self.context.request.format is None

    async def assert_conversion_rejected(self, params, config_context):
        with self.assertRaises(HTTPError) as error:
            await self.get_filtered(
                "source.jpg", "thumbor.filters.format", params, config_context
            )

        assert error.exception.status_code == 400
        assert self.context.request.format is None

    @gen_test
    async def test_should_allow_listed_conversion(self):
        await self.get_filtered(
            "source.jpg",
            "thumbor.filters.format",
            "format(webp)",
            allowed_conversions({"jpg": ["webp"]}),
        )
        assert self.context.request.format == "webp"

    @gen_test
    async def test_should_reject_conversion_not_listed(self):
        await self.assert_conversion_rejected(
            "format(png)", allowed_conversions({"jpg": ["webp"]})
        )

    @gen_test
    async def test_should_reject_source_format_not_listed(self):
        await self.assert_conversion_rejected(
            "format(jpg)", allowed_conversions({"jpg": ["webp"]})
        )

    @gen_test
    async def test_should_reject_invalid_format_for_listed_source(self):
        await self.assert_conversion_rejected(
            "format(invalid)", allowed_conversions({"jpg": ["webp"]})
        )

    @gen_test
    async def test_should_reject_invalid_format_matching_an_allowed_one(self):
        await self.assert_conversion_rejected(
            "format(.png)", allowed_conversions({"jpg": ["png"]})
        )

    @gen_test
    async def test_should_reject_every_format_for_empty_list(self):
        await self.assert_conversion_rejected(
            "format(jpg)", allowed_conversions({"jpg": []})
        )

    @gen_test
    async def test_should_escape_the_rejected_format_in_the_message(self):
        with self.assertRaises(HTTPError) as error:
            await self.get_filtered(
                "source.jpg",
                "thumbor.filters.format",
                "format(png\nFORGED LINE)",
                allowed_conversions({"jpg": ["webp"]}),
            )

        message = str(error.exception)
        assert "FORGED LINE" in message
        assert "\n" not in message

    @gen_test
    async def test_should_not_restrict_sources_not_listed(self):
        await self.get_filtered(
            "source.jpg",
            "thumbor.filters.format",
            "format(webp)",
            allowed_conversions({"png": ["png"]}),
        )
        assert self.context.request.format == "webp"

    @gen_test
    async def test_should_not_restrict_unknown_source(self):
        await self.get_filtered(
            "source.jpg",
            "thumbor.filters.format",
            "format(webp)",
            allowed_conversions({"jpg": ["jpg"]}, extension=None),
        )
        assert self.context.request.format == "webp"

    @gen_test
    async def test_should_match_format_aliases(self):
        for conversions, extension, params, expected in (
            ({"jpeg": ["WEBP"]}, ".jpg", "format(webp)", "webp"),
            ({"JPG": ["heif"]}, ".jpg", "format(HEIC)", "heic"),
            ({"tiff": ["jpeg"]}, ".tif", "format(jpg)", "jpg"),
            ({"tif": ["png"]}, ".tiff", "format(png)", "png"),
            ({"jpg": ["jpg"]}, ".jpg", "format(jpeg)", "jpeg"),
            ({"heic": ["heic"]}, ".heic", "format(heif)", "heif"),
        ):
            with self.subTest(conversions=conversions, params=params):
                await self.get_filtered(
                    "source.jpg",
                    "thumbor.filters.format",
                    params,
                    allowed_conversions(conversions, extension),
                )
                assert self.context.request.format == expected

    @gen_test
    async def test_should_count_rejections_apart_from_errors(self):
        metrics = MagicMock()

        def config_context(context):
            allowed_conversions({"jpg": ["webp"]})(context)
            context.metrics = metrics

        with self.assertRaises(HTTPError):
            await self.get_filtered(
                "source.jpg",
                "thumbor.filters.format",
                "format(png)",
                config_context,
            )

        counted = [call.args[0] for call in metrics.incr.call_args_list]
        assert "filter.format.rejected" in counted
        assert "filter.format.error" not in counted

    @gen_test
    async def test_gif_with_gifv_among_the_filters_keeps_its_format(self):
        def gif_with_gifv(context):
            context.request.extension = ".gif"
            context.request.filters = "gifv(webm):format(webp)"
            context.request.format = None

        await self.get_filtered(
            "source.jpg",
            "thumbor.filters.format",
            "format(webp)",
            gif_with_gifv,
        )

        assert self.context.request.format is None

    @gen_test
    async def test_gif_with_gifv_in_an_argument_is_converted(self):
        def gif_with_gifv_in_a_url(context):
            context.request.extension = ".gif"
            context.request.filters = "watermark(gifv.png,0,0,50):format(webp)"

        await self.get_filtered(
            "source.jpg",
            "thumbor.filters.format",
            "format(webp)",
            gif_with_gifv_in_a_url,
        )

        assert self.context.request.format == "webp"

    @gen_test
    async def test_other_source_with_gifv_among_the_filters_is_converted(self):
        def jpeg_with_gifv(context):
            context.request.extension = ".jpg"
            context.request.filters = "gifv():format(webp)"

        await self.get_filtered(
            "source.jpg",
            "thumbor.filters.format",
            "format(webp)",
            jpeg_with_gifv,
        )

        assert self.context.request.format == "webp"

    @gen_test
    async def test_gif_with_gifv_is_not_a_conversion_to_reject(self):
        def gif_with_gifv(context):
            context.config.FORMAT_FILTER_ALLOWED_CONVERSIONS = {"gif": ["gif"]}
            context.request.extension = ".gif"
            context.request.filters = "gifv():format(webp)"
            context.request.format = None

        await self.get_filtered(
            "source.jpg",
            "thumbor.filters.format",
            "format(webp)",
            gif_with_gifv,
        )

        assert self.context.request.format is None


@pytest.mark.parametrize(
    "image_format,expected",
    [
        ("png", "png"),
        ("JPEG", "jpg"),
        (".jpg", "jpg"),
        ("tiff", "tif"),
        ("HEIF", "heic"),
    ],
)
def test_normalize_format(image_format, expected):
    assert normalize_format(image_format) == expected


@pytest.mark.parametrize(
    "conversions,source_extension,expected",
    [
        ({"svg": ["png"]}, ".svg", {"png"}),
        ({"JPEG": ("WEBP", "jpeg")}, ".jpg", {"webp", "jpg"}),
        ({"svg": []}, ".svg", set()),
        ({"svg": ["png"]}, ".png", None),
        ({"svg": ["png"]}, None, None),
    ],
)
def test_get_allowed_conversions(conversions, source_extension, expected):
    assert get_allowed_conversions(conversions, source_extension) == expected
