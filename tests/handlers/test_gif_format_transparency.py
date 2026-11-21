# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from itertools import product
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp
from unittest import mock

from PIL import GifImagePlugin, Image, ImageSequence
from tornado.testing import gen_test

from tests.base import AVIF_AVAILABLE, HEIF_AVAILABLE, TestCase
from thumbor.config import Config

TABLE = ((0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255))


def l_shaped_gif(frames, local_tables=False, canvas=None):
    # Pillow's GIF writer picks the color tables and the transparent entry
    # of every frame itself, so the blocks are put together here. The shape
    # is not a rectangle because libwebp stores an opaque rectangle alone,
    # with no alpha, and Pillow reads such a WebP back as opaque
    blocks = []
    for colors, transparent, ink in frames:
        fill = transparent if canvas is None else canvas
        frame = Image.new("P", (32, 16), fill)
        frame.putpalette([channel for color in colors for channel in color])
        frame.paste(ink, (8, 4, 24, 8))
        frame.paste(ink, (8, 8, 16, 12))
        if not blocks:
            header, _ = GifImagePlugin.getheader(frame, info={"duration": 100})
            blocks += header
        blocks += GifImagePlugin.getdata(
            frame,
            duration=100,
            transparency=transparent,
            disposal=2,
            include_color_table=local_tables,
        )
    return b"".join(blocks) + b";"


SOURCES = {
    "shared-table.gif": {"frames": [(TABLE, 0, ink) for ink in (1, 2, 3)]},
    "local-tables.gif": {
        "frames": [((TABLE[0], color), 0, 1) for color in TABLE[1:]],
        "local_tables": True,
    },
    "moving-entry.gif": {
        "frames": [(TABLE, 0, 1), (TABLE, 0, 2), (TABLE, 1, 3)]
    },
    # The transparent entry is past the four colors of the table
    "entry-past-the-table.gif": {
        "frames": [(TABLE, 255, ink) for ink in (1, 2, 3)]
    },
}

# The same entry, which no frame paints: the canvas is opaque
UNPAINTED = {
    "unpainted-entry-past-the-table.gif": {
        "frames": [(TABLE, 255, ink) for ink in (1, 2, 3)],
        "canvas": 0,
    },
}


class GifFormatTransparencyTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        for name, options in (SOURCES | UNPAINTED).items():
            (self.loader_path / name).write_bytes(l_shaped_gif(**options))
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    @gen_test
    async def test_formats_without_a_palette_keep_the_transparency(self):
        # The frames are marked in place, and max_bytes() has them read a
        # second time, which the handler only does for WebP
        chains = ["format(webp)", "format(webp):max_bytes(1)"]
        if AVIF_AVAILABLE:
            chains.append("format(avif)")
        if HEIF_AVAILABLE:
            chains.append("format(heic)")
        for name, filters in product(SOURCES, chains):
            with self.subTest(source=name, filters=filters):
                response = await self.async_fetch(
                    f"/unsafe/filters:{filters}/{name}"
                )
                assert response.code == 200
                with Image.open(BytesIO(response.body)) as result:
                    frames = [
                        frame.convert("RGBA")
                        for frame in ImageSequence.Iterator(result)
                    ]
                assert len(frames) == 3
                for color, frame in zip(TABLE[1:], frames):
                    shape = frame.getpixel((12, 6))
                    assert shape.index(max(shape[:3])) == color.index(255)
                    assert shape[3] > 127
                    assert frame.getpixel((20, 10))[3] < 128
                    assert frame.getpixel((0, 0))[3] < 128

    @gen_test
    async def test_png_keeps_the_colors_and_transparency_of_every_frame(self):
        for name in SOURCES:
            with self.subTest(source=name):
                response = await self.async_fetch(
                    f"/unsafe/filters:format(png)/{name}"
                )
                assert response.code == 200
                with Image.open(BytesIO(response.body)) as result:
                    frames = [
                        frame.convert("RGBA")
                        for frame in ImageSequence.Iterator(result)
                    ]
                assert len(frames) == 3
                for color, frame in zip(TABLE[1:], frames):
                    assert frame.getpixel((12, 6)) == color + (255,)
                    assert frame.getpixel((20, 10))[3] == 0
                    assert frame.getpixel((0, 0))[3] == 0

    @gen_test
    async def test_png_gets_a_palette_only_when_the_frames_share_it(self):
        # Pillow 13 converts such frames itself, which would hide a writer
        # that got them as they were loaded
        for name, modes in (
            ("shared-table.gif", {"P"}),
            ("local-tables.gif", {"RGBA"}),
            ("moving-entry.gif", {"RGBA"}),
            ("entry-past-the-table.gif", {"RGBA"}),
            ("unpainted-entry-past-the-table.gif", {"P"}),
        ):
            with (
                self.subTest(source=name),
                mock.patch.object(
                    Image.Image,
                    "save",
                    autospec=True,
                    side_effect=Image.Image.save,
                ) as save,
            ):
                response = await self.async_fetch(
                    f"/unsafe/filters:format(png)/{name}"
                )
                assert response.code == 200
                (first, *_), options = save.call_args
                frames = [first, *options["append_images"]]
                assert len(frames) == 3
                assert {frame.mode for frame in frames} == modes
