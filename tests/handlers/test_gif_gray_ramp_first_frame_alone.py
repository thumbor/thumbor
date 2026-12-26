# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp

from tornado.testing import gen_test

from tests.base import TestCase
from tests.handlers.test_gif_frame_tables_and_disposal import (
    GRAY_RAMP,
    KEPT,
    KEPT_WITH_ITS_TABLE,
    LEFT,
    PLAIN,
    SHORT_GRAY_RAMP,
    TRANSPARENT,
    WITH_ITS_TABLE,
    decoded_frames,
    gif,
    gray,
    painted,
    shown,
)
from thumbor.config import Config

FRAME, CORNER = (30, 20), (5, 5)
INSIDE, OUTSIDE = (20, 15), (38, 28)
HALF_INSIDE, HALF_OUTSIDE = (10, 7), (19, 14)


def gray_ramp_first(ramp, first, later):
    # The first frame is painted with index 2, a gray in its own table and
    # green in the global one, and leaves the screen around it clear when
    # index 0 is transparent
    return gif(
        (painted(2, FRAME, ramp), CORNER, first),
        (painted(3), LEFT, later),
    )


SOURCES = {
    "gray-ramp-first.gif": gray_ramp_first(GRAY_RAMP, WITH_ITS_TABLE, PLAIN),
    "clear-gray-ramp-first.gif": gray_ramp_first(
        GRAY_RAMP, KEPT_WITH_ITS_TABLE, KEPT
    ),
    "clear-short-gray-ramp-first.gif": gray_ramp_first(
        SHORT_GRAY_RAMP, KEPT_WITH_ITS_TABLE, KEPT
    ),
}


def around(name, black=gray(0)):
    # Pillow fills the screen around the frame with index 0
    return TRANSPARENT if name.startswith("clear-") else black


class GifGrayRampFirstFrameAloneTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        for name, data in SOURCES.items():
            (self.loader_path / name).write_bytes(data)
        super().setUp()

    def get_config(self):
        return Config(
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            ALLOW_ANIMATED_GIFS=False,
        )

    async def frame_of(self, url):
        response = await self.async_fetch(url)
        assert response.code == 200
        (frame,) = decoded_frames(response.body)
        return frame

    @gen_test
    async def test_the_frame_alone_is_shown_in_its_grays(self):
        for name in SOURCES:
            with self.subTest(source=name):
                frame = await self.frame_of(f"/unsafe/{name}")
                assert shown(frame, INSIDE) == gray(2)
                assert shown(frame, OUTSIDE) == around(name)

    @gen_test
    async def test_a_filter_gets_the_grays_of_the_frame(self):
        for name in SOURCES:
            for filters, inside, black in (
                ("grayscale()", gray(2), gray(0)),
                ("blur(2)", gray(2), gray(0)),
                ("brightness(20)", gray(53), gray(51)),
                ("rotate(180)", gray(2), gray(0)),
                ("format(png)", gray(2), gray(0)),
                ("quality(100):format(webp)", gray(2), gray(0)),
            ):
                with self.subTest(source=name, filters=filters):
                    frame = await self.frame_of(
                        f"/unsafe/filters:{filters}/{name}"
                    )
                    assert shown(frame, INSIDE) == inside
                    assert shown(frame, OUTSIDE) == around(name, black)

    @gen_test
    async def test_the_frame_is_resized_in_its_grays(self):
        for name in SOURCES:
            with self.subTest(source=name):
                frame = await self.frame_of(f"/unsafe/20x15/{name}")
                assert shown(frame, HALF_INSIDE) == gray(2)
                assert shown(frame, HALF_OUTSIDE) == around(name)

    @gen_test
    async def test_the_frame_is_cropped_in_its_grays(self):
        for name in SOURCES:
            with self.subTest(source=name):
                frame = await self.frame_of(f"/unsafe/0x10:40x30/{name}")
                assert frame.size == (40, 20)
                assert shown(frame, (20, 5)) == gray(2)
                assert shown(frame, (38, 18)) == around(name)

    @gen_test
    async def test_the_frame_is_trimmed_to_its_grays(self):
        for name in SOURCES:
            with self.subTest(source=name):
                frame = await self.frame_of(f"/unsafe/trim/{name}")
                assert frame.size == FRAME
                assert shown(frame, HALF_INSIDE) == gray(2)

    @gen_test
    async def test_the_frame_is_flipped_in_its_grays(self):
        for name in SOURCES:
            for flipped in ("-0x0", "0x-0"):
                with self.subTest(source=name, size=flipped):
                    frame = await self.frame_of(f"/unsafe/{flipped}/{name}")
                    assert shown(frame, INSIDE) == gray(2)
                    assert shown(frame, OUTSIDE) == around(name)

    @gen_test
    async def test_the_frame_is_a_jpeg_in_its_grays(self):
        for name in SOURCES:
            with self.subTest(source=name):
                frame = await self.frame_of(
                    f"/unsafe/filters:quality(100):format(jpeg)/{name}"
                )
                assert shown(frame, INSIDE) == gray(2)
