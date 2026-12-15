# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from os.path import abspath, dirname, join

from PIL import Image

from tests.fixtures.animated_webp import animation_bytes, decoded_frames
from thumbor.config import Config
from thumbor.context import Context
from thumbor.engines.pil import Engine

STORAGE_PATH = abspath(join(dirname(__file__), "../fixtures/images/"))


def load_engine(data, **settings):
    engine = Engine(Context(config=Config(**settings)))
    engine.load(data, None)
    return engine


def methods_replaced_on(engine):
    return sorted(
        name
        for name, value in vars(engine).items()
        if callable(value) and hasattr(Engine, name)
    )


def test_gif_engine_holds_one_frame_after_extract_cover():
    with open(join(STORAGE_PATH, "animated.gif"), "rb") as source:
        engine = load_engine(source.read())
    assert engine.is_multiple()
    assert engine.frame_count == 2
    assert methods_replaced_on(engine) == [
        "crop",
        "flip_horizontally",
        "flip_vertically",
        "read",
        "resize",
    ]

    engine.extract_cover()

    assert not engine.is_multiple()
    assert engine.frame_count == 1
    assert not methods_replaced_on(engine)


def test_webp_engine_keeps_its_transformed_first_frame():
    source = animation_bytes()
    engine = load_engine(source, QUALITY=100)
    assert "rotate" in methods_replaced_on(engine)
    engine.crop(4, 2, 44, 22)

    engine.extract_cover()
    engine.rotate(90)

    assert not methods_replaced_on(engine)
    expected = (
        decoded_frames(source)[0]
        .crop((4, 2, 44, 22))
        .transpose(Image.Transpose.ROTATE_90)
    )
    assert [frame.tobytes() for frame in decoded_frames(engine.read())] == [
        expected.tobytes()
    ]
