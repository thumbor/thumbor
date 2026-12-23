# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

from io import BytesIO
from unittest import mock

import pytest
from PIL import GifImagePlugin, Image, ImageSequence
from PIL import __version__ as PILLOW_VERSION

from tests.base import AVIF_AVAILABLE, HEIF_AVAILABLE
from tests.handlers.test_gif_format_transparency import TABLE, l_shaped_gif
from thumbor.config import Config
from thumbor.context import Context
from thumbor.engines.pil import Engine, _gif_with_a_palette_for_every_frame

# Pillow reads this color table as no palette
GRAYS = tuple((level,) * 3 for level in range(256))
COLORS = TABLE * 64
SHAPE, OUTSIDE = (12, 6), (20, 10)

gray_frames_from_pillow = pytest.mark.skipif(
    int(PILLOW_VERSION.split(".", maxsplit=1)[0]) < 11,
    reason="Pillow before 11 hands the frame over in P, with every color black",
)

FORMATS = [
    ".gif",
    ".png",
    ".webp",
    pytest.param(
        ".avif",
        marks=pytest.mark.skipif(not AVIF_AVAILABLE, reason="no AVIF"),
    ),
    pytest.param(
        ".heic",
        marks=pytest.mark.skipif(not HEIF_AVAILABLE, reason="no HEIF"),
    ),
]


def load(*frames, **options):
    engine = Engine(Context(config=Config()))
    engine.load(l_shaped_gif(frames, local_tables=True, **options), ".gif")
    return engine


def in_rgba(frames):
    return [frame.convert("RGBA") for frame in frames]


def written_frames(engine, extension):
    with Image.open(BytesIO(engine.read(extension, None))) as result:
        return in_rgba(ImageSequence.Iterator(result))


def png_of(frames):
    engine = Engine(Context(config=Config()))
    engine.image = frames[0]
    with mock.patch.object(
        Image.Image, "save", autospec=True, side_effect=Image.Image.save
    ) as save:
        data = engine.read_multiple(frames, ".png")

    (first, *_), options = save.call_args
    return [frame.mode for frame in (first, *options["append_images"])], data


def test_every_frame_after_a_gray_one_has_a_palette():
    engine = load(
        (GRAYS, 0, 90), (COLORS, 0, 200), (GRAYS, 0, 90), (COLORS, 0, 100)
    )

    assert [frame.image.mode for frame in engine.frame_engines()] == ["P"] * 4


@pytest.mark.parametrize("extension", FORMATS)
def test_a_frame_after_a_gray_one_keeps_its_transparency(extension):
    engine = load((GRAYS, 0, 90), (COLORS, 0, 200))

    written = written_frames(engine, extension)

    assert [frame.getpixel(OUTSIDE)[3] < 128 for frame in written] == [
        True
    ] * 2
    assert [frame.getpixel(SHAPE)[3] < 128 for frame in written] == [False] * 2


@gray_frames_from_pillow
@pytest.mark.parametrize("extension", FORMATS)
def test_a_frame_after_an_opaque_gray_one_clears_what_it_drew(extension):
    # The gray frame paints its whole canvas: its transparent entry is 7
    engine = load((GRAYS, 7, 90), (COLORS, 0, 200), canvas=0)

    written = written_frames(engine, extension)

    assert [frame.getpixel(OUTSIDE)[3] < 128 for frame in written] == [
        False,
        True,
    ]
    assert [frame.getpixel(SHAPE)[3] < 128 for frame in written] == [False] * 2


@gray_frames_from_pillow
@pytest.mark.parametrize("extension", FORMATS)
def test_a_frame_that_paints_with_the_clear_entry_stays_opaque(extension):
    # The second frame names no transparent entry and paints its background
    # with entry 0, the one the gray frame before it left clear
    engine = load((GRAYS, 0, 90), (COLORS, None, 200))

    written = written_frames(engine, extension)

    assert [frame.getpixel(OUTSIDE)[3] < 128 for frame in written] == [
        True,
        False,
    ]
    assert [frame.getpixel(SHAPE)[3] < 128 for frame in written] == [False] * 2


@gray_frames_from_pillow
@pytest.mark.parametrize("extension", FORMATS)
def test_ink_of_the_clear_entry_of_the_first_frame_stays_opaque(extension):
    # No frame paints with its own transparent entry, and the third one
    # draws its shape with entry 200, the transparent one of the first
    engine = load((GRAYS, 200, 1), (GRAYS, 0, 90), (COLORS, 0, 200), canvas=2)

    written = written_frames(engine, extension)

    assert not any(frame.getpixel(SHAPE)[3] < 128 for frame in written)
    assert not any(frame.getpixel(OUTSIDE)[3] < 128 for frame in written)


@gray_frames_from_pillow
def test_png_shows_the_gray_of_what_was_painted_with_the_clear_entry():
    engine = load((GRAYS, 50, 90), (COLORS, None, 200), canvas=50)

    written = written_frames(engine, ".png")

    first, second = written
    assert first.getpixel(OUTSIDE)[3] == 0
    assert second.getpixel(OUTSIDE) == (50, 50, 50, 255)


@gray_frames_from_pillow
def test_a_frame_that_paints_no_clear_entry_gets_the_ramp_of_grays():
    engine = load((GRAYS, 0, 90), (COLORS, 0, 200))

    _, second = [frame.image for frame in engine.frame_engines()]

    assert second.getpalette() == [
        channel for color in GRAYS for channel in color
    ]


@pytest.mark.parametrize(
    "first, transparent", ((COLORS, None), (COLORS, 0), (GRAYS, None))
)
def test_a_gif_with_no_clear_entry_in_a_gray_frame_is_decoded_once(
    first, transparent
):
    with mock.patch.object(Engine, "_gif_opaque_pixels") as decode_again:
        load((first, transparent, 1), (COLORS, transparent, 2), canvas=0)

    decode_again.assert_not_called()


@gray_frames_from_pillow
def test_a_gif_whose_blocks_cannot_be_walked_still_gets_its_palettes():
    data = l_shaped_gif([(GRAYS, 0, 90), (COLORS, 0, 200)], local_tables=True)
    engine = Engine(Context(config=Config()))

    engine.load(data.removesuffix(b";"), ".gif")

    assert [frame.image.mode for frame in engine.frame_engines()] == ["P"] * 2


@gray_frames_from_pillow
def test_a_gray_frame_with_no_level_to_spare_is_left_as_it_is():
    # The second frame paints with all 256 entries, so no level is left to
    # tell its entry 0 from the clear one of the first frame
    every_entry = Image.frombytes("P", (32, 16), bytes(range(256)) * 2)
    every_entry.putpalette([channel for color in COLORS for channel in color])
    data = l_shaped_gif([(GRAYS, 0, 90)], local_tables=True).removesuffix(b";")
    data += b"".join(
        GifImagePlugin.getdata(every_entry, include_color_table=True)
    )
    engine = Engine(Context(config=Config()))

    engine.load(data + b";", ".gif")

    _, second = [frame.image for frame in engine.frame_engines()]
    assert second.mode == "P"
    assert second.tobytes() == every_entry.tobytes()


def test_every_color_table_gets_a_first_color_that_is_not_black():
    red_first = ((255, 0, 0),) + TABLE[1:]
    data = l_shaped_gif(
        [(GRAYS, 0, 90), (red_first, 0, 1), (COLORS, 0, 200)],
        local_tables=True,
    )

    palettes = _gif_with_a_palette_for_every_frame(data)

    changed = [
        offset for offset, byte in enumerate(palettes) if byte != data[offset]
    ]
    gray_table = bytes(channel for color in GRAYS for channel in color)
    color_table = bytes(channel for color in COLORS for channel in color)
    first_local = data.index(gray_table, 13 + len(gray_table))
    assert changed == [13, first_local, data.index(color_table)]
    assert {palettes[offset] for offset in changed} == {1}


@pytest.mark.parametrize("clear_first", (True, False))
def test_grayscale_png_has_alpha_when_any_frame_has_it(clear_first):
    clear = Image.new("LA", (32, 16))
    clear.paste((90, 255), (8, 4, 16, 12))
    frames = [clear, Image.new("L", clear.size, 200)]
    if not clear_first:
        frames.reverse()

    modes, data = png_of(frames)

    assert modes == ["LA", "LA"]
    with Image.open(BytesIO(data)) as result:
        written = in_rgba(ImageSequence.Iterator(result))
    corners = [frame.getpixel(OUTSIDE)[3] for frame in written]
    assert corners == ([0, 255] if clear_first else [255, 0])


@pytest.mark.parametrize(
    "modes", (["L", "L"], ["LA", "LA"], ["L", "LA", "RGB"])
)
def test_png_frames_in_other_modes_are_not_converted(modes):
    written_modes, _ = png_of([Image.new(mode, (32, 16)) for mode in modes])

    assert written_modes == modes


@gray_frames_from_pillow
@pytest.mark.parametrize("transparent", (None, 0))
def test_png_keeps_the_gray_of_a_frame_after_a_gray_one(transparent):
    frames = ((GRAYS, transparent, 90), (COLORS, transparent, 200))
    engine = load(*frames, canvas=0)

    written = written_frames(engine, ".png")

    assert [frame.getpixel(SHAPE) for frame in written] == [
        (90, 90, 90, 255),
        (200, 200, 200, 255),
    ]
