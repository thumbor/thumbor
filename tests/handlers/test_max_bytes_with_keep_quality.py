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

from PIL import Image
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.engines.pil import Engine

FIXTURES = Path(__file__).parent.parent / "fixtures" / "images"
PHOTO = FIXTURES / "Giunchedi%2C_Filippo_January_2015_01.jpg"
AT_THE_DEFAULT_QUALITY = f"quality({Config().QUALITY})"
UNTOUCHED_JPEG = ("", [], "image.jpg")
WEBP = ("", ["format(webp)"], "photo.jpg")
ANSWERS = {
    "untouched JPEG": UNTOUCHED_JPEG,
    "JPEG saved at 60": ("", [], "saved-at-60.jpg"),
    "resized JPEG": ("200x300/", [], "photo.jpg"),
    "WebP": WEBP,
}
ANIMATED_WEBP = ("", ["format(webp)"], "animated.gif")
NOTHING_FITS = {
    **ANSWERS,
    "animated WebP": ANIMATED_WEBP,
    "meta": ("meta/", [], "image.jpg"),
}


class KeepQualityTestCase(TestCase):
    keep = {}

    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        copy(FIXTURES / "image.jpg", self.loader_path)
        copy(FIXTURES / "animated.gif", self.loader_path)
        copy(PHOTO, self.loader_path / "photo.jpg")
        with Image.open(PHOTO) as photo:
            photo.thumbnail((400, 400))
            photo.save(self.loader_path / "saved-at-60.jpg", quality=60)
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            **self.keep,
        )

    async def answer(self, size, filters, source):
        chain = f"filters:{':'.join(filters)}/" if filters else ""
        response = await self.async_fetch(f"/unsafe/{size}{chain}{source}")
        assert response.code == 200
        return response.body

    async def assert_shrinks_as_from_the_default_quality(
        self, size, filters, source
    ):
        kept = await self.answer(size, filters, source)
        at_default = await self.answer(
            size, filters + [AT_THE_DEFAULT_QUALITY], source
        )
        # A byte too few for both, so that both have to shrink
        limit = min(len(kept), len(at_default)) - 1
        max_bytes = f"max_bytes({limit})"
        shrunk = await self.answer(size, filters + [max_bytes], source)
        assert len(shrunk) <= limit
        assert shrunk == await self.answer(
            size, filters + [AT_THE_DEFAULT_QUALITY, max_bytes], source
        )

    async def assert_stays_as_written(self, size, filters, source):
        assert await self.answer(
            size, filters + ["max_bytes(1)"], source
        ) == await self.answer(size, filters, source)


class MaxBytesWithKeepQualityTestCase(KeepQualityTestCase):
    keep = {"QUALITY": "keep"}

    @gen_test
    async def test_max_bytes_shrinks_as_from_the_default_quality(self):
        for name, answer in ANSWERS.items():
            with self.subTest(answer=name):
                await self.assert_shrinks_as_from_the_default_quality(*answer)

    @gen_test
    async def test_max_bytes_gives_the_default_quality_when_it_fits(self):
        size, filters, source = UNTOUCHED_JPEG
        kept = await self.answer(size, filters, source)
        at_default = await self.answer(
            size, filters + [AT_THE_DEFAULT_QUALITY], source
        )
        assert len(at_default) < len(kept)
        assert (
            await self.answer(
                size, filters + [f"max_bytes({len(at_default)})"], source
            )
            == at_default
        )

    @gen_test
    async def test_max_bytes_starts_a_numeric_quality_from_itself(self):
        written = await self.answer("", ["quality(100)"], "image.jpg")
        max_bytes = f"max_bytes({len(written) - 1})"
        with mock.patch.object(
            Engine, "read", autospec=True, side_effect=Engine.read
        ) as read:
            await self.answer("", ["quality(100)", max_bytes], "image.jpg")
        qualities = [call.args[2] for call in read.call_args_list]
        assert qualities[:2] == [100, 75]

    @gen_test
    async def test_max_bytes_gives_what_keep_wrote_when_nothing_fits(self):
        for name, answer in NOTHING_FITS.items():
            with self.subTest(answer=name):
                await self.assert_stays_as_written(*answer)

    @gen_test
    async def test_max_bytes_stops_when_the_encoder_ignores_quality(self):
        size, filters, source = ANIMATED_WEBP
        with mock.patch.object(
            Engine,
            "read_multiple",
            autospec=True,
            side_effect=Engine.read_multiple,
        ) as read_multiple:
            await self.answer(size, filters + ["max_bytes(1)"], source)
        # What "keep" wrote, the answer at the default quality and a single
        # attempt below it, which comes back the same
        assert read_multiple.call_count == 3


class MaxBytesWithKeepWebPQualityTestCase(KeepQualityTestCase):
    keep = {"WEBP_QUALITY": "keep"}

    @gen_test
    async def test_max_bytes_shrinks_as_from_the_default_quality(self):
        await self.assert_shrinks_as_from_the_default_quality(*WEBP)

    @gen_test
    async def test_max_bytes_gives_what_keep_wrote_when_nothing_fits(self):
        for name, answer in (("WebP", WEBP), ("animated WebP", ANIMATED_WEBP)):
            with self.subTest(answer=name):
                await self.assert_stays_as_written(*answer)


class MaxBytesWithKeepQualityAndSourceTablesTestCase(KeepQualityTestCase):
    keep = {"QUALITY": "keep", "PILLOW_JPEG_QTABLES": "keep"}

    @gen_test
    async def test_max_bytes_gives_what_keep_wrote_when_quality_is_ignored(
        self,
    ):
        # The source's tables replace the quality of an RGB image only, and
        # the grayscale one becomes RGB when "keep" writes it
        for name, filters in (("RGB", []), ("grayscale", ["grayscale()"])):
            with self.subTest(image=name):
                await self.assert_stays_as_written("", filters, "image.jpg")
