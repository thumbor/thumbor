# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from itertools import product
from unittest import mock

import pytest
from PIL import Image, ImageSequence

from tests.base import AVIF_AVAILABLE, HEIF_AVAILABLE
from tests.handlers.test_gif_format_transparency import TABLE, l_shaped_gif
from thumbor.config import Config
from thumbor.context import Context
from thumbor.engines.pil import Engine

pytestmark = pytest.mark.skipif(
    not AVIF_AVAILABLE, reason="AVIF format support not found"
)

SIZE = (32, 16)
SQUARE = (8, 4, 24, 12)
INSIDE, OUTSIDE = (16, 8), (2, 2)

# Pillow reads a color table that starts like this one as no table
GRAYS = tuple((level,) * 3 for level in range(4))


def square(mode, canvas, ink, transparent=None):
    frame = Image.new(mode, SIZE, canvas)
    if mode == "P":
        frame.putpalette([0, 0, 0, 200, 40, 40])
    frame.paste(ink, SQUARE)
    if transparent is not None:
        frame.info["transparency"] = transparent
    return frame


def clear_palette():
    frame = square("P", 0, 1)
    frame.putpalette([0, 0, 0, 0, 200, 40, 40, 255], "RGBA")
    return frame


OPAQUE = {
    "P": lambda: square("P", 0, 1),
    "L": lambda: square("L", 0, 90),
    "RGB": lambda: square("RGB", (0, 0, 0), (200, 40, 40)),
}
CLEAR = {
    "P": lambda: square("P", 0, 1, transparent=0),
    "palette": clear_palette,
    "1": lambda: square("1", 0, 255, transparent=0),
    "L": lambda: square("L", 0, 90, transparent=0),
    "RGB": lambda: square("RGB", (0,) * 3, (200, 40, 40), (0,) * 3),
    "LA": lambda: square("LA", (0, 0), (90, 255)),
    "RGBA": lambda: square("RGBA", (0,) * 4, (200, 40, 40, 255)),
}
INKS = {
    **dict.fromkeys(("P", "palette", "RGB", "RGBA"), (200, 40, 40)),
    **dict.fromkeys(("L", "LA"), (90, 90, 90)),
    "1": (255, 255, 255),
}


def written_frames(data):
    with Image.open(BytesIO(data)) as result:
        assert result.format == "AVIF"
        return result.mode, [
            frame.convert("RGBA") for frame in ImageSequence.Iterator(result)
        ]


def clear_at(frames, position):
    # The alpha is lossy too: an opaque pixel can come back as 254
    return [frame.getpixel(position)[3] < 128 for frame in frames]


def write(*frames):
    engine = Engine(Context(config=Config()))
    engine.image = frames[0]
    return written_frames(engine.read_multiple(list(frames), ".avif"))


def modes_for_the_writer(frames, extension):
    engine = Engine(Context(config=Config()))
    engine.image = frames[0]
    with mock.patch.object(
        Image.Image, "save", autospec=True, side_effect=Image.Image.save
    ) as save:
        engine.read_multiple(frames, extension)

    (first, *_), options = save.call_args
    return [frame.mode for frame in (first, *options["append_images"])]


@pytest.mark.parametrize("opaque,clear", list(product(OPAQUE, CLEAR)))
@pytest.mark.parametrize("clear_first", (True, False))
def test_every_frame_keeps_its_own_transparency(opaque, clear, clear_first):
    frames = [CLEAR[clear](), OPAQUE[opaque]()]
    inks = [INKS[clear], INKS[opaque]]
    if not clear_first:
        frames.reverse()
        inks.reverse()

    _, written = write(*frames)

    assert clear_at(written, OUTSIDE) == [clear_first, not clear_first]
    assert clear_at(written, INSIDE) == [False, False]
    for frame, ink in zip(written, inks):
        assert frame.getpixel(INSIDE)[:3] == pytest.approx(ink, abs=16)


@pytest.mark.parametrize("first,second", list(product(CLEAR, repeat=2)))
def test_frames_that_are_all_transparent_stay_so(first, second):
    _, written = write(CLEAR[first](), CLEAR[second]())

    assert clear_at(written, OUTSIDE) == [True, True]
    assert clear_at(written, INSIDE) == [False, False]


@pytest.mark.parametrize("first,second", list(product(OPAQUE, repeat=2)))
def test_opaque_frames_are_written_without_alpha(first, second):
    mode, written = write(OPAQUE[first](), OPAQUE[second]())

    assert mode in ("L", "RGB")
    assert len(written) == 2


def test_frames_the_writer_converts_by_itself_are_not_copied():
    frames = [OPAQUE["P"](), CLEAR["P"](), CLEAR["LA"]()]

    assert modes_for_the_writer(frames, ".avif") == ["P", "P", "LA"]
    _, written = write(*frames)
    assert clear_at(written, OUTSIDE) == [False, True, True]
    assert clear_at(written, INSIDE) == [False, False, False]


@pytest.mark.parametrize(
    "extension",
    [
        ".gif",
        ".png",
        ".webp",
        pytest.param(
            ".heic",
            marks=pytest.mark.skipif(not HEIF_AVAILABLE, reason="no HEIF"),
        ),
    ],
)
def test_other_formats_get_the_frames_as_they_are(extension):
    frames = [OPAQUE["P"](), CLEAR["L"]()]

    assert modes_for_the_writer(frames, extension) == ["P", "L"]


@pytest.mark.parametrize("resize", (False, True))
def test_gif_with_gray_and_colored_tables_becomes_an_avif(resize):
    engine = Engine(Context(config=Config()))
    engine.load(
        l_shaped_gif([(GRAYS, 0, 3), (TABLE, 0, 1)], local_tables=True),
        ".gif",
    )
    if resize:
        engine.resize(64, 32)

    _, written = written_frames(engine.read(".avif", None))

    scale = 2 if resize else 1
    assert clear_at(written, (0, 0)) == [True, True]
    assert clear_at(written, (12 * scale, 6 * scale)) == [False, False]
