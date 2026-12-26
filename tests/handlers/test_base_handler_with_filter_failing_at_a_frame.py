# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from tornado.testing import gen_test

from tests.handlers.test_base_handler import BaseImagingTestCase
from tests.handlers.test_base_handler_with_engine_without_pixels import (
    frames_of,
    is_gray,
)
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer


class FilterFailingAtAFrameTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.no_storage"
        cfg.FILTERS = [
            *cfg.FILTERS,
            "tests.fixtures.filter_failing_after_first_frame",
        ]

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_gif_is_not_answered_with_some_frames_filtered(self):
        with self.assertLogs("thumbor", "ERROR") as logs:
            response = await self.async_fetch(
                "/unsafe/50x50/filters:gray_first_frame_only()/animated.gif"
            )

        assert response.code == 500
        assert any(
            "gray_first_frame_only changed the first frames" in line
            for line in logs.output
        )

    @gen_test
    async def test_gif_of_one_frame_gets_the_filter(self):
        response = await self.async_fetch(
            "/unsafe/50x50/filters:gray_first_frame_only()/"
            "animated-one-frame.gif"
        )

        assert response.code == 200
        _, frames = frames_of(response.body)
        assert [is_gray(frame) for frame in frames] == [True]

    @gen_test
    async def test_gif_fixtures_are_not_gray(self):
        for name in ("animated.gif", "animated-one-frame.gif"):
            with self.subTest(name=name):
                response = await self.async_fetch(f"/unsafe/50x50/{name}")

                _, frames = frames_of(response.body)
                assert not any(is_gray(frame) for frame in frames)
