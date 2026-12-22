# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from os import makedirs
from os.path import join

import pytest
from PIL import Image
from tornado.testing import gen_test

from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer

# pylint: disable=abstract-method,attribute-defined-outside-init

COLORKEY = (200, 30, 30)
BORDER = (20, 40, 160)
# In the area of the colorkey once the border is trimmed or the image halved,
# and far enough from its edges for JPEG to keep the color
KEYED = (40, 40)


class ImageOperationsWithColorkeyTestCase(BaseImagingTestCase):
    def get_context(self):
        loader_path = join(self.root_path, "sources")
        makedirs(loader_path)
        image = Image.new("RGB", (240, 160), BORDER)
        image.paste(COLORKEY, (40, 40, 160, 120))
        image.paste((0, 160, 0), (160, 40, 200, 120))
        image.save(join(loader_path, "keyed.png"), transparency=COLORKEY)
        image.save(join(loader_path, "opaque.png"))

        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = loader_path
        cfg.STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = join(self.root_path, "storage")

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    async def fetch_jpeg(self, url):
        response = await self.async_fetch(url)
        assert response.code == 200
        assert response.headers["Content-Type"] == "image/jpeg"

        return Image.open(BytesIO(response.body)).convert("RGB")

    @gen_test
    async def test_resized_colorkey_is_the_background_of_a_jpeg(self):
        url = "/unsafe/120x80/filters:format(jpeg)/"
        keyed = await self.fetch_jpeg(url + "keyed.png")
        opaque = await self.fetch_jpeg(url + "opaque.png")

        assert opaque.getpixel(KEYED) == pytest.approx(COLORKEY, abs=4)
        assert keyed.getpixel(KEYED) == pytest.approx(
            opaque.getpixel(KEYED), abs=4
        )

    @gen_test
    async def test_trimmed_colorkey_is_the_background_of_a_jpeg(self):
        url = "/unsafe/trim/120x60/filters:format(jpeg)/"
        keyed = await self.fetch_jpeg(url + "keyed.png")
        opaque = await self.fetch_jpeg(url + "opaque.png")

        assert keyed.size == (120, 60)
        assert opaque.getpixel(KEYED) == pytest.approx(COLORKEY, abs=4)
        assert keyed.getpixel(KEYED) == pytest.approx(
            opaque.getpixel(KEYED), abs=4
        )

    @gen_test
    async def test_gray_of_the_colorkey_is_the_background_of_a_jpeg(self):
        url = "/unsafe/filters:grayscale():proportion(0.5):format(jpeg)/"
        keyed = await self.fetch_jpeg(url + "keyed.png")
        opaque = await self.fetch_jpeg(url + "opaque.png")

        assert keyed.size == (120, 80)
        assert opaque.getpixel(KEYED) != pytest.approx(COLORKEY, abs=4)
        assert keyed.getpixel(KEYED) == pytest.approx(
            opaque.getpixel(KEYED), abs=4
        )

    @gen_test
    async def test_colorkey_a_filter_changed_is_the_background_of_a_jpeg(self):
        url = "/unsafe/filters:brightness(20):proportion(0.5):format(jpeg)/"
        keyed = await self.fetch_jpeg(url + "keyed.png")
        opaque = await self.fetch_jpeg(url + "opaque.png")

        assert keyed.size == (120, 80)
        assert opaque.getpixel(KEYED) != pytest.approx(COLORKEY, abs=4)
        assert keyed.getpixel(KEYED) == pytest.approx(
            opaque.getpixel(KEYED), abs=4
        )
