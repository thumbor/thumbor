# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from pathlib import Path
from shutil import rmtree
from struct import pack
from tempfile import mkdtemp

from PIL import GifImagePlugin, Image, ImageSequence
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config

SCREEN = (40, 30)
BLACK = (0, 0, 0)
YELLOW, RED, GREEN, BLUE = (255, 255, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255)
COLOR_TABLE = bytes(YELLOW + RED + GREEN + BLUE)
# Begins with the four colors above, so that a frame shows the same color
# whichever of the two tables it uses
LONGER_TABLE = COLOR_TABLE + bytes(
    value for index in range(4, 16) for value in (index * 16, 128, 255 - index)
)
ONLY_IN_THE_LONGER_TABLE = 5
ITS_COLOR = tuple(LONGER_TABLE[15:18])
OTHER_ORDER = bytes(BLUE + GREEN + RED + YELLOW)
GRAYS = bytes(value for gray in range(256) for value in (gray, gray, gray))
PLAIN = {"duration": 100}
OWN_TABLE = {**PLAIN, "include_color_table": True}
# The WebP writer is lossy
TOLERANCE = 16


def painted(index, table=COLOR_TABLE):
    image = Image.new("P", SCREEN, index)
    image.putpalette(table)
    return image


def blocks_of(*frames):
    return [
        block
        for image, options in frames
        for block in GifImagePlugin.getdata(image, (0, 0), **options)
    ]


def gif(background, *frames, table=COLOR_TABLE):
    # save() picks the color tables itself, so the blocks are put together
    # here
    header, _ = GifImagePlugin.getheader(
        painted(0, table), info={"background": background}
    )
    blocks = [b"GIF89a" + header[0][6:], *header[1:], *blocks_of(*frames)]
    return b"".join(blocks) + b";"


def gif_without_a_global_table(*frames):
    screen = pack("<2H3B", *SCREEN, 0, 0, 0)
    return b"".join([b"GIF89a" + screen, *blocks_of(*frames)]) + b";"


FRAMES = [RED, BLUE]
GRAY_FRAMES = [(64, 64, 64), (192, 192, 192)]
RED_FRAME, BLUE_FRAME = (painted(1), PLAIN), (painted(3), PLAIN)
# Each GIF with the background color its WebP gets
WITH_A_COLOR = {
    "index-in-the-table.gif": (gif(2, RED_FRAME, BLUE_FRAME), GREEN),
    "last-entry-of-the-table.gif": (gif(3, RED_FRAME, BLUE_FRAME), BLUE),
    "table-of-the-second-frame.gif": (
        gif(
            ONLY_IN_THE_LONGER_TABLE,
            (painted(1, LONGER_TABLE), PLAIN),
            (painted(3), OWN_TABLE),
            table=LONGER_TABLE,
        ),
        ITS_COLOR,
    ),
    # Pillow reads the color in the table of the first frame, where the
    # global table has red for the index
    "tables-with-other-colors-for-the-index.gif": (
        gif(
            2,
            (painted(1), OWN_TABLE),
            (painted(3), OWN_TABLE),
            table=OTHER_ORDER,
        ),
        GREEN,
    ),
}
WITHOUT_A_COLOR = {
    "index-after-the-table.gif": gif(4, RED_FRAME, BLUE_FRAME),
    "last-index.gif": gif(255, RED_FRAME, BLUE_FRAME),
    "transparent-entry.gif": gif(
        255, (painted(1), {**PLAIN, "transparency": 0}), BLUE_FRAME
    ),
    # A well-formed file: the index has a color in the global table, which
    # is longer than the table the first frame brings
    "table-of-the-first-frame.gif": gif(
        ONLY_IN_THE_LONGER_TABLE,
        (painted(1), OWN_TABLE),
        (painted(3, LONGER_TABLE), PLAIN),
        table=LONGER_TABLE,
    ),
}
NO_GLOBAL_TABLE = "no-global-table.gif"
TABLE_OF_GRAYS = "table-of-grays.gif"
SOURCES = {
    **{name: data for name, (data, _) in WITH_A_COLOR.items()},
    **WITHOUT_A_COLOR,
    NO_GLOBAL_TABLE: gif_without_a_global_table(
        (painted(1), OWN_TABLE), (painted(3), OWN_TABLE)
    ),
    # Well-formed as well: Pillow reads it without a palette, and the
    # engine then holds each frame with a palette of the grays it paints
    TABLE_OF_GRAYS: gif(
        200,
        (painted(64, GRAYS), PLAIN),
        (painted(192, GRAYS), PLAIN),
        table=GRAYS,
    ),
}


def shown(data):
    with Image.open(BytesIO(data)) as image:
        center = (image.width // 2, image.height // 2)
        return [
            frame.convert("RGB").getpixel(center)
            for frame in ImageSequence.Iterator(image)
        ]


def background_of(data):
    with Image.open(BytesIO(data)) as image:
        return image.info.get("background")


def shows_the_frames(data, expected=None):
    expected = expected or FRAMES
    frames = shown(data)
    if len(frames) != len(expected):
        return False

    return TOLERANCE >= max(
        abs(value - wanted)
        for color, wanted_color in zip(frames, expected)
        for value, wanted in zip(color, wanted_color)
    )


class GifBackgroundIndexAsWebpTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        for name, data in SOURCES.items():
            (self.loader_path / name).write_bytes(data)
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    async def as_webp(self, name, transform=""):
        response = await self.async_fetch(
            f"/unsafe/{transform}filters:format(webp)/{name}"
        )
        assert response.code == 200
        assert response.headers["Content-Type"] == "image/webp"
        return response.body

    def test_the_sources_show_their_frames(self):
        for name, data in SOURCES.items():
            with self.subTest(source=name):
                expected = GRAY_FRAMES if name == TABLE_OF_GRAYS else FRAMES
                assert shown(data) == expected

    def test_the_first_palette_has_the_background_index(self):
        for name, (data, _) in WITH_A_COLOR.items():
            with self.subTest(source=name):
                with Image.open(BytesIO(data)) as image:
                    entries = len(image.getpalette()) // 3
                    assert image.info["background"] < entries

    def test_the_first_palette_lacks_the_background_index(self):
        for name, data in WITHOUT_A_COLOR.items():
            with self.subTest(source=name):
                with Image.open(BytesIO(data)) as image:
                    entries = len(image.getpalette()) // 3
                    assert image.info["background"] >= entries

    def test_a_gif_without_a_global_table_names_no_background(self):
        assert background_of(SOURCES[NO_GLOBAL_TABLE]) is None

    @gen_test
    async def test_webp_gets_black_for_an_index_the_palette_lacks(self):
        for name in WITHOUT_A_COLOR:
            with self.subTest(source=name):
                webp = await self.as_webp(name)
                assert shows_the_frames(webp)
                assert background_of(webp) == BLACK + (255,)

    @gen_test
    async def test_webp_gets_black_for_an_index_of_a_table_of_grays(self):
        webp = await self.as_webp(TABLE_OF_GRAYS)
        assert shows_the_frames(webp, GRAY_FRAMES)
        assert background_of(webp) == BLACK + (255,)

    @gen_test
    async def test_webp_keeps_the_color_the_palette_has_for_the_index(self):
        for name, (_, color) in WITH_A_COLOR.items():
            with self.subTest(source=name):
                webp = await self.as_webp(name)
                assert shows_the_frames(webp)
                assert background_of(webp) == color + (255,)

    @gen_test
    async def test_webp_of_a_gif_that_names_no_background(self):
        assert shows_the_frames(await self.as_webp(NO_GLOBAL_TABLE))

    @gen_test
    async def test_webp_of_frames_a_resize_left_without_a_palette(self):
        for name in WITHOUT_A_COLOR:
            with self.subTest(source=name):
                assert shows_the_frames(await self.as_webp(name, "20x15/"))
