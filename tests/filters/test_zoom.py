# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from tornado.testing import gen_test

from tests.base import FilterTestCase


class ZoomFilterTestCase(FilterTestCase):
    async def run_zoom(self, params):
        fltr = self.get_filter("thumbor.filters.zoom", params)
        await fltr.run()
        return self.context.request.zoom

    @gen_test
    async def test_zoom_filter_sets_the_amount(self):
        for params, expected in [
            ("zoom(0.5)", 0.5),
            ("zoom(.25)", 0.25),
            ("zoom(1)", 1.0),
            ("zoom(0)", 0.0),
            ("zoom( 0.75 )", 0.75),
        ]:
            with self.subTest(params=params):
                assert await self.run_zoom(params) == expected

    @gen_test
    async def test_zoom_filter_caps_the_amount_at_one(self):
        for params in ("zoom(1.5)", "zoom(10)", f"zoom({'9' * 400})"):
            with self.subTest(params=params[:20]):
                assert await self.run_zoom(params) == 1.0

    @gen_test
    async def test_zoom_filter_ignores_invalid_amounts(self):
        for params in ("zoom()", "zoom(-0.5)", "zoom(abc)", "zoom(0.5,1)"):
            with self.subTest(params=params):
                assert await self.run_zoom(params) == 0.0
