# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

# pylint: disable=unsupported-membership-test,too-many-lines

import logging
import struct
import zlib
from io import BytesIO
from os.path import abspath, dirname, join
from random import Random
from unittest import TestCase, mock

import pytest
from PIL import (
    ExifTags,
    GifImagePlugin,
    Image,
    ImageChops,
    ImageDraw,
    ImageOps,
    ImageSequence,
    PngImagePlugin,
)

from tests.base import (
    AVIF_AVAILABLE,
    HEIF_AVAILABLE,
    skip_unless_16_bit_resampling,
    skip_unless_avif,
    skip_unless_avif_encoder,
    skip_unless_heif,
)
from thumbor.config import Config
from thumbor.context import Context
from thumbor.engines.pil import (
    KEEP_EXIF_COPYRIGHT_TAGS,
    Engine,
    _gif_frames_share_transparency,
    _gif_transparency_indexes,
    _with_exif_header,
    _without_exif_header,
)

FIXTURES_PATH = abspath(join(dirname(__file__), "../fixtures/"))
STORAGE_PATH = join(FIXTURES_PATH, "images")


class PilEngineTestCase(TestCase):
    def get_context(self):
        cfg = Config(
            SECURITY_KEY="ACME-SEC",
            ENGINE="thumbor.engines.pil",
            IMAGE_METADATA_READ_FORMATS="exif,xmp",
        )
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = STORAGE_PATH
        cfg.STORAGE = "thumbor.storages.no_storage"

        return Context(config=cfg)

    def setUp(self):
        self.context = self.get_context()

    def test_create_engine(self):
        engine = Engine(self.context)
        assert isinstance(engine, Engine)

    def test_load_image(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "image.jpg"), "rb") as image_file:
            buffer = image_file.read()
        image = engine.create_image(buffer)
        assert image.format == "JPEG"
        assert engine.subsampling == 0

    def test_load_jp2_image(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "image.jp2"), "rb") as image_file:
            buffer = image_file.read()
        image = engine.create_image(buffer)
        assert image.format == "JPEG2000"
        assert engine.subsampling is None

    def test_load_psd_image(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "1x1.psd"), "rb") as image_file:
            buffer = image_file.read()
        image = engine.create_image(buffer)
        assert image.format == "PSD"
        assert engine.subsampling is None

    def test_load_tif_16bit_per_channel_lsb(self):
        engine = Engine(self.context)
        with open(
            join(STORAGE_PATH, "gradient_lsb_16bperchannel.tif"), "rb"
        ) as image_file:
            buffer = image_file.read()
        assert buffer is not None
        engine.load(buffer, None)

        final_bytes = BytesIO(engine.read())
        image_file = Image.open(final_bytes)
        assert image_file.format == "PNG"
        assert image_file.size == (100, 100)

    def test_load_animated_gif(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "animated.gif"), "rb") as image_file:
            buffer = image_file.read()
        assert buffer is not None
        engine.load(buffer, None)

        final_bytes = BytesIO(engine.read())
        image_file = Image.open(final_bytes)
        assert image_file.format == "GIF"
        assert image_file.size == (100, 100)
        assert image_file.is_animated

    def test_load_rotating_earth_gif(self):
        engine = Engine(self.context)
        with open(
            join(STORAGE_PATH, "Rotating_earth_(large).gif"), "rb"
        ) as image_file:
            buffer = image_file.read()
        assert buffer is not None
        engine.load(buffer, None)

        final_bytes = BytesIO(engine.read())
        image_file = Image.open(final_bytes)
        assert image_file.format == "GIF"
        assert image_file.size == (400, 400)

    def test_load_tif_16bit_per_channel_msb(self):
        engine = Engine(self.context)
        with open(
            join(STORAGE_PATH, "gradient_msb_16bperchannel.tif"), "rb"
        ) as image_file:
            buffer = image_file.read()
        assert buffer is not None
        engine.load(buffer, None)

        final_bytes = BytesIO(engine.read())
        image_file = Image.open(final_bytes)
        assert image_file.format == "PNG"
        assert image_file.size == (100, 100)

    def test_load_tif_8bit_per_channel(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "gradient_8bit.tif"), "rb") as image_file:
            buffer = image_file.read()
        assert buffer is not None
        engine.load(buffer, None)

        final_bytes = BytesIO(engine.read())
        image_file = Image.open(final_bytes)
        assert image_file.format == "PNG"
        assert image_file.size == (100, 100)

    def test_convert_png_1bit_to_png(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "1bit.png"), "rb") as image_file:
            buffer = image_file.read()
        engine.load(buffer, ".png")
        assert engine.original_mode == "P"

        engine.resize(10, 10)
        mode, _ = engine.image_data_as_rgb()
        assert mode == "RGB"

        final_bytes = BytesIO(engine.read())
        mode = Image.open(final_bytes).mode
        assert mode == "P"

    def test_convert_should_preserve_palette_mode(self):
        engine = Engine(self.context)
        with open(
            join(STORAGE_PATH, "256_color_palette.png"), "rb"
        ) as image_file:
            buffer = image_file.read()
        engine.load(buffer, ".png")
        assert engine.original_mode == "P"

        engine.resize(10, 10)
        mode, _ = engine.image_data_as_rgb()
        assert mode == "RGB"

        final_bytes = BytesIO(engine.read())
        mode = Image.open(final_bytes).mode
        assert mode == "P"

    def test_can_set_resampling_filter(self):
        to_test = {
            "LANCZOS": Image.Resampling.LANCZOS,
            "NEAREST": Image.Resampling.NEAREST,
            "BiLinear": Image.Resampling.BILINEAR,
            "bicubic": Image.Resampling.BICUBIC,
            "garbage": Image.Resampling.LANCZOS,
        }

        if hasattr(Image, "HAMMING"):
            to_test["HAMMING"] = Image.Resampling.HAMMING

        for setting, expected in to_test.items():
            cfg = Config(PILLOW_RESAMPLING_FILTER=setting)
            engine = Engine(Context(config=cfg))
            assert engine.get_resize_filter() == expected

        cfg = Config()
        engine = Engine(Context(config=cfg))
        assert engine.get_resize_filter() == Image.Resampling.LANCZOS

    def test_resize_truncated_image(self):
        engine = Engine(self.context)
        with open(
            join(STORAGE_PATH, "BlueSquare_truncated.jpg"), "rb"
        ) as image_file:
            buffer = image_file.read()
        engine.load(buffer, ".jpg")
        engine.resize(10, 10)
        mode, _ = engine.image_data_as_rgb()
        assert mode == "RGB"

    def test_load_image_with_metadata(self):
        engine = Engine(self.context)
        with open(
            join(STORAGE_PATH, "Christophe_Henner_-_June_2016.jpg"), "rb"
        ) as image_file:
            buffer = image_file.read()

        engine.load(buffer, None)
        image = engine.image
        assert image.format == "JPEG"
        assert isinstance(engine.metadata, Image.Exif)

        details = engine.metadata.get_ifd(ExifTags.IFD.Exif)

        assert details[ExifTags.Base.LensSerialNumber] == "0000c139be"
        assert (
            engine.metadata[ExifTags.Base.Software]
            == "Adobe Photoshop Lightroom 4.4 (Macintosh)"
        )
        assert details[ExifTags.Base.DateTimeOriginal] == "2016:06:23 13:18:05"

    def test_should_preserve_png_transparency(self):
        engine = Engine(self.context)

        with open(
            join(STORAGE_PATH, "paletted-transparent.png"), "rb"
        ) as image_file:
            buffer = image_file.read()

        engine.load(buffer, "png")
        assert engine.original_mode == "P"
        engine.resize(200, 150)

        img = Image.open(BytesIO(engine.read(".png")))

        assert img.mode == "P"
        assert img.format.lower() == "png"

        transparent_pixels_count = sum(
            img.convert("RGBA")
            .split()[3]
            .point(lambda x: 0 if x else 1)
            .getdata()
        )
        assert transparent_pixels_count > 19000

        alpha_histogram = img.convert("RGBA").getchannel("A").histogram()
        assert sum(alpha_histogram[1:255]) > 0

    def bilevel_png(self, **options):
        bilevel = Image.new("1", (20, 20), 1)
        bilevel.paste(0, (0, 0, 10, 20))
        png_buffer = BytesIO()
        bilevel.save(png_buffer, "PNG", **options)

        return png_buffer.getvalue()

    def test_resize_should_promote_bilevel_colorkey_to_alpha(self):
        engine = Engine(self.context)

        engine.load(self.bilevel_png(transparency=0), "png")
        assert engine.original_mode == "1"
        expected_alpha = (
            engine.image.convert("RGBA")
            .resize((10, 10), engine.get_resize_filter())
            .getchannel("A")
            .tobytes()
        )
        assert 0 < min(expected_alpha[4:6]) < max(expected_alpha[4:6]) < 255

        engine.resize(10, 10)

        assert engine.image.mode == "RGBA"
        assert engine.image.getchannel("A").tobytes() == expected_alpha

    def test_read_should_quantize_resized_bilevel_colorkey_image(self):
        engine = Engine(self.context)

        engine.load(self.bilevel_png(transparency=0), "png")
        engine.resize(10, 10)

        image = Image.open(BytesIO(engine.read(".png")))
        alpha = image.convert("RGBA").getchannel("A")

        assert image.mode == "P"
        assert alpha.getpixel((0, 5)) == 0
        assert alpha.getpixel((9, 5)) > 240

    def test_read_should_keep_bilevel_colorkey_alpha_without_indexed_mode(
        self,
    ):
        self.context.config.PILLOW_PRESERVE_INDEXED_MODE = False
        engine = Engine(self.context)

        engine.load(self.bilevel_png(transparency=0), "png")
        engine.resize(10, 10)

        image = Image.open(BytesIO(engine.read(".png")))
        alpha = image.getchannel("A")

        assert image.mode == "RGBA"
        assert alpha.getpixel((0, 5)) == 0
        assert alpha.getpixel((9, 5)) == 255

    def test_read_should_keep_bilevel_colorkey_alpha_in_webp(self):
        engine = Engine(self.context)

        engine.load(self.bilevel_png(transparency=0), "png")
        engine.resize(10, 10)

        image = Image.open(BytesIO(engine.read(".webp")))
        alpha = image.getchannel("A")

        assert image.mode == "RGBA"
        assert alpha.getpixel((0, 5)) == 0
        assert alpha.getpixel((9, 5)) == 255

    def test_read_should_keep_bilevel_colorkey_alpha_in_webp_without_resize(
        self,
    ):
        engine = Engine(self.context)

        engine.load(self.bilevel_png(transparency=0), "png")
        engine.crop(0, 0, 20, 10)

        image = Image.open(BytesIO(engine.read(".webp")))
        alpha = image.getchannel("A")

        assert image.mode == "RGBA"
        assert alpha.getpixel((0, 5)) == 0
        assert alpha.getpixel((19, 5)) == 255

    def test_create_image_should_normalize_raw_bilevel_colorkey(self):
        engine = Engine(self.context)
        png = self.bilevel_png(transparency=1)
        raw_key_image = Image.open(BytesIO(png))
        raw_key_image.info["transparency"] = 1

        with mock.patch.object(Image, "open", return_value=raw_key_image):
            engine.load(png, "png")

        assert engine.image.info["transparency"] == 255

        engine.resize(10, 10)
        alpha = engine.image.getchannel("A")

        assert alpha.getpixel((0, 5)) == 255
        assert alpha.getpixel((9, 5)) == 0

    def test_read_should_restore_bilevel_mode_without_colorkey(self):
        engine = Engine(self.context)

        engine.load(self.bilevel_png(), "png")
        engine.resize(10, 10)

        image = Image.open(BytesIO(engine.read(".png")))

        assert image.mode == "1"
        assert "transparency" not in image.info

    def test_should_preserve_gif_transparency_from_indexed_source(self):
        source = Image.new("P", (200, 200))
        source.putpalette([255, 0, 0] + [0, 0, 0] * 255)
        source.paste(1, (0, 100, 200, 200))

        source_buffer = BytesIO()
        source.save(source_buffer, "GIF", transparency=1)

        engine = Engine(self.context)
        engine.load(source_buffer.getvalue(), ".gif")
        engine.resize(100, 100)

        image = Image.open(BytesIO(engine.read(".gif")))
        rgba_image = image.convert("RGBA")

        assert image.mode == "P"
        assert image.format == "GIF"
        assert "transparency" in image.info
        assert rgba_image.getpixel((50, 25))[3] == 255
        assert rgba_image.getpixel((50, 75))[3] == 0

    def test_should_preserve_gif_transparency_around_dark_edges(self):
        source = Image.new("P", (400, 200), 1)
        source.putpalette([10, 10, 10, 255, 255, 255] + [0, 0, 0] * 254)
        draw = ImageDraw.Draw(source)
        for x in range(0, 400, 20):
            draw.line((x, 20, x + 60, 180), fill=0, width=3)

        source_buffer = BytesIO()
        source.save(source_buffer, "GIF", transparency=1)

        engine = Engine(self.context)
        engine.load(source_buffer.getvalue(), ".gif")
        engine.resize(133, 66)

        image = Image.open(BytesIO(engine.read(".gif")))
        alpha = image.convert("RGBA").getchannel("A")

        assert "transparency" in image.info
        assert alpha.getextrema() == (0, 255)
        assert alpha.getpixel((60, 2)) == 0

    def test_should_keep_opaque_indexed_gif_opaque(self):
        source = Image.new("P", (200, 200))
        source.putpalette([255, 0, 0, 0, 0, 255] + [0, 0, 0] * 254)
        source.paste(1, (0, 100, 200, 200))

        source_buffer = BytesIO()
        source.save(source_buffer, "GIF")

        engine = Engine(self.context)
        engine.load(source_buffer.getvalue(), ".gif")
        engine.resize(100, 100)

        image = Image.open(BytesIO(engine.read(".gif")))

        assert image.mode == "P"
        assert image.format == "GIF"
        assert "transparency" not in image.info

    def test_should_keep_gif_opaque_when_transparency_index_is_unused(self):
        source = Image.new("P", (200, 200))
        source.putpalette([255, 0, 0, 0, 0, 255] + [0, 0, 0] * 254)
        source.paste(1, (0, 100, 200, 200))

        source_buffer = BytesIO()
        source.save(source_buffer, "GIF", transparency=2, optimize=False)

        engine = Engine(self.context)
        engine.load(source_buffer.getvalue(), ".gif")
        engine.resize(100, 100)

        image = Image.open(BytesIO(engine.read(".gif")))
        alpha = image.convert("RGBA").getchannel("A")

        assert alpha.getextrema() == (255, 255)

    def test_should_preserve_png_transparency_after_grayscale(self):
        engine = Engine(self.context)

        with open(
            join(STORAGE_PATH, "paletted-transparent.png"), "rb"
        ) as image_file:
            buffer = image_file.read()

        engine.load(buffer, "png")
        assert engine.original_mode == "P"
        engine.resize(200, 150)
        # Leaves the image in LA mode, which quantize() does not accept
        engine.convert_to_grayscale()

        img = Image.open(BytesIO(engine.read(".png")))

        assert img.mode == "P"
        assert img.format.lower() == "png"

        # Every pixel must be grey, so that neither a no-op grayscale nor
        # colour reintroduced by the quantization goes unnoticed
        red, green, blue = img.convert("RGB").split()
        assert ImageChops.difference(red, green).getextrema()[1] == 0
        assert ImageChops.difference(green, blue).getextrema()[1] == 0

        transparent_pixels_count = sum(
            img.convert("RGBA")
            .split()[3]
            .point(lambda x: 0 if x else 1)
            .getdata()
        )

        assert transparent_pixels_count > 19000

    def test_convert_to_grayscale_should_preserve_palette_transparency(self):
        engine = Engine(self.context)

        with open(
            join(STORAGE_PATH, "paletted-transparent.png"), "rb"
        ) as image_file:
            buffer = image_file.read()

        engine.load(buffer, "png")
        assert engine.original_mode == "P"
        expected_alpha = engine.image.convert("RGBA").getchannel("A").tobytes()

        image = engine.convert_to_grayscale()

        assert image.mode == "LA"
        assert image.getchannel("A").tobytes() == expected_alpha

    def test_image_data_as_rgb_should_preserve_colorkey_transparency(self):
        engine = Engine(self.context)

        gray = Image.new("L", (5, 5), 128)
        png_buffer = BytesIO()
        gray.save(png_buffer, "PNG", transparency=128)

        engine.load(png_buffer.getvalue(), "png")
        assert engine.original_mode == "L"
        expected_alpha = engine.image.convert("RGBA").getchannel("A").tobytes()

        mode, data = engine.image_data_as_rgb()

        assert mode == "RGBA"
        assert data[3::4] == expected_alpha

    def test_image_data_as_rgb_should_preserve_rgb_colorkey_transparency(
        self,
    ):
        engine = Engine(self.context)

        magenta = Image.new("RGB", (5, 5), (255, 0, 255))
        png_buffer = BytesIO()
        magenta.save(png_buffer, "PNG", transparency=(255, 0, 255))

        engine.load(png_buffer.getvalue(), "png")
        assert engine.original_mode == "RGB"
        expected_alpha = engine.image.convert("RGBA").getchannel("A").tobytes()

        mode, data = engine.image_data_as_rgb()

        assert mode == "RGBA"
        assert data[3::4] == expected_alpha

    def test_read_should_quantize_grayscale_images_with_alpha(self):
        engine = Engine(self.context)

        palette = Image.new("RGBA", (5, 5), (255, 0, 255, 0)).quantize()
        png_buffer = BytesIO()
        palette.save(png_buffer, "PNG")

        engine.load(png_buffer.getvalue(), "png")
        assert engine.original_mode == "P"
        engine.convert_to_grayscale()
        assert engine.image.mode == "LA"
        expected_alpha = engine.image.getchannel("A").tobytes()

        image = Image.open(BytesIO(engine.read(".png")))

        assert image.mode == "P"
        assert (
            image.convert("RGBA").getchannel("A").tobytes() == expected_alpha
        )

    def test_resize_should_promote_colorkey_to_alpha(self):
        engine = Engine(self.context)

        gray = Image.new("L", (2, 1))
        gray.putdata([128, 255])
        png_buffer = BytesIO()
        gray.save(png_buffer, "PNG", transparency=128)

        engine.load(png_buffer.getvalue(), "png")
        expected_alpha = (
            engine.image.convert("LA")
            .resize((4, 1), engine.get_resize_filter())
            .getchannel("A")
            .tobytes()
        )
        assert 0 < expected_alpha[1] < 255

        engine.resize(4, 1)
        assert engine.image.mode == "LA"

        mode, data = engine.image_data_as_rgb()

        assert mode == "RGBA"
        assert data[3::4] == expected_alpha

    def test_resize_should_promote_rgb_colorkey_to_alpha(self):
        engine = Engine(self.context)

        magenta = Image.new("RGB", (2, 1))
        magenta.putdata([(255, 0, 255), (0, 200, 0)])
        png_buffer = BytesIO()
        magenta.save(png_buffer, "PNG", transparency=(255, 0, 255))

        engine.load(png_buffer.getvalue(), "png")
        expected_alpha = (
            engine.image.convert("RGBA")
            .resize((4, 1), engine.get_resize_filter())
            .getchannel("A")
            .tobytes()
        )
        assert 0 < expected_alpha[1] < 255

        engine.resize(4, 1)
        assert engine.image.mode == "RGBA"

        image = engine.convert_to_grayscale()

        assert image.mode == "LA"
        assert image.getchannel("A").tobytes() == expected_alpha

    def test_convert_to_grayscale_should_ignore_unused_colorkey(self):
        engine = Engine(self.context)

        gray = Image.new("RGB", (5, 5), (105, 105, 105))
        png_buffer = BytesIO()
        gray.save(png_buffer, "PNG", transparency=(255, 0, 255))

        engine.load(png_buffer.getvalue(), "png")
        engine.convert_to_grayscale()

        image = Image.open(BytesIO(engine.read(".png")))

        assert "transparency" not in image.info
        assert image.convert("RGBA").getchannel("A").getextrema() == (
            255,
            255,
        )

    def test_should_keep_alpha_channel_of_opaque_images(self):
        engine = Engine(self.context)

        engine.image = Image.new("LA", (5, 5), (128, 255))
        mode, _ = engine.image_data_as_rgb()
        assert mode == "RGBA"

        engine.image = Image.new("RGBA", (5, 5), (128, 128, 128, 255))
        assert engine.convert_to_grayscale().mode == "LA"

    def test_read_should_keep_gif_transparency_after_grayscale(self):
        engine = Engine(self.context)

        source = Image.new("RGBA", (10, 10), (200, 30, 30, 255))
        source.paste((90, 200, 90, 0), (0, 0, 5, 10))
        png_buffer = BytesIO()
        source.save(png_buffer, "PNG")

        engine.load(png_buffer.getvalue(), "png")
        engine.convert_to_grayscale()
        assert engine.image.mode == "LA"

        image = Image.open(BytesIO(engine.read(".gif")))
        alpha = image.convert("RGBA").getchannel("A")

        assert image.format == "GIF"
        assert alpha.getpixel((2, 5)) == 0
        assert alpha.getpixel((7, 5)) == 255

    def test_read_should_clip_32bit_grayscale_to_16bit_png(self):
        for extension in (".png", ".tif"):
            with self.subTest(extension=extension):
                engine = Engine(self.context)
                engine.image = Image.new("I", (3, 1))
                engine.image.putdata([-5, 1000, 70000])

                image = Image.open(BytesIO(engine.read(extension)))

                assert image.format == "PNG"
                assert [image.getpixel((x, 0)) for x in range(3)] == [
                    0,
                    1000,
                    65535,
                ]

    def test_read_should_clamp_float_grayscale_to_8bit_png(self):
        for extension in (".png", ".tif"):
            with self.subTest(extension=extension):
                engine = Engine(self.context)
                engine.image = Image.new("F", (3, 1))
                engine.image.putdata([-5.0, 100.5, 300.0])

                image = Image.open(BytesIO(engine.read(extension)))

                assert image.format == "PNG"
                assert image.mode == "L"
                assert [image.getpixel((x, 0)) for x in range(3)] == [
                    0,
                    100,
                    255,
                ]

    def test_read_should_convert_cmyk_tif_to_png(self):
        engine = Engine(self.context)
        engine.image = Image.new("CMYK", (1, 1), (0, 255, 255, 0))

        image = Image.open(BytesIO(engine.read(".tif")))

        assert image.format == "PNG"
        assert image.getpixel((0, 0)) == (255, 0, 0, 255)

    @skip_unless_avif
    def test_convert_jpg_to_avif(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "image.jpg"), "rb") as image_file:
            buffer = image_file.read()
        engine.load(buffer, ".jpg")
        assert engine.image.format == "JPEG"
        avif_bytes = BytesIO(engine.read(".avif"))
        with Image.open(avif_bytes) as img:
            assert img.format == "AVIF"

    @skip_unless_avif_encoder("aom")
    def test_avif_codec_setting(self):
        self.context.config.AVIF_CODEC = "aom"
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "image.jpg"), "rb") as image_file:
            buffer = image_file.read()
        engine.load(buffer, ".jpg")

        with mock.patch("PIL.ImageFile.ImageFile.save") as mock_save:
            engine.read(".avif")
            mock_save.assert_called_once()
            assert mock_save.call_args[1].get("codec") == "aom"

    @skip_unless_avif
    def test_avif_speed_setting(self):
        self.context.config.AVIF_SPEED = 5
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "image.jpg"), "rb") as image_file:
            buffer = image_file.read()
        engine.load(buffer, ".jpg")

        with mock.patch("PIL.ImageFile.ImageFile.save") as mock_save:
            engine.read(".avif")
            mock_save.assert_called_once()
            assert mock_save.call_args[1].get("speed") == 5

    @skip_unless_avif_encoder("svt")
    def test_avif_svt_odd_dimensions(self):
        self.context.config.AVIF_CODEC = "svt"
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "1bit.png"), "rb") as image_file:
            buffer = image_file.read()
        engine.load(buffer, ".png")
        assert engine.size == (691, 212)
        avif_bytes = BytesIO(engine.read(".avif"))
        with Image.open(avif_bytes) as img:
            assert img.format == "AVIF"
            assert img.size == (690, 212)

    @skip_unless_heif
    def test_convert_jpg_to_heif(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "image.jpg"), "rb") as image_file:
            buffer = image_file.read()
        engine.load(buffer, ".jpg")
        assert engine.image.format == "JPEG"
        heif_bytes = BytesIO(engine.read(".heic"))
        with Image.open(heif_bytes) as img:
            assert img.format == "HEIF"

    @skip_unless_heif
    def test_heif_odd_dimensions(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "1bit.png"), "rb") as image_file:
            buffer = image_file.read()
        engine.load(buffer, ".png")
        assert engine.size == (691, 212)
        heif_bytes = BytesIO(engine.read(".heic"))
        with Image.open(heif_bytes) as img:
            assert img.format == "HEIF"
            assert img.size == (691, 212)

    @skip_unless_heif
    def test_convert_float_grayscale_to_heif(self):
        engine = Engine(self.context)
        engine.image = Image.new("F", (64, 64), 100.5)

        heif_bytes = BytesIO(engine.read(".heic"))
        with Image.open(heif_bytes) as img:
            assert img.format == "HEIF"
            assert img.mode == "L"
            assert abs(img.getpixel((32, 32)) - 100) <= 2

    @skip_unless_heif
    def test_convert_cmyk_to_heif(self):
        engine = Engine(self.context)
        engine.image = Image.new("CMYK", (64, 64), (0, 255, 255, 0))

        heif_bytes = BytesIO(engine.read(".heic"))
        with Image.open(heif_bytes) as img:
            assert img.format == "HEIF"
            red, green, blue = img.convert("RGB").getpixel((32, 32))
            assert red >= 250 and green <= 5 and blue <= 5

    def test_should_preserve_copyright_exif_in_image(self):
        self.context.config.PRESERVE_EXIF_COPYRIGHT_INFO = True
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "thumbor-exif.png"), "rb") as image_file:
            buffer_image = image_file.read()
        engine.load(buffer_image, None)

        final_bytes = BytesIO(engine.read())
        image = Image.open(final_bytes)
        assert image.info.get("exif") is not None

        exif = Image.Exif()
        exif.load(engine.get_exif_copyright())

        assert sorted(exif) == sorted(KEEP_EXIF_COPYRIGHT_TAGS)
        for k in KEEP_EXIF_COPYRIGHT_TAGS:
            assert exif[k]

    def test_should_preserve_copyright_exif_in_image_with_broken_exif_tag(
        self,
    ):
        self.context.config.PRESERVE_EXIF_COPYRIGHT_INFO = True
        engine = Engine(self.context)
        with open(
            join(STORAGE_PATH, "broken-exif-tag.jpg"), "rb"
        ) as image_file:
            buffer_image = image_file.read()
        engine.load(buffer_image, None)

        final_bytes = BytesIO(engine.read())
        image = Image.open(final_bytes)
        exif_original = image.info.get("exif")

        assert exif_original is not None

        exif = engine.get_exif_copyright()

        assert exif == exif_original

    def test_should_read_image_without_copyright_exif(self):
        engine = Engine(self.context)
        with open(join(STORAGE_PATH, "1bit.png"), "rb") as image_file:
            buffer = image_file.read()
        engine.load(buffer, None)

        final_bytes = BytesIO(engine.read())
        image = Image.open(final_bytes)
        assert image.info.get("exif") is None


@pytest.mark.parametrize(
    "extension",
    [
        ".gif",
        ".webp",
        ".png",
        pytest.param(
            ".avif",
            marks=pytest.mark.skipif(
                not AVIF_AVAILABLE, reason="AVIF format support not found"
            ),
        ),
    ],
)
@pytest.mark.parametrize("resize", [False, True])
@pytest.mark.parametrize("durations", [[100, 200, 6010], None])
def test_animated_gif_frame_durations(extension, resize, durations):
    frames = [
        Image.new("RGB", (32, 32), color) for color in ("red", "green", "blue")
    ]
    options = {} if durations is None else {"duration": durations}
    with BytesIO() as source:
        frames[0].save(
            source,
            "GIF",
            save_all=True,
            append_images=frames[1:],
            loop=0,
            optimize=False,
            **options,
        )
        engine = Engine(PilEngineTestCase().get_context())
        engine.load(source.getvalue(), ".gif")

    if resize:
        engine.resize(16, 16)

    with Image.open(BytesIO(engine.read(extension))) as result:
        assert result.size == ((16, 16) if resize else (32, 32))
        assert result.n_frames == len(frames)
        actual_durations = []
        for frame in ImageSequence.Iterator(result):
            # WebP exposes the frame duration after loading its pixels.
            frame.load()
            actual_durations.append(frame.info.get("duration", 0))

    assert actual_durations == (
        durations if durations is not None else [80] * len(frames)
    )


def test_animated_gif_frames_keep_their_colors():
    frames = []
    for offset in (0, 8, 16):
        frame = Image.new("RGB", (32, 32), (40, 90, 160))
        ImageDraw.Draw(frame).rectangle(
            [offset, 8, offset + 8, 16], fill=(250, 200, 30)
        )
        frames.append(frame)
    with BytesIO() as source:
        frames[0].save(
            source, "GIF", save_all=True, append_images=frames[1:], loop=0
        )
        engine = Engine(PilEngineTestCase().get_context())
        engine.load(source.getvalue(), ".gif")

    with Image.open(BytesIO(engine.read(".gif"))) as result:
        actual = [
            frame.convert("RGB").tobytes()
            for frame in ImageSequence.Iterator(result)
        ]

    assert actual == [frame.tobytes() for frame in frames]


def test_animated_gif_frames_sharing_a_palette_keep_it():
    engine = Engine(PilEngineTestCase().get_context())
    with open(
        join(STORAGE_PATH, "Rotating_earth_(large).gif"), "rb"
    ) as image_file:
        engine.load(image_file.read(), ".gif")

    palettes = {
        tuple(frame.image.getpalette()) for frame in engine.frame_engines()
    }
    assert len(palettes) == 1


GIF_PALETTE = bytes([0, 0, 0, 30, 60, 90, 200, 100, 20, 250, 250, 250])


def global_palette_gif(transparencies, disposal=0):
    frames = []
    for index, transparency in enumerate(transparencies):
        frame = Image.new("P", (24, 24), 1)
        frame.putpalette(GIF_PALETTE)
        draw = ImageDraw.Draw(frame)
        draw.rectangle([index * 4, 2, index * 4 + 6, 10], fill=2)
        if transparency == 0:
            draw.rectangle([2, 12, 10, 20], fill=0)
        else:
            # entry 0 is an opaque color in this frame
            draw.rectangle([12, 2, 19, 11], fill=0)
            if transparency is not None:
                draw.rectangle([2, 12, 10, 20], fill=transparency)
        if transparency is not None:
            frame.info["transparency"] = transparency
        frames.append(frame)
    with BytesIO() as output:
        frames[0].save(
            output,
            "GIF",
            save_all=True,
            append_images=frames[1:],
            palette=GIF_PALETTE + bytes(768 - len(GIF_PALETTE)),
            optimize=False,
            disposal=disposal,
            loop=0,
        )
        return output.getvalue()


def rgba_frames(data):
    with Image.open(BytesIO(data)) as image:
        return [
            frame.convert("RGBA").tobytes()
            for frame in ImageSequence.Iterator(image)
        ]


@pytest.mark.parametrize(
    "transparencies, shared",
    [
        ((None, None, None), True),
        ((0, 0, 0), True),
        ((None, 0, 0), True),
        ((0, 0, 2), False),
        ((0, None, 0), False),
    ],
)
def test_gif_frames_share_transparency(transparencies, shared):
    data = global_palette_gif(transparencies)

    assert _gif_frames_share_transparency(data) is shared


@pytest.mark.parametrize(
    "data",
    [
        global_palette_gif((None, None))[:10],
        global_palette_gif((None, None))[:40],
        b"GIF89a" + bytes(40),
        b"\x89PNG\r\n\x1a\n" + bytes(40),
    ],
)
def test_gif_frames_share_transparency_rejects_broken_data(data):
    assert _gif_frames_share_transparency(data) is False


@pytest.mark.parametrize("transparencies", [(0, 0, 2), (0, None, 0)])
def test_animated_gif_changing_transparent_index_keeps_opaque_pixels(
    transparencies,
):
    source = global_palette_gif(transparencies)
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(source, ".gif")

    assert rgba_frames(engine.read(".gif")) == rgba_frames(source)


def test_animated_gif_frames_with_one_transparent_index_keep_the_palette():
    source = global_palette_gif((0, 0, 0))
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(source, ".gif")

    palettes = {
        tuple(frame.image.getpalette()) for frame in engine.frame_engines()
    }
    assert len(palettes) == 1
    assert rgba_frames(engine.read(".gif")) == rgba_frames(source)


def test_animated_gif_load_restores_the_pillow_loading_strategy():
    previous = GifImagePlugin.LOADING_STRATEGY
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(global_palette_gif((0, 0, 0)), ".gif")

    assert GifImagePlugin.LOADING_STRATEGY is previous


def test_webp_keep_quality_uses_the_pillow_default():
    engine = Engine(PilEngineTestCase().get_context())
    with open(join(STORAGE_PATH, "image.jpg"), "rb") as image_file:
        engine.load(image_file.read(), ".jpg")

    kept = engine.read(".webp", "keep")

    with Image.open(BytesIO(kept)) as img:
        assert img.format == "WEBP"
    assert kept == engine.read(".webp", 80)


@skip_unless_avif_encoder("svt")
@pytest.mark.parametrize(
    "image_basename", ("20x20.jpg", "Christophe_Henner_-_June_2016.jpg")
)
def test_avif_svt_codec_fallback(image_basename):
    context = PilEngineTestCase().get_context()
    context.config.AVIF_CODEC = "svt"
    engine = Engine(context)
    with open(join(STORAGE_PATH, image_basename), "rb") as image_file:
        buffer = image_file.read()
    engine.load(buffer, ".jpg")

    with mock.patch("PIL.ImageFile.ImageFile.save") as mock_save:
        engine.read(".avif")
        mock_save.assert_called_once()
        assert mock_save.call_args[1].get("codec") == "auto"


@pytest.mark.xfail(reason="flaky test depending on the state of a dependency")
@skip_unless_avif
@pytest.mark.parametrize("srgb_profile", [None, "srgb.icc"])
def test_avif_convert_cmyk_color_profile_to_srgb(srgb_profile):
    context = PilEngineTestCase().get_context()
    if srgb_profile:
        context.config.SRGB_PROFILE = join(FIXTURES_PATH, srgb_profile)
    engine = Engine(context)
    with open(join(STORAGE_PATH, "cmyk-icc.jpg"), "rb") as image_file:
        buffer = image_file.read()
    engine.load(buffer, ".jpg")
    assert engine.image.getpixel((0, 0)) == (102, 1, 45, 0)
    avif_bytes = BytesIO(engine.read(".avif"))
    with Image.open(avif_bytes) as img:
        assert img.format == "AVIF"
        assert img.mode == "RGB"
        rgb_color = img.getpixel((0, 0))
        assert rgb_color == (148, 212, 212)


@skip_unless_avif
def test_avif_convert_gray_color_profile_to_srgb():
    context = PilEngineTestCase().get_context()
    engine = Engine(context)
    with open(join(STORAGE_PATH, "grayscale-icc.jpg"), "rb") as image_file:
        buffer = image_file.read()
    engine.load(buffer, ".jpg")
    assert engine.image.getpixel((0, 0)) == 186
    avif_bytes = BytesIO(engine.read(".avif"))
    with Image.open(avif_bytes) as img:
        assert img.format == "AVIF"
        assert img.mode == "RGB"
        rgb_color = img.getpixel((0, 0))
        assert rgb_color == (200, 200, 200)


def _animated_gif(frames, disposal, **options):
    with BytesIO() as source:
        frames[0].save(
            source,
            "GIF",
            save_all=True,
            append_images=frames[1:],
            loop=0,
            disposal=disposal,
            **options,
        )
        return source.getvalue()


def _frame_alphas(buffer):
    with Image.open(BytesIO(buffer)) as image:
        return [
            frame.convert("RGBA").getchannel("A").tobytes()
            for frame in ImageSequence.Iterator(image)
        ]


def _visible_pixels(frame):
    # Premultiplied, so every transparent pixel compares equal
    return frame.convert("RGBA").convert("RGBa").tobytes()


def _visible_frames(buffer):
    with Image.open(BytesIO(buffer)) as image:
        return [
            _visible_pixels(frame) for frame in ImageSequence.Iterator(image)
        ]


def _expected_alphas(engine):
    # convert() on a copy, since it rewrites the palette of a P image
    return [
        frame.image.copy().convert("RGBA").getchannel("A").tobytes()
        for frame in engine.frame_engines()
    ]


def _assert_alphas_match(actual, expected):
    assert len(actual) == len(expected)
    for frame_alphas, expected_alphas in zip(actual, expected):
        # GIF has no partial alpha, so resampled edges may go either way
        mismatches = [
            alpha
            for alpha, expected_alpha in zip(frame_alphas, expected_alphas)
            if expected_alpha in (0, 255)
            and (alpha == 0) != (expected_alpha == 0)
        ]
        assert not mismatches


def _moving_squares(*fills):
    frames = []
    for offset, fill in enumerate(fills):
        frame = Image.new("RGBA", (48, 24), (0, 0, 0, 0))
        ImageDraw.Draw(frame).rectangle(
            [offset * 16, 4, offset * 16 + 12, 16], fill=fill + (255,)
        )
        frames.append(frame)
    return frames


@pytest.mark.parametrize("resize", [False, True])
def test_animated_gif_frames_clear_what_moved_away(resize):
    frames = _moving_squares((220, 40, 60), (40, 160, 60), (40, 60, 220))
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(_animated_gif(frames, disposal=2), ".gif")
    if resize:
        engine.resize(24, 12)
    expected = _expected_alphas(engine)

    actual = _frame_alphas(engine.read(".gif"))

    _assert_alphas_match(actual, expected)


def _palette_frames(frames):
    # The opaque colors get palette entries of their own, apart from the
    # transparent one at index 0. Pillow turns an opaque black edge of the
    # later frames transparent when it makes the palette from RGBA frames
    # (10.4 and 11.1) and when it optimizes this one (10.4 to 13.0)
    pixels = [frame.tobytes() for frame in frames]
    opaque = sorted(
        {
            data[offset : offset + 3]
            for data in pixels
            for offset in range(0, len(data), 4)
            if data[offset + 3]
        }
    )
    palette_frames = []
    for frame, data in zip(frames, pixels):
        indexes = bytes(
            (
                1 + opaque.index(data[offset : offset + 3])
                if data[offset + 3]
                else 0
            )
            for offset in range(0, len(data), 4)
        )
        palette_frame = Image.frombytes("P", frame.size, indexes)
        palette_frame.putpalette(bytes(3) + b"".join(opaque))
        palette_frames.append(palette_frame)

    return palette_frames


def test_animated_gif_frames_keep_opaque_edges_in_the_transparent_color():
    frames = _moving_squares((220, 40, 60), (40, 160, 60), (40, 60, 220))
    for frame in frames:
        ImageDraw.Draw(frame).rectangle([0, 21, 47, 23], fill=(0, 0, 0, 255))
    source = _animated_gif(
        _palette_frames(frames), disposal=2, transparency=0, optimize=False
    )
    assert _visible_frames(source) == [_visible_pixels(f) for f in frames]
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(source, ".gif")

    result = engine.read(".gif")

    assert _visible_frames(result) == [_visible_pixels(f) for f in frames]


def _expected_visible_frames(engine):
    return [
        _visible_pixels(frame.image.copy()) for frame in engine.frame_engines()
    ]


def test_animated_gif_starting_transparent_keeps_a_single_header():
    blank = Image.new("RGBA", (48, 24), (0, 0, 0, 0))
    squares = _moving_squares((220, 40, 60), (40, 160, 60))
    frames = [blank, squares[0], blank, squares[1], blank]
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(_animated_gif(frames, disposal=2), ".gif")
    expected = _expected_visible_frames(engine)

    result = engine.read(".gif")

    # Pillow reads past a second GIF header, browsers and gifsicle do not
    assert len(_gif_transparency_indexes(result)) == len(frames)
    assert _visible_frames(result) == expected


def test_animated_gif_sharing_its_first_frame_keeps_a_single_header():
    blank = Image.new("RGBA", (48, 24), (0, 0, 0, 0))
    frames = [blank, *_moving_squares((220, 40, 60), (40, 160, 60))]
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(_animated_gif(frames, disposal=2), ".gif")
    frame_engines = engine.frame_engines()
    frame_engines[-1].image = frame_engines[0].image
    expected = _expected_visible_frames(engine)

    result = engine.read(".gif")

    assert len(_gif_transparency_indexes(result)) == len(frames)
    assert _visible_frames(result) == expected


@pytest.mark.parametrize("first_visible", [True, False])
def test_animated_gif_painting_past_its_palette_keeps_its_frames(
    first_visible,
):
    frames = [Image.new("P", (48, 24), 3) for _ in range(3)]
    frames[0].putpalette(
        [220, 40, 60, 40, 160, 60, 40, 60, 220, 250, 250, 250]
    )
    if first_visible:
        ImageDraw.Draw(frames[0]).rectangle([0, 4, 12, 16], fill=0)
    # Past the four entries of the color table
    frames[1].paste(4, (0, 0, 48, 24))
    ImageDraw.Draw(frames[2]).rectangle([16, 4, 28, 16], fill=1)
    header, _ = GifImagePlugin.getheader(frames[0])
    source = b"".join(header)
    for frame in frames:
        source += b"".join(
            GifImagePlugin.getdata(frame, transparency=3, disposal=2)
        )
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(source + b";", ".gif")
    expected = _expected_visible_frames(engine)

    result = engine.read(".gif")

    assert len(_gif_transparency_indexes(result)) == len(frames)
    assert _visible_frames(result) == expected


@pytest.mark.parametrize("resize", [False, True])
def test_animated_gif_frames_clear_after_an_opaque_frame(resize):
    frames = []
    for offset in range(3):
        frame = Image.new("P", (48, 24), 0 if offset else 1)
        frame.putpalette([0, 0, 0, 40, 60, 220, 220, 40, 60])
        ImageDraw.Draw(frame).rectangle(
            [offset * 16, 4, offset * 16 + 12, 16], fill=2
        )
        frames.append(frame)
    source = _animated_gif(frames, disposal=2, transparency=0, optimize=False)
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(source, ".gif")
    if resize:
        engine.resize(24, 12)
    expected = _expected_alphas(engine)

    actual = _frame_alphas(engine.read(".gif"))

    # Decoders that restore a disposed frame to its background color, as
    # Pillow does, need a transparent entry even in an opaque frame
    _assert_alphas_match(actual, expected)


def test_animated_gif_frames_clear_after_an_opaque_canvas():
    frames = _moving_squares((220, 40, 60), (40, 160, 60), (40, 60, 220))
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(_animated_gif(frames, disposal=2), ".gif")
    engine.frame_engines()[1].image = Image.new("RGB", (48, 24), (40, 60, 220))
    expected = _expected_alphas(engine)

    actual = _frame_alphas(engine.read(".gif"))

    _assert_alphas_match(actual, expected)


def test_animated_gif_frames_clear_after_a_frame_using_every_color():
    frames = _moving_squares((220, 40, 60), (40, 160, 60), (40, 60, 220))
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(_animated_gif(frames, disposal=2), ".gif")
    rng = Random(0)
    every_color = Image.new("P", (48, 24))
    every_color.putpalette([rng.randrange(256) for _ in range(768)])
    every_color.putdata([index % 256 for index in range(48 * 24)])
    engine.frame_engines()[0].image = every_color
    expected = _expected_alphas(engine)

    actual = _frame_alphas(engine.read(".gif"))

    _assert_alphas_match(actual, expected)
    assert actual[1].count(0) > 0


def test_animated_gif_frames_that_never_clear_keep_their_disposal():
    frames = []
    for count in range(1, 4):
        frame = Image.new("RGBA", (48, 24), (0, 0, 0, 0))
        for offset in range(count):
            ImageDraw.Draw(frame).rectangle(
                [offset * 16, 4, offset * 16 + 12, 16], fill=(220, 40, 60, 255)
            )
        frames.append(frame)
    source = _animated_gif(frames, disposal=1)
    engine = Engine(PilEngineTestCase().get_context())
    engine.load(source, ".gif")

    result = engine.read(".gif")

    with Image.open(BytesIO(result)) as image:
        disposals = [
            frame.disposal_method for frame in ImageSequence.Iterator(image)
        ]
    assert disposals == [0] * len(frames)
    assert _frame_alphas(result) == _frame_alphas(source)


GRAY_16BIT_SAMPLES = (0x2000, 0x8000, 0xFEFF, 0xFFFF)
GRAY_16BIT_AS_8BIT = [0x20, 0x80, 0xFE, 0xFF]
GRAY_16BIT_SHARED_BYTES = (0x20FF, 0x8000, 0xFF80, 0xFFFF)
GRAY_BAND = 16


def gray_16bit_engine(mode="I;16", samples=GRAY_16BIT_SAMPLES, **info):
    byte_order = ">" if mode == "I;16B" else "<"
    row = b"".join(
        struct.pack(f"{byte_order}H", sample) * GRAY_BAND for sample in samples
    )
    size = (GRAY_BAND * len(samples), GRAY_BAND)
    image = Image.frombytes(mode, size, row * GRAY_BAND)
    image.info.update(info)
    engine = Engine(Context(config=Config()))
    engine.image = image

    return engine


def gray_bands(image, band=0):
    middle = GRAY_BAND // 2
    image = image.convert("RGBA")

    return [
        image.getpixel((GRAY_BAND * index + middle, middle))[band]
        for index in range(len(GRAY_16BIT_SAMPLES))
    ]


@pytest.mark.parametrize("mode", ["I;16", "I;16L", "I;16B"])
@pytest.mark.parametrize(
    "extension, tolerance",
    [
        (".gif", 0),
        (".webp", 0),
        (".jpg", 2),
        pytest.param(
            ".avif",
            2,
            marks=pytest.mark.skipif(
                not AVIF_AVAILABLE, reason="AVIF format support not found"
            ),
        ),
    ],
)
def test_16bit_grayscale_is_scaled_down_for_8bit_formats(
    mode, extension, tolerance
):
    engine = gray_16bit_engine(mode)

    image = Image.open(BytesIO(engine.read(extension, 100)))

    for got, expected in zip(gray_bands(image), GRAY_16BIT_AS_8BIT):
        assert abs(got - expected) <= tolerance


@pytest.mark.parametrize(
    "extension, tolerance",
    [
        (".png", 0),
        (".tif", 0),
        pytest.param(
            ".heic",
            0x100,
            marks=pytest.mark.skipif(
                not HEIF_AVAILABLE, reason="HEIF format support not found"
            ),
        ),
    ],
)
@pytest.mark.parametrize("mode", ["I;16", "I;16B"])
def test_16bit_grayscale_keeps_its_depth_where_the_format_holds_it(
    mode, extension, tolerance
):
    engine = gray_16bit_engine(mode)

    image = Image.open(BytesIO(engine.read(extension, 100)))

    assert image.mode == "I;16"
    for got, expected in zip(image.getextrema(), (0x2000, 0xFFFF)):
        assert abs(got - expected) <= tolerance


@skip_unless_16_bit_resampling
def test_16bit_grayscale_big_endian_is_resized_like_little_endian():
    little = gray_16bit_engine("I;16", dpi=(300, 300))
    big = gray_16bit_engine("I;16B", dpi=(300, 300))

    for engine in (little, big):
        engine.resize(GRAY_BAND * 2, GRAY_BAND // 2)

    assert (
        big.image.convert("I").tobytes() == little.image.convert("I").tobytes()
    )
    assert big.image.info == {"dpi": (300, 300)}


@pytest.mark.parametrize("mode", ["I;16", "I;16L", "I;16B"])
def test_16bit_grayscale_is_scaled_down_for_the_filters(mode):
    engine = gray_16bit_engine(mode)

    data_mode, data = engine.image_data_as_rgb()

    assert data_mode == "RGB"
    assert data == engine.image.tobytes()
    assert gray_bands(engine.image) == GRAY_16BIT_AS_8BIT


@pytest.mark.parametrize("update_image", [True, False])
def test_16bit_grayscale_is_scaled_down_to_8bit_grayscale(update_image):
    engine = gray_16bit_engine()

    image = engine.convert_to_grayscale(update_image=update_image)

    assert image.mode == "L"
    assert gray_bands(image) == GRAY_16BIT_AS_8BIT
    assert engine.image.mode == ("L" if update_image else "I;16")


def test_16bit_grayscale_is_scaled_down_when_it_gains_alpha():
    engine = gray_16bit_engine()

    engine.enable_alpha()

    assert engine.image.mode == "RGBA"
    assert gray_bands(engine.image) == GRAY_16BIT_AS_8BIT
    assert gray_bands(engine.image, band=3) == [255, 255, 255, 255]


def test_16bit_grayscale_colorkey_follows_the_samples():
    engine = gray_16bit_engine(transparency=0x8000)

    assert engine.has_transparency()

    mode, _ = engine.image_data_as_rgb()

    assert mode == "RGBA"
    assert gray_bands(engine.image) == GRAY_16BIT_AS_8BIT
    assert gray_bands(engine.image, band=3) == [255, 0, 255, 255]


@pytest.mark.parametrize("alpha, mode", [(True, "LA"), (False, "L")])
def test_16bit_grayscale_colorkey_reaches_8bit_grayscale(alpha, mode):
    engine = gray_16bit_engine(transparency=0x8000)

    engine.convert_to_grayscale(alpha=alpha)

    assert engine.image.mode == mode
    assert gray_bands(engine.image) == GRAY_16BIT_AS_8BIT
    assert gray_bands(engine.image, band=3) == [255, 0, 255, 255]


@pytest.mark.parametrize("alpha,mode", [(True, "LA"), (False, "L")])
def test_premultiplied_gray_is_converted_to_grayscale(alpha, mode):
    engine = Engine(Context(config=Config()))
    engine.image = Image.new("LA", (4, 4), (100, 51)).convert("La")

    image = engine.convert_to_grayscale(alpha=alpha)

    assert image.mode == mode
    assert image.getpixel((0, 0)) == ((100, 51) if alpha else 100)


@pytest.mark.parametrize("alpha", [True, False])
def test_lab_is_converted_to_grayscale_for_the_detectors(alpha):
    engine = Engine(Context(config=Config()))
    engine.image = Image.new("LAB", (4, 4), (137, 128, 128))

    image = engine.convert_to_grayscale(update_image=False, alpha=alpha)

    assert image.mode == "L"
    assert abs(image.getpixel((0, 0)) - 128) <= 3
    assert engine.image.mode == "LAB"


def test_16bit_grayscale_keeps_what_the_image_carries():
    engine = gray_16bit_engine(icc_profile=b"profile", dpi=(300, 300))

    engine.convert_to_grayscale()

    assert engine.image.info == {"icc_profile": b"profile", "dpi": (300, 300)}


def test_16bit_grayscale_colorkey_reaches_an_8bit_format():
    engine = gray_16bit_engine(transparency=0x8000)

    image = Image.open(BytesIO(engine.read(".webp", 100)))

    assert gray_bands(image, band=3) == [255, 0, 255, 255]


@pytest.mark.parametrize("mode", ["I;16", "I;16L", "I;16B"])
def test_16bit_grayscale_colorkey_becomes_alpha_before_a_resize(mode):
    engine = gray_16bit_engine(mode, transparency=0x8000)
    band = GRAY_BAND // 2

    engine.resize(band * len(GRAY_16BIT_SAMPLES), band)

    assert engine.image.mode == "LA"
    middles = [
        engine.image.getpixel((band * index + band // 2, band // 2))
        for index in range(len(GRAY_16BIT_SAMPLES))
    ]
    assert [alpha for _, alpha in middles] == [255, 0, 255, 255]
    assert [gray for gray, alpha in middles if alpha] == [0x20, 0xFE, 0xFF]
    image = Image.open(BytesIO(engine.read(".webp", 100))).convert("RGBA")
    assert image.getpixel((band + band // 2, band // 2))[3] == 0


def test_16bit_grayscale_colorkey_of_no_sample_is_not_transparency():
    engine = gray_16bit_engine(transparency=0x4000)

    assert not engine.has_transparency()


def test_16bit_grayscale_colorkey_next_to_a_sample_is_not_transparency():
    engine = gray_16bit_engine(transparency=0x8001)

    assert not engine.has_transparency()

    data_mode, _ = engine.image_data_as_rgb()

    assert data_mode == "RGB"
    assert gray_bands(engine.image) == GRAY_16BIT_AS_8BIT


@pytest.mark.parametrize("mode", ["I;16", "I;16L", "I;16B"])
def test_16bit_grayscale_colorkey_takes_whole_samples_only(mode):
    engine = gray_16bit_engine(
        mode, GRAY_16BIT_SHARED_BYTES, transparency=0xFFFF
    )

    assert engine.has_transparency()

    data_mode, _ = engine.image_data_as_rgb()

    assert data_mode == "RGBA"
    assert gray_bands(engine.image) == [0x20, 0x80, 0xFF, 0xFF]
    assert gray_bands(engine.image, band=3) == [255, 255, 255, 0]


@pytest.mark.parametrize("extension", [".webp", ".gif"])
def test_16bit_grayscale_whole_sample_colorkey_reaches_8bit_formats(extension):
    engine = gray_16bit_engine(
        samples=GRAY_16BIT_SHARED_BYTES, transparency=0xFFFF
    )

    image = Image.open(BytesIO(engine.read(extension, 100)))

    assert gray_bands(image, band=3) == [255, 255, 255, 0]


def test_16bit_grayscale_whole_sample_colorkey_survives_a_resize():
    engine = gray_16bit_engine(
        samples=GRAY_16BIT_SHARED_BYTES, transparency=0xFFFF
    )
    band = GRAY_BAND // 2

    engine.resize(band * len(GRAY_16BIT_SAMPLES), band)

    middles = [
        engine.image.getpixel((band * index + band // 2, band // 2))
        for index in range(len(GRAY_16BIT_SAMPLES))
    ]
    assert middles[:3] == [(0x20, 255), (0x80, 255), (0xFF, 255)]
    assert middles[3][1] == 0


EXIF_SOURCES = ["JPEG", "PNG", "WEBP"] + (["AVIF"] if AVIF_AVAILABLE else [])
EXIF_OUTPUTS = [".jpg", ".png", ".webp"] + (
    [".avif"] if AVIF_AVAILABLE else []
)


def _source_with_exif(image_format, **options):
    image = Image.new("RGB", (60, 40), "red")
    image.paste("blue", (0, 0, 30, 40))
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    exif[ExifTags.Base.Make] = "thumbor"

    with BytesIO() as buffer:
        image.save(
            buffer, image_format, exif=exif.tobytes(), quality=100, **options
        )
        return buffer.getvalue()


def _engine_with_exif(image_format, **settings):
    config = Config(SECURITY_KEY="ACME-SEC", **settings)
    engine = Engine(Context(config=config))
    engine.load(_source_with_exif(image_format), None)

    return engine


@pytest.mark.parametrize("image_format", EXIF_SOURCES)
def test_reorientate_reads_the_exif_of_the_source(image_format, caplog):
    source = _source_with_exif(image_format)
    with Image.open(BytesIO(source)) as image:
        expected = ImageOps.exif_transpose(image).convert("RGB")
    engine = _engine_with_exif(image_format)

    with caplog.at_level(logging.ERROR, logger="thumbor"):
        assert engine.get_orientation() == 6
        engine.reorientate()

    assert engine.size == (40, 60)
    assert engine.get_orientation() == 1
    assert caplog.records == []

    assert engine.image.convert("RGB").tobytes() == expected.tobytes()


@skip_unless_heif
@pytest.mark.parametrize("image_format", EXIF_SOURCES)
def test_reorientated_pixels_are_not_turned_again_in_heif(image_format):
    engine = _engine_with_exif(image_format)
    engine.reorientate()

    with Image.open(BytesIO(engine.read(".heic", 80))) as result:
        assert result.size == (40, 60)
        assert result.getexif().get(ExifTags.Base.Orientation, 1) == 1


XMP = (
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description xmlns:tiff="http://ns.adobe.com/tiff/1.0/"'
    ' xmlns:dc="http://purl.org/dc/elements/1.1/" dc:title="thumbor"{}'
    "</rdf:RDF></x:xmpmeta>"
)


def _xmp_option(image_format, xmp):
    if image_format != "PNG":
        return {"xmp": xmp.encode()}

    text = PngImagePlugin.PngInfo()
    text.add_itxt("XML:com.adobe.xmp", xmp)

    return {"pnginfo": text}


@skip_unless_heif
@pytest.mark.parametrize("image_format", ["JPEG", "PNG", "WEBP"])
@pytest.mark.parametrize(
    "orientation",
    [
        ' tiff:Orientation="6"/>',
        "><tiff:Orientation>6</tiff:Orientation></rdf:Description>",
    ],
    ids=["attribute", "element"],
)
def test_reorientated_pixels_are_not_turned_again_by_the_xmp(
    image_format, orientation
):
    options = _xmp_option(image_format, XMP.format(orientation))
    config = Config(SECURITY_KEY="ACME-SEC")
    engine = Engine(Context(config=config))
    engine.load(_source_with_exif(image_format, **options), None)
    engine.reorientate()

    packets = [
        engine.image.info[name]
        for name in ("xmp", "XML:com.adobe.xmp")
        if name in engine.image.info
    ]
    assert packets
    for packet in packets:
        if isinstance(packet, bytes):
            packet = packet.decode()
        assert "tiff:Orientation" not in packet
        assert 'dc:title="thumbor"' in packet

    with Image.open(BytesIO(engine.read(".heic", 80))) as result:
        assert result.size == (40, 60)


def test_reorientate_adds_no_exif_to_an_image_that_carries_none():
    engine = _engine_with_exif("JPEG")
    del engine.image.info["exif"]
    engine.reorientate()

    assert engine.size == (40, 60)
    assert "exif" not in engine.image.info


@pytest.mark.parametrize("image_format", EXIF_SOURCES)
@pytest.mark.parametrize("extension", EXIF_OUTPUTS)
def test_preserved_exif_reaches_the_output(image_format, extension):
    engine = _engine_with_exif(image_format, PRESERVE_EXIF_INFO=True)

    with Image.open(BytesIO(engine.read(extension, 80))) as result:
        exif = result.getexif()

    assert exif[ExifTags.Base.Make] == "thumbor"
    assert exif[ExifTags.Base.Orientation] == 6


BARE_EXIF_SOURCES = (
    ["WEBP"]
    + (["AVIF"] if AVIF_AVAILABLE else [])
    + (["HEIF"] if HEIF_AVAILABLE else [])
)


@pytest.mark.parametrize("image_format", BARE_EXIF_SOURCES)
def test_exif_stored_without_the_header_reaches_a_jpeg(image_format):
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "thumbor"
    bare_exif = exif.tobytes().removeprefix(b"Exif\x00\x00")

    with BytesIO() as buffer:
        image = Image.new("RGB", (60, 40), "red")
        image.save(buffer, image_format, exif=bare_exif)
        source = buffer.getvalue()

    with Image.open(BytesIO(source)) as image:
        assert image.info["exif"].startswith((b"II", b"MM"))

    config = Config(SECURITY_KEY="ACME-SEC", PRESERVE_EXIF_INFO=True)
    engine = Engine(Context(config=config))
    engine.load(source, None)

    with Image.open(BytesIO(engine.read(".jpg", 80))) as result:
        assert result.getexif()[ExifTags.Base.Make] == "thumbor"


def test_exif_kept_whole_for_its_copyright_reaches_a_jpeg():
    # This EXIF cannot be read, so the copyright option keeps all of it
    with Image.open(join(STORAGE_PATH, "broken-exif-tag.jpg")) as image:
        exif = image.info["exif"]

    with BytesIO() as buffer:
        image = Image.new("RGB", (60, 40), "red")
        image.save(buffer, "WEBP", exif=exif.removeprefix(b"Exif\x00\x00"))
        source = buffer.getvalue()

    config = Config(SECURITY_KEY="ACME-SEC", PRESERVE_EXIF_COPYRIGHT_INFO=True)
    engine = Engine(Context(config=config))
    engine.load(source, None)

    with Image.open(BytesIO(engine.read(".jpg", 80))) as result:
        assert result.info["exif"] == exif


def _png_with_text_exif(chunk, after_image_data):
    text = PngImagePlugin.PngInfo()
    if chunk == "iTXt":
        text.add_itxt("exif", "not exif")
    else:
        text.add_text("exif", "not exif", zip=True)

    with BytesIO() as buffer:
        Image.new("RGB", (60, 40), "red").save(buffer, "PNG", pnginfo=text)
        source = buffer.getvalue()

    if after_image_data:
        start = source.index(chunk.encode()) - 4
        (length,) = struct.unpack(">I", source[start : start + 4])
        end = start + length + 12
        image_end = source.index(b"IEND") - 4
        source = (
            source[:start]
            + source[end:image_end]
            + source[start:end]
            + source[image_end:]
        )

    return source


@pytest.mark.parametrize("extension", [".png", ".jpg", ".webp"])
@pytest.mark.parametrize(
    "option", ["PRESERVE_EXIF_INFO", "PRESERVE_EXIF_COPYRIGHT_INFO"]
)
@pytest.mark.parametrize("after_image_data", [False, True])
@pytest.mark.parametrize("chunk", ["iTXt", "zTXt"])
def test_exif_that_comes_as_text_is_ignored(
    chunk, after_image_data, option, extension
):
    source = _png_with_text_exif(chunk, after_image_data)

    with Image.open(BytesIO(source)) as image:
        assert ("exif" in image.info) is not after_image_data
        image.load()
        assert isinstance(image.info["exif"], str)

    config = Config(SECURITY_KEY="ACME-SEC", **{option: True})
    engine = Engine(Context(config=config))
    engine.load(source, None)
    # Loads the pixels, and with them a chunk that follows the image data
    engine.resize(30, 20)

    assert engine.exif is None

    with Image.open(BytesIO(engine.read(extension, 80))) as result:
        assert result.size == (30, 20)
        assert "exif" not in result.info


@pytest.mark.parametrize(
    "exif, expected",
    [
        (None, None),
        ("text", None),
        (b"", b""),
        (b"MM\x00*tiff", b"Exif\x00\x00MM\x00*tiff"),
        (b"II*\x00tiff", b"Exif\x00\x00II*\x00tiff"),
        (b"MM*\x00tiff", b"Exif\x00\x00MM*\x00tiff"),
        (b"Exif\x00\x00MM\x00*tiff", b"Exif\x00\x00MM\x00*tiff"),
        (b"something else", b"something else"),
    ],
)
def test_adds_the_exif_header_to_a_bare_tiff_block(exif, expected):
    assert _with_exif_header(exif) == expected


@pytest.mark.parametrize(
    "exif, expected",
    [
        (None, None),
        (b"", b""),
        (b"Exif\x00\x00MM\x00*tiff", b"MM\x00*tiff"),
        (b"MM\x00*tiff", b"MM\x00*tiff"),
        (b"something else", b"something else"),
    ],
)
def test_strips_the_exif_header(exif, expected):
    assert _without_exif_header(exif) == expected


def bilinear_engine(source, engine_class=Engine, **options):
    # The default filter overshoots next to an edge, and alpha is clipped there
    config = Config(
        SECURITY_KEY="ACME-SEC", PILLOW_RESAMPLING_FILTER="BILINEAR", **options
    )
    engine = engine_class(Context(config=config))
    engine.load(source, None)

    return engine


def png_engine(image, **png_options):
    png_buffer = BytesIO()
    image.save(png_buffer, "PNG", **png_options)

    return bilinear_engine(png_buffer.getvalue())


def colorkey_engine(mode, colorkey, color):
    image = Image.new(mode, (40, 20), color)
    image.paste(colorkey, (0, 0, 20, 20))
    engine = png_engine(image, transparency=colorkey)
    assert engine.has_transparency()

    return engine, image


def png_chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data))
    )


def rgb_16bit_colorkey_engine(colorkey, color):
    # Pillow writes no 16-bit RGB, and reads it as 8-bit RGB next to a
    # colorkey that keeps its 16-bit samples
    row = b"\0" + struct.pack(">3H", *colorkey) * 20
    row += struct.pack(">3H", *color) * 20
    engine = bilinear_engine(
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">2I5B", 40, 20, 16, 2, 0, 0, 0))
        + png_chunk(b"tRNS", struct.pack(">3H", *colorkey))
        + png_chunk(b"IDAT", zlib.compress(row * 20))
        + png_chunk(b"IEND", b"")
    )
    assert engine.has_transparency()

    return engine


@pytest.mark.parametrize(
    "mode, colorkey, color",
    [
        ("1", 255, 0),
        ("L", 255, 40),
        ("L", 90, 200),
        ("RGB", (255, 255, 255), (20, 40, 160)),
        ("RGB", (200, 30, 30), (20, 40, 160)),
    ],
)
def test_resized_colorkey_is_the_background_of_a_jpeg(mode, colorkey, color):
    engine, source = colorkey_engine(mode, colorkey, color)
    expected = source.convert("RGB").resize(
        (15, 9), engine.get_resize_filter()
    )

    engine.resize(15, 9)
    result = Image.open(BytesIO(engine.read(".jpg", 100)))

    difference = ImageChops.difference(engine.image, expected)
    assert max(high for _, high in difference.getextrema()) <= 2
    background = result.convert("RGB").getpixel((0, 4))
    assert background == pytest.approx(expected.getpixel((0, 4)), abs=4)


@pytest.mark.parametrize(
    "steps",
    [
        ["resize", "convert_to_grayscale"],
        ["convert_to_grayscale", "resize"],
        ["convert_to_grayscale"],
    ],
)
def test_colorkey_background_of_a_jpeg_follows_the_grayscale_filter(steps):
    engine, _ = colorkey_engine("RGB", (200, 30, 30), (20, 40, 160))
    gray = Image.new("RGB", (1, 1), (200, 30, 30)).convert("L")
    arguments = {"resize": (20, 10), "convert_to_grayscale": ()}

    for step in steps:
        getattr(engine, step)(*arguments[step])
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == (gray.getpixel((0, 0)),) * 3


def test_grayscale_with_no_alpha_keeps_the_colorkey_of_an_rgb_image():
    engine, _ = colorkey_engine("RGB", (200, 30, 30), (20, 40, 160))
    gray = Image.new("RGB", (1, 1), (200, 30, 30)).convert("L")

    engine.convert_to_grayscale(alpha=False)

    assert engine.image.mode == "L"
    assert engine.image.info["transparency"] == gray.getpixel((0, 0))


def test_colorkey_background_of_a_jpeg_ignores_a_grayscale_copy():
    engine, _ = colorkey_engine("RGB", (200, 30, 30), (20, 40, 160))

    engine.resize(20, 10)
    engine.convert_to_grayscale(update_image=False)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == (200, 30, 30)


@pytest.mark.parametrize("promote", ["image_data_as_rgb", "enable_alpha"])
def test_colorkey_made_alpha_before_the_resize_is_the_background_of_a_jpeg(
    promote,
):
    engine, _ = colorkey_engine("RGB", (200, 30, 30), (20, 40, 160))

    getattr(engine, promote)()
    engine.resize(20, 10)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == (200, 30, 30)


def test_colorkey_background_of_a_jpeg_is_read_from_the_transparent_pixels():
    engine, _ = colorkey_engine("RGB", (200, 30, 30), (20, 40, 160))

    engine.enable_alpha()
    # Most of the transparent pixels change color, next to translucent ones
    engine.image.paste((90, 60, 30, 0), (0, 0, 12, 20))
    engine.image.paste((0, 160, 0, 128), (16, 0, 40, 20))
    engine.resize(20, 10)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == (90, 60, 30)


def test_colorkey_background_of_a_jpeg_survives_a_second_resize():
    engine, _ = colorkey_engine("RGB", (200, 30, 30), (20, 40, 160))

    engine.resize(20, 10)
    engine.resize(10, 5)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 2)) == (200, 30, 30)


def test_colorkey_of_no_pixel_is_not_the_background_of_a_jpeg():
    image = Image.new("RGB", (40, 20), (20, 40, 160))
    engine = png_engine(image, transparency=(200, 30, 30))

    engine.resize(20, 10)
    engine.image.putalpha(0)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == (20, 40, 160)


def test_colorkey_is_not_laid_under_an_image_with_no_alpha_channel():
    engine, _ = colorkey_engine("RGB", (200, 30, 30), (20, 40, 160))

    engine.resize(20, 10)
    engine.image = engine.image.convert("L")
    expected = engine.image.convert("RGB")
    engine.read(".jpg", 100)

    assert engine.image.tobytes() == expected.tobytes()


def test_transparent_pixels_of_an_alpha_channel_have_no_colorkey():
    engine, _ = colorkey_engine("RGB", (255, 255, 255), (20, 40, 160))
    engine.resize(20, 10)
    image = Image.new("RGBA", (40, 20), (20, 40, 160, 255))
    image.paste((200, 30, 30, 0), (0, 0, 20, 20))
    png_buffer = BytesIO()
    image.save(png_buffer, "PNG")
    engine.load(png_buffer.getvalue(), None)

    engine.resize(20, 10)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == (0, 0, 0)


def test_colorkey_of_an_engine_with_its_own_create_image_is_kept():
    class OwnImageEngine(Engine):
        def create_image(self, buffer):
            return Image.open(BytesIO(buffer))

    image = Image.new("RGB", (40, 20), (20, 40, 160))
    image.paste((200, 30, 30), (0, 0, 20, 20))
    png_buffer = BytesIO()
    image.save(png_buffer, "PNG", transparency=(200, 30, 30))
    engine = bilinear_engine(png_buffer.getvalue(), OwnImageEngine)

    engine.resize(20, 10)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == (200, 30, 30)


@pytest.mark.parametrize(
    "animated, background", [(True, (0, 0, 0)), (False, (90, 90, 90))]
)
def test_transparency_of_a_gif_is_a_colorkey_when_it_is_no_palette(
    animated, background
):
    image = Image.new("L", (40, 20), 200)
    image.paste(90, (0, 0, 20, 20))
    gif_buffer = BytesIO()
    image.save(gif_buffer, "GIF", transparency=90, optimize=False)
    # Pillow opens it in gray, but the frames of a GIF that may be animated
    # are palette images
    assert Image.open(BytesIO(gif_buffer.getvalue())).mode == "L"
    engine = bilinear_engine(
        gif_buffer.getvalue(), ALLOW_ANIMATED_GIFS=animated
    )

    engine.resize(20, 10)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == background


def test_transparent_entry_of_a_palette_is_not_a_colorkey():
    image = Image.new("P", (40, 20), 1)
    image.putpalette([200, 30, 30, 20, 40, 160])
    image.paste(0, (0, 0, 20, 20))
    engine = png_engine(image, transparency=0)
    assert engine.has_transparency()

    engine.resize(20, 10)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == (0, 0, 0)


def resized_gray_bands_of_a_jpeg(samples, colorkey):
    engine = png_engine(
        gray_16bit_engine(samples=samples).image, transparency=colorkey
    )
    band = GRAY_BAND // 2

    engine.resize(band * len(samples), band)
    engine.read(".jpg", 100)

    return [
        engine.image.getpixel((band * index + band // 2, band // 2))[0]
        for index in range(len(samples))
    ]


@pytest.mark.parametrize(
    "samples, colorkey, expected",
    [
        (GRAY_16BIT_SAMPLES, 0x8000, GRAY_16BIT_AS_8BIT),
        (GRAY_16BIT_SHARED_BYTES, 0xFFFF, [0x20, 0x80, 0xFF, 0xFF]),
    ],
)
def test_resized_16bit_grayscale_colorkey_is_the_background_of_a_jpeg(
    samples, colorkey, expected
):
    assert resized_gray_bands_of_a_jpeg(samples, colorkey) == expected


def test_16bit_grayscale_colorkey_next_to_a_sample_survives_a_resize():
    bands = resized_gray_bands_of_a_jpeg(GRAY_16BIT_SAMPLES, 0x8001)

    assert bands == GRAY_16BIT_AS_8BIT


def test_resized_16bit_rgb_colorkey_is_the_background_of_a_jpeg():
    engine = rgb_16bit_colorkey_engine((0x8080,) * 3, (0x1400, 0x2800, 0xA000))

    engine.resize(20, 10)
    engine.read(".jpg", 100)

    assert engine.image.getpixel((0, 5)) == (0x80, 0x80, 0x80)


def indexed_engine(mode, **png_options):
    image = Image.new(mode, (40, 20), 255 if mode == "1" else 1)
    if mode == "P":
        image.putpalette([200, 30, 30, 20, 40, 160])
    image.paste(0, (0, 0, 20, 20))

    return png_engine(image, **png_options)


def run_steps(engine, steps):
    arguments = {"resize": (20, 10), "convert_to_grayscale": ()}
    for step in steps:
        getattr(engine, step)(*arguments[step])


@pytest.mark.parametrize(
    "mode, png_options",
    [
        ("1", {"transparency": 0}),
        ("1", {"transparency": 255}),
        ("1", {}),
        ("P", {"transparency": 0}),
        ("P", {"transparency": bytes([0, 128])}),
        ("P", {}),
    ],
)
@pytest.mark.parametrize(
    "steps", [["resize"], ["resize", "convert_to_grayscale"]]
)
@pytest.mark.parametrize("extension", [".png", ".gif", None])
def test_reading_an_indexed_source_again_gives_the_same_bytes(
    mode, png_options, steps, extension
):
    engine = indexed_engine(mode, **png_options)
    run_steps(engine, steps)

    first = engine.read(extension)
    second = engine.read(extension)

    assert second == first


@pytest.mark.parametrize("mode", ["1", "P"])
@pytest.mark.parametrize(
    "steps", [["resize"], ["resize", "convert_to_grayscale"]]
)
@pytest.mark.parametrize("extension", [".png", None])
def test_every_read_writes_an_opaque_indexed_source_in_its_mode(
    mode, steps, extension
):
    engine = indexed_engine(mode)
    run_steps(engine, steps)

    written = [
        Image.open(BytesIO(engine.read(extension))).mode for _ in range(2)
    ]

    assert written == [mode, mode]


@pytest.mark.parametrize("extension", [".png", ".gif", None])
def test_reading_a_1bit_colorkey_of_no_pixel_again_gives_the_same_bytes(
    extension,
):
    engine = png_engine(Image.new("1", (40, 20), 0), transparency=255)
    engine.resize(20, 10)

    first = engine.read(extension)
    second = engine.read(extension)

    assert second == first


def test_second_read_keeps_the_transparency_of_a_resized_1bit_colorkey():
    engine = indexed_engine("1", transparency=0)
    engine.resize(20, 10)
    engine.read(".png")

    image = Image.open(BytesIO(engine.read(".png")))

    alpha = image.convert("RGBA").getchannel("A")
    assert alpha.getpixel((0, 5)) == 0
    assert alpha.getpixel((19, 5)) == 255
