# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import zlib
from io import BytesIO
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp

from PIL import GifImagePlugin, Image, ImageSequence
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.engines.pil import Engine, _gif_palette_frames

SCREEN, HALF_SCREEN = (40, 30), (20, 30)
BLOCK = (10, 10)
BLACK, DARK_GRAY = (0, 0, 0), (2, 2, 2)
YELLOW, RED, GREEN, BLUE = (255, 255, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255)
TRANSPARENT = None
# Without black, which is what an index past the table is shown as
COLOR_TABLE = bytes(YELLOW + RED + GREEN + BLUE)
# Pillow reads a table that gives every index its own level as no table
GRAY_RAMP = bytes(level for level in range(4) for _ in range(3))
NEXT_INDEX, SOME_INDEX, LAST_INDEX = 4, 6, 255
WHOLE_SCREEN, LEFT, RIGHT = (0, 0), (0, 0), (20, 0)
INSIDE_LEFT, INSIDE_RIGHT, ELSEWHERE = (5, 5), (25, 5), (35, 25)
PLAIN = {"duration": 100}
AS_IT_IS, AS_PNG = "", "filters:format(png)/"


def painted(index, size=BLOCK, block=None, table=COLOR_TABLE):
    image = Image.new("P", size, index)
    image.putpalette(table)
    if block is not None:
        image.paste(block, (*LEFT, *BLOCK))
    return image


def distinct_colors(step):
    return bytes(
        value
        for index in range(256)
        for value in (index * step % 256, (index * step * 7 + 13) % 256, index)
    )


def every_index(size, step):
    image = Image.new("P", size)
    image.putpalette(distinct_colors(step))
    image.putdata([index % 256 for index in range(size[0] * size[1])])
    return image


def gif(*frames, table=COLOR_TABLE):
    # save() leaves no index without a color, so the blocks are put
    # together here
    header, _ = GifImagePlugin.getheader(painted(0, SCREEN, table=table))
    blocks = [b"GIF89a" + header[0][6:], *header[1:]]
    for image, offset, options in frames:
        blocks += GifImagePlugin.getdata(image, offset, **options)
    return b"".join(blocks) + b";"


def chunk(kind, data):
    checksum = zlib.crc32(kind + data)
    return (
        len(data).to_bytes(4, "big")
        + kind
        + data
        + checksum.to_bytes(4, "big")
    )


def png(image, table=COLOR_TABLE):
    # save() leaves no index without a color here either
    width, height = image.size
    pixels = image.tobytes()
    rows = b"".join(
        b"\0" + pixels[top * width : (top + 1) * width]
        for top in range(height)
    )
    header = width.to_bytes(4, "big") + height.to_bytes(4, "big")
    return b"".join(
        (
            b"\x89PNG\r\n\x1a\n",
            chunk(b"IHDR", header + bytes((8, 3, 0, 0, 0))),
            chunk(b"PLTE", table),
            chunk(b"IDAT", zlib.compress(rows)),
            chunk(b"IEND", b""),
        )
    )


SOURCES = {
    "later-frame.gif": gif(
        (painted(1, SCREEN), WHOLE_SCREEN, PLAIN),
        (painted(NEXT_INDEX), LEFT, PLAIN),
        (painted(3), RIGHT, PLAIN),
    ),
    "first-frame.gif": gif(
        (painted(1, SCREEN, block=SOME_INDEX), WHOLE_SCREEN, PLAIN),
        (painted(2), RIGHT, PLAIN),
        (painted(3), LEFT, PLAIN),
    ),
    "still.gif": gif(
        (painted(1, SCREEN, block=LAST_INDEX), WHOLE_SCREEN, PLAIN),
    ),
    "transparent-index.gif": gif(
        (
            painted(1, SCREEN, block=SOME_INDEX),
            WHOLE_SCREEN,
            {"duration": 100, "transparency": SOME_INDEX},
        ),
    ),
}
HIGHEST_INDEXES = {
    "later-frame.gif": NEXT_INDEX,
    "first-frame.gif": SOME_INDEX,
    "still.gif": LAST_INDEX,
    "transparent-index.gif": SOME_INDEX,
}
# What Chromium and Pillow show at INSIDE_LEFT, INSIDE_RIGHT and ELSEWHERE
SHOWN = {
    "later-frame.gif": [
        (RED, RED, RED),
        (BLACK, RED, RED),
        (BLACK, BLUE, RED),
    ],
    "first-frame.gif": [
        (BLACK, RED, RED),
        (BLACK, GREEN, RED),
        (BLUE, GREEN, RED),
    ],
    "still.gif": [(BLACK, RED, RED)],
    "transparent-index.gif": [(TRANSPARENT, RED, RED)],
}
GRAY_SOURCE = gif(
    (painted(2, SCREEN, table=GRAY_RAMP), WHOLE_SCREEN, PLAIN),
    table=GRAY_RAMP,
)
STRAY_PNG = png(painted(1, SCREEN, block=SOME_INDEX))
# The second frame brings its own colors, so what the screen then shows
# takes a whole palette
COLORFUL_SOURCE = gif(
    (
        every_index(SCREEN, step=1),
        WHOLE_SCREEN,
        {"duration": 100, "transparency": 0},
    ),
    (
        every_index(HALF_SCREEN, step=3),
        RIGHT,
        {"duration": 100, "include_color_table": True},
    ),
    table=distinct_colors(step=1),
)
# No frame uses an index its color table lacks
COMPLETE_SOURCE = gif(
    (painted(1, SCREEN), WHOLE_SCREEN, PLAIN),
    (
        every_index(HALF_SCREEN, step=3),
        RIGHT,
        {"duration": 100, "include_color_table": True},
    ),
)


def highest_index(data):
    with Image.open(BytesIO(data)) as image:
        return max(
            frame.getextrema()[1] for frame in ImageSequence.Iterator(image)
        )


def lacks_a_color(data):
    with Image.open(BytesIO(data)) as image:
        return any(
            frame.mode == "P"
            and frame.getextrema()[1] >= len(frame.getpalette()) // 3
            for frame in ImageSequence.Iterator(image)
        )


def transparent_pixels(data):
    with Image.open(BytesIO(data)) as image:
        return [
            frame.convert("RGBA").getchannel("A").tobytes()
            for frame in ImageSequence.Iterator(image)
        ]


def shown(data):
    frames = []
    with Image.open(BytesIO(data)) as image:
        for frame in ImageSequence.Iterator(image):
            pixels = [
                frame.convert("RGBA").getpixel(point)
                for point in (INSIDE_LEFT, INSIDE_RIGHT, ELSEWHERE)
            ]
            frames.append(
                tuple(
                    pixel[:3] if pixel[3] else TRANSPARENT for pixel in pixels
                )
            )
    return frames


class GifIndexPastTheColorTableTestCase(TestCase):
    allow_animated_gifs = True

    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        for name, data in SOURCES.items():
            (self.loader_path / name).write_bytes(data)
        (self.loader_path / "gray.gif").write_bytes(GRAY_SOURCE)
        (self.loader_path / "colorful.gif").write_bytes(COLORFUL_SOURCE)
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            ALLOW_ANIMATED_GIFS=self.allow_animated_gifs,
        )

    def held_frames(self, data):
        engine = Engine(self.context)
        engine.load(data, ".gif")
        engines = engine.frame_engines() if engine.is_multiple() else [engine]
        return [frame.image for frame in engines]

    def test_the_sources_use_an_index_their_color_table_lacks(self):
        for name, data in SOURCES.items():
            with self.subTest(source=name):
                with _gif_palette_frames(data):
                    assert highest_index(data) == HIGHEST_INDEXES[name]
                    assert lacks_a_color(data)
                assert shown(data) == SHOWN[name]

    def test_the_gray_source_is_read_with_no_palette(self):
        with Image.open(BytesIO(GRAY_SOURCE)) as image:
            assert image.mode == "L"

    @gen_test
    async def test_every_frame_stays_as_the_source_shows_it(self):
        for name, frames in SHOWN.items():
            if not self.allow_animated_gifs:
                frames = frames[:1]
            for operation in (AS_IT_IS, AS_PNG):
                with self.subTest(source=name, operation=operation):
                    response = await self.async_fetch(
                        f"/unsafe/{operation}{name}"
                    )
                    assert response.code == 200
                    assert shown(response.body) == frames
                    assert not lacks_a_color(response.body)

    def test_every_frame_gets_the_entries_the_highest_index_takes(self):
        for name, data in SOURCES.items():
            with self.subTest(source=name):
                frames = self.held_frames(data)
                highest = max(frame.getextrema()[1] for frame in frames)
                entries = max(highest + 1, len(COLOR_TABLE) // 3)
                for frame in frames:
                    assert len(frame.getpalette()) // 3 == entries

    @gen_test
    async def test_the_palette_grows_only_to_the_highest_index(self):
        response = await self.async_fetch(
            f"/unsafe/{AS_PNG}transparent-index.gif"
        )
        assert response.code == 200
        with Image.open(BytesIO(response.body)) as image:
            assert len(image.getpalette()) // 3 == SOME_INDEX + 1

    @gen_test
    async def test_frames_of_one_color_table_share_the_palette_of_a_png(self):
        for name in ("later-frame.gif", "first-frame.gif"):
            with self.subTest(source=name):
                response = await self.async_fetch(f"/unsafe/{AS_PNG}{name}")
                assert response.code == 200
                with Image.open(BytesIO(response.body)) as image:
                    modes = {
                        frame.mode for frame in ImageSequence.Iterator(image)
                    }
                assert modes == {"P"}

    def test_a_complete_palette_is_not_padded(self):
        first, *others = self.held_frames(COMPLETE_SOURCE)
        assert len(others) == (1 if self.allow_animated_gifs else 0)
        for other in others:
            assert other.getextrema()[1] >= len(COLOR_TABLE) // 3
        assert first.getpalette() == list(COLOR_TABLE)

    def test_a_png_palette_is_left_as_it_is(self):
        assert lacks_a_color(STRAY_PNG)
        engine = Engine(self.context)
        engine.load(STRAY_PNG, ".png")
        assert engine.image.getpalette() == list(COLOR_TABLE)

    def test_the_colorful_source_fills_the_palette_of_every_frame(self):
        frames = self.held_frames(COLORFUL_SOURCE)
        assert len(frames) == (2 if self.allow_animated_gifs else 1)
        for frame in frames:
            assert frame.getextrema()[1] == LAST_INDEX

    @gen_test
    async def test_a_frame_with_a_full_palette_stays_transparent(self):
        transparent = transparent_pixels(COLORFUL_SOURCE)
        if not self.allow_animated_gifs:
            transparent = transparent[:1]
        assert all(frame.count(0) for frame in transparent)
        for operation in (AS_IT_IS, AS_PNG):
            with self.subTest(operation=operation):
                response = await self.async_fetch(
                    f"/unsafe/{operation}colorful.gif"
                )
                assert response.code == 200
                assert transparent_pixels(response.body) == transparent

    @gen_test
    async def test_a_gray_gif_has_no_palette_to_pad(self):
        response = await self.async_fetch(f"/unsafe/{AS_PNG}gray.gif")
        assert response.code == 200
        assert shown(response.body) == [(DARK_GRAY, DARK_GRAY, DARK_GRAY)]


class StillGifIndexPastTheColorTableTestCase(
    GifIndexPastTheColorTableTestCase
):
    allow_animated_gifs = False
    # A single frame has no other to share a palette with
    test_frames_of_one_color_table_share_the_palette_of_a_png = None


def test_only_frames_of_one_palette_are_padded_together():
    # pylint: disable=protected-access
    other_table = bytes(reversed(COLOR_TABLE))
    stray, other = painted(SOME_INDEX), painted(1, table=other_table)

    Engine._pad_palettes([stray, other])

    assert len(stray.getpalette()) // 3 == SOME_INDEX + 1
    assert other.getpalette() == list(other_table)


def test_a_palette_with_alpha_is_left_as_it_is():
    # pylint: disable=protected-access
    stray, quantized = painted(SOME_INDEX), painted(1)
    quantized.putpalette(
        bytes(YELLOW + (255,) + RED + (0,) + GREEN + (255,) + BLUE + (255,)),
        "RGBA",
    )

    Engine._pad_palettes([stray, quantized])

    assert quantized.convert("RGBA").getpixel(INSIDE_LEFT) == RED + (0,)
