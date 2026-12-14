# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import re
from io import BytesIO
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp

from PIL import GifImagePlugin, Image, ImageSequence
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.engines.pil import (
    _gif_frame_headers,
    _gif_palette_frames,
    _gif_tables_fit_a_palette_canvas,
)

SCREEN = (40, 30)
BLOCK = (10, 10)
BLACK, RED, GREEN, BLUE = (0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255)
CYAN, MAGENTA, YELLOW = (0, 255, 255), (255, 0, 255), (255, 255, 0)
TRANSPARENT = None
GLOBAL_TABLE = bytes(BLACK + RED + GREEN + BLUE)
OWN_TABLE = bytes(BLACK + CYAN + MAGENTA + YELLOW)
YELLOW_FIRST = bytes(YELLOW + CYAN + MAGENTA + BLACK)
LONGER_TABLE = GLOBAL_TABLE + OWN_TABLE
# Pillow reads a table that gives every index its own level as no table
GRAY_RAMP = bytes(level for level in range(256) for _ in range(3))
SHORT_GRAY_RAMP = GRAY_RAMP[:12]
GRAY_RAMP_AND_MORE = SHORT_GRAY_RAMP + OWN_TABLE
HEADER_LENGTH = 13 + len(GLOBAL_TABLE)
WHOLE_SCREEN, LEFT, RIGHT, BELOW = (0, 0), (0, 0), (20, 0), (0, 20)
# From RIGHT a block this wide ends past the screen
WIDE_BLOCK = (30, 10)
INSIDE_LEFT, INSIDE_RIGHT, INSIDE_BELOW = (5, 5), (25, 5), (5, 25)
ELSEWHERE = (35, 25)
PLAIN = {"duration": 100}
WITH_ITS_TABLE = {"duration": 100, "include_color_table": True}
KEPT = {"duration": 100, "transparency": 0, "disposal": 1}
KEPT_WITH_ITS_TABLE = {**KEPT, "include_color_table": True}
NO_DISPOSAL = {"duration": 100, "transparency": 0}
NO_CONTROL_EXTENSION = {}
BACKGROUND, PREVIOUS = 2, 3


def gray(level):
    return (level, level, level)


def painted(index, size=BLOCK, table=GLOBAL_TABLE):
    image = Image.new("P", size, index)
    image.putpalette(table)
    return image


def gif(*frames, global_table=GLOBAL_TABLE):
    # save() decides by itself which frames carry a color table or a
    # graphic control extension, so the blocks are put together here
    header, _ = GifImagePlugin.getheader(painted(0, SCREEN, global_table))
    blocks = [b"GIF89a" + header[0][6:], *header[1:]]
    for image, offset, options in frames:
        blocks += GifImagePlugin.getdata(image, offset, **options)
    return b"".join(blocks) + b";"


def disposed_then_gif(disposal, following, block=BLOCK):
    # The second frame asks for a disposal and the third one for none, so
    # the third one is still on the canvas when the fourth is shown
    return gif(
        (painted(1, SCREEN), WHOLE_SCREEN, KEPT),
        (painted(2), LEFT, {**KEPT, "disposal": disposal}),
        (painted(3, block), RIGHT, following),
        (painted(2), BELOW, KEPT),
    )


def without_global_table(data):
    flags = bytes([data[10] & 0x7F])
    return data[:10] + flags + data[11:13] + data[HEADER_LENGTH:]


OWN_TABLE_FIRST = gif(
    (painted(1, SCREEN, OWN_TABLE), WHOLE_SCREEN, WITH_ITS_TABLE),
    (painted(2), LEFT, PLAIN),
    (painted(3), RIGHT, PLAIN),
)
SOURCES = {
    "own-table-first.gif": OWN_TABLE_FIRST,
    "own-table-later.gif": gif(
        (painted(1, SCREEN), WHOLE_SCREEN, PLAIN),
        (painted(2, BLOCK, OWN_TABLE), LEFT, WITH_ITS_TABLE),
        (painted(3), RIGHT, PLAIN),
    ),
    "global-table-again.gif": gif(
        (painted(1, SCREEN, GLOBAL_TABLE), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(2), LEFT, PLAIN),
        (painted(3), RIGHT, PLAIN),
    ),
    # Chromium and Pillow's default strategy paint an index past the
    # color table black
    "past-the-global-table.gif": gif(
        (painted(5, SCREEN, LONGER_TABLE), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(6), LEFT, PLAIN),
        (painted(3), RIGHT, PLAIN),
    ),
    "global-table-cut-short.gif": gif(
        (painted(1, SCREEN, GLOBAL_TABLE), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(5, BLOCK, LONGER_TABLE), LEFT, PLAIN),
        (painted(6, BLOCK, LONGER_TABLE), RIGHT, PLAIN),
        global_table=LONGER_TABLE,
    ),
    # With no color table at all Chromium paints black and Pillow the
    # index as a gray level, which are the same for index 0
    "no-global-table.gif": without_global_table(
        gif(
            (painted(1, SCREEN, YELLOW_FIRST), WHOLE_SCREEN, WITH_ITS_TABLE),
            (painted(0), LEFT, PLAIN),
            (painted(0), RIGHT, PLAIN),
        )
    ),
    "gray-ramp-later.gif": gif(
        (painted(1, SCREEN), WHOLE_SCREEN, PLAIN),
        (painted(2), LEFT, PLAIN),
        (painted(200, BLOCK, GRAY_RAMP), RIGHT, WITH_ITS_TABLE),
    ),
    "short-gray-ramp-later.gif": gif(
        (painted(1, SCREEN), WHOLE_SCREEN, PLAIN),
        (painted(2, BLOCK, SHORT_GRAY_RAMP), LEFT, WITH_ITS_TABLE),
        (painted(3), RIGHT, PLAIN),
    ),
    "gray-ramp-after-own-table.gif": gif(
        (painted(1, SCREEN), WHOLE_SCREEN, PLAIN),
        (painted(2, BLOCK, OWN_TABLE), LEFT, WITH_ITS_TABLE),
        (painted(200, BLOCK, GRAY_RAMP), RIGHT, WITH_ITS_TABLE),
    ),
    "gray-global-table-and-more.gif": gif(
        (painted(5, SCREEN, GRAY_RAMP_AND_MORE), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(2, BLOCK, SHORT_GRAY_RAMP), LEFT, PLAIN),
        (painted(3, BLOCK, SHORT_GRAY_RAMP), RIGHT, PLAIN),
        global_table=SHORT_GRAY_RAMP,
    ),
    "gray-canvas.gif": gif(
        (painted(100, SCREEN, GRAY_RAMP), WHOLE_SCREEN, KEPT),
        (painted(150, BLOCK, GRAY_RAMP), LEFT, KEPT_WITH_ITS_TABLE),
        (painted(2, BLOCK, OWN_TABLE), RIGHT, KEPT_WITH_ITS_TABLE),
        (painted(200, BLOCK, GRAY_RAMP), BELOW, KEPT),
        global_table=GRAY_RAMP,
    ),
    "background-then-no-disposal.gif": disposed_then_gif(
        BACKGROUND, NO_DISPOSAL
    ),
    "background-then-no-extension.gif": disposed_then_gif(
        BACKGROUND, NO_CONTROL_EXTENSION
    ),
    "previous-then-no-disposal.gif": disposed_then_gif(PREVIOUS, NO_DISPOSAL),
    "previous-then-no-extension.gif": disposed_then_gif(
        PREVIOUS, NO_CONTROL_EXTENSION
    ),
    "leaves-the-screen.gif": disposed_then_gif(
        BACKGROUND, NO_DISPOSAL, WIDE_BLOCK
    ),
}


def global_table_of(data):
    size = 3 << ((data[10] & 7) + 1) if data[10] & 0x80 else 0
    return data[13 : 13 + size]


def own_tables(data):
    return [table for _, _, table in _gif_frame_headers(data)]


def disposals(data):
    return [
        (packed[0] >> 2) & 7
        for packed in re.findall(rb"!\xf9\x04(.)", data, re.DOTALL)
    ]


def leaves_the_screen(data):
    return any(
        right > SCREEN[0] for (right, _), _, _ in _gif_frame_headers(data)
    )


def decoded_frames(data):
    with Image.open(BytesIO(data)) as image:
        return [
            frame.convert("RGBA") for frame in ImageSequence.Iterator(image)
        ]


def shown(frame, point):
    *color, alpha = frame.getpixel(point)
    return tuple(color) if alpha else TRANSPARENT


class GifFrameTablesAndDisposalTestCase(TestCase):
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
        )

    async def frames_of(self, name, count):
        response = await self.async_fetch(f"/unsafe/{name}")
        assert response.code == 200
        frames = decoded_frames(response.body)
        assert [frame.size for frame in frames] == [SCREEN] * count
        return frames

    def test_the_sources_have_the_tables_their_names_say(self):
        none = b""
        for name, global_table, tables in (
            ("own-table-first.gif", GLOBAL_TABLE, [OWN_TABLE, none, none]),
            ("own-table-later.gif", GLOBAL_TABLE, [none, OWN_TABLE, none]),
            (
                "global-table-again.gif",
                GLOBAL_TABLE,
                [GLOBAL_TABLE, none, none],
            ),
            (
                "past-the-global-table.gif",
                GLOBAL_TABLE,
                [LONGER_TABLE, none, none],
            ),
            (
                "global-table-cut-short.gif",
                LONGER_TABLE,
                [GLOBAL_TABLE, none, none],
            ),
            ("no-global-table.gif", none, [YELLOW_FIRST, none, none]),
            ("gray-ramp-later.gif", GLOBAL_TABLE, [none, none, GRAY_RAMP]),
            (
                "short-gray-ramp-later.gif",
                GLOBAL_TABLE,
                [none, SHORT_GRAY_RAMP, none],
            ),
            (
                "gray-ramp-after-own-table.gif",
                GLOBAL_TABLE,
                [none, OWN_TABLE, GRAY_RAMP],
            ),
            (
                "gray-global-table-and-more.gif",
                SHORT_GRAY_RAMP,
                [GRAY_RAMP_AND_MORE, none, none],
            ),
            (
                "gray-canvas.gif",
                GRAY_RAMP,
                [none, GRAY_RAMP, OWN_TABLE, none],
            ),
            ("background-then-no-disposal.gif", GLOBAL_TABLE, [none] * 4),
        ):
            with self.subTest(source=name):
                assert global_table_of(SOURCES[name]) == global_table
                assert own_tables(SOURCES[name]) == tables

    def test_the_sources_have_the_disposals_their_names_say(self):
        for name, methods in (
            ("background-then-no-disposal.gif", [1, 2, 0, 1]),
            ("background-then-no-extension.gif", [1, 2, 1]),
            ("previous-then-no-disposal.gif", [1, 3, 0, 1]),
            ("previous-then-no-extension.gif", [1, 3, 1]),
            ("leaves-the-screen.gif", [1, 2, 0, 1]),
        ):
            with self.subTest(source=name):
                assert len(own_tables(SOURCES[name])) == 4
                assert disposals(SOURCES[name]) == methods
        past_the_screen = [
            name for name, data in SOURCES.items() if leaves_the_screen(data)
        ]
        assert past_the_screen == ["leaves-the-screen.gif"]

    def test_the_palette_strategy_needs_tables_its_canvas_can_hold(self):
        default = GifImagePlugin.LOADING_STRATEGY
        palette = (
            GifImagePlugin.LoadingStrategy.RGB_AFTER_DIFFERENT_PALETTE_ONLY
        )
        for name, strategy in (
            ("own-table-first.gif", default),
            ("own-table-later.gif", palette),
            ("global-table-again.gif", palette),
            ("past-the-global-table.gif", default),
            ("global-table-cut-short.gif", default),
            ("no-global-table.gif", default),
            ("gray-ramp-later.gif", default),
            ("short-gray-ramp-later.gif", default),
            ("gray-ramp-after-own-table.gif", palette),
            ("gray-global-table-and-more.gif", default),
            ("gray-canvas.gif", palette),
            ("background-then-no-disposal.gif", palette),
        ):
            with (
                self.subTest(source=name),
                _gif_palette_frames(SOURCES[name]),
            ):
                assert GifImagePlugin.LOADING_STRATEGY is strategy
            assert GifImagePlugin.LOADING_STRATEGY is default

    def test_tables_that_cannot_be_read_fit_no_palette_canvas(self):
        for name, data in (
            ("no frame", OWN_TABLE_FIRST[:HEADER_LENGTH] + b";"),
            ("cut frame", OWN_TABLE_FIRST[: HEADER_LENGTH + 15]),
            ("no screen", OWN_TABLE_FIRST[:8]),
            ("not a GIF", b"\x89PNG\r\n\x1a\n" + bytes(40)),
        ):
            with self.subTest(data=name):
                assert _gif_tables_fit_a_palette_canvas(data) is False

    def test_the_tables_are_read_from_any_buffer_of_bytes(self):
        for buffer in (bytearray, memoryview):
            for name, fit in (
                ("own-table-first.gif", False),
                ("global-table-again.gif", True),
                ("gray-ramp-later.gif", False),
            ):
                with self.subTest(buffer=buffer.__name__, source=name):
                    data = buffer(SOURCES[name])
                    assert _gif_tables_fit_a_palette_canvas(data) is fit

    @gen_test
    async def test_every_frame_is_shown_in_the_colors_of_its_table(self):
        for name, whole, left, right in (
            ("own-table-first.gif", CYAN, GREEN, BLUE),
            ("own-table-later.gif", RED, MAGENTA, BLUE),
            ("global-table-again.gif", RED, GREEN, BLUE),
            ("past-the-global-table.gif", CYAN, BLACK, BLUE),
            ("global-table-cut-short.gif", RED, CYAN, MAGENTA),
            ("no-global-table.gif", CYAN, BLACK, BLACK),
            ("gray-ramp-later.gif", RED, GREEN, gray(200)),
            ("short-gray-ramp-later.gif", RED, gray(2), BLUE),
            ("gray-ramp-after-own-table.gif", RED, MAGENTA, gray(200)),
            ("gray-global-table-and-more.gif", CYAN, gray(2), gray(3)),
        ):
            with self.subTest(source=name):
                frames = await self.frames_of(name, 3)
                assert shown(frames[0], INSIDE_LEFT) == whole
                assert shown(frames[1], INSIDE_LEFT) == left
                assert shown(frames[2], INSIDE_LEFT) == left
                assert shown(frames[2], INSIDE_RIGHT) == right
                assert shown(frames[2], ELSEWHERE) == whole

    @gen_test
    async def test_an_animation_on_a_gray_canvas_is_still_decoded(self):
        frames = await self.frames_of("gray-canvas.gif", 4)
        assert shown(frames[0], ELSEWHERE) == gray(100)
        assert shown(frames[1], INSIDE_LEFT) == gray(150)

    @gen_test
    async def test_a_frame_that_asks_for_no_disposal_stays_on_the_canvas(self):
        for name, left in (
            ("background-then-no-disposal.gif", TRANSPARENT),
            ("background-then-no-extension.gif", TRANSPARENT),
            ("previous-then-no-disposal.gif", RED),
            ("previous-then-no-extension.gif", RED),
            ("leaves-the-screen.gif", TRANSPARENT),
        ):
            with self.subTest(source=name):
                last = (await self.frames_of(name, 4))[3]
                # The second frame was still disposed of the way it asked
                assert shown(last, INSIDE_LEFT) == left
                assert shown(last, INSIDE_RIGHT) == BLUE
                assert shown(last, INSIDE_BELOW) == GREEN
                assert shown(last, ELSEWHERE) == RED
