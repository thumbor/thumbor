# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import json
from io import BytesIO
from pathlib import Path
from shutil import rmtree, which
from tempfile import mkdtemp
from unittest import mock

from PIL import Image
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.context import ServerParameters

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)
ACCEPTING_JPEG = ("image/jpeg", "image/jpg", "image/*", "*/*")
ACCEPTING_ANOTHER_FORMAT = (
    "image/webp",
    "image/avif",
    "image/heif",
    "image/png",
)
ONE_FRAME = ("one-frame.gif", "one-frame-with-a-clear-corner.gif")
GIF = "image/gif"


class GifsicleEngineWithAutoJpgTestCase(TestCase):
    negotiation = {"AUTO_JPG": True}
    accepted = ACCEPTING_JPEG

    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        frames = [
            Image.new("RGB", (16, 8), color) for color in (RED, GREEN, BLUE)
        ]
        frames[0].save(self.loader_path / "one-frame.gif")
        frames[0].save(self.loader_path / "opaque.png")
        frames[0].save(
            self.loader_path / "animated.gif",
            save_all=True,
            append_images=frames[1:],
            duration=100,
            loop=0,
        )
        clear_corner = Image.new("RGBA", (16, 8), RED + (255,))
        clear_corner.paste((0, 0, 0, 0), (0, 0, 4, 4))
        clear_corner.save(
            self.loader_path / "one-frame-with-a-clear-corner.gif"
        )
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            USE_GIFSICLE_ENGINE=True,
            **self.negotiation,
        )

    def get_server(self):
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.gifsicle_path = which("gifsicle")
        return server

    async def fetch_accepting(self, accept, url):
        return await self.async_fetch(url, headers={"Accept": accept})

    @gen_test
    async def test_gif_with_one_frame_is_the_gif_gifsicle_wrote(self):
        for source in ONE_FRAME:
            url = f"/unsafe/8x4/{source}"
            not_negotiated = await self.async_fetch(url)
            assert not_negotiated.code == 200
            with Image.open(BytesIO(not_negotiated.body)) as resized:
                assert (resized.format, resized.size) == ("GIF", (8, 4))
            for accept in self.accepted:
                with self.subTest(source=source, accept=accept):
                    response = await self.fetch_accepting(accept, url)
                    assert response.code == 200
                    assert response.headers["Content-Type"] == GIF
                    assert response.body == not_negotiated.body

    @gen_test
    async def test_gif_over_max_pixels_is_served_when_resized_below_it(self):
        self.context.config.MAX_PIXELS = 40
        url = "/unsafe/8x4/one-frame.gif"
        with mock.patch.object(
            Image, "MAX_IMAGE_PIXELS", Image.MAX_IMAGE_PIXELS
        ):
            not_negotiated = await self.async_fetch(url)
            assert not_negotiated.code == 200
            assert Image.MAX_IMAGE_PIXELS == 40
            for accept in self.accepted:
                with self.subTest(accept=accept):
                    response = await self.fetch_accepting(accept, url)
                    assert response.code == 200
                    assert response.body == not_negotiated.body

    @gen_test
    async def test_cover_of_an_animated_gif_is_a_gif(self):
        for accept in self.accepted:
            with self.subTest(accept=accept):
                response = await self.fetch_accepting(
                    accept, "/unsafe/filters:cover()/animated.gif"
                )
                assert response.code == 200
                assert response.headers["Content-Type"] == GIF
                with Image.open(BytesIO(response.body)) as cover:
                    assert cover.n_frames == 1
                    assert cover.convert("RGB").getpixel((0, 0)) == RED

    @gen_test
    async def test_meta_of_a_gif_counts_its_frames(self):
        for source, frames in (("one-frame.gif", 1), ("animated.gif", 3)):
            for accept in self.accepted:
                with self.subTest(source=source, accept=accept):
                    response = await self.fetch_accepting(
                        accept, f"/unsafe/meta/{source}"
                    )
                    assert response.code == 200
                    meta = json.loads(response.body)
                    assert meta["thumbor"]["source"]["frameCount"] == frames

    @gen_test
    async def test_negotiation_still_turns_a_png_into_a_jpeg(self):
        for accept in ACCEPTING_JPEG:
            with self.subTest(accept=accept):
                response = await self.fetch_accepting(
                    accept, "/unsafe/opaque.png"
                )
                assert response.code == 200
                assert response.headers["Content-Type"] == "image/jpeg"

    @gen_test
    async def test_animated_gif_keeps_its_frames(self):
        for accept in self.accepted:
            with self.subTest(accept=accept):
                response = await self.fetch_accepting(
                    accept, "/unsafe/animated.gif"
                )
                assert response.code == 200
                assert response.headers["Content-Type"] == GIF
                with Image.open(BytesIO(response.body)) as animation:
                    assert animation.n_frames == 3


class GifsicleEngineWithJpgPreferenceTestCase(
    GifsicleEngineWithAutoJpgTestCase
):
    negotiation = {"AUTO_IMAGE_FORMAT_PREFERENCE": ["jpg", "webp"]}


class GifsicleEngineWithEveryAutoFormatTestCase(
    GifsicleEngineWithAutoJpgTestCase
):
    negotiation = {
        "AUTO_WEBP": True,
        "AUTO_AVIF": True,
        "AUTO_JPG": True,
        "AUTO_HEIF": True,
        "AUTO_PNG": True,
    }
    accepted = ACCEPTING_JPEG + ACCEPTING_ANOTHER_FORMAT
