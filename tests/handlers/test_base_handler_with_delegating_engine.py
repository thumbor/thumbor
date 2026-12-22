# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from os.path import join

from tornado.testing import gen_test

from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer

RED = (255, 0, 0, 255)
BLUE = (0, 0, 255, 255)
# Next to each other only when the SVG is drawn at this size, not enlarged
MIDDLE = ((399, 200), (400, 200))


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
