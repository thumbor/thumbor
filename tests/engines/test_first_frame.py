# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from unittest import TestCase

from PIL import Image

from thumbor.config import Config
from thumbor.context import Context
from thumbor.engines.json_engine import JSONEngine
from thumbor.engines.pil import Engine
from thumbor.importer import Importer


def gif(colors):
    buffer = BytesIO()
    first, *rest = [Image.new("RGB", (80, 60), color) for color in colors]
    first.save(buffer, "GIF", save_all=bool(rest), append_images=rest)

    return buffer.getvalue()


class FirstFrameTestCase(TestCase):
    @staticmethod
    def engine_of(*colors):
        config = Config(MAX_WIDTH=40, MAX_HEIGHT=40)
        importer = Importer(config)
        importer.import_modules()
        engine = Engine(Context(None, config, importer))
        engine.load(gif(colors), ".gif")
        engine.normalize()

        return engine

    def test_an_image_is_its_own_first_frame(self):
        engine = self.engine_of("red")

        assert engine.first_frame() is engine
        assert engine.image.size == (40, 30)

    def test_the_first_frame_of_an_animation_is_the_one_it_resized(self):
        engine = self.engine_of("red", "green", "blue")

        assert engine.first_frame() is engine.frame_engines()[0]
        assert engine.first_frame().image.size == (40, 30)
        assert engine.first_frame().image.convert("RGB").getpixel((0, 0)) == (
            255,
            0,
            0,
        )

    def test_json_engine_measures_itself_for_an_image(self):
        engine = JSONEngine(self.engine_of("red"), "red.gif")

        assert engine.first_frame() is engine

    def test_json_engine_measures_the_first_frame_of_an_animation(self):
        animation = self.engine_of("red", "green", "blue")
        engine = JSONEngine(animation, "animation.gif")

        assert engine.first_frame() is animation.frame_engines()[0]
