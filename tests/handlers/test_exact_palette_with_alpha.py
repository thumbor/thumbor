# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp

from PIL import Image, ImageDraw
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.context import Context
from thumbor.engines.pil import Engine

# Neighbors one level apart: Pillow's RGBA quantizer keeps one color for
# every 16 levels of each channel
COLORS = [(level, 255 - level, 128) for level in range(256)]
GRAYS = list(range(100, 148))
CLEAR = (0, 0, 0, 0)
GIF, PNG = "image/gif", "image/png"
COMMENT = b"a comment"
COPYRIGHT_TAG, COPYRIGHT = 0x8298, "ACME"
PIXEL_FILTER = "filters:brightness(0)"


def rows(*lines):
    image = Image.new("RGBA", (len(lines[0]), len(lines)))
    image.putdata([pixel for line in lines for pixel in line])
    return image


def with_alpha(colors, alpha):
    return [color + (alpha,) for color in colors]


def hidden(count, seed):
    return [(x, 7 * x % 256, seed, 0) for x in range(count)]


def shown(image, alpha=None):
    # What a viewer shows: the color under a clear pixel is not seen
    picture = image.convert("RGBA")
    alpha = alpha or picture.getchannel("A")
    picture.putalpha(alpha)
    picture.paste(CLEAR, mask=alpha.point(lambda level: 0 if level else 255))
    return picture.tobytes()


def drawn_by_pillow(image):
    # The pixels Pillow's GIF writer draws: all but those of the first
    # entry with no alpha of the palette it quantizes the image to
    quantized = image.convert("P", palette=Image.Palette.ADAPTIVE)
    clear = next(
        entry
        for rgba, entry in quantized.palette.colors.items()
        if rgba[3] == 0
    )
    return Image.frombytes("L", image.size, quantized.tobytes()).point(
        lambda entry: 0 if entry == clear else 255
    )


def soft_disc():
    # Stripes of neighbor colors under a disc with every level of alpha
    # on its edge. The edge starts over the color of the first clear pixel,
    # where Pillow's quantizer takes the faintest pixels for clear ones
    large = Image.new("L", (800, 256), 0)
    ImageDraw.Draw(large).ellipse((8, 16, 720, 240), fill=255)
    image = rows(*[with_alpha(COLORS[:200], 255)] * 64)
    image.putalpha(large.resize(image.size, Image.Resampling.BILINEAR))
    return image


def colors_and_clear(colors):
    return rows(with_alpha(colors, 255) + hidden(1, 9))


def gray_colorkey():
    image = Image.new("L", (len(GRAYS), 4))
    image.putdata(GRAYS * 4)
    image.info["transparency"] = GRAYS[-1]
    return image


def gray_table(alphas):
    image = Image.new("P", (len(GRAYS), 4))
    image.putpalette([gray for gray in GRAYS for _ in range(3)])
    image.putdata(list(range(len(GRAYS))) * 4)
    image.info["transparency"] = bytes(
        alphas[entry % len(alphas)] for entry in range(len(GRAYS))
    )
    exif = Image.Exif()
    exif[COPYRIGHT_TAG] = COPYRIGHT
    image.info["exif"] = exif.tobytes()
    return image


def two_alphas_table():
    # Every entry of the palette is taken: one more alpha level, such as
    # that of a corner cut out of the image, is one entry too many
    colors = COLORS[:128]
    image = Image.new("P", (len(colors), 8))
    image.putpalette([band for color in colors for band in color] * 2)
    image.putdata(
        list(range(len(colors))) * 4 + list(range(len(colors), 256)) * 4
    )
    image.info["transparency"] = bytes([255] * len(colors) + [128] * 128)
    return image


def color_table():
    colors = COLORS[:200]
    image = Image.new("P", (len(colors), 4))
    image.putpalette([band for color in colors for band in color])
    image.putdata(list(range(len(colors))) * 4)
    image.info["transparency"] = len(colors) - 1
    image.info["comment"] = COMMENT
    return image


def faint_and_clear():
    # Pillow's quantizer merges these faint pixels with the clear ones, in
    # an entry that is left with some alpha, so it draws all of them
    pixels = [
        COLORS[position * 3 % 10] + ((255, 0, 3, 128)[position % 4],)
        for position in range(256)
    ]
    return rows(*[pixels[line * 32 : line * 32 + 32] for line in range(8)])


SOURCES = {
    "gray_colorkey.png": gray_colorkey(),
    "gray_table.png": gray_table((255, 128, 0, 1)),
    "gray_holes.png": gray_table((255, 255, 0)),
    "color_table.gif": color_table(),
    "two_alphas_table.png": two_alphas_table(),
    "colors.png": rows(
        with_alpha(COLORS[:200], 255), hidden(200, 40), hidden(200, 80)
    ),
    "soft_disc.png": soft_disc(),
    "faint_and_clear.png": faint_and_clear(),
    "full_palette.png": colors_and_clear(COLORS[:255]),
    "one_color_too_many.png": colors_and_clear(COLORS),
    "opaque.png": rows(with_alpha(COLORS, 255)),
    "clear.png": rows(hidden(8, 40), hidden(8, 80)),
}


class ExactPaletteWithAlphaTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        for name, image in SOURCES.items():
            image.save(self.loader_path / name, **image.info)
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            PRESERVE_EXIF_COPYRIGHT_INFO=True,
        )

    async def answer(self, url, content_type):
        response = await self.async_fetch(f"/unsafe/{url}")
        assert response.code == 200
        assert response.headers["Content-Type"] == content_type
        return Image.open(BytesIO(response.body))

    @gen_test
    async def test_gif_keeps_the_grays_of_a_colorkey_after_a_pixel_filter(
        self,
    ):
        name = "gray_colorkey.png"

        answer = await self.answer(f"{PIXEL_FILTER}:format(gif)/{name}", GIF)

        assert shown(answer) == shown(SOURCES[name])

    @gen_test
    async def test_gif_keeps_the_colors_that_fit_in_its_palette(self):
        for name in ("colors.png", "full_palette.png", "clear.png"):
            for filters in ("format(gif)", f"{PIXEL_FILTER[8:]}:format(gif)"):
                with self.subTest(source=name, filters=filters):
                    answer = await self.answer(
                        f"filters:{filters}/{name}", GIF
                    )

                    assert shown(answer) == shown(SOURCES[name])

    @gen_test
    async def test_gif_clears_the_pixels_that_the_quantizer_of_pillow_clears(
        self,
    ):
        name = "soft_disc.png"
        drawn = drawn_by_pillow(SOURCES[name])

        answer = await self.answer(f"filters:format(gif)/{name}", GIF)

        assert (
            drawn.tobytes()
            != SOURCES[name]
            .getchannel("A")
            .point(lambda level: 255 if level else 0)
            .tobytes()
        )
        assert shown(answer) == shown(SOURCES[name], drawn)

    @gen_test
    async def test_gif_of_an_image_without_clear_pixels_names_no_clear_entry(
        self,
    ):
        name = "opaque.png"

        answer = await self.answer(f"filters:format(gif)/{name}", GIF)

        assert "transparency" not in answer.info
        assert shown(answer) == shown(SOURCES[name])

    @gen_test
    async def test_gif_of_more_colors_than_its_palette_holds_is_quantized(
        self,
    ):
        name = "one_color_too_many.png"

        answer = await self.answer(f"filters:format(gif)/{name}", GIF)

        clear = answer.convert("RGBA").getchannel("A").tobytes()
        assert clear == SOURCES[name].getchannel("A").tobytes()
        assert shown(answer) != shown(SOURCES[name])

    @gen_test
    async def test_gif_keeps_the_colors_of_a_palette_source_after_a_filter(
        self,
    ):
        for name in ("gray_holes.png", "color_table.gif"):
            with self.subTest(source=name):
                answer = await self.answer(
                    f"{PIXEL_FILTER}:format(gif)/{name}", GIF
                )

                assert shown(answer) == shown(SOURCES[name])

    @gen_test
    async def test_png_keeps_colors_and_alpha_of_a_palette_source_after_a_filter(
        self,
    ):
        name = "gray_table.png"

        for filters in ("filters:grayscale()", PIXEL_FILTER):
            with self.subTest(filters=filters):
                answer = await self.answer(f"{filters}/{name}", PNG)

                assert answer.mode == "P"
                assert shown(answer) == shown(SOURCES[name])

    @gen_test
    async def test_gif_takes_the_colors_of_a_palette_source_for_any_alpha(
        self,
    ):
        name = "two_alphas_table.png"
        inside = (8, 0, 120, 8)

        answer = await self.answer(
            f"filters:round_corner(4,0,0,0,1):format(gif)/{name}", GIF
        )

        assert answer.convert("RGBA").getpixel((0, 0))[3] == 0
        drawn = SOURCES[name].convert("RGB").crop(inside)
        assert shown(answer.crop(inside)) == shown(drawn)

    @gen_test
    async def test_gif_clear_entry_holds_a_color_from_under_a_clear_pixel(
        self,
    ):
        answer = await self.answer("filters:format(gif)/full_palette.png", GIF)

        entry = answer.info["transparency"]
        assert answer.getpalette()[entry * 3 : entry * 3 + 3] == [0, 0, 9]

    @gen_test
    async def test_gif_draws_in_one_color_the_clear_pixels_that_pillow_draws(
        self,
    ):
        name = "faint_and_clear.png"
        clear = (
            SOURCES[name]
            .getchannel("A")
            .point(lambda level: 0 if level else 255)
        )

        answer = await self.answer(f"filters:format(gif)/{name}", GIF)

        assert "transparency" not in answer.info
        colors = answer.convert("RGB").getcolors(256)
        assert len(colors) == 10
        under = Image.composite(
            answer.convert("RGB"), Image.new("RGB", answer.size), clear
        )
        assert len(under.getcolors()) == 2

    @gen_test
    async def test_gif_keeps_its_comment(self):
        answer = await self.answer(f"{PIXEL_FILTER}/color_table.gif", GIF)

        assert answer.info["comment"] == COMMENT

    @gen_test
    async def test_png_keeps_its_copyright(self):
        answer = await self.answer(f"{PIXEL_FILTER}/gray_table.png", PNG)

        assert answer.mode == "P"
        assert answer.getexif()[COPYRIGHT_TAG] == COPYRIGHT

    def test_png_takes_its_alpha_from_the_pixels_over_a_table_left_in_info(
        self,
    ):
        name = "gray_table.png"
        engine = Engine(Context(config=self.get_config()))
        engine.load((self.loader_path / name).read_bytes(), ".png")
        # Pillow drops the table as it converts, a filter may not
        table = engine.image.info["transparency"]
        engine.image = engine.image.convert("RGBA")
        engine.image.info["transparency"] = bytes(len(table))

        answer = Image.open(BytesIO(engine.read(".png")))

        assert answer.mode == "P"
        assert shown(answer) == shown(SOURCES[name])

    def test_palette_source_left_premultiplied_by_a_filter_keeps_its_colors(
        self,
    ):
        name = "colors.png"
        for extension in (".gif", ".png"):
            with self.subTest(extension=extension):
                engine = Engine(Context(config=self.get_config()))
                engine.load((self.loader_path / name).read_bytes(), ".png")
                engine.original_mode = "P"
                engine.image = engine.image.convert("RGBa")

                answer = Image.open(BytesIO(engine.read(extension)))

                assert answer.mode == "P"
                assert shown(answer) == shown(SOURCES[name])
