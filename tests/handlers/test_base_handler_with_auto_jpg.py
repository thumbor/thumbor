# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2022 globo.com thumbor@googlegroups.com

from shutil import which

from tornado.testing import gen_test

from tests.base import (
    assert_is_gif,
    assert_is_jpeg,
    assert_is_png,
    skip_unless_heif,
)
from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer

# pylint: disable=broad-except,abstract-method,attribute-defined-outside-init,line-too-long,too-many-public-methods
# pylint: disable=too-many-lines


MIMETYPE_ALL = "*/*"
MIMETYPE_JPG = "image/jpg"
MIMETYPE_JPEG = "image/jpeg"


class ImageOperationsWithAutoJpgTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.no_storage"
        cfg.AUTO_JPG = True
        cfg.FILTERS = [*cfg.FILTERS, "thumbor.filters.autojpg"]

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        ctx = Context(server, cfg, importer)
        ctx.server.gifsicle_path = which("gifsicle")
        return ctx

    async def get_as_jpg(self, url, mimetype):
        return await self.async_fetch(
            url, headers={"Accept": f"{mimetype};q=0.8"}
        )

    @gen_test
    async def test_autojpg_false_does_not_disable_auto_jpg(self):
        response = await self.get_as_jpg(
            "/unsafe/filters:autojpg(false)/"
            "Giunchedi%2C_Filippo_January_2015_01.png",
            MIMETYPE_JPEG,
        )

        assert response.code == 200
        assert_is_jpeg(response.body)

    @gen_test
    async def test_can_auto_convert_avif_to_jpg_with_accept_all(self):
        response = await self.get_as_jpg("/unsafe/image.avif", MIMETYPE_ALL)

        assert response.code == 200
        assert "Accept" in response.headers["Vary"]
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_can_auto_convert_avif_to_jpg_with_accept_jpg(self):
        response = await self.get_as_jpg("/unsafe/image.avif", MIMETYPE_JPG)

        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_can_auto_convert_avif_to_jpg_with_accept_jpeg(self):
        response = await self.get_as_jpg("/unsafe/image.avif", MIMETYPE_JPEG)

        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @skip_unless_heif
    @gen_test
    async def test_can_auto_convert_heic_to_jpg_with_accept_all(self):
        response = await self.get_as_jpg("/unsafe/image.heic", MIMETYPE_ALL)

        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @skip_unless_heif
    @gen_test
    async def test_can_auto_convert_heic_to_jpg_with_accept_jpg(self):
        response = await self.get_as_jpg("/unsafe/image.heic", MIMETYPE_JPG)

        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @skip_unless_heif
    @gen_test
    async def test_can_auto_convert_heic_to_jpg_with_accept_jpeg(self):
        response = await self.get_as_jpg("/unsafe/image.heic", MIMETYPE_JPEG)

        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_not_convert_animated_gifs_to_jpg_with_accept_all(
        self,
    ):
        response = await self.get_as_jpg("/unsafe/animated.gif", MIMETYPE_ALL)

        assert response.code == 200
        assert "Vary" not in response.headers
        assert_is_gif(response.body)

    @gen_test
    async def test_should_not_convert_animated_gifs_to_jpg_with_accept_jpg(
        self,
    ):
        response = await self.get_as_jpg("/unsafe/animated.gif", MIMETYPE_JPG)

        assert response.code == 200
        assert_is_gif(response.body)

    @gen_test
    async def test_should_not_convert_animated_gifs_to_jpg_with_accept_jpeg(
        self,
    ):
        response = await self.get_as_jpg("/unsafe/animated.gif", MIMETYPE_JPEG)

        assert response.code == 200
        assert_is_gif(response.body)

    @gen_test
    async def test_should_convert_image_with_small_width_and_no_height_to_jpg_with_accept_all(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/0x0:1681x596/1x/image.jpg", MIMETYPE_ALL
        )

        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_image_with_small_width_and_no_height_to_jpg_with_accept_jpg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/0x0:1681x596/1x/image.jpg", MIMETYPE_JPG
        )

        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_image_with_small_width_and_no_height_to_jpg_with_accept_jpeg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/0x0:1681x596/1x/image.jpg", MIMETYPE_JPEG
        )

        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_monochromatic_jpeg_to_jpg_with_accept_all(
        self,
    ):
        response = await self.get_as_jpg("/unsafe/grayscale.jpg", MIMETYPE_ALL)
        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_monochromatic_jpeg_to_jpg_with_accept_jpg(
        self,
    ):
        response = await self.get_as_jpg("/unsafe/grayscale.jpg", MIMETYPE_JPG)
        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_monochromatic_jpeg_to_jpg_with_accept_jpeg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/grayscale.jpg", MIMETYPE_JPEG
        )
        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_cmyk_jpeg_to_jpg_with_accept_all(self):
        response = await self.get_as_jpg("/unsafe/cmyk.jpg", MIMETYPE_ALL)
        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_cmyk_jpeg_to_jpg_with_accept_jpg(self):
        response = await self.get_as_jpg("/unsafe/cmyk.jpg", MIMETYPE_JPG)
        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_cmyk_jpeg_to_jpg_with_accept_jpeg(self):
        response = await self.get_as_jpg("/unsafe/cmyk.jpg", MIMETYPE_JPEG)
        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_shouldnt_convert_to_cmyk_to_jpg_if_format_specified_with_accept_all(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(png)/cmyk.jpg", MIMETYPE_ALL
        )
        assert response.code == 200
        assert_is_png(response.body)

    @gen_test
    async def test_shouldnt_convert_to_cmyk_to_jpg_if_format_specified_with_accept_jpg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(png)/cmyk.jpg", MIMETYPE_JPG
        )
        assert response.code == 200
        assert_is_png(response.body)

    @gen_test
    async def test_shouldnt_convert_to_cmyk_to_jpg_if_format_specified_with_accept_jpeg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(png)/cmyk.jpg", MIMETYPE_JPEG
        )
        assert response.code == 200
        assert_is_png(response.body)

    @gen_test
    async def test_shouldnt_convert_cmyk_to_jpg_if_gif_with_accept_all(self):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(gif)/cmyk.jpg", MIMETYPE_ALL
        )
        assert response.code == 200
        assert_is_gif(response.body)

    @gen_test
    async def test_shouldnt_convert_cmyk_to_jpg_if_gif_with_accept_jpg(self):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(gif)/cmyk.jpg", MIMETYPE_JPG
        )
        assert response.code == 200
        assert_is_gif(response.body)

    @gen_test
    async def test_shouldnt_convert_cmyk_to_jpg_if_gif_with_accept_jpeg(self):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(gif)/cmyk.jpg", MIMETYPE_JPEG
        )
        assert response.code == 200
        assert_is_gif(response.body)

    @gen_test
    async def test_shouldnt_convert_gif_to_jpg_if_format_specified_with_accept_all(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(gif)/image.jpg", MIMETYPE_ALL
        )
        assert response.code == 200
        assert_is_gif(response.body)

    @gen_test
    async def test_shouldnt_convert_gif_to_jpg_if_format_specified_with_accept_jpg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(gif)/image.jpg", MIMETYPE_JPG
        )
        assert response.code == 200
        assert_is_gif(response.body)

    @gen_test
    async def test_shouldnt_convert_gif_to_jpg_if_format_specified_with_accept_jpeg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(gif)/image.jpg", MIMETYPE_JPEG
        )
        assert response.code == 200
        assert_is_gif(response.body)

    @gen_test
    async def test_should_convert_to_jpg_if_format_invalid_with_accept_all(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(asdf)/image.jpg", MIMETYPE_ALL
        )
        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_to_jpg_if_format_invalid_with_accept_jpg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(asdf)/image.jpg", MIMETYPE_JPG
        )
        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_convert_to_jpg_if_format_invalid_with_accept_jpeg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/filters:format(asdf)/image.jpg", MIMETYPE_JPEG
        )
        assert response.code == 200
        assert response.headers["Content-type"] == MIMETYPE_JPEG
        assert_is_jpeg(response.body)

    @gen_test
    async def test_should_not_convert_to_jpg_if_image_has_transparency_with_accept_jpeg(
        self,
    ):
        response = await self.get_as_jpg(
            "/unsafe/paletted-transparent.png", MIMETYPE_JPEG
        )
        assert response.code == 200
        assert response.headers["Content-type"] == "image/png"
        assert_is_png(response.body)
