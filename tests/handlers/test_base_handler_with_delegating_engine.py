# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from os.path import join

from PIL import Image, ImageSequence
from tornado.testing import gen_test

from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer

RED = (255, 0, 0, 255)
BLUE = (0, 0, 255, 255)
# Next to each other only when the SVG is drawn at this size, not enlarged
MIDDLE = ((399, 200), (400, 200))
DARK_BLUE = (0, 0, 153)
DARK_RED = (153, 0, 0)


def main_color_of_each_frame(buffer):
    with Image.open(BytesIO(buffer)) as image:
        return [
            max(frame.convert("RGB").getcolors(frame.width * frame.height))[1]
            for frame in ImageSequence.Iterator(image)
        ]


class ImageOperationsWithDelegatingEngineTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path
        cfg.ENGINE = "tests.fixtures.delegating_engine"

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_svg_is_drawn_at_the_size_of_the_request(self):
        size, pixels = await self.fetch_png_pixels(
            "/unsafe/800x400/red-blue-200x100.svg", *MIDDLE
        )

        assert size == (800, 400)
        assert pixels == [RED, BLUE]

    @gen_test
    async def test_stored_svg_is_drawn_at_the_size_of_the_request(self):
        with open(join(self.loader_path, "red-blue-200x100.svg"), "rb") as svg:
            await self.context.modules.storage.put("stored.svg", svg.read())

        size, pixels = await self.fetch_png_pixels(
            "/unsafe/800x400/stored.svg", *MIDDLE
        )

        assert size == (800, 400)
        assert pixels == [RED, BLUE]

    @gen_test
    async def test_filter_reaches_each_frame_of_an_animated_gif(self):
        response = await self.async_fetch(
            "/unsafe/filters:brightness(-40)/animated.gif"
        )

        assert response.code == 200
        assert main_color_of_each_frame(response.body) == [
            DARK_BLUE,
            DARK_RED,
        ]

    @gen_test
    async def test_filter_reaches_each_resized_frame_of_an_animated_gif(self):
        response = await self.async_fetch(
            "/unsafe/50x50/filters:brightness(-40)/animated.gif"
        )

        assert response.code == 200
        assert main_color_of_each_frame(response.body) == [
            DARK_BLUE,
            DARK_RED,
        ]

    @gen_test
    async def test_jpeg_format_keeps_an_animated_gif_animated(self):
        for image_format in ("jpeg", "jpg"):
            with self.subTest(image_format=image_format):
                response = await self.async_fetch(
                    f"/unsafe/filters:format({image_format})/animated.gif"
                )

                assert response.code == 200
                assert response.headers["Content-Type"] == "image/gif"
                assert len(main_color_of_each_frame(response.body)) == 2
