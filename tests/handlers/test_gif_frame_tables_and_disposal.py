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
from unittest import mock

import pytest
from PIL import GifImagePlugin, Image, ImageSequence
from PIL import __version__ as PILLOW_VERSION
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.engines.pil import (
    _PILLOW_COMPOSES_TRANSPARENT_GRAY_FRAMES,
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
KEPT_WITH_INDEX_1 = {**KEPT, "transparency": 1}
NO_DISPOSAL = {"duration": 100, "transparency": 0}
NO_CONTROL_EXTENSION = {}
BACKGROUND, PREVIOUS = 2, 3

gray_frames_with_a_transparent_color = pytest.mark.skipif(
    tuple(int(part) for part in PILLOW_VERSION.split(".")[:2]) < (11, 3),
    reason="Pillow before 11.3 raises when it composes such a frame",
)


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
    # Pillow paints a first frame that has a gray ramp of its own with the
    # global table, where index 0 is the black of the ramp
    "gray-ramp-first-and-later.gif": gif(
        (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(2), LEFT, PLAIN),
        (painted(200, BLOCK, GRAY_RAMP), RIGHT, WITH_ITS_TABLE),
    ),
    "short-gray-ramp-first-and-later.gif": gif(
        (painted(0, SCREEN, SHORT_GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(2, BLOCK, GLOBAL_TABLE), LEFT, WITH_ITS_TABLE),
        (painted(3, BLOCK, SHORT_GRAY_RAMP), RIGHT, WITH_ITS_TABLE),
    ),
    "gray-ramp-first-and-kept-later.gif": gif(
        (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(2), LEFT, KEPT),
        (painted(200, BLOCK, GRAY_RAMP), RIGHT, KEPT_WITH_ITS_TABLE),
    ),
    "clear-gray-ramp-first-and-kept-later.gif": gif(
        (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, KEPT_WITH_ITS_TABLE),
        (painted(2), LEFT, KEPT),
        (painted(200, BLOCK, GRAY_RAMP), RIGHT, KEPT_WITH_ITS_TABLE),
    ),
    "kept-gray-ramp-before-the-global-table.gif": gif(
        (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(100, BLOCK, GRAY_RAMP), LEFT, KEPT_WITH_ITS_TABLE),
        (painted(2), RIGHT, PLAIN),
        (painted(200, BLOCK, GRAY_RAMP), BELOW, WITH_ITS_TABLE),
    ),
    "gray-ramp-first-then-global-table.gif": gif(
        (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(2), LEFT, PLAIN),
        (painted(3), RIGHT, PLAIN),
    ),
    # The palette strategy does not leave its canvas at a frame with the
    # global table, and paints the gray frame after two of them with it
    "gray-ramp-after-two-global-table-frames.gif": gif(
        (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(2), LEFT, PLAIN),
        (painted(3), RIGHT, PLAIN),
        (painted(200, BLOCK, GRAY_RAMP), BELOW, WITH_ITS_TABLE),
    ),
    # Both strategies have left the canvas when the gray frame comes: the
    # palette one at the third frame, a color table right after a frame
    # with a palette
    "gray-ramp-after-both-tables.gif": gif(
        (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(2), LEFT, PLAIN),
        (painted(2, BLOCK, OWN_TABLE), RIGHT, WITH_ITS_TABLE),
        (painted(200, BLOCK, GRAY_RAMP), BELOW, WITH_ITS_TABLE),
    ),
    # A gray canvas shows the first color table it gets in the gray of the
    # index, which is black for index 0
    "color-tables-on-a-gray-canvas.gif": gif(
        (painted(100, SCREEN, GRAY_RAMP), WHOLE_SCREEN, PLAIN),
        (painted(0, BLOCK, OWN_TABLE), LEFT, WITH_ITS_TABLE),
        (painted(150, BLOCK, GRAY_RAMP), RIGHT, PLAIN),
        (painted(2, BLOCK, OWN_TABLE), BELOW, WITH_ITS_TABLE),
        global_table=GRAY_RAMP,
    ),
    "color-table-on-a-gray-canvas.gif": gif(
        (painted(100, SCREEN, GRAY_RAMP), WHOLE_SCREEN, PLAIN),
        (painted(0, BLOCK, OWN_TABLE), LEFT, WITH_ITS_TABLE),
        (painted(150, BLOCK, GRAY_RAMP), RIGHT, PLAIN),
        (painted(200, BLOCK, GRAY_RAMP), BELOW, PLAIN),
        global_table=GRAY_RAMP,
    ),
    "color-tables-around-a-kept-gray-frame.gif": gif(
        (painted(100, SCREEN, GRAY_RAMP), WHOLE_SCREEN, PLAIN),
        (painted(0, BLOCK, OWN_TABLE), LEFT, WITH_ITS_TABLE),
        (painted(150, BLOCK, GRAY_RAMP), RIGHT, KEPT),
        (painted(2, BLOCK, OWN_TABLE), BELOW, WITH_ITS_TABLE),
        global_table=GRAY_RAMP,
    ),
    "kept-color-table-on-a-gray-canvas.gif": gif(
        (painted(100, SCREEN, GRAY_RAMP), WHOLE_SCREEN, PLAIN),
        (painted(1, BLOCK, OWN_TABLE), LEFT, KEPT_WITH_ITS_TABLE),
        (painted(150, BLOCK, GRAY_RAMP), RIGHT, PLAIN),
        (painted(2, BLOCK, OWN_TABLE), BELOW, WITH_ITS_TABLE),
        global_table=GRAY_RAMP,
    ),
    "color-tables-on-a-kept-gray-canvas.gif": gif(
        (painted(100, SCREEN, GRAY_RAMP), WHOLE_SCREEN, KEPT),
        (painted(1, BLOCK, OWN_TABLE), LEFT, KEPT_WITH_ITS_TABLE),
        (painted(150, BLOCK, GRAY_RAMP), RIGHT, KEPT),
        (painted(2, BLOCK, OWN_TABLE), BELOW, KEPT_WITH_ITS_TABLE),
        global_table=GRAY_RAMP,
    ),
    "gray-frames-between-color-tables.gif": without_global_table(
        gif(
            (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
            (painted(100, BLOCK, GRAY_RAMP), LEFT, KEPT_WITH_ITS_TABLE),
            (painted(0, BLOCK, OWN_TABLE), RIGHT, WITH_ITS_TABLE),
            (painted(150, BLOCK, GRAY_RAMP), BELOW, WITH_ITS_TABLE),
            (painted(2, BLOCK, OWN_TABLE), LEFT, WITH_ITS_TABLE),
            (painted(200, BLOCK, GRAY_RAMP), RIGHT, WITH_ITS_TABLE),
        )
    ),
    "gray-ramp-twice-around-the-global-table.gif": gif(
        (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
        (painted(2), LEFT, PLAIN),
        (painted(200, BLOCK, GRAY_RAMP), RIGHT, WITH_ITS_TABLE),
        (painted(3), BELOW, PLAIN),
    ),
    "color-tables-on-a-gray-canvas-kept-with-index-1.gif": gif(
        (painted(100, SCREEN, GRAY_RAMP), WHOLE_SCREEN, KEPT_WITH_INDEX_1),
        (
            painted(2, BLOCK, OWN_TABLE),
            LEFT,
            {**KEPT_WITH_INDEX_1, "include_color_table": True},
        ),
        (painted(150, BLOCK, GRAY_RAMP), RIGHT, KEPT_WITH_INDEX_1),
        (
            painted(2, BLOCK, OWN_TABLE),
            BELOW,
            {**KEPT_WITH_INDEX_1, "include_color_table": True},
        ),
        global_table=GRAY_RAMP,
    ),
    "color-tables-and-gray-frames-in-turns.gif": without_global_table(
        gif(
            (painted(0, SCREEN, GRAY_RAMP), WHOLE_SCREEN, WITH_ITS_TABLE),
            (painted(1, BLOCK, OWN_TABLE), LEFT, WITH_ITS_TABLE),
            (painted(150, BLOCK, GRAY_RAMP), RIGHT, WITH_ITS_TABLE),
            (painted(2, BLOCK, OWN_TABLE), BELOW, WITH_ITS_TABLE),
            (painted(200, BLOCK, GRAY_RAMP), LEFT, WITH_ITS_TABLE),
            (painted(3, BLOCK, OWN_TABLE), RIGHT, WITH_ITS_TABLE),
        )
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


def transparent_indexes(data):
    return [index for _, index, _ in _gif_frame_headers(data)]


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


def full_color_frames(data):
    with mock.patch.object(
        GifImagePlugin,
        "LOADING_STRATEGY",
        GifImagePlugin.LoadingStrategy.RGB_ALWAYS,
    ):
        return decoded_frames(data)


def pixels(frames):
    return [frame.tobytes() for frame in frames]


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
            (
                "gray-ramp-first-and-later.gif",
                GLOBAL_TABLE,
                [GRAY_RAMP, none, GRAY_RAMP],
            ),
            (
                "short-gray-ramp-first-and-later.gif",
                GLOBAL_TABLE,
                [SHORT_GRAY_RAMP, GLOBAL_TABLE, SHORT_GRAY_RAMP],
            ),
            (
                "gray-ramp-first-and-kept-later.gif",
                GLOBAL_TABLE,
                [GRAY_RAMP, none, GRAY_RAMP],
            ),
            (
                "clear-gray-ramp-first-and-kept-later.gif",
                GLOBAL_TABLE,
                [GRAY_RAMP, none, GRAY_RAMP],
            ),
            (
                "kept-gray-ramp-before-the-global-table.gif",
                GLOBAL_TABLE,
                [GRAY_RAMP, GRAY_RAMP, none, GRAY_RAMP],
            ),
            (
                "gray-ramp-first-then-global-table.gif",
                GLOBAL_TABLE,
                [GRAY_RAMP, none, none],
            ),
            (
                "gray-ramp-after-two-global-table-frames.gif",
                GLOBAL_TABLE,
                [GRAY_RAMP, none, none, GRAY_RAMP],
            ),
            (
                "gray-ramp-after-both-tables.gif",
                GLOBAL_TABLE,
                [GRAY_RAMP, none, OWN_TABLE, GRAY_RAMP],
            ),
            (
                "color-tables-on-a-gray-canvas.gif",
                GRAY_RAMP,
                [none, OWN_TABLE, none, OWN_TABLE],
            ),
            (
                "color-table-on-a-gray-canvas.gif",
                GRAY_RAMP,
                [none, OWN_TABLE, none, none],
            ),
            (
                "color-tables-around-a-kept-gray-frame.gif",
                GRAY_RAMP,
                [none, OWN_TABLE, none, OWN_TABLE],
            ),
            (
                "kept-color-table-on-a-gray-canvas.gif",
                GRAY_RAMP,
                [none, OWN_TABLE, none, OWN_TABLE],
            ),
            (
                "color-tables-on-a-kept-gray-canvas.gif",
                GRAY_RAMP,
                [none, OWN_TABLE, none, OWN_TABLE],
            ),
            (
                "gray-frames-between-color-tables.gif",
                none,
                [GRAY_RAMP] + [GRAY_RAMP, OWN_TABLE] * 2 + [GRAY_RAMP],
            ),
            (
                "gray-ramp-twice-around-the-global-table.gif",
                GLOBAL_TABLE,
                [GRAY_RAMP, none, GRAY_RAMP, none],
            ),
            (
                "color-tables-on-a-gray-canvas-kept-with-index-1.gif",
                GRAY_RAMP,
                [none, OWN_TABLE, none, OWN_TABLE],
            ),
            (
                "color-tables-and-gray-frames-in-turns.gif",
                none,
                [GRAY_RAMP, OWN_TABLE] * 3,
            ),
            ("background-then-no-disposal.gif", GLOBAL_TABLE, [none] * 4),
        ):
            with self.subTest(source=name):
                assert global_table_of(SOURCES[name]) == global_table
                assert own_tables(SOURCES[name]) == tables

    def test_the_sources_have_the_transparent_colors_their_names_say(self):
        for name, indexes in (
            ("gray-ramp-first-and-later.gif", [None, None, None]),
            ("gray-ramp-first-and-kept-later.gif", [None, 0, 0]),
            ("clear-gray-ramp-first-and-kept-later.gif", [0, 0, 0]),
            (
                "kept-gray-ramp-before-the-global-table.gif",
                [None, 0, None, None],
            ),
            ("color-tables-on-a-gray-canvas.gif", [None] * 4),
            (
                "color-tables-around-a-kept-gray-frame.gif",
                [None, None, 0, None],
            ),
            ("kept-color-table-on-a-gray-canvas.gif", [None, 0, None, None]),
            ("color-tables-on-a-kept-gray-canvas.gif", [0] * 4),
            (
                "gray-frames-between-color-tables.gif",
                [None, 0, None, None, None, None],
            ),
            ("gray-ramp-twice-around-the-global-table.gif", [None] * 4),
            (
                "color-tables-on-a-gray-canvas-kept-with-index-1.gif",
                [1] * 4,
            ),
            ("color-tables-and-gray-frames-in-turns.gif", [None] * 6),
        ):
            with self.subTest(source=name):
                assert transparent_indexes(SOURCES[name]) == indexes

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
            ("gray-ramp-first-and-later.gif", default),
            ("short-gray-ramp-first-and-later.gif", default),
            ("gray-ramp-first-then-global-table.gif", palette),
            ("gray-ramp-after-two-global-table-frames.gif", default),
            ("gray-ramp-after-both-tables.gif", default),
            ("kept-gray-ramp-before-the-global-table.gif", default),
            ("kept-color-table-on-a-gray-canvas.gif", default),
            ("color-tables-on-a-gray-canvas.gif", default),
            ("color-table-on-a-gray-canvas.gif", palette),
            # The default strategy raises when it leaves a gray canvas
            # whose first frame has a transparent color
            ("color-tables-on-a-kept-gray-canvas.gif", palette),
            (
                "color-tables-on-a-gray-canvas-kept-with-index-1.gif",
                palette,
            ),
            ("gray-frames-between-color-tables.gif", default),
            ("gray-ramp-twice-around-the-global-table.gif", default),
            ("color-tables-and-gray-frames-in-turns.gif", default),
            ("background-then-no-disposal.gif", palette),
        ):
            with (
                self.subTest(source=name),
                _gif_palette_frames(SOURCES[name]),
            ):
                assert GifImagePlugin.LOADING_STRATEGY is strategy
            assert GifImagePlugin.LOADING_STRATEGY is default

    def test_pillow_composes_a_transparent_gray_frame_from_11_3_on(self):
        data = SOURCES["gray-ramp-first-and-kept-later.gif"]
        if _PILLOW_COMPOSES_TRANSPARENT_GRAY_FRAMES:
            assert len(decoded_frames(data)) == 3
        else:
            with pytest.raises(ValueError, match="image has no palette"):
                decoded_frames(data)

    def test_the_default_strategy_needs_a_pillow_that_can_follow_it(self):
        # Pillow before 11.3 only stops at a transparent gray frame that
        # comes after the first frame with a palette
        for name, stops_older_pillow in (
            ("gray-ramp-first-and-kept-later.gif", True),
            ("clear-gray-ramp-first-and-kept-later.gif", True),
            ("color-tables-around-a-kept-gray-frame.gif", True),
            ("kept-gray-ramp-before-the-global-table.gif", False),
            ("kept-color-table-on-a-gray-canvas.gif", False),
        ):
            for composed, fit in ((True, False), (False, stops_older_pillow)):
                with (
                    self.subTest(source=name, pillow_composes=composed),
                    mock.patch(
                        "thumbor.engines.pil."
                        "_PILLOW_COMPOSES_TRANSPARENT_GRAY_FRAMES",
                        composed,
                    ),
                ):
                    fits = _gif_tables_fit_a_palette_canvas(SOURCES[name])
                    assert fits is fit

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
            ("gray-ramp-first-and-later.gif", BLACK, GREEN, gray(200)),
            ("short-gray-ramp-first-and-later.gif", BLACK, GREEN, gray(3)),
            ("gray-ramp-first-then-global-table.gif", BLACK, GREEN, BLUE),
        ):
            with self.subTest(source=name):
                frames = await self.frames_of(name, 3)
                assert shown(frames[0], INSIDE_LEFT) == whole
                assert shown(frames[1], INSIDE_LEFT) == left
                assert shown(frames[2], INSIDE_LEFT) == left
                assert shown(frames[2], INSIDE_RIGHT) == right
                assert shown(frames[2], ELSEWHERE) == whole

    @gen_test
    async def test_frames_after_a_gray_first_one_match_full_color(self):
        for name, count in (
            ("gray-ramp-first-and-later.gif", 3),
            ("short-gray-ramp-first-and-later.gif", 3),
            ("gray-ramp-first-then-global-table.gif", 3),
            ("gray-ramp-after-two-global-table-frames.gif", 4),
            ("gray-ramp-after-both-tables.gif", 4),
            ("gray-ramp-twice-around-the-global-table.gif", 4),
            # Pillow 10.4 loses the gray background of the next two on both
            # sides of the comparison, which leaves it the blocks
            ("color-tables-on-a-gray-canvas.gif", 4),
            ("color-table-on-a-gray-canvas.gif", 4),
        ):
            with self.subTest(source=name):
                frames = await self.frames_of(name, count)
                expected = full_color_frames(SOURCES[name])
                assert pixels(frames) == pixels(expected)

    @gen_test
    async def test_a_gray_frame_is_shown_where_both_strategies_left(self):
        last = (await self.frames_of("gray-ramp-after-both-tables.gif", 4))[3]
        assert shown(last, INSIDE_LEFT) == GREEN
        assert shown(last, INSIDE_RIGHT) == MAGENTA
        assert shown(last, INSIDE_BELOW) == gray(200)

    @gen_test
    async def test_a_gray_frame_after_a_transparent_gray_one_is_shown(self):
        name = "kept-gray-ramp-before-the-global-table.gif"
        response = await self.async_fetch(f"/unsafe/{name}")
        assert response.code == 200
        last = decoded_frames(response.body)[-1]
        # Not compared with Pillow's full color decode, which paints the
        # transparent gray frame on the left with the global table too
        assert shown(last, INSIDE_BELOW) == gray(200)
        assert shown(last, ELSEWHERE) == BLACK

    @gen_test
    async def test_a_color_table_after_a_transparent_one_is_shown(self):
        frames = await self.frames_of(
            "kept-color-table-on-a-gray-canvas.gif", 4
        )
        # Not compared with Pillow's full color decode, which shows the
        # first color table, on the left, in grays too
        assert shown(frames[3], INSIDE_RIGHT) == gray(150)
        assert shown(frames[3], INSIDE_BELOW) == MAGENTA

    @gen_test
    async def test_tables_keep_changing_after_the_canvas_is_left(self):
        name = "gray-frames-between-color-tables.gif"
        response = await self.async_fetch(f"/unsafe/{name}")
        assert response.code == 200
        last = decoded_frames(response.body)[-1]
        assert shown(last, INSIDE_BELOW) == gray(150)
        assert shown(last, INSIDE_LEFT) == MAGENTA
        assert shown(last, INSIDE_RIGHT) == gray(200)

    @gray_frames_with_a_transparent_color
    @gen_test
    async def test_a_transparent_gray_frame_is_shown_in_its_grays(self):
        name = "gray-ramp-first-and-kept-later.gif"
        frames = await self.frames_of(name, 3)
        assert shown(frames[2], INSIDE_LEFT) == GREEN
        assert shown(frames[2], INSIDE_RIGHT) == gray(200)
        assert shown(frames[2], ELSEWHERE) == BLACK
        assert pixels(frames) == pixels(full_color_frames(SOURCES[name]))

    @gray_frames_with_a_transparent_color
    @gen_test
    async def test_a_gray_frame_after_a_clear_gray_first_one_is_shown(self):
        frames = await self.frames_of(
            "clear-gray-ramp-first-and-kept-later.gif", 3
        )
        assert shown(frames[2], INSIDE_LEFT) == GREEN
        assert shown(frames[2], INSIDE_RIGHT) == gray(200)
        assert shown(frames[2], ELSEWHERE) == TRANSPARENT

    @gray_frames_with_a_transparent_color
    @gen_test
    async def test_color_tables_around_a_transparent_gray_frame_are_shown(
        self,
    ):
        name = "color-tables-around-a-kept-gray-frame.gif"
        frames = await self.frames_of(name, 4)
        assert shown(frames[3], INSIDE_RIGHT) == gray(150)
        assert shown(frames[3], INSIDE_BELOW) == MAGENTA
        assert pixels(frames) == pixels(full_color_frames(SOURCES[name]))

    @gen_test
    async def test_an_animation_on_a_gray_canvas_is_still_decoded(self):
        frames = await self.frames_of("gray-canvas.gif", 4)
        assert shown(frames[0], ELSEWHERE) == gray(100)
        assert shown(frames[1], INSIDE_LEFT) == gray(150)

    @gen_test
    async def test_a_gray_canvas_shows_a_color_table_after_a_gray_frame(self):
        for name, below in (
            ("color-tables-on-a-gray-canvas.gif", MAGENTA),
            ("color-table-on-a-gray-canvas.gif", gray(200)),
        ):
            with self.subTest(source=name):
                last = (await self.frames_of(name, 4))[3]
                assert shown(last, INSIDE_LEFT) == BLACK
                assert shown(last, INSIDE_RIGHT) == gray(150)
                assert shown(last, INSIDE_BELOW) == below

    @gen_test
    async def test_a_clear_gray_canvas_with_color_tables_is_decoded(self):
        frames = await self.frames_of(
            "color-tables-on-a-kept-gray-canvas.gif", 4
        )
        assert shown(frames[0], ELSEWHERE) == gray(100)
        assert shown(frames[2], INSIDE_RIGHT) == gray(150)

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
