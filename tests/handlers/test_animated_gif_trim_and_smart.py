# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import json
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp

from PIL import Image, ImageSequence
from tornado.testing import gen_test

from tests.base import TestCase
from tests.fixtures.images import get_abs_path
from thumbor.config import Config

FLAT, MARGIN = (200, 200, 200), (20, 60, 160)
INKS = ((0, 0, 0), (255, 255, 255))
PATCH, SQUARE = 48, 8
RAMP = 200
HOLE = RAMP + 1
# Each frame has its patch, and its margins, somewhere else
PATCHES = ((40, 66), (96, 66), (160, 66))
MARGINS = ((60, 20, 20, 40), (40, 30, 40, 30), (20, 40, 60, 20))
FACE = get_abs_path("Giunchedi%2C_Filippo_January_2015_01.jpg")


def textured(size, corner):
    # A detector finds the corners of a checkerboard and nothing in the rest
    image = Image.new("RGB", size, FLAT)
    for row in range(PATCH):
        for column in range(PATCH):
            ink = INKS[(column // SQUARE + row // SQUARE) % 2]
            image.putpixel((corner[0] + column, corner[1] + row), ink)

    return image


def with_margins(image, left, top, right, bottom):
    width, height = image.size
    size = (left + width + right, top + height + bottom)
    framed = Image.new("RGB", size, MARGIN)
    framed.paste(image, (left, top))

    return framed


def gif(frames):
    buffer = BytesIO()
    first, *rest = [frame.quantize(64) for frame in frames]
    first.save(buffer, "GIF", save_all=bool(rest), append_images=rest)

    return buffer.getvalue()


def ramp(channel):
    # A frame with a palette of its own and a hole that shows the page
    image = Image.new("P", (120, 90))
    palette = list(MARGIN)
    for level in range(RAMP):
        color = [10, 10, 10]
        color[channel] = 40 + level
        palette += color
    image.putpalette(palette + list(MARGIN))
    image.putdata(
        [
            1 + (column * 7 + row * 13) % RAMP
            for row in range(90)
            for column in range(120)
        ]
    )
    image.paste(HOLE, (30, 20, 70, 60))
    image.info["transparency"] = HOLE

    return image


def with_palette_margins(image, left, top, right, bottom):
    width, height = image.size
    framed = Image.new("P", (left + width + right, top + height + bottom))
    framed.putpalette(image.getpalette())
    framed.paste(image, (left, top))

    return framed


RAMPS = [ramp(channel) for channel in range(3)]


@lru_cache
def sources():
    first, *rest = [
        with_palette_margins(image, 60, 20, 20, 40) for image in RAMPS
    ]
    ramps = BytesIO()
    first.save(
        ramps, "GIF", save_all=True, append_images=rest, transparency=HOLE
    )
    gray = BytesIO()
    margins = Image.new("L", (40, 30), 200)
    margins.paste(50, (10, 10, 30, 20))
    margins.save(gray, "PNG")
    files = {"ramps.gif": ramps.getvalue(), "gray.png": gray.getvalue()}

    with Image.open(FACE) as face:
        face = face.convert("RGB")
    animations = {
        "smart": [textured((240, 180), corner) for corner in PATCHES],
        "trim": [
            with_margins(textured((160, 120), (16, 36)), *margins)
            for margins in MARGINS
        ],
        "face": [face, Image.new("RGB", face.size, FLAT)],
    }
    for name, frames in animations.items():
        files[f"{name}.gif"] = gif(frames)
        files[f"{name}-first.gif"] = gif(frames[:1])

    return files


def shown(frame):
    frame = frame.convert("RGBA")
    page = Image.new("RGBA", frame.size, "white")

    return Image.alpha_composite(page, frame).tobytes()


def decoded(body):
    with Image.open(BytesIO(body)) as image:
        return image.size, [
            shown(frame) for frame in ImageSequence.Iterator(image)
        ]


class AnimatedGifTestCase(TestCase):
    limit = 0
    detector = "thumbor.detectors.feature_detector"

    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        for name, data in sources().items():
            (self.loader_path / name).write_bytes(data)
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            DETECTORS=[self.detector],
            MAX_WIDTH=self.limit,
            MAX_HEIGHT=self.limit,
        )

    async def picture(self, url):
        response = await self.async_fetch(f"/unsafe/{url}")
        assert response.code == 200, url

        return decoded(response.body)

    async def measures(self, url):
        response = await self.async_fetch(f"/unsafe/meta/{url}")
        assert response.code == 200, url
        answer = json.loads(response.body)["thumbor"]

        return answer["operations"], answer["focal_points"]

    async def is_processed_as_its_first_frame(self, operations, name):
        size, frames = await self.picture(f"{operations}/{name}.gif")
        first_frame = await self.picture(f"{operations}/{name}-first.gif")

        assert len(frames) == 3
        assert (size, frames[:1]) == first_frame
        assert await self.measures(
            f"{operations}/{name}.gif"
        ) == await self.measures(f"{operations}/{name}-first.gif")


class AnimatedGifOverTheSizeLimitsTestCase(AnimatedGifTestCase):
    limit = 60

    @gen_test
    async def test_smart_crop_is_the_one_of_the_first_frame(self):
        centered = await self.picture("20x40/smart-first.gif")
        assert centered != await self.picture("20x40/smart/smart-first.gif")

        for operations in ("20x40/smart", "40x20/smart", "fit-in/40x40/smart"):
            with self.subTest(operations=operations):
                await self.is_processed_as_its_first_frame(operations, "smart")

    @gen_test
    async def test_trim_is_the_one_of_the_first_frame(self):
        size, _ = await self.picture("trim-first.gif")
        trimmed, _ = await self.picture("trim/trim-first.gif")
        assert trimmed[0] < size[0]
        assert trimmed[1] < size[1]

        for operations in (
            "trim",
            "trim:bottom-right/30x30",
            "trim/20x40/smart",
        ):
            with self.subTest(operations=operations):
                await self.is_processed_as_its_first_frame(operations, "trim")


class AnimatedGifWithoutSizeLimitsTestCase(AnimatedGifTestCase):
    @gen_test
    async def test_trim_leaves_the_colors_of_the_frame_it_measures(self):
        size, frames = await self.picture("trim/ramps.gif")

        assert size == (120, 90)
        assert len(frames) == 3
        assert frames[0] == shown(RAMPS[0])

    @gen_test
    async def test_trim_of_an_image_still_answers_it_in_rgb(self):
        response = await self.async_fetch("/unsafe/trim/gray.png")

        with Image.open(BytesIO(response.body)) as image:
            assert (image.mode, image.size) == ("RGB", (20, 10))

    @gen_test
    async def test_smart_crop_after_a_trim_is_the_one_of_the_first_frame(self):
        centered = await self.picture("trim/30x45/trim-first.gif")
        smart = await self.picture("trim/30x45/smart/trim-first.gif")
        assert centered != smart

        await self.is_processed_as_its_first_frame("trim/30x45/smart", "trim")


class AnimatedGifWithAFaceTestCase(AnimatedGifTestCase):
    limit = 300
    detector = "thumbor.detectors.face_detector"

    @gen_test
    async def test_smart_crop_finds_the_face_of_the_first_frame(self):
        found = await self.measures("150x50/smart/face-first.gif")
        assert found[1][0]["origin"] == "Face Detection"
        assert found[0] != (await self.measures("150x50/face-first.gif"))[0]

        assert await self.measures("150x50/smart/face.gif") == found
