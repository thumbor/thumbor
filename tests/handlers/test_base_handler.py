# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import logging
import shutil
import tempfile
from os.path import abspath, dirname, join
from shutil import which
from unittest import mock
from urllib.parse import quote

import pytest
import tornado.web
from PIL import Image
from tornado.testing import gen_test

import thumbor.engines.pil
from tests.base import (
    TestCase,
    assert_is_avif,
    assert_is_heif,
    assert_is_jpeg,
    assert_is_png,
    assert_similar_to,
    skip_unless_avif,
    skip_unless_heif,
)
from tests.fixtures.images import (
    alabama1,
    default_image,
    invalid_quantization,
    space_image,
)
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.engines.pil import Engine
from thumbor.handlers import BaseHandler
from thumbor.importer import Importer

JPEGTRAN_AVAILABLE = which("jpegtran") is not None
EXIFTOOL_AVAILABLE = which("exiftool") is not None


@pytest.fixture(scope="function")
def unittest_caplog(request, caplog):
    request.function.__self__.caplog = caplog


class ErrorHandler(BaseHandler):
    def get(self):
        self._error(403)


class BaseHandlerTestApp(tornado.web.Application):
    def __init__(self, context):
        self.context = context
        super().__init__([(r"/error", ErrorHandler)])


RED = (255, 0, 0, 255)
BLUE = (0, 0, 255, 255)
RED_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" %s>'
    '<rect width="100%%" height="100%%" fill="#f00"/></svg>'
)


class BaseImagingTestCase(TestCase):
    def setUp(self):
        self.root_path = tempfile.mkdtemp()
        self.loader_path = abspath(
            join(dirname(__file__), "../fixtures/images/")
        )
        self.base_uri = "/image"
        super().setUp()

    def tearDown(self):
        shutil.rmtree(self.root_path)

    async def fetch_png_pixels(self, url, *positions):
        response = await self.async_fetch(url)
        assert response.code == 200
        assert_is_png(response.body)

        engine = Engine(self.context)
        engine.load(response.body, ".png")
        image = engine.image.convert("RGBA")
        return image.size, [image.getpixel(position) for position in positions]


class ImagingOperationsTestCase(BaseImagingTestCase):
    caplog = None  # can be added by unittest_caplog fixture

    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.QUALITY = "keep"
        cfg.SVG_DPI = 200

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_can_get_image(self):
        response = await self.async_fetch("/unsafe/smart/image.jpg")
        assert response.code == 200
        assert_similar_to(response.body, default_image())

    @gen_test
    async def test_can_get_image_without_extension(self):
        response = await self.async_fetch("/unsafe/smart/image")
        assert response.code == 200
        assert_similar_to(response.body, default_image())

    @gen_test
    async def test_can_get_webp_when_quality_is_keep(self):
        response = await self.async_fetch(
            "/unsafe/filters:format(webp)/image.jpg"
        )

        assert response.code == 200
        assert response.headers["Content-Type"] == "image/webp"

    @gen_test
    async def test_can_get_auto_webp_when_quality_is_keep(self):
        self.context.config.AUTO_WEBP = True

        response = await self.async_fetch(
            "/unsafe/image.jpg", headers={"Accept": "image/webp,*/*"}
        )

        assert response.code == 200
        assert response.headers["Content-Type"] == "image/webp"

    @gen_test
    async def test_get_unknown_image_returns_not_found(self):
        response = await self.async_fetch("/unsafe/smart/imag")
        assert response.code == 404

    @gen_test
    async def test_can_get_unicode_image(self):
        enc_url = quote(
            "15967251_212831_19242645_АгатавЗоопарке.jpg".encode("utf-8")
        )
        response = await self.async_fetch(f"/unsafe/{enc_url}")
        assert response.code == 200
        assert_similar_to(response.body, default_image())

    @gen_test
    async def test_can_get_signed_regular_image(self):
        response = await self.async_fetch(
            "/_wIUeSaeHw8dricKG2MGhqu5thk=/smart/image.jpg"
        )
        assert response.code == 200
        assert_similar_to(response.body, default_image())

    @gen_test
    async def test_url_without_unsafe_or_hash_fails(self):
        response = await self.async_fetch("/alabama1_ap620%C3%A9.jpg")
        assert response.code == 400

    @gen_test
    async def test_url_without_image(self):
        response = await self.async_fetch("/unsafe/")
        assert response.code == 400

    @gen_test
    async def test_utf8_encoded_image_name_with_encoded_url(self):
        url = "/lc6e3kkm_2Ww7NWho8HPOe-sqLU=/smart/alabama1_ap620%C3%A9.jpg"
        response = await self.async_fetch(url)
        assert response.code == 200
        assert_similar_to(response.body, alabama1())

    @gen_test
    async def test_url_with_encoded_hash(self):
        url = "/%D1%80=/alabama1_ap620%C3%A9.jpg"
        response = await self.async_fetch(url)
        assert response.code == 400

    @gen_test
    async def test_image_with_spaces_on_url(self):
        response = await self.async_fetch("/unsafe/image%20space.jpg")
        assert response.code == 200
        assert_similar_to(response.body, space_image())

    @gen_test
    async def test_can_get_image_with_filter(self):
        response = await self.async_fetch(
            "/5YRxzS2yxZxj9SZ50SoZ11eIdDI=/filters:fill(blue)/image.jpg"
        )
        assert response.code == 200

    @gen_test
    async def test_no_upscale_accepts_original_dimensions(self):
        response = await self.async_fetch(
            "/unsafe/fit-in/origxorig/"
            "filters:no_upscale():format(png)/20x20.jpg"
        )

        assert response.code == 200

        engine = Engine(self.context)
        engine.load(response.body, ".png")

        assert engine.size == (20, 20)

    @gen_test
    async def test_no_upscale_keeps_original_dimensions_of_crop(self):
        response = await self.async_fetch(
            "/unsafe/0x0:10x10/origxorig/"
            "filters:no_upscale():format(png)/20x20.jpg"
        )

        assert response.code == 200

        engine = Engine(self.context)
        engine.load(response.body, ".png")

        assert engine.size == (10, 10)

    @gen_test
    async def test_no_upscale_preserves_fill_canvas(self):
        expected = await self.async_fetch(
            "/unsafe/fit-in/400x300/filters:fill(ff0000)/20x20.jpg"
        )
        fit_modes = ("", "fit-in/", "full-fit-in/")
        filter_orders = (
            "no_upscale():fill(ff0000)",
            "fill(ff0000):no_upscale()",
        )

        assert expected.code == 200

        for fit_mode in fit_modes:
            for filters in filter_orders:
                response = await self.async_fetch(
                    f"/unsafe/{fit_mode}400x300/filters:{filters}/20x20.jpg"
                )

                assert response.code == 200

                engine = Engine(self.context)
                engine.load(response.body, ".jpg")

                assert engine.size == (400, 300)
                assert_similar_to(response.body, expected.body)

    @gen_test
    async def test_no_upscale_preserves_adaptive_fill_orientation(self):
        expected = await self.async_fetch(
            "/unsafe/adaptive-fit-in/400x300/filters:fill(ff0000)/image.jpg"
        )
        response = await self.async_fetch(
            "/unsafe/adaptive-fit-in/400x300/"
            "filters:no_upscale():fill(ff0000)/image.jpg"
        )

        assert expected.code == 200
        assert response.code == 200

        engine = Engine(self.context)
        engine.load(response.body, ".jpg")

        assert engine.size == (300, 400)
        assert_similar_to(response.body, expected.body)

    @gen_test
    async def test_no_upscale_adaptive_swap_matches_plain_request(self):
        expected = await self.async_fetch(
            "/unsafe/0x0:100x200/full-fit-in/300x400/"
            "filters:no_upscale()/image.jpg"
        )
        response = await self.async_fetch(
            "/unsafe/0x0:100x200/adaptive-full-fit-in/400x300/"
            "filters:no_upscale()/image.jpg"
        )

        assert expected.code == 200
        assert response.code == 200

        engine = Engine(self.context)
        engine.load(response.body, ".jpg")

        assert engine.size == (100, 200)
        assert_similar_to(response.body, expected.body)

    @gen_test
    async def test_no_upscale_limits_to_cropped_area(self):
        for fit_mode in ("", "fit-in/", "full-fit-in/"):
            response = await self.async_fetch(
                f"/unsafe/0x0:100x200/{fit_mode}300x400/"
                "filters:no_upscale()/image.jpg"
            )
            filled = await self.async_fetch(
                f"/unsafe/0x0:100x200/{fit_mode}300x400/"
                "filters:no_upscale():fill(ff0000)/image.jpg"
            )

            assert response.code == 200
            assert filled.code == 200

            engine = Engine(self.context)
            engine.load(response.body, ".jpg")
            filled_engine = Engine(self.context)
            filled_engine.load(filled.body, ".jpg")

            assert engine.size == (100, 200)
            assert filled_engine.size == (300, 400)

    @gen_test
    async def test_no_upscale_limits_to_trimmed_area(self):
        expected = await self.async_fetch("/unsafe/trim/single_point.jpg")
        response = await self.async_fetch(
            "/unsafe/trim/1000x1000/filters:no_upscale()/single_point.jpg"
        )

        assert expected.code == 200
        assert response.code == 200

        engine = Engine(self.context)
        engine.load(response.body, ".jpg")

        assert engine.size == (16, 16)
        assert_similar_to(response.body, expected.body)

    @gen_test
    async def test_upscale_cannot_bypass_no_upscale_limit(self):
        for filters in ("no_upscale():upscale()", "upscale():no_upscale()"):
            response = await self.async_fetch(
                "/unsafe/0x0:100x200/fit-in/300x400/"
                f"filters:{filters}/image.jpg"
            )

            assert response.code == 200

            engine = Engine(self.context)
            engine.load(response.body, ".jpg")

            assert engine.size == (100, 200)

    @gen_test
    async def test_can_get_image_with_invalid_quantization_table(self):
        response = await self.async_fetch("/unsafe/invalid_quantization.jpg")
        assert response.code == 200
        assert_similar_to(response.body, invalid_quantization())

    @gen_test
    async def test_getting_invalid_image_returns_bad_request(self):
        response = await self.async_fetch("/unsafe/image_invalid.jpg")
        assert response.code == 400

    @gen_test
    async def test_getting_invalid_watermark_returns_bad_request(self):
        response = await self.async_fetch(
            "/unsafe/filters:watermark(boom.jpg,0,0,0)/image.jpg"
        )
        assert response.code == 400

    @gen_test
    async def test_can_read_monochromatic_jpeg(self):
        response = await self.async_fetch("/unsafe/grayscale.jpg")
        assert response.code == 200
        assert_is_jpeg(response.body)

    @gen_test
    async def test_can_read_image_with_small_width_and_no_height(self):
        response = await self.async_fetch("/unsafe/0x0:1681x596/1x/image.jpg")
        assert response.code == 200
        assert_is_jpeg(response.body)

    @gen_test
    async def test_can_read_image_with_no_width_and_small_height(self):
        response = await self.async_fetch("/unsafe/0x0:1x400/x1/image.jpg")
        assert response.code == 200
        assert_is_jpeg(response.body)

    @gen_test
    async def test_can_fit_in_image_with_extreme_aspect_ratio(self):
        for url, expected_size in [
            ("/unsafe/0x0:300x1/fit-in/1x1/image.jpg", (1, 1)),
            ("/unsafe/0x0:300x1/fit-in/2x1/image.jpg", (2, 1)),
            ("/unsafe/0x0:300x1/fit-in/50x/image.jpg", (50, 1)),
            ("/unsafe/0x0:300x1/full-fit-in/50x/image.jpg", (50, 1)),
            ("/unsafe/0x0:1x300/fit-in/x50/image.jpg", (1, 50)),
            ("/unsafe/0x0:1x300/adaptive-fit-in/1x1/image.jpg", (1, 1)),
        ]:
            response = await self.async_fetch(url)
            assert response.code == 200, url
            assert_is_jpeg(response.body)

            engine = Engine(self.context)
            engine.load(response.body, ".jpg")
            assert engine.size == expected_size, url

    @gen_test
    async def test_upscale_with_orig_or_an_omitted_dimension(self):
        for url, expected_size in (
            ("/unsafe/fit-in/600x/filters:upscale()/image.jpg", (600, 800)),
            ("/unsafe/fit-in/x800/filters:upscale()/image.jpg", (600, 800)),
            ("/unsafe/fit-in/600x0/filters:upscale()/image.jpg", (600, 800)),
            ("/unsafe/fit-in/350x/filters:upscale()/image.jpg", (350, 466)),
            (
                "/unsafe/fit-in/origxorig/filters:upscale()/image.jpg",
                (300, 400),
            ),
            (
                "/unsafe/fit-in/600xorig/filters:upscale()/image.jpg",
                (300, 400),
            ),
            (
                "/unsafe/fit-in/origx600/filters:upscale()/image.jpg",
                (300, 400),
            ),
            ("/unsafe/origx200/filters:upscale()/image.jpg", (300, 200)),
            ("/unsafe/origx0/filters:upscale()/image.jpg", (300, 400)),
            ("/unsafe/0xorig/filters:upscale()/image.jpg", (300, 400)),
            (
                "/unsafe/fit-in/origx0/filters:upscale()/image.jpg",
                (300, 400),
            ),
            (
                "/unsafe/fit-in/0xorig/filters:upscale()/image.jpg",
                (300, 400),
            ),
            (
                "/unsafe/fit-in/origx600/filters:no_upscale():upscale()"
                "/image.jpg",
                (300, 400),
            ),
            ("/unsafe/fit-in/x769/filters:upscale()/no_face.jpg", (1025, 769)),
            ("/unsafe/fit-in/805x/filters:upscale()/no_face.jpg", (805, 603)),
            ("/unsafe/fit-in/x500/filters:upscale()/no_face.jpg", (666, 500)),
            (
                "/unsafe/fit-in/157x/filters:upscale()/single_point.jpg",
                (157, 42),
            ),
            (
                "/unsafe/adaptive-fit-in/x800/filters:upscale()/no_face.jpg",
                (1066, 800),
            ),
            (
                "/unsafe/400x/filters:rotate(90):upscale()/no_face.jpg",
                (300, 400),
            ),
        ):
            response = await self.async_fetch(url)

            assert response.code == 200, url
            engine = Engine(self.context)
            engine.load(response.body, ".jpg")
            assert engine.size == expected_size, url

    @gen_test
    async def test_can_read_cmyk_jpeg(self):
        response = await self.async_fetch("/unsafe/cmyk.jpg")
        assert response.code == 200
        assert_is_jpeg(response.body)

    @gen_test
    async def test_can_read_cmyk_jpeg_as_png(self):
        response = await self.async_fetch(
            "/unsafe/filters:format(png)/cmyk.jpg"
        )
        assert response.code == 200
        assert_is_png(response.body)

    @gen_test
    async def test_orig_with_a_proportional_dimension(self):
        for url in (
            "/unsafe/origx0/image.jpg",
            "/unsafe/0xorig/image.jpg",
            "/unsafe/origx/image.jpg",
            "/unsafe/xorig/image.jpg",
            "/unsafe/fit-in/origx0/image.jpg",
            "/unsafe/fit-in/0xorig/image.jpg",
        ):
            response = await self.async_fetch(url)

            assert response.code == 200, url
            engine = Engine(self.context)
            engine.load(response.body, ".jpg")
            assert engine.size == (300, 400), url

    @gen_test
    async def test_adaptive_fit_in_keeps_orig_on_its_own_axis(self):
        for url, expected_size in (
            ("/unsafe/adaptive-fit-in/origx250/image.jpg", (225, 300)),
            (
                "/unsafe/adaptive-fit-in/origx250/filters:no_upscale()/"
                "image.jpg",
                (225, 300),
            ),
            (
                "/unsafe/adaptive-fit-in/origx250/filters:fill(red)/image.jpg",
                (250, 300),
            ),
            (
                "/unsafe/adaptive-fit-in/origx250/filters:upscale()/image.jpg",
                (225, 300),
            ),
            (
                "/unsafe/adaptive-fit-in/800xorig/filters:upscale()/image.jpg",
                (400, 533),
            ),
        ):
            response = await self.async_fetch(url)

            assert response.code == 200, url
            engine = Engine(self.context)
            engine.load(response.body, ".jpg")
            assert engine.size == expected_size, url

    @gen_test
    async def test_can_read_image_svg_with_px_units_and_convert_png(self):
        response = await self.async_fetch("/unsafe/Commons-logo.svg")
        assert response.code == 200
        assert_is_png(response.body)

        engine = Engine(self.context)
        engine.load(response.body, ".png")
        assert engine.size == (1024, 1376)

    @gen_test
    async def test_can_read_image_svg_with_inch_units_and_convert_png(self):
        response = await self.async_fetch("/unsafe/Commons-logo-inches.svg")
        assert response.code == 200
        assert_is_png(response.body)

        engine = Engine(self.context)
        engine.load(response.body, ".png")
        assert engine.size == (2000, 2600)

    @gen_test
    async def test_svg_with_px_units_and_convert_to_png_with_size(self):
        width, height = 400, 500
        self.context.request = mock.Mock(width=width, height=height)
        response = await self.async_fetch(
            f"/unsafe/{width}x{height}/Commons-logo.svg"
        )
        assert response.code == 200
        assert_is_png(response.body)

        engine = Engine(self.context)
        engine.load(response.body, ".png")
        assert engine.size == (width, height)

    @gen_test
    async def test_svg_with_inch_units_and_convert_to_png_with_size(self):
        width, height = 400, 500
        self.context.request = mock.Mock(width=width, height=height)
        response = await self.async_fetch(
            f"/unsafe/{width}x{height}/Commons-logo-inches.svg"
        )
        assert response.code == 200
        assert_is_png(response.body)

        engine = Engine(self.context)
        engine.load(response.body, ".png")
        assert engine.size == (width, height)

    @gen_test
    async def test_svg_with_px_units_and_convert_to_png_with_width(self):
        width = 300
        self.context.request = mock.Mock(width=width)
        response = await self.async_fetch(
            f"/unsafe/fit-in/{width}x/Commons-logo.svg"
        )
        assert response.code == 200
        assert_is_png(response.body)

        engine = Engine(self.context)
        engine.load(response.body, ".png")
        assert engine.size == (width, 403)

    @gen_test
    async def test_svg_fit_in_keeps_the_aspect_ratio(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/fit-in/100x100/red-blue-200x100.svg", (0, 0), (99, 49)
        )

        assert size == (100, 50)
        assert pixels == [RED, BLUE]

    @gen_test
    async def test_svg_stretch_fills_the_requested_box(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/400x400/filters:stretch()/red-blue-200x100.svg",
            (0, 0),
            (399, 399),
        )

        assert size == (400, 400)
        assert pixels == [RED, BLUE]

    @gen_test
    async def test_svg_no_upscale_keeps_the_document_size(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/fit-in/400x400/filters:no_upscale()/red-blue-200x100.svg",
            (0, 0),
            (199, 99),
        )

        assert size == (200, 100)
        assert pixels == [RED, BLUE]

    @gen_test
    async def test_svg_fits_in_a_box_smaller_than_its_aspect_ratio(self):
        size, _ = await self.fetch_png_pixels(
            "/unsafe/fit-in/1x1/red-blue-200x100.svg"
        )

        assert size == (1, 1)

    @gen_test
    async def test_svg_accepts_orig_as_a_dimension(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/origx100/red-blue-200x100.svg", (0, 0), (199, 99)
        )

        assert size == (200, 100)
        assert pixels == [RED, BLUE]

    @gen_test
    async def test_svg_orig_keeps_the_document_size_on_that_axis(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/400xorig/red-blue-200x100.svg", (0, 0), (399, 99)
        )

        assert size == (400, 100)
        assert pixels == [RED, BLUE]

        size, pixels = await self.fetch_png_pixels(
            "/unsafe/origx400/red-blue-200x100.svg", (0, 0), (199, 399)
        )

        assert size == (200, 400)
        assert pixels == [RED, BLUE]

    @gen_test
    async def test_svg_manual_crop_uses_document_coordinates(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/10x10:110x60/fit-in/50x50/red-blue-200x100.svg",
            (40, 12),
            (48, 12),
        )

        assert size == (50, 25)
        assert pixels == [RED, BLUE]

    @gen_test
    async def test_svg_manual_crop_keeps_the_size_a_raster_would_have(self):
        for crop, expected_size in (
            ("100x0:103x100/fit-in/10x10", (1, 10)),
            ("12x13:112x63/fit-in/150x75", (150, 75)),
        ):
            size, _ = await self.fetch_png_pixels(
                f"/unsafe/{crop}/red-blue-200x100.svg"
            )

            assert size == expected_size

    @gen_test
    async def test_svg_focal_filter_follows_the_raster_scale(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/400x400/filters:focal(150x0:200x100)/red-blue-200x100.svg",
            (0, 0),
            (399, 399),
        )

        assert size == (400, 400)
        assert pixels == [BLUE, BLUE]

    @gen_test
    async def test_svg_watermark_keeps_the_document_size(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/300x400/filters:watermark(red-blue-200x100.svg,0,0,0)"
            ":format(png)/image.jpg",
            (50, 50),
            (150, 50),
            (250, 50),
        )

        assert size == (300, 400)
        assert pixels[:2] == [RED, BLUE]
        assert pixels[2] not in (RED, BLUE)

    @gen_test
    async def test_can_read_8bit_tiff_as_png(self):
        response = await self.async_fetch("/unsafe/gradient_8bit.tif")
        assert response.code == 200
        assert_is_png(response.body)

    @gen_test
    async def test_can_read_16bit_lsb_tiff_as_png(self):
        response = await self.async_fetch(
            "/unsafe/gradient_lsb_16bperchannel.tif"
        )
        assert response.code == 200
        assert_is_png(response.body)

    @gen_test
    async def test_can_read_16bit_msb_tiff_as_png(self):
        response = await self.async_fetch(
            "/unsafe/gradient_msb_16bperchannel.tif"
        )
        assert response.code == 200
        assert_is_png(response.body)

    @skip_unless_avif
    @gen_test
    async def test_avif_format(self):
        response = await self.async_fetch(
            "/unsafe/filters:format(avif)/image.jpg"
        )
        assert response.code == 200
        assert_is_avif(response.body)

    @gen_test
    @pytest.mark.usefixtures("unittest_caplog")
    async def test_avif_unavailable_format_jpg(self):
        self.caplog.set_level(logging.WARNING)
        with mock.patch.object(thumbor.engines.pil, "HAVE_AVIF", False):
            response = await self.async_fetch(
                "/unsafe/filters:format(avif)/image.jpg"
            )
            assert response.code == 200
            assert_is_jpeg(response.body)
            assert self.caplog.record_tuples == [
                (
                    "thumbor",
                    logging.WARNING,
                    "[PILEngine] AVIF encoding unavailable, defaulting to .jpg",
                )
            ]

    @gen_test
    @pytest.mark.usefixtures("unittest_caplog")
    async def test_avif_unavailable_format_png(self):
        self.caplog.set_level(logging.WARNING)
        with mock.patch.object(thumbor.engines.pil, "HAVE_AVIF", False):
            response = await self.async_fetch(
                "/unsafe/filters:format(avif)/1x1.png"
            )
            assert response.code == 200
            assert_is_png(response.body)
            assert self.caplog.record_tuples == [
                (
                    "thumbor",
                    logging.WARNING,
                    "[PILEngine] AVIF encoding unavailable, defaulting to .png",
                )
            ]

    @skip_unless_avif
    @gen_test
    async def test_avif_quality_setting(self):
        self.context.config.QUALITY = 80
        self.context.config.AVIF_QUALITY = 50
        with mock.patch.object(
            Engine,
            "read",
            autospec=True,
            side_effect=Engine.read,
        ) as mock_read:
            response = await self.async_fetch(
                "/unsafe/filters:format(avif)/image.jpg"
            )
            assert response.code == 200
            assert_is_avif(response.body)
            mock_read.assert_called_with(mock.ANY, ".avif", 50)

    @skip_unless_heif
    @gen_test
    async def test_can_read_heif(self):
        response = await self.async_fetch("/unsafe/image.heic")
        assert response.code == 200
        assert_is_heif(response.body)

    @skip_unless_heif
    @gen_test
    async def test_heif_format(self):
        response = await self.async_fetch(
            "/unsafe/filters:format(heic)/image.jpg"
        )
        assert response.code == 200
        assert_is_heif(response.body)

    @skip_unless_heif
    @gen_test
    async def test_heif_quality_setting(self):
        self.context.config.QUALITY = 80
        self.context.config.HEIF_QUALITY = 50
        with mock.patch.object(
            Engine,
            "read",
            autospec=True,
            side_effect=Engine.read,
        ) as mock_read:
            response = await self.async_fetch(
                "/unsafe/filters:format(heif)/image.jpg"
            )
            assert response.code == 200
            assert_is_heif(response.body)
            mock_read.assert_called_with(mock.ANY, ".heif", 50)

    @skip_unless_heif
    @gen_test
    async def test_heif_quality_when_the_setting_is_unset(self):
        self.context.config.QUALITY = 80
        self.context.config.HEIF_QUALITY = None
        with mock.patch.object(
            Engine,
            "read",
            autospec=True,
            side_effect=Engine.read,
        ) as mock_read:
            response = await self.async_fetch(
                "/unsafe/filters:format(heif)/image.jpg"
            )
            assert response.code == 200
            assert_is_heif(response.body)
            mock_read.assert_called_with(mock.ANY, ".heif", 75)

    @gen_test
    @pytest.mark.usefixtures("unittest_caplog")
    async def test_heif_unavailable_format_jpg(self):
        self.caplog.set_level(logging.WARNING)
        with mock.patch.object(thumbor.engines.pil, "HAVE_HEIF", False):
            response = await self.async_fetch(
                "/unsafe/filters:format(heif)/image.jpg"
            )
            assert response.code == 200
            assert_is_jpeg(response.body)
            assert self.caplog.record_tuples == [
                (
                    "thumbor",
                    logging.WARNING,
                    "[PILEngine] HEIF encoding unavailable, defaulting to .jpg",
                )
            ]

    @gen_test
    @pytest.mark.usefixtures("unittest_caplog")
    async def test_heif_unavailable_format_png(self):
        self.caplog.set_level(logging.WARNING)
        with mock.patch.object(thumbor.engines.pil, "HAVE_HEIF", False):
            response = await self.async_fetch(
                "/unsafe/filters:format(heif)/1x1.png"
            )
            assert response.code == 200
            assert_is_png(response.body)
            assert self.caplog.record_tuples == [
                (
                    "thumbor",
                    logging.WARNING,
                    "[PILEngine] HEIF encoding unavailable, defaulting to .png",
                )
            ]

    @gen_test
    async def test_palette_png_stays_indexed_without_the_encoder(self):
        for requested, flag in (("avif", "HAVE_AVIF"), ("heic", "HAVE_HEIF")):
            with (
                self.subTest(format=requested),
                mock.patch.object(thumbor.engines.pil, flag, False),
            ):
                response = await self.async_fetch(
                    f"/unsafe/100x100/filters:format({requested})/"
                    "paletted-transparent.png"
                )

                assert response.code == 200
                engine = Engine(self.context)
                engine.load(response.body, None)
                assert engine.extension == ".png"
                assert engine.image.mode == "P"

    @gen_test
    @pytest.mark.usefixtures("unittest_caplog")
    async def test_animated_gif_keeps_its_format_without_the_encoder(self):
        self.caplog.set_level(logging.WARNING)
        # Pillow registers its own writers on first use, AVIF among them
        Image.init()
        for requested, flag, encoder in (
            ("heic", "HAVE_HEIF", "HEIF"),
            ("heif", "HAVE_HEIF", "HEIF"),
            ("avif", "HAVE_AVIF", "AVIF"),
        ):
            self.caplog.clear()
            with (
                self.subTest(format=requested),
                mock.patch.object(thumbor.engines.pil, flag, False),
                mock.patch.dict(Image.SAVE_ALL),
            ):
                # A missing plugin leaves Pillow without the writer as well
                Image.SAVE_ALL.pop(encoder, None)
                response = await self.async_fetch(
                    f"/unsafe/40x30/filters:format({requested})/animated.gif"
                )

                assert response.code == 200
                assert response.headers["Content-Type"] == "image/gif"
                engine = Engine(self.context)
                engine.load(response.body, None)
                assert engine.extension == ".gif"
                assert engine.frame_count == 2
                assert engine.size == (40, 30)
                assert self.caplog.record_tuples == [
                    (
                        "thumbor",
                        logging.WARNING,
                        f"[PILEngine] {encoder} encoding unavailable, "
                        "defaulting to .gif",
                    )
                ]


class SvgDocumentsTestCase(BaseImagingTestCase):
    def get_context(self):
        for name, root in (
            ("one-side.svg", 'height="64" viewBox="0 0 512 512"'),
            ("flat.svg", 'width="200" height="100"'),
        ):
            with open(
                join(self.root_path, name), "w", encoding="utf-8"
            ) as svg:
                svg.write(RED_SVG % root)

        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.root_path
        cfg.STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = join(self.root_path, "storage")
        cfg.DETECTORS = ["thumbor.detectors.feature_detector"]

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_svg_with_one_declared_side_is_served_whole(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/100x100/left/top/one-side.svg", (0, 0), (99, 99)
        )

        assert size == (100, 100)
        assert pixels == [RED, RED]

    @gen_test
    async def test_svg_focal_point_scaled_to_nothing_is_cached_usable(self):
        response = await self.async_fetch(
            "/unsafe/10x5/smart/filters:focal(0x0:8x8)/flat.svg"
        )
        assert response.code == 200

        response = await self.async_fetch("/unsafe/50x50/smart/flat.svg")
        assert response.code == 200
