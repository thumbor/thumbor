# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from os import makedirs
from os.path import join
from unittest import mock

from PIL import Image, ImageCms
from tornado.testing import gen_test

from tests.base import (
    AVIF_AVAILABLE,
    HEIF_AVAILABLE,
    skip_unless_avif,
    skip_unless_heif,
)
from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.engines.pil import Engine
from thumbor.importer import Importer

# pylint: disable=abstract-method,attribute-defined-outside-init

SRGB_COLORS = [(200, 100, 50), (90, 160, 90), (128, 128, 128), (180, 60, 120)]
# The same colors in CIELAB under D50, as Pillow keeps them: L from 0 to
# 255 and the a and b axes around 128
LAB_COLORS = [
    (138, 166, 174),
    (153, 94, 157),
    (137, 128, 128),
    (115, 181, 121),
]
ALPHAS = [255, 0, 128, 255]
RGBA_COLORS = [color + (alpha,) for color, alpha in zip(SRGB_COLORS, ALPHAS)]
# Far apart, so that a palette index between two of them is another color
PALETTE_INDEXES = [0, 85, 170, 255]
BETWEEN_THE_INDEXES = (255, 0, 255)
CONVERTED_MODES = {"LAB": "RGB", "YCbCr": "RGB", "PA": "RGBA", "RGBa": "RGBA"}
QUADRANTS = [(0, 0), (8, 0), (0, 8), (8, 8)]
YCBCR_TIFF_READ_AS_RGB = (
    "Pillow before 13.0 reads an uncompressed YCbCr TIFF as RGB."
)


def quadrants(mode, colors):
    image = Image.new(mode, (16, 16))

    for (left, top), color in zip(QUADRANTS, colors):
        image.paste(color, (left, top, left + 8, top + 8))

    return image


def palette_with_alpha():
    palette = list(BETWEEN_THE_INDEXES) * 256

    for index, color in zip(PALETTE_INDEXES, SRGB_COLORS):
        palette[3 * index : 3 * index + 3] = color

    image = quadrants("P", PALETTE_INDEXES)
    image.putpalette(palette)
    image.putalpha(quadrants("L", ALPHAS))

    return image


def pixels(body):
    return Image.open(BytesIO(body)).convert("RGBA").tobytes()


def profile_of(color_space):
    return ImageCms.ImageCmsProfile(
        ImageCms.createProfile(color_space)
    ).tobytes()


def served_profile(response):
    return Image.open(BytesIO(response.body)).info.get("icc_profile")


def assert_close_to_the_srgb_colors(image):
    for corner, color in zip(QUADRANTS, SRGB_COLORS):
        served = image.getpixel(corner)
        assert max(abs(a - b) for a, b in zip(served, color)) <= 3


class ImageOperationsWithModesWritersRefuseTestCase(BaseImagingTestCase):
    def get_context(self):
        self.loader_path = join(self.root_path, "sources")
        makedirs(self.loader_path)
        self.modes = {}
        self.add_source("lab.tif", quadrants("LAB", LAB_COLORS))
        self.add_source("pa.tif", palette_with_alpha())
        self.srgb_profile = profile_of("sRGB")
        self.add_source(
            "lab_with_profile.tif",
            quadrants("LAB", LAB_COLORS),
            icc_profile=profile_of("LAB"),
        )
        self.add_source(
            "pa_with_profile.tif",
            palette_with_alpha(),
            icc_profile=self.srgb_profile,
        )
        self.add_source(
            "ycbcr.tif", quadrants("RGB", SRGB_COLORS).convert("YCbCr")
        )
        self.add_source(
            "ycbcr_with_profile.tif",
            quadrants("RGB", SRGB_COLORS).convert("YCbCr"),
            icc_profile=self.srgb_profile,
        )

        if HEIF_AVAILABLE:
            self.add_source(
                "premultiplied.heic",
                quadrants("RGBA", RGBA_COLORS).convert("RGBa"),
                quality=-1,
            )

        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = join(self.root_path, "storage")

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    def add_source(self, name, image, **options):
        path = join(self.loader_path, name)
        image.save(path, **options)

        with Image.open(path) as source:
            if source.mode == image.mode:
                self.modes[name] = source.mode
                self.converted(name).save(f"{path}.png")

    def converted(self, name):
        with Image.open(join(self.loader_path, name)) as source:
            return source.convert(CONVERTED_MODES[self.modes[name]])

    def sources_in(self, mode):
        return [name for name, read in self.modes.items() if read == mode]

    async def assert_served_as_png_like_its_conversion(self, url, name):
        response = await self.async_fetch(url)

        assert response.code == 200
        assert response.headers["Content-Type"] == "image/png"
        image = Image.open(BytesIO(response.body))
        converted = self.converted(name)
        assert image.mode == converted.mode
        assert image.tobytes() == converted.tobytes()

        return image

    @gen_test
    async def test_serves_lab_as_png_in_the_colors_of_the_source(self):
        assert self.modes["lab.tif"] == "LAB"

        image = await self.assert_served_as_png_like_its_conversion(
            "/unsafe/lab.tif", "lab.tif"
        )

        assert image.mode == "RGB"
        assert_close_to_the_srgb_colors(image)

    @gen_test
    async def test_serves_lab_in_grayscale(self):
        grays = [
            Image.new("RGB", (1, 1), color).convert("L").getpixel((0, 0))
            for color in SRGB_COLORS
        ]

        for size in ("", "16x16/", "32x32/"):
            with self.subTest(size=size):
                response = await self.async_fetch(
                    f"/unsafe/{size}filters:grayscale():format(png)/lab.tif"
                )

                assert response.code == 200
                image = Image.open(BytesIO(response.body))
                assert image.mode == "L"
                scale = image.width // 16

                for (left, top), gray in zip(QUADRANTS, grays):
                    center = ((left + 4) * scale, (top + 4) * scale)
                    assert abs(image.getpixel(center) - gray) <= 3

    @gen_test
    async def test_serves_ycbcr_as_png_in_the_colors_of_the_source(self):
        if "ycbcr.tif" not in self.modes:
            self.skipTest(YCBCR_TIFF_READ_AS_RGB)

        image = await self.assert_served_as_png_like_its_conversion(
            "/unsafe/ycbcr.tif", "ycbcr.tif"
        )

        assert image.mode == "RGB"
        assert_close_to_the_srgb_colors(image)

    @gen_test
    async def test_serves_a_palette_with_alpha_as_png_with_its_alpha(self):
        assert self.modes["pa.tif"] == "PA"

        image = await self.assert_served_as_png_like_its_conversion(
            "/unsafe/pa.tif", "pa.tif"
        )

        assert [image.getpixel(corner) for corner in QUADRANTS] == RGBA_COLORS

    @skip_unless_heif
    @gen_test
    async def test_serves_premultiplied_alpha_as_png(self):
        assert self.modes["premultiplied.heic"] == "RGBa"

        image = await self.assert_served_as_png_like_its_conversion(
            "/unsafe/filters:format(png)/premultiplied.heic",
            "premultiplied.heic",
        )

        assert image.mode == "RGBA"
        assert image.getpixel(QUADRANTS[0]) == RGBA_COLORS[0]
        assert [image.getpixel(corner)[3] for corner in QUADRANTS] == ALPHAS

    @gen_test
    async def test_serves_them_as_gif_like_their_conversion(self):
        for name in self.modes:
            with self.subTest(source=name):
                response = await self.async_fetch(
                    f"/unsafe/filters:format(gif)/{name}"
                )
                converted = await self.async_fetch(
                    f"/unsafe/filters:format(gif)/{name}.png"
                )

                assert response.code == 200
                assert response.headers["Content-Type"] == "image/gif"
                assert pixels(response.body) == pixels(converted.body)

    @skip_unless_heif
    @gen_test
    async def test_serves_lab_and_a_palette_with_alpha_as_heic(self):
        for name, mode in (("lab.tif", "RGB"), ("pa.tif", "RGBA")):
            with self.subTest(source=name):
                response = await self.async_fetch(
                    f"/unsafe/filters:format(heic)/{name}"
                )
                converted = await self.async_fetch(
                    f"/unsafe/filters:format(heic)/{name}.png"
                )

                assert response.code == 200
                assert response.headers["Content-Type"] == "image/heif"
                assert Image.open(BytesIO(response.body)).mode == mode
                assert pixels(response.body) == pixels(converted.body)

    @skip_unless_heif
    @gen_test
    async def test_leaves_the_modes_pillow_heif_stores_to_its_writer(self):
        for name in self.sources_in("YCbCr") + self.sources_in("RGBa"):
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
                    f"/unsafe/filters:format(heic)/{name}"
                )

                assert response.code == 200
                assert response.headers["Content-Type"] == "image/heif"
                assert [call.args[0].mode for call in save.call_args_list] == [
                    self.modes[name]
                ]

    @gen_test
    async def test_serves_a_lab_source_with_no_profile(self):
        outputs = ["png", "jpeg", "webp"]
        outputs += ["avif"] * AVIF_AVAILABLE + ["heic"] * HEIF_AVAILABLE

        for name in self.sources_in("LAB"):
            for output in outputs:
                with self.subTest(source=name, output=output):
                    response = await self.async_fetch(
                        f"/unsafe/filters:format({output})/{name}"
                    )

                    assert response.code == 200
                    assert served_profile(response) is None

    @gen_test
    async def test_keeps_the_profile_of_the_other_sources(self):
        sources = ["pa_with_profile.tif"] + [
            name for name in self.modes if name == "ycbcr_with_profile.tif"
        ]

        # Pillow's PNG writer takes the profile from the image when the
        # engine hands it none, the JPEG and WebP writers do not
        for name in sources:
            for output in ("png", "jpeg", "webp"):
                with self.subTest(source=name, output=output):
                    response = await self.async_fetch(
                        f"/unsafe/filters:format({output})/{name}"
                    )

                    assert response.code == 200
                    assert served_profile(response) == self.srgb_profile

    @skip_unless_heif
    @skip_unless_avif
    @gen_test
    async def test_serves_premultiplied_alpha_as_avif_with_its_alpha(self):
        response = await self.async_fetch(
            "/unsafe/filters:quality(100):format(avif)/premultiplied.heic"
        )

        assert response.code == 200
        image = Image.open(BytesIO(response.body))
        assert image.mode == "RGBA"
        assert [image.getpixel(corner)[3] for corner in QUADRANTS] == ALPHAS

    @gen_test
    async def test_resizes_lab_before_it_converts_it(self):
        with Image.open(join(self.loader_path, "lab.tif")) as source:
            resized = source.resize((8, 8), Image.Resampling.LANCZOS)
            converted_first = source.convert("RGB").resize(
                (8, 8), Image.Resampling.LANCZOS
            )
        assert resized.convert("RGB").tobytes() != converted_first.tobytes()

        response = await self.async_fetch("/unsafe/8x8/lab.tif")

        assert response.code == 200
        image = Image.open(BytesIO(response.body))
        assert image.tobytes() == resized.convert("RGB").tobytes()

    @gen_test
    async def test_filters_that_need_alpha_keep_a_resized_lab_picture(self):
        plain = await self.async_fetch("/unsafe/8x8/lab.tif")
        assert plain.code == 200

        # None of them has anything to paint on an opaque picture
        for filter_ in (
            "background_color(blue)",
            "fill(blue)",
            "watermark(lab.tif.png,0,0,100)",
        ):
            with self.subTest(filter=filter_):
                response = await self.async_fetch(
                    f"/unsafe/8x8/filters:{filter_}/lab.tif"
                )

                assert response.code == 200
                assert pixels(response.body) == pixels(plain.body)

    def test_finds_the_transparency_of_gray_with_premultiplied_alpha(self):
        for alpha, transparent in ((128, True), (255, False)):
            with self.subTest(alpha=alpha):
                engine = Engine(self.context)
                engine.image = Image.new("LA", (1, 1), (200, alpha)).convert(
                    "La"
                )

                assert engine.has_transparency() is transparent

    @gen_test
    async def test_resizes_a_palette_with_alpha_by_its_colors(self):
        resized = self.converted("pa.tif").resize(
            (8, 8), Image.Resampling.LANCZOS
        )

        for url in (
            "/unsafe/8x8/pa.tif",
            "/unsafe/8x8/filters:quality(100):format(webp)/pa.tif",
        ):
            with self.subTest(url=url):
                response = await self.async_fetch(url)

                assert response.code == 200
                image = Image.open(BytesIO(response.body))
                assert image.mode == "RGBA"
                # Lossless WebP does not keep the colors under alpha 0
                assert (
                    image.convert("RGBa").tobytes()
                    == resized.convert("RGBa").tobytes()
                )

    @skip_unless_heif
    @gen_test
    async def test_keeps_premultiplied_alpha_out_of_a_negotiated_jpeg(self):
        self.context.config.AUTO_JPG = True

        for url in (
            "/unsafe/premultiplied.heic",
            "/unsafe/8x8/premultiplied.heic",
        ):
            with self.subTest(url=url):
                response = await self.async_fetch(
                    url, headers={"Accept": "image/jpeg"}
                )

                assert response.code == 200
                assert response.headers["Content-Type"] == "image/heif"
                image = Image.open(BytesIO(response.body)).convert("RGBA")
                assert image.getchannel("A").getextrema() == (0, 255)

    @gen_test
    async def test_negotiates_a_jpeg_for_a_lab_source(self):
        self.context.config.AUTO_JPG = True

        for url in ("/unsafe/lab.tif", "/unsafe/8x8/lab.tif"):
            with self.subTest(url=url):
                response = await self.async_fetch(
                    url, headers={"Accept": "image/jpeg"}
                )

                assert response.code == 200
                assert response.headers["Content-Type"] == "image/jpeg"
