# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp
from zlib import crc32

from PIL import Image
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config

BLACK, WHITE = 0, 1
PAST_THE_DEPTH = 255
ONE_BIT_GRAY = bytes([1, 0])


def chunks(data):
    position = 8
    while position < len(data):
        size = int.from_bytes(data[position : position + 4], "big")
        kind = data[position + 4 : position + 8]
        yield position, kind, data[position + 8 : position + 8 + size]
        position += size + 12


def chunk(data, kind):
    return next(body for _, name, body in chunks(data) if name == kind)


def one_bit_png(colorkey):
    # The sample of the colorkey as a PNG holds it, written here because
    # the Pillow versions do not agree on how to write one
    image = Image.new("1", (8, 4), 0)
    image.paste(255, (4, 0, 8, 4))
    buffer = BytesIO()
    image.save(buffer, "PNG")
    data = buffer.getvalue()
    first_data = next(at for at, kind, _ in chunks(data) if kind == b"IDAT")
    body = b"tRNS" + colorkey.to_bytes(2, "big")
    return (
        data[:first_data]
        + (2).to_bytes(4, "big")
        + body
        + crc32(body).to_bytes(4, "big")
        + data[first_data:]
    )


class PngOneBitColorkeyTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        (self.loader_path / "white.png").write_bytes(one_bit_png(WHITE))
        (self.loader_path / "black.png").write_bytes(one_bit_png(BLACK))
        (self.loader_path / "past_the_depth.png").write_bytes(
            one_bit_png(PAST_THE_DEPTH)
        )
        Image.new("L", (8, 4), 255).save(
            self.loader_path / "gray.png", transparency=255
        )
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    async def one_bit_answer(self, url):
        response = await self.async_fetch(url)
        assert response.code == 200
        assert response.headers["Content-Type"] == "image/png"
        assert chunk(response.body, b"IHDR")[8:10] == ONE_BIT_GRAY
        return response.body

    @gen_test
    async def test_colorkey_is_written_in_the_depth_of_the_image(self):
        for name, colorkey in (("white.png", WHITE), ("black.png", BLACK)):
            source = (self.loader_path / name).read_bytes()
            assert chunk(source, b"tRNS") == bytes([0, colorkey])

            for transform in ("", "-0x0/", "0x0:8x2/"):
                with self.subTest(source=name, transform=transform):
                    answer = await self.one_bit_answer(
                        f"/unsafe/{transform}{name}"
                    )

                    assert chunk(answer, b"tRNS") == bytes([0, colorkey])

    @gen_test
    async def test_sample_past_the_depth_is_written_as_the_white_it_reads_as(
        self,
    ):
        answer = await self.one_bit_answer("/unsafe/past_the_depth.png")

        assert chunk(answer, b"tRNS") == bytes([0, WHITE])

    @gen_test
    async def test_white_colorkey_of_a_deeper_image_stays_255(self):
        response = await self.async_fetch("/unsafe/gray.png")

        assert response.code == 200
        assert chunk(response.body, b"IHDR")[8:10] == bytes([8, 0])
        assert chunk(response.body, b"tRNS") == bytes([0, 255])

    @gen_test
    async def test_white_colorkey_is_still_the_clear_color_of_a_gif(self):
        response = await self.async_fetch(
            "/unsafe/filters:format(gif)/white.png"
        )

        assert response.code == 200
        with Image.open(BytesIO(response.body)) as image:
            alphas = image.convert("RGBA").getchannel("A")
        assert alphas.crop((0, 0, 4, 4)).getextrema() == (255, 255)
        assert alphas.crop((4, 0, 8, 4)).getextrema() == (0, 0)
