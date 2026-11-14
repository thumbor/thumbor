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
from zlib import compress, crc32

from PIL import Image
from PIL import __version__ as PILLOW_VERSION
from tornado.testing import gen_test

from tests.base import (
    TestCase,
    skip_unless_avif,
    skip_unless_heif,
    skip_unless_jxl,
)
from thumbor.config import Config

SIZE = (48, 32)
HOLE = (16, 8, 32, 24)
GRAY, GRAY_KEY = 200, 40
ORANGE, GREEN_KEY = (230, 120, 20), (10, 200, 30)
# No other sample has the high byte of the colorkey
DEEP_GRAY, DEEP_KEY = 0xC0FF, 0x1388
# Same high byte as the colorkey, so the gray level alone does not tell
# the two apart once the image has 8 bits
NEIGHBOR_GRAY = 0x13FF
DEEP_ORANGE, BLACK = (0xE6FF, 0x7800, 0x1400), (0, 0, 0)
# No pixel has it, but its low bytes are the ones of black
DEEP_KEY_LIKE_BLACK = (0x0100, 0, 0)
# No pixel has it either, but it is what Pillow reads the other as in 8 bits
LOW_KEY, READ_AS_LOW_KEY = (1, 0, 0), (0x0100, 0, 0)
# The writers are lossy
TOLERANCE = 16
# Pillow before 12.1 reads the white colorkey of a 1-bit PNG as a sample no
# pixel has, and shows the image opaque
SEES_A_WHITE_COLORKEY = tuple(
    int(part) for part in PILLOW_VERSION.split(".")[:2]
) >= (12, 1)


def png(image, **options):
    buffer = BytesIO()
    image.save(buffer, "PNG", **options)
    return buffer.getvalue()


def with_a_hole(mode, color, hole_color):
    image = Image.new(mode, SIZE, color)
    image.paste(hole_color, HOLE)
    return image


def palette_with_a_hole():
    image = with_a_hole("P", 0, 1)
    image.putpalette(ORANGE + GREEN_KEY)
    return image


THE_HOLE = with_a_hole("L", 0, 255).tobytes()
NO_HOLE = Image.new("L", SIZE, 0).tobytes()


def gray_16_bits(sample, hole_sample):
    samples = b"".join(
        pack("<H", hole_sample if inside else sample) for inside in THE_HOLE
    )
    return Image.frombytes("I;16", SIZE, samples)


def chunk(name, data):
    return pack(">I", len(data)) + name + data + pack(">I", crc32(name + data))


def rgb_16_bits(color, hole_color, colorkey):
    # Pillow reads 16-bit RGB, as 8-bit, but does not write it
    width, height = SIZE
    rows = b"".join(
        b"\0"
        + b"".join(
            pack(">3H", *(hole_color if inside else color))
            for inside in THE_HOLE[row * width : (row + 1) * width]
        )
        for row in range(height)
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", pack(">IIBBBBB", width, height, 16, 2, 0, 0, 0))
        + chunk(b"tRNS", pack(">3H", *colorkey))
        + chunk(b"IDAT", compress(rows))
        + chunk(b"IEND", b"")
    )


# Each PNG with the color of its opaque pixels in the 8-bit formats
EIGHT_BITS = {
    "gray.png": (
        png(with_a_hole("L", GRAY, GRAY_KEY), transparency=GRAY_KEY),
        (GRAY, GRAY, GRAY),
    ),
    "rgb.png": (
        png(with_a_hole("RGB", ORANGE, GREEN_KEY), transparency=GREEN_KEY),
        ORANGE,
    ),
    "black-and-white-black-key.png": (
        png(with_a_hole("1", 1, 0), transparency=0),
        (255, 255, 255),
    ),
    "black-and-white-white-key.png": (
        png(with_a_hole("1", 0, 1), transparency=1),
        (0, 0, 0),
    ),
}
SIXTEEN_BITS = {
    "gray-16-bits.png": (
        png(gray_16_bits(DEEP_GRAY, DEEP_KEY), transparency=DEEP_KEY),
        (0xC0, 0xC0, 0xC0),
    ),
    "gray-16-bits-neighbor.png": (
        png(gray_16_bits(NEIGHBOR_GRAY, DEEP_KEY), transparency=DEEP_KEY),
        (0x13, 0x13, 0x13),
    ),
}
IN_USE = {**EIGHT_BITS, **SIXTEEN_BITS}
# A palette names its transparent entry the same way and never lost it
PALETTE = {"palette.png": (png(palette_with_a_hole(), transparency=1), ORANGE)}
# The colorkey is a sample no pixel has
UNUSED = "gray-unused-key.png"
UNUSED_16_BITS = "gray-16-bits-unused-key.png"
UNUSED_RGB_16_BITS = "rgb-16-bits-unused-key.png"
UNUSED_RGB_16_BITS_LOW = "rgb-16-bits-unused-low-key.png"
NOT_IN_USE = {
    UNUSED: png(Image.new("L", SIZE, GRAY), transparency=GRAY_KEY),
    UNUSED_16_BITS: png(
        gray_16_bits(DEEP_GRAY, DEEP_GRAY), transparency=DEEP_KEY
    ),
    UNUSED_RGB_16_BITS: rgb_16_bits(DEEP_ORANGE, BLACK, DEEP_KEY_LIKE_BLACK),
    UNUSED_RGB_16_BITS_LOW: rgb_16_bits(DEEP_ORANGE, READ_AS_LOW_KEY, LOW_KEY),
}
SOURCES = {
    **{name: data for name, (data, _) in {**IN_USE, **PALETTE}.items()},
    **NOT_IN_USE,
}


def has_a_white_colorkey(image):
    return image.mode == "1" and image.info.get("transparency") == 1


def white_pixels(image):
    return image.convert("L").tobytes()


def transparent_pixels(data):
    with Image.open(BytesIO(data)) as image:
        if not SEES_A_WHITE_COLORKEY and has_a_white_colorkey(image):
            return white_pixels(image)
        alpha = image.convert("RGBA").getchannel("A")

    return alpha.point(lambda value: 255 * (value < 128)).tobytes()


def mode_and_colorkey(data):
    with Image.open(BytesIO(data)) as image:
        return image.mode, "transparency" in image.info


def opaque_color(data):
    with Image.open(BytesIO(data)) as image:
        return image.convert("RGB").getpixel((4, 4))


def close_to(color, expected):
    return TOLERANCE >= max(
        abs(value - wanted) for value, wanted in zip(color, expected)
    )


class PngColorkeyAsWebpAvifAndHeifTestCase(TestCase):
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

    async def answer(self, name, extension, content_type):
        response = await self.async_fetch(
            f"/unsafe/filters:format({extension})/{name}"
        )
        assert response.code == 200
        assert response.headers["Content-Type"] == content_type
        return response.body

    async def keeps_the_hole(self, extension, content_type):
        for name, (_, color) in {**IN_USE, **PALETTE}.items():
            with self.subTest(source=name):
                body = await self.answer(name, extension, content_type)
                assert transparent_pixels(body) == THE_HOLE
                assert close_to(opaque_color(body), color)

    def test_the_sources_have_transparency_and_no_alpha_channel(self):
        for name, data in SOURCES.items():
            with self.subTest(source=name):
                with Image.open(BytesIO(data)) as image:
                    assert image.mode in ("1", "L", "RGB", "I;16", "P")
                    assert "transparency" in image.info

    @gen_test
    async def test_png_keeps_the_hole(self):
        # A 16-bit PNG still has a colorkey, which Pillow drops when it
        # converts the image. A PNG holds a colorkey, so it keeps one
        for name, (data, _) in EIGHT_BITS.items():
            with self.subTest(source=name):
                body = await self.answer(name, "png", "image/png")
                assert transparent_pixels(body) == THE_HOLE
                assert mode_and_colorkey(body) == mode_and_colorkey(data)

    @gen_test
    async def test_webp_keeps_the_hole(self):
        await self.keeps_the_hole("webp", "image/webp")

    @skip_unless_avif
    @gen_test
    async def test_avif_keeps_the_hole(self):
        await self.keeps_the_hole("avif", "image/avif")

    @skip_unless_heif
    @gen_test
    async def test_heif_keeps_the_hole(self):
        await self.keeps_the_hole("heic", "image/heif")

    @skip_unless_jxl
    @gen_test
    async def test_jxl_keeps_the_hole(self):
        await self.keeps_the_hole("jxl", "image/jxl")

    @gen_test
    async def test_webp_has_no_hole_for_a_colorkey_no_pixel_has(self):
        for name in NOT_IN_USE:
            with self.subTest(source=name):
                body = await self.answer(name, "webp", "image/webp")
                assert transparent_pixels(body) == NO_HOLE

    @skip_unless_avif
    @gen_test
    async def test_avif_gets_no_alpha_for_a_colorkey_no_pixel_has(self):
        for name in NOT_IN_USE:
            with self.subTest(source=name):
                body = await self.answer(name, "avif", "image/avif")
                with Image.open(BytesIO(body)) as image:
                    assert not image.has_transparency_data

    @skip_unless_jxl
    @gen_test
    async def test_jxl_gets_no_alpha_for_a_colorkey_no_pixel_has(self):
        for name in NOT_IN_USE:
            with self.subTest(source=name):
                body = await self.answer(name, "jxl", "image/jxl")
                with Image.open(BytesIO(body)) as image:
                    assert not image.has_transparency_data

    @skip_unless_heif
    @gen_test
    async def test_heif_gets_no_alpha_for_a_colorkey_no_pixel_has(self):
        for name in (UNUSED, UNUSED_RGB_16_BITS, UNUSED_RGB_16_BITS_LOW):
            with self.subTest(source=name):
                body = await self.answer(name, "heic", "image/heif")
                with Image.open(BytesIO(body)) as image:
                    assert not image.has_transparency_data

    @skip_unless_heif
    @gen_test
    async def test_heif_keeps_a_gray_image_gray(self):
        chroma = {}
        for name in ("gray.png", "rgb.png"):
            body = await self.answer(name, "heic", "image/heif")
            with Image.open(BytesIO(body)) as image:
                chroma[name] = image.info.get("chroma")
        assert chroma == {"gray.png": None, "rgb.png": 420}

    @skip_unless_heif
    @gen_test
    async def test_heif_keeps_16_bits_for_a_colorkey_no_pixel_has(self):
        body = await self.answer(UNUSED_16_BITS, "heic", "image/heif")
        with Image.open(BytesIO(body)) as image:
            assert image.mode == "I;16"
            low, high = image.getextrema()
        assert abs(low - DEEP_GRAY) <= 0x100
        assert abs(high - DEEP_GRAY) <= 0x100
