# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import json
from io import BytesIO
from os.path import join
from shutil import which
from tempfile import TemporaryDirectory
from unittest import skipUnless

from PIL import Image
from tornado.testing import gen_test

from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer

ORIENTED = "Giunchedi%2C_Filippo_January_2015_01-cmyk-orientation-exif.jpg"


class MetaTestCase(BaseImagingTestCase):
    use_gifsicle_engine = False

    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.no_storage"
        cfg.RESPECT_ORIENTATION = True
        cfg.USE_GIFSICLE_ENGINE = self.use_gifsicle_engine

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        server.gifsicle_path = which("gifsicle")
        return Context(server, cfg, importer)

    async def meta(self, url):
        response = await self.async_fetch(f"/unsafe/meta/{url}")
        assert response.code == 200, url

        return json.loads(response.body)["thumbor"]

    async def sizes(self, url):
        meta = await self.meta(url)

        return [
            (meta[image]["width"], meta[image]["height"])
            for image in ("source", "target")
        ]

    async def served_size(self, url):
        response = await self.async_fetch(f"/unsafe/{url}")
        assert response.code == 200, url

        with Image.open(BytesIO(response.body)) as image:
            return image.size


class MetaSizesTestCase(MetaTestCase):
    @gen_test
    async def test_source_is_the_size_before_the_operations(self):
        for operations in (
            "",
            "30x30/",
            "0x100/",
            "fit-in/100x100/",
            "10x10:110x210/",
            "10x10:110x210/50x50/",
            "trim/30x30/",
            "fit-in/100x100/filters:fill(red)/",
            "filters:rotate(90)/",
        ):
            with self.subTest(operations=operations):
                source, _ = await self.sizes(f"{operations}image.jpg")

                assert source == (300, 400)

    @gen_test
    async def test_source_is_the_size_of_the_oriented_image(self):
        for operations in ("", "100x50/"):
            with self.subTest(operations=operations):
                source, _ = await self.sizes(f"{operations}{ORIENTED}")

                assert source == (533, 800)

    @gen_test
    async def test_target_is_the_size_of_the_image_served(self):
        for operations in (
            "",
            "30x30",
            "10x10:110x210",
            "fit-in/100x100",
            "fit-in/100x100/filters:fill(red)",
            "fit-in/100x100/filters:rotate(90)",
            "30x30/filters:frame(watermark.png)",
            "30x30/filters:proportion(0.5)",
            "fit-in/600x600/filters:upscale()",
        ):
            for source in ("image.jpg", ORIENTED):
                with self.subTest(operations=operations, source=source):
                    url = f"{operations}/{source}".lstrip("/")
                    _, target = await self.sizes(url)

                    assert target == await self.served_size(url)


@skipUnless(which("gifsicle"), "gifsicle is not installed")
class MetaSizesWithGifsicleTestCase(MetaTestCase):
    use_gifsicle_engine = True

    @gen_test
    async def test_sizes_of_a_gif(self):
        size = await self.served_size("animated.gif")

        for operations in ("", "30x30", "10x10:40x30", "10x10:40x30/15x10"):
            with self.subTest(operations=operations):
                url = f"{operations}/animated.gif".lstrip("/")
                source, target = await self.sizes(url)

                assert source == size
                assert target == await self.served_size(url)


@skipUnless(which("gifsicle"), "gifsicle is not installed")
class MetaSizesWithGifsicleAndLimitsTestCase(MetaTestCase):
    use_gifsicle_engine = True

    def get_context(self):
        root = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(root.cleanup)
        frames = [Image.new("RGB", (160, 100), c) for c in ("red", "blue")]
        frames[0].save(
            join(root.name, "wide.gif"),
            save_all=True,
            append_images=frames[1:],
        )

        context = super().get_context()
        context.config.FILE_LOADER_ROOT_PATH = root.name
        context.config.MAX_WIDTH = 100
        context.config.MAX_HEIGHT = 90

        return context

    @gen_test
    async def test_target_of_a_gif_over_the_limits(self):
        assert await self.served_size("wide.gif") == (100, 62)

        for operations in (
            "",
            "30x30",
            "0x20",
            "fit-in/300x300",
            # Cropped to the proportion of 100x62, which is the size the
            # limits had already asked gifsicle for
            "120x0",
        ):
            with self.subTest(operations=operations):
                url = f"{operations}/wide.gif".lstrip("/")
                _, target = await self.sizes(url)

                assert target == await self.served_size(url)

    @gen_test
    async def test_source_of_a_gif_over_the_limits_is_the_one_cropped(self):
        meta = await self.meta("30x30/wide.gif")
        source = meta["source"]
        crop = meta["operations"][0]

        assert source["width"] == 160
        assert source["height"] == 100
        assert crop["type"] == "crop"
        assert crop["right"] == 130
        assert crop["bottom"] == 100
