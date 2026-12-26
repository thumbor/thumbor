# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO

from PIL import Image, ImageSequence
from tornado.testing import gen_test

from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer


def frames_of(buffer):
    with Image.open(BytesIO(buffer)) as image:
        return image.format, [
            frame.convert("RGB") for frame in ImageSequence.Iterator(image)
        ]


def is_gray(frame):
    red, green, blue = frame.split()
    return red.tobytes() == green.tobytes() == blue.tobytes()


class FiltersWithEngineWithoutPixelsTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.no_storage"
        cfg.ENGINE = "tests.fixtures.engine_without_pixels"

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_gif_skips_the_filter_the_engine_cannot_run(self):
        plain = await self.async_fetch("/unsafe/50x50/animated.gif")

        with self.assertLogs("thumbor", "WARNING") as logs:
            response = await self.async_fetch(
                "/unsafe/50x50/filters:blur(2)/animated.gif"
            )

        assert response.code == 200
        assert response.body == plain.body
        assert len(frames_of(response.body)[1]) == 2
        assert any("blur skipped" in line for line in logs.output)

    @gen_test
    async def test_gif_runs_the_filters_around_the_skipped_one(self):
        response = await self.async_fetch(
            "/unsafe/50x50/filters:blur(2):grayscale():blur(2)/animated.gif"
        )

        assert response.code == 200
        image_format, frames = frames_of(response.body)
        assert image_format == "GIF"
        assert [is_gray(frame) for frame in frames] == [True, True]

    @gen_test
    async def test_gif_fixture_is_not_gray(self):
        response = await self.async_fetch("/unsafe/50x50/animated.gif")

        _, frames = frames_of(response.body)
        assert [is_gray(frame) for frame in frames] == [False, False]

    @gen_test
    async def test_gif_skips_the_watermark_the_engine_cannot_draw(self):
        plain = await self.async_fetch("/unsafe/50x50/animated.gif")

        response = await self.async_fetch(
            "/unsafe/50x50/filters:watermark(image.jpg,0,0,0)/animated.gif"
        )

        assert response.code == 200
        assert response.body == plain.body

    @gen_test
    async def test_gif_is_the_same_when_the_skipped_filter_began_to_run(self):
        plain = await self.async_fetch("/unsafe/50x50/animated.gif")

        for filters in (
            "round_corner(10,255,255,255,1)",
            "fill(blue,1)",
            "frame(image.jpg)",
            "background_color(blue)",
        ):
            with self.subTest(filters=filters):
                response = await self.async_fetch(
                    f"/unsafe/50x50/filters:{filters}/animated.gif"
                )

                assert response.code == 200
                assert response.body == plain.body

    @gen_test
    async def test_other_source_fails_on_the_filter_as_before(self):
        for filters in ("blur(2)", "watermark(image.jpg,0,0,0)"):
            with self.subTest(filters=filters):
                response = await self.async_fetch(
                    f"/unsafe/50x50/filters:{filters}/image.jpg"
                )

                assert response.code == 500
