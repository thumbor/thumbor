# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

from pathlib import Path

from tornado.testing import gen_test

from tests.base import FilterTestCase, TestCase
from thumbor.config import Config

FIXTURES = Path(__file__).parent.parent / "fixtures" / "images"


class QualityFilterTestCase(FilterTestCase):
    @gen_test
    async def test_quality_filter(self):
        image = await self.get_filtered(
            "source.jpg", "thumbor.filters.quality", "quality(10)"
        )
        expected = self.get_fixture("quality-10%.jpg")

        assert self.context.request.quality == 10
        ssim = self.get_ssim(image, expected)
        assert ssim > 0.99

    @gen_test
    async def test_quality_above_100_counts_as_100(self):
        await self.get_filtered(
            "source.jpg", "thumbor.filters.quality", "quality(200)"
        )

        assert self.context.request.quality == 100


class QualityAbove100TestCase(TestCase):
    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(FIXTURES),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    async def answer(self, *filters):
        response = await self.async_fetch(
            f"/unsafe/300x200/filters:{':'.join(filters)}/image.jpg"
        )
        assert response.code == 200
        return response.body

    @gen_test
    async def test_max_bytes_shrinks_the_answer(self):
        written = await self.answer("quality(200)")
        max_bytes = f"max_bytes({len(written) // 2})"

        shrunk = await self.answer("quality(200)", max_bytes)

        assert len(shrunk) <= len(written) // 2
        assert shrunk == await self.answer("quality(100)", max_bytes)

    @gen_test
    async def test_webp_is_written_as_quality_100(self):
        written = await self.answer("quality(200)", "format(webp)")

        assert written == await self.answer("quality(100)", "format(webp)")
