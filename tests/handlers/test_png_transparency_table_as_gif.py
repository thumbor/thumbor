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
from zlib import crc32

from PIL import Image
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config

YELLOW, RED, GREEN, BLUE = (255, 255, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255)
COLORS = [YELLOW, RED, GREEN, BLUE]
CLEAR, NEARLY_CLEAR, HALF_CLEAR, OPAQUE = 0, 1, 128, 255
STRIPE = 4
FIXTURE = "paletted-transparent.png"
FIXTURES = Path(__file__).parent.parent / "fixtures" / "images"


def png(alphas, unpainted=0):
    # One stripe for each of the last four entries of the palette
    image = Image.new("P", (STRIPE * len(COLORS), STRIPE))
    image.putpalette(
        bytes(unpainted * 3)
        + bytes(value for color in COLORS for value in color)
    )
    for stripe in range(len(COLORS)):
        image.paste(
            unpainted + stripe,
            (stripe * STRIPE, 0, (stripe + 1) * STRIPE, STRIPE),
        )
    buffer = BytesIO()
    image.save(buffer, "PNG", transparency=bytes(alphas))
    return buffer.getvalue()


def with_table(data, table):
    # Pillow cuts the table it writes at the size of the palette
    start = data.index(b"tRNS") - 4
    size = int.from_bytes(data[start : start + 4], "big")
    chunk = b"tRNS" + bytes(table)
    return (
        data[:start]
        + len(table).to_bytes(4, "big")
        + chunk
        + crc32(chunk).to_bytes(4, "big")
        + data[start + size + 12 :]
    )


def with_table_after_the_pixels(data):
    start = data.index(b"tRNS") - 4
    size = int.from_bytes(data[start : start + 4], "big")
    table = data[start : start + size + 12]
    end = data.index(b"IEND") - 4
    return data[:start] + data[start + len(table) : end] + table + data[end:]


CLEAR_AND_PARTLY_CLEAR = "clear-and-partly-clear-entries.png"
TABLE_LONGER_THAN_ANY_PALETTE = "table-longer-than-any-palette.png"
CLEAR_TO_OPAQUE = [CLEAR, NEARLY_CLEAR, HALF_CLEAR, OPAQUE]
# Each PNG with what its four stripes show in a GIF, None for a clear one
SOURCES = {
    "clear-entries.png": (
        png([CLEAR, CLEAR, OPAQUE, CLEAR]),
        [None, None, GREEN, None],
    ),
    CLEAR_AND_PARTLY_CLEAR: (
        png(CLEAR_TO_OPAQUE),
        [None, RED, GREEN, BLUE],
    ),
    "partly-clear-entries.png": (
        png([NEARLY_CLEAR, HALF_CLEAR, OPAQUE, OPAQUE]),
        COLORS,
    ),
    "opaque-entries.png": (png([OPAQUE] * 4), COLORS),
    # No alpha at all, which Pillow's GIF writer takes for the entry 0
    "empty-table.png": (with_table(png([OPAQUE] * 4), []), COLORS),
    "table-after-the-pixels.png": (
        with_table_after_the_pixels(png(CLEAR_TO_OPAQUE)),
        [None, RED, GREEN, BLUE],
    ),
    "table-shorter-than-the-palette.png": (
        png([OPAQUE, CLEAR, CLEAR]),
        [YELLOW, None, None, BLUE],
    ),
    # Pillow's GIF writer trims a palette that has entries nobody paints,
    # and then it drops the table instead of raising
    "entries-nobody-paints.png": (
        png([OPAQUE] * 252 + [CLEAR, OPAQUE, CLEAR, CLEAR], unpainted=252),
        [None, RED, None, None],
    ),
    # A palette has at most 256 entries, so a longer table is damaged and
    # is ignored whole, the alphas of the entries the palette has included
    TABLE_LONGER_THAN_ANY_PALETTE: (
        with_table(png([OPAQUE] * 4), [CLEAR, OPAQUE] * 129),
        COLORS,
    ),
}
# Pillow reads a table whose only clear entry is the 256th as its index,
# and one whose only clear entry is the 281st as an index no palette has
LAST_ENTRY_CLEAR = "last-entry-of-a-full-palette-clear.png"
CLEAR_ENTRY_PAST_ANY_PALETTE = "clear-entry-past-any-palette.png"
DAMAGED_SOURCES = {
    TABLE_LONGER_THAN_ANY_PALETTE: SOURCES[TABLE_LONGER_THAN_ANY_PALETTE][0],
    CLEAR_ENTRY_PAST_ANY_PALETTE: with_table(
        png([OPAQUE] * 4), [OPAQUE] * 280 + [CLEAR]
    ),
}


def holds_a_table(data):
    with Image.open(BytesIO(data)) as image:
        image.load()
        return image.mode == "P" and isinstance(
            image.info["transparency"], bytes
        )


def stripes_with_alpha(data):
    with Image.open(BytesIO(data)) as image:
        middle = STRIPE // 2
        return [
            image.convert("RGBA").getpixel((x, middle))
            for x in range(middle, image.width, STRIPE)
        ]


def stripes(data):
    return [
        None if pixel[3] == 0 else pixel[:3]
        for pixel in stripes_with_alpha(data)
    ]


def is_opaque(data):
    with Image.open(BytesIO(data)) as image:
        alphas = image.convert("RGBA").getchannel("A")

    return alphas.getextrema() == (255, 255)


def as_a_gif_holds_it(data):
    # A GIF pixel is either opaque or clear, and a clear one has no color
    with Image.open(BytesIO(data)) as image:
        rgba = image.convert("RGBA")
    opaque = rgba.getchannel("A").point(lambda alpha: 255 if alpha else 0)
    held = Image.new("RGBA", rgba.size)
    held.paste(rgba.convert("RGB"), mask=opaque)

    return held.tobytes()


class PngTransparencyTableAsGifTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        for name, (data, _) in SOURCES.items():
            (self.loader_path / name).write_bytes(data)
        for name, data in DAMAGED_SOURCES.items():
            (self.loader_path / name).write_bytes(data)
        (self.loader_path / LAST_ENTRY_CLEAR).write_bytes(
            png([OPAQUE] * 255 + [CLEAR], unpainted=252)
        )
        copy(FIXTURES / FIXTURE, self.loader_path)
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    async def as_gif(self, name, transform=""):
        response = await self.async_fetch(
            f"/unsafe/{transform}filters:format(gif)/{name}"
        )
        assert response.code == 200
        assert response.headers["Content-Type"] == "image/gif"
        return response.body

    @gen_test
    async def test_gif_of_a_png_with_a_transparency_table(self):
        for name, (data, shown) in SOURCES.items():
            with self.subTest(source=name):
                assert holds_a_table(data)
                assert stripes(await self.as_gif(name)) == shown

    @gen_test
    async def test_gif_of_a_flipped_png_with_a_transparency_table(self):
        for name, (data, shown) in SOURCES.items():
            with self.subTest(source=name):
                assert holds_a_table(data)
                assert stripes(await self.as_gif(name, "-0x0/")) == shown[::-1]

    @gen_test
    async def test_only_the_gif_gives_up_the_partly_clear_entries(self):
        assert stripes(await self.as_gif(CLEAR_AND_PARTLY_CLEAR)) == [
            None,
            RED,
            GREEN,
            BLUE,
        ]
        response = await self.async_fetch(
            f"/unsafe/filters:format(png)/{CLEAR_AND_PARTLY_CLEAR}"
        )
        assert response.code == 200
        assert stripes_with_alpha(response.body) == [
            color + (alpha,) for color, alpha in zip(COLORS, CLEAR_TO_OPAQUE)
        ]

    @gen_test
    async def test_gif_of_a_png_with_most_entries_partly_clear(self):
        source = (FIXTURES / FIXTURE).read_bytes()
        assert holds_a_table(source)
        gif = await self.as_gif(FIXTURE)
        assert as_a_gif_holds_it(gif) == as_a_gif_holds_it(source)

    @gen_test
    async def test_a_table_longer_than_any_palette_is_ignored(self):
        for name in DAMAGED_SOURCES:
            for transform in (
                "",
                "8x2/",
                "trim/",
                "filters:brightness(10)/",
                "filters:format(webp)/",
                "filters:format(gif)/",
            ):
                with self.subTest(source=name, transform=transform):
                    response = await self.async_fetch(
                        f"/unsafe/{transform}{name}"
                    )

                    assert response.code == 200
                    assert is_opaque(response.body)

    @gen_test
    async def test_a_clear_last_entry_of_a_full_palette_is_kept(self):
        with Image.open(self.loader_path / LAST_ENTRY_CLEAR) as image:
            assert image.info["transparency"] == 255

        gif = await self.as_gif(LAST_ENTRY_CLEAR)

        assert stripes(gif) == [YELLOW, RED, GREEN, None]

    @gen_test
    async def test_a_gray_colorkey_above_255_is_not_a_damaged_table(self):
        source = BytesIO()
        Image.new("I;16", (4, 4), 40000).save(
            source, "PNG", transparency=40000
        )
        (self.loader_path / "gray.png").write_bytes(source.getvalue())

        response = await self.async_fetch("/unsafe/gray.png")

        assert response.code == 200
        with Image.open(BytesIO(response.body)) as image:
            assert image.info["transparency"] == 40000
