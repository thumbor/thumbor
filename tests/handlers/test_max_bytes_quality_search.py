# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from pathlib import Path
from shutil import copy, rmtree
from tempfile import mkdtemp
from unittest import mock

import pytest
from tornado.testing import gen_test

from tests.base import TestCase, skip_unless_avif, skip_unless_heif
from thumbor.config import Config
from thumbor.engines import BaseEngine
from thumbor.engines.pil import Engine
from thumbor.handlers import BaseHandler

FIXTURES = Path(__file__).parent.parent / "fixtures" / "images"
PHOTO = FIXTURES / "Giunchedi%2C_Filippo_January_2015_01.jpg"


class SizedByQuality:
    def __init__(self):
        self.qualities = []

    def read(self, _extension, quality):
        self.qualities.append(quality)
        return written_at(quality)


def written_at(quality):
    return b"\0" * quality * 100


@pytest.mark.parametrize(
    "initial_quality,max_bytes,qualities,answered",
    [
        pytest.param(
            80, 4900, [60, 45, 49, 53], 49, id="below-the-first-too-big"
        ),
        pytest.param(
            30, 2900, [22, 24, 26, 28], 28, id="landing-on-the-initial"
        ),
        pytest.param(
            80, 7950, [60, 66, 72, 79], 79, id="stepping-past-the-initial"
        ),
        pytest.param(
            40, 2900, [30, 22, 24, 26, 28], 28, id="landing-on-a-too-big"
        ),
        pytest.param(
            80, 5900, [60, 45, 49, 53, 58], 58, id="stepping-past-a-too-big"
        ),
    ],
)
def test_max_bytes_gives_the_highest_quality_tried_that_fits(
    initial_quality, max_bytes, qualities, answered
):
    engine = SizedByQuality()
    results = BaseHandler.reload_to_fit_in_kb(
        engine,
        written_at(initial_quality),
        ".jpg",
        initial_quality,
        max_bytes,
    )
    assert engine.qualities == qualities
    assert results == written_at(answered)


class MaxBytesQualitySearchTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        copy(PHOTO, self.loader_path / "photo.jpg")
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    async def answer(self, *filters):
        response = await self.async_fetch(
            f"/unsafe/300x200/filters:{':'.join(filters)}/photo.jpg"
        )
        assert response.code == 200
        return response.body

    @gen_test
    async def test_max_bytes_climbs_back_below_the_initial_quality(self):
        written = await self.answer("quality(80)")
        max_bytes = f"max_bytes({len(written) - 1})"
        with mock.patch.object(
            Engine, "read", autospec=True, side_effect=Engine.read
        ) as read:
            shrunk = await self.answer("quality(80)", max_bytes)
        qualities = [call.args[2] for call in read.call_args_list]
        assert qualities == [80, 60, 66, 72, 79]
        assert shrunk == await self.answer("quality(79)")


class QualitySettingsAbove100TestCase(TestCase):
    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(FIXTURES),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            QUALITY=150,
            WEBP_QUALITY=150,
            AVIF_QUALITY=150,
            HEIF_QUALITY=150,
        )

    async def answer(self, *filters):
        response = await self.async_fetch(
            f"/unsafe/300x200/filters:{':'.join(filters)}/image.jpg"
        )
        assert response.code == 200
        return response.body

    @gen_test
    async def test_max_bytes_shrinks_the_answer(self):
        written = await self.answer("format(jpeg)")
        max_bytes = f"max_bytes({len(written) // 2})"

        shrunk = await self.answer("format(jpeg)", max_bytes)

        assert len(shrunk) <= len(written) // 2
        assert shrunk == await self.answer("quality(100)", max_bytes)

    @gen_test
    async def test_jpeg_is_written_as_quality_100(self):
        with mock.patch.object(
            Engine, "read", autospec=True, side_effect=Engine.read
        ) as read:
            await self.answer("format(jpeg)")

        assert [call.args[2] for call in read.call_args_list] == [100]

    @gen_test
    async def test_webp_is_written_as_quality_100(self):
        written = await self.answer("format(webp)")

        assert written == await self.answer("quality(100)", "format(webp)")

    @skip_unless_avif
    @gen_test
    async def test_avif_is_written_as_quality_100(self):
        written = await self.answer("format(avif)")

        assert written == await self.answer("quality(100)", "format(avif)")

    @skip_unless_heif
    @gen_test
    async def test_heic_is_written_as_quality_100(self):
        written = await self.answer("format(heic)")

        assert written == await self.answer("quality(100)", "format(heic)")

    @gen_test
    async def test_frame_filter_can_read_its_webp_image(self):
        response = await self.async_fetch(
            "/unsafe/300x200/filters:frame(image.webp)/image.jpg"
        )

        assert response.code == 200

    def test_engine_read_with_no_quality_writes_quality_100(self):
        engine = Engine(self.context)
        engine.load((FIXTURES / "image.webp").read_bytes(), None)

        assert engine.read() == engine.read(quality=100)


@pytest.mark.parametrize(
    "quality,capped",
    [
        pytest.param(150, 100, id="above-100"),
        pytest.param(100, 100, id="100"),
        pytest.param(80, 80, id="below-100"),
        pytest.param(150.5, 150.5, id="not-a-whole-number"),
        pytest.param("keep", "keep", id="keep"),
        pytest.param("150", "150", id="text"),
        pytest.param(None, None, id="none"),
    ],
)
def test_only_a_whole_number_above_100_is_capped(quality, capped):
    assert BaseEngine.capped_quality(quality) == capped
