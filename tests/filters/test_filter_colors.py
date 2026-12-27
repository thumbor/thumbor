# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from unittest import mock

import pytest
from tornado.testing import gen_test
from tornado.web import HTTPError

from tests.base import FilterTestCase
from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.engines.pil import Engine
from thumbor.filters import BaseFilter
from thumbor.importer import Importer

REFUSED_COLORS = (
    "background_color(nocolor)",
    "background_color(12)",
    "colorize(10,10,10,nocolor)",
    "colorize(10,10,10,fff)",
    "colorize(10,10,10,ffff)",
    "colorize(10,10,10,ffffffff)",
    "fill(nocolor)",
    "fill(12)",
    "round_corner(5,256,0,0)",
    "round_corner(5,0,256,0)",
    "round_corner(5,0,0,256)",
)
ACCEPTED_COLORS = (
    "background_color(blue)",
    "background_color(00f)",
    "background_color(auto)",
    "colorize(10,10,10,0000ff)",
    "fill(blue)",
    "fill(0000ff)",
    "fill(auto)",
    "fill(blur)",
    "fill(transparent)",
    "round_corner(5,255,255,255)",
)


class FilterColorsTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.no_storage"

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    async def assert_status(self, colors, status):
        for source in ("image.jpg", "animated.gif"):
            for color in colors:
                with self.subTest(source=source, color=color):
                    response = await self.async_fetch(
                        f"/unsafe/fit-in/40x40/filters:{color}/{source}"
                    )

                    assert response.code == status

    @gen_test
    async def test_color_that_is_none_is_a_bad_request(self):
        await self.assert_status(REFUSED_COLORS, 400)

    @gen_test
    async def test_color_by_name_or_hex_digits_is_served(self):
        await self.assert_status(ACCEPTED_COLORS, 200)


class ColorImageTestCase(FilterTestCase):
    def test_engine_that_cannot_paint_is_not_a_color_error(self):
        # NotImplementedError is a RuntimeError, which some engines raise for
        # a color they do not know
        engine = Engine(self.context)

        with mock.patch.object(
            engine, "gen_image", side_effect=NotImplementedError
        ):
            with pytest.raises(NotImplementedError):
                BaseFilter.gen_color_image(engine, (4, 4), "blue")

    def test_engine_may_refuse_a_color_with_a_runtime_error(self):
        engine = Engine(self.context)
        refusal = RuntimeError("unable to parse color")

        with mock.patch.object(engine, "gen_image", side_effect=refusal):
            with pytest.raises(HTTPError) as error:
                BaseFilter.gen_color_image(engine, (4, 4), "blue")

        assert error.value.status_code == 400
        assert "unable to parse color" in str(error.value)
