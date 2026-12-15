# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import warnings
from io import BytesIO
from shutil import which
from unittest import mock

from PIL import GifImagePlugin, Image

from tests.base import TestCase
from thumbor.config import Config
from thumbor.context import ServerParameters
from thumbor.engines.gif import Engine
from thumbor.importer import Importer

PAINTED = [0, 1, 2, 2]
GRAPHIC_CONTROL = bytes((0x21, 0xF9, 0x04))


def frame(painted):
    image = Image.new("P", (len(painted), 1))
    image.putpalette(bytes((255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0)))
    image.putdata(painted)

    return image


def still_gif(**options):
    buffer = BytesIO()
    frame(PAINTED).save(buffer, "GIF", **options)

    return buffer.getvalue()


def gif_of_two_frames():
    buffer = BytesIO()
    frame(PAINTED).save(
        buffer,
        "GIF",
        save_all=True,
        append_images=[frame(PAINTED[::-1])],
        transparency=1,
        disposal=2,
        duration=100,
    )

    return buffer.getvalue()


def naming_another_transparent_entry(data, entry):
    index = data.index(GRAPHIC_CONTROL) + len(GRAPHIC_CONTROL) + 3

    return data[:index] + bytes((entry,)) + data[index + 1 :]


def frames_naming_a_transparent_entry(data):
    return [bool(block[0] & 1) for block in data.split(GRAPHIC_CONTROL)[1:]]


def naming_none_in_frame(data, number):
    blocks = data.split(GRAPHIC_CONTROL)
    block = blocks[number + 1]
    blocks[number + 1] = bytes((block[0] & ~1,)) + block[1:]

    return GRAPHIC_CONTROL.join(blocks)


class GifsicleEngineHasTransparencyTestCase(TestCase):
    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            ENGINE="thumbor.engines.gif",
            USE_GIFSICLE_ENGINE=True,
        )

    def get_importer(self):
        return Importer(self.config)

    def get_server(self):
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.gifsicle_path = which("gifsicle")
        return server

    def loaded(self, buffer):
        engine = Engine(self.context)
        engine.load(buffer, ".gif")

        return engine

    def test_has_transparency_is_what_the_first_frame_names(self):
        with_a_transparent_pixel = still_gif(transparency=1)
        two_frames = gif_of_two_frames()
        only_in_the_first = naming_none_in_frame(two_frames, 1)
        only_in_the_second = naming_none_in_frame(two_frames, 0)
        assert frames_naming_a_transparent_entry(only_in_the_first) == [
            True,
            False,
        ]
        assert frames_naming_a_transparent_entry(only_in_the_second) == [
            False,
            True,
        ]
        gifs = {
            "opaque": (still_gif(), False),
            "with a transparent pixel": (with_a_transparent_pixel, True),
            "with a transparent entry that no pixel has": (
                naming_another_transparent_entry(with_a_transparent_pixel, 3),
                True,
            ),
            "naming one only in the first frame": (only_in_the_first, True),
            "naming one only in the second frame": (only_in_the_second, False),
        }
        for name, (buffer, expected) in gifs.items():
            with self.subTest(gif=name):
                assert self.loaded(buffer).has_transparency() is expected

    def test_has_transparency_decodes_no_frame(self):
        engine = self.loaded(still_gif(transparency=1))
        with mock.patch.object(
            GifImagePlugin.GifImageFile,
            "load",
            autospec=True,
            side_effect=GifImagePlugin.GifImageFile.load,
        ) as load:
            assert engine.has_transparency()
            assert not load.called

            Image.open(BytesIO(engine.buffer)).convert("RGBA")
            assert load.called

    def test_has_transparency_of_a_gif_over_max_pixels(self):
        engine = self.loaded(still_gif())
        assert not engine.has_transparency()

        for limit, refusal in (
            (1, Image.DecompressionBombError),
            (3, Image.DecompressionBombWarning),
        ):
            with (
                self.subTest(limit=limit),
                mock.patch.object(Image, "MAX_IMAGE_PIXELS", limit),
                warnings.catch_warnings(),
            ):
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with self.assertRaises(refusal):
                    Image.open(BytesIO(engine.buffer))

                assert engine.has_transparency()
