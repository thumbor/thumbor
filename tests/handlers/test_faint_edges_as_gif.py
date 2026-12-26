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

from PIL import Image, ImageDraw, ImageSequence
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config

# Pillow's quantizer splits the alpha of an image in 8 ranges, and a GIF
# clears the pixels that share the first one with the transparent ones. What
# does not fit in the palette that way is split in 4 ranges instead
FAINT = 32
FAINT_AMONG_MANY_COLORS = 64
SIZE = (200, 120)
WHITE, BLACK = 255, 0
OPAQUE = 255
# Clear on the left, then six faint columns, then what a GIF draws
SHADOW = [0] * 40 + [min(255, 5 * column) for column in range(1, 61)]
SHADOW_HEIGHT = 20


def drawing(mode, ink, paper):
    image = Image.new(mode, SIZE, paper)
    draw = ImageDraw.Draw(image)
    draw.ellipse((20, 20, 100, 100), fill=ink)
    draw.rectangle((120, 30, 180, 90), fill=ink)
    draw.line((0, 110, 199, 110), fill=ink, width=3)
    return image


def shadow(mode):
    alpha = Image.new("L", (len(SHADOW), 1))
    alpha.putdata(SHADOW)
    image = Image.new(mode, (len(SHADOW), SHADOW_HEIGHT), BLACK)
    image.putalpha(alpha.resize(image.size, Image.Resampling.NEAREST))
    return image


def many_colors():
    # A pixel in every combination of 4 ranges of each channel takes all the
    # entries of a palette, so the clear pixel shares one with the faint ones
    image = Image.new("RGBA", (32, 16), (BLACK, BLACK, BLACK, 40))
    image.putdata(list(product((40, 104, 168, 232), repeat=4)))
    image.putpixel((31, 15), (BLACK,) * 4)
    return image


def line_art(shift):
    frame = Image.new("P", SIZE, 1)
    frame.putpalette([BLACK] * 3 + [WHITE] * 3)
    draw = ImageDraw.Draw(frame)
    draw.ellipse((20 + shift, 20, 100 + shift, 100), fill=0)
    for left in range(-SIZE[1], SIZE[0], 9):
        draw.line((left + shift, 0, left + shift + 120, 120), fill=0)
    return frame


def saved(image, image_format="PNG", **options):
    buffer = BytesIO()
    image.save(buffer, image_format, **options)
    return buffer.getvalue()


def animation():
    first, *others = [line_art(shift) for shift in (0, 12, 24)]
    return saved(
        first,
        "GIF",
        save_all=True,
        append_images=others,
        transparency=1,
        disposal=2,
        duration=80,
    )


COLORKEYS = {
    "colorkey.png": saved(
        drawing("RGB", (BLACK,) * 3, (WHITE,) * 3),
        transparency=(WHITE,) * 3,
    ),
    "gray-colorkey.png": saved(drawing("L", BLACK, WHITE), transparency=WHITE),
    "one-bit-colorkey.png": saved(drawing("1", BLACK, WHITE), transparency=1),
}
SHADOWS = {
    "shadow.png": saved(shadow("RGBA")),
    "gray-shadow.png": saved(shadow("LA")),
}
MANY_COLORS = saved(many_colors())
VEIL = saved(Image.new("RGBA", (40, 20), (BLACK, BLACK, BLACK, 20)))


class FaintEdgesAsGifTestCase(TestCase):
    preserve_indexed_mode = True
    # The alpha of a 1-bit colorkey goes back to 1 bit for a GIF, dithered,
    # so any of its pixels may be cleared but the opaque ones
    dithered = frozenset({"one-bit-colorkey.png"})

    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        files = COLORKEYS | SHADOWS
        files |= {
            "veil.png": VEIL,
            "many-colors.png": MANY_COLORS,
            "line-art.gif": animation(),
        }
        for name, data in files.items():
            (self.loader_path / name).write_bytes(data)
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            PILLOW_PRESERVE_INDEXED_MODE=self.preserve_indexed_mode,
        )

    async def fetch_alphas(self, path, image_format):
        response = await self.async_fetch(f"/unsafe/{path}")
        assert response.code == 200
        with Image.open(BytesIO(response.body)) as result:
            assert result.format == image_format
            return [
                frame.convert("RGBA").getchannel("A").tobytes()
                for frame in ImageSequence.Iterator(result)
            ]

    async def assert_gif_clears_what_is_clear(
        self, path, frames=1, faint=FAINT
    ):
        as_png = await self.fetch_alphas(path % "png", "PNG")
        as_gif = await self.fetch_alphas(path % "gif", "GIF")
        assert len(as_gif) == frames
        assert len(as_png) == frames
        for gif_frame, png_frame in zip(as_gif, as_png):
            cleared = {at for at, alpha in enumerate(gif_frame) if not alpha}
            clear = {at for at, alpha in enumerate(png_frame) if not alpha}
            drawn = {
                at for at, alpha in enumerate(png_frame) if alpha >= faint
            }
            assert clear
            assert clear <= cleared
            assert not cleared & drawn

    @gen_test
    async def test_resized_colorkey_keeps_its_hole_as_gif(self):
        for name in COLORKEYS:
            faint = OPAQUE if name in self.dithered else FAINT

            for size in ("100x60", "50x30"):
                with self.subTest(source=name, size=size):
                    await self.assert_gif_clears_what_is_clear(
                        f"{size}/filters:format(%s)/{name}", faint=faint
                    )

    @gen_test
    async def test_shadow_keeps_what_is_clear_around_it_as_gif(self):
        for name in SHADOWS:
            with self.subTest(source=name):
                await self.assert_gif_clears_what_is_clear(
                    f"filters:format(%s)/{name}"
                )

    @gen_test
    async def test_clear_pixel_of_an_image_of_many_colors_is_cleared(self):
        await self.assert_gif_clears_what_is_clear(
            "filters:format(%s)/many-colors.png",
            faint=FAINT_AMONG_MANY_COLORS,
        )

    @gen_test
    async def test_resized_animation_keeps_the_hole_of_every_frame(self):
        await self.assert_gif_clears_what_is_clear(
            "100x60/filters:format(%s)/line-art.gif", frames=3
        )

    @gen_test
    async def test_faint_pixels_are_cleared_only_along_with_clear_ones(self):
        (veil,) = await self.fetch_alphas(
            "filters:format(gif)/veil.png", "GIF"
        )
        (shade,) = await self.fetch_alphas(
            "filters:format(gif)/shadow.png", "GIF"
        )
        assert set(veil) == {255}
        assert shade == SHADOW_HEIGHT * bytes(
            255 if level >= FAINT else 0 for level in SHADOW
        )


class FaintEdgesAsGifFromFullColorTestCase(FaintEdgesAsGifTestCase):
    preserve_indexed_mode = False
    dithered = frozenset()
