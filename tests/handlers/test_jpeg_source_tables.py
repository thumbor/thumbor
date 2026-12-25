# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from pathlib import Path
from shutil import copy, rmtree
from tempfile import mkdtemp

from PIL import Image, JpegImagePlugin
from PIL.JpegPresets import presets
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config

FIXTURES = Path(__file__).parent.parent / "fixtures" / "images"
SUBSAMPLING_4_4_4 = 0
SUBSAMPLING_4_2_0 = 2
OTHER_SOURCES = ("gradient.png", "alpha.png", "gray.png")


def tables_and_subsampling(buffer):
    with Image.open(BytesIO(buffer)) as image:
        assert image.format == "JPEG"
        tables = [
            list(table) for _, table in sorted(image.quantization.items())
        ]
        return tables, JpegImagePlugin.get_sampling(image)


def with_table_ids(jpeg, luma, chroma):
    """Renumbers the tables of a baseline JPEG, which Pillow writes as 0 and 1"""
    renumbered = bytearray(jpeg)
    luma_table = jpeg.index(b"\xff\xdb\x00\x43\x00") + 4
    chroma_table = jpeg.index(b"\xff\xdb\x00\x43\x01") + 4
    components = jpeg.index(b"\xff\xc0") + 10
    renumbered[luma_table] = renumbered[components + 2] = luma
    renumbered[chroma_table] = chroma
    renumbered[components + 5] = renumbered[components + 8] = chroma
    return bytes(renumbered)


def with_chroma_table_first(jpeg):
    """Swaps the tables of a baseline JPEG in the file, and keeps their ids"""
    luma_table = jpeg.index(b"\xff\xdb\x00\x43\x00")
    chroma_table = jpeg.index(b"\xff\xdb\x00\x43\x01")
    end = chroma_table + 2 + 0x43
    return (
        jpeg[:luma_table]
        + jpeg[chroma_table:end]
        + jpeg[luma_table:chroma_table]
        + jpeg[end:]
    )


def written_by_pillow(**options):
    buffer = BytesIO()
    Image.new("RGB", (16, 16)).save(buffer, "JPEG", **options)
    return tables_and_subsampling(buffer.getvalue())


class JpegSourceTablesTestCase(TestCase):
    settings = {}

    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        copy(FIXTURES / "image.jpg", self.loader_path)
        gradient = Image.linear_gradient("L")
        gradient.save(self.loader_path / "gray.png")
        gradient.convert("RGB").save(self.loader_path / "gradient.png")
        gradient.convert("RGBA").save(self.loader_path / "alpha.png")
        Image.new("RGBA", (20, 20), (255, 0, 0, 128)).save(
            self.loader_path / "translucent.png"
        )
        self.source = tables_and_subsampling(
            (FIXTURES / "image.jpg").read_bytes()
        )
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            **self.settings,
        )

    def write_source(self, name, **options):
        buffer = BytesIO()
        with Image.open(FIXTURES / "image.jpg") as image:
            image.save(buffer, "JPEG", **options)
        (self.loader_path / name).write_bytes(buffer.getvalue())
        return buffer.getvalue()

    async def answer(self, url):
        response = await self.async_fetch(f"/unsafe/{url}")
        assert response.code == 200
        return tables_and_subsampling(response.body)


class KeepQtablesTestCase(JpegSourceTablesTestCase):
    settings = {"PILLOW_JPEG_QTABLES": "keep"}

    def test_the_source_has_what_the_defaults_would_not_write(self):
        assert self.source != written_by_pillow(quality=Config().QUALITY)
        assert self.source[1] == SUBSAMPLING_4_4_4

    @gen_test
    async def test_jpeg_keeps_the_tables_and_subsampling_of_the_source(self):
        assert await self.answer("150x200/image.jpg") == self.source

    @gen_test
    async def test_quality_does_not_scale_the_tables_of_the_source(self):
        answer = await self.answer("150x200/filters:quality(10)/image.jpg")

        assert answer == self.source

    @gen_test
    async def test_jpeg_keeps_the_only_table_of_the_source(self):
        table = self.source[0][0]
        self.write_source(
            "one-table.jpg", qtables=[table], subsampling=SUBSAMPLING_4_2_0
        )

        answer = await self.answer("150x200/one-table.jpg")

        assert answer == ([table], SUBSAMPLING_4_2_0)

    @gen_test
    async def test_jpeg_keeps_the_tables_whatever_their_ids(self):
        jpeg = self.write_source("source.jpg", quality=60)
        expected = tables_and_subsampling(jpeg)

        for ids in ((0, 2), (2, 3)):
            with self.subTest(ids=ids):
                renumbered = with_table_ids(jpeg, *ids)
                with Image.open(BytesIO(renumbered)) as image:
                    assert sorted(image.quantization) == list(ids)
                (self.loader_path / "ids.jpg").write_bytes(renumbered)

                assert await self.answer("150x200/ids.jpg") == expected

    @gen_test
    async def test_jpeg_keeps_the_tables_whatever_their_order(self):
        jpeg = self.write_source("source.jpg", quality=60)
        swapped = with_chroma_table_first(jpeg)
        with Image.open(BytesIO(swapped)) as image:
            assert list(image.quantization) == [1, 0]
        (self.loader_path / "order.jpg").write_bytes(swapped)

        answer = await self.answer("150x200/order.jpg")

        assert answer == tables_and_subsampling(jpeg)

    @gen_test
    async def test_jpeg_that_a_filter_takes_out_of_rgb_keeps_them_too(self):
        for name in ("grayscale()", "watermark(translucent.png,0,0,0)"):
            with self.subTest(filter=name):
                answer = await self.answer(f"filters:{name}/image.jpg")

                assert answer == self.source

    @gen_test
    async def test_other_source_is_written_at_the_quality(self):
        for quality in (Config().QUALITY, 50):
            with self.subTest(quality=quality):
                answer = await self.answer(
                    f"filters:format(jpeg):quality({quality})/gradient.png"
                )

                assert answer == written_by_pillow(quality=quality)


class KeepSubsamplingTestCase(JpegSourceTablesTestCase):
    settings = {"PILLOW_JPEG_SUBSAMPLING": "keep"}

    @gen_test
    async def test_jpeg_keeps_the_tables_and_subsampling_of_the_source(self):
        assert await self.answer("150x200/image.jpg") == self.source

    @gen_test
    async def test_other_source_is_written_at_the_quality(self):
        answer = await self.answer("filters:format(jpeg)/gradient.png")

        assert answer == written_by_pillow(quality=Config().QUALITY)


class SubsamplingValueTestCase(JpegSourceTablesTestCase):
    settings = {"PILLOW_JPEG_SUBSAMPLING": SUBSAMPLING_4_2_0}

    @gen_test
    async def test_jpeg_keeps_the_tables_of_the_source(self):
        answer = await self.answer("150x200/image.jpg")

        assert answer == (self.source[0], SUBSAMPLING_4_2_0)


class SubsamplingValueOnOtherSourceTestCase(JpegSourceTablesTestCase):
    settings = {"PILLOW_JPEG_SUBSAMPLING": SUBSAMPLING_4_4_4}

    @gen_test
    async def test_other_source_is_written_at_the_quality(self):
        expected = written_by_pillow(
            quality=Config().QUALITY, subsampling=SUBSAMPLING_4_4_4
        )

        for source in OTHER_SOURCES:
            with self.subTest(source=source):
                answer = await self.answer(f"filters:format(jpeg)/{source}")

                assert answer == expected


class SubsamplingValueWithKeepQualityTestCase(JpegSourceTablesTestCase):
    settings = {
        "PILLOW_JPEG_SUBSAMPLING": SUBSAMPLING_4_4_4,
        "QUALITY": "keep",
    }

    @gen_test
    async def test_other_source_is_written_with_the_subsampling(self):
        answer = await self.answer("filters:format(jpeg)/gradient.png")

        assert answer == written_by_pillow(subsampling=SUBSAMPLING_4_4_4)


class QtablesValueTestCase(JpegSourceTablesTestCase):
    settings = {"PILLOW_JPEG_QTABLES": "web_high"}

    @gen_test
    async def test_tables_of_the_setting_are_written_as_they_are(self):
        expected = [
            list(table) for table in presets["web_high"]["quantization"]
        ]

        for source in ("image.jpg", *OTHER_SOURCES):
            with self.subTest(source=source):
                tables, _ = await self.answer(f"filters:format(jpeg)/{source}")

                assert tables == expected
