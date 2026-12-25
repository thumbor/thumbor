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
from thumbor.engines.pil import (
    Engine,
    _gif_gray_canvas_clear_level,
    _gif_with_a_palette_for_every_frame,
    _gif_with_whole_gray_ramps,
)

# Pillow reads this color table as no palette
GRAYS = tuple((level,) * 3 for level in range(256))
FEW_GRAYS = GRAYS[:4]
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


def gray_gif(*frames, **options):
    return l_shaped_gif(frames, local_tables=True, **options)


def with_no_global_table(data):
    size = 3 << ((data[10] & 7) + 1)
    return (
        data[:10] + bytes([data[10] & 0x78]) + data[11:13] + data[13 + size :]
    )


def loaded(data):
    engine = Engine(Context(config=Config()))
    engine.load(data, ".gif")
    return [
        (
            frame.image.mode,
            frame.image.tobytes(),
            frame.image.getpalette(),
            frame.image.info.get("transparency"),
        )
        for frame in engine.frame_engines()
    ]


def loaded_with_one_decode(data):
    with mock.patch(
        "thumbor.engines.pil._gif_gray_canvas_clear_level", return_value=None
    ):
        return loaded(data)


@pytest.mark.parametrize(
    "data, level",
    (
        (gray_gif((GRAYS, 50, 90), (GRAYS, None, 200)), 50),
        (gray_gif((GRAYS, 50, 90), (GRAYS, 7, 200)), 50),
        (gray_gif((GRAYS, 0, 90), (GRAYS, None, 200)), 0),
        (with_no_global_table(gray_gif((GRAYS, 5, 1), (GRAYS, 7, 2))), 5),
        # One transparent entry for every frame, or none for the first one
        (gray_gif((GRAYS, 50, 90), (GRAYS, 50, 200)), None),
        (gray_gif((GRAYS, None, 90), (GRAYS, 7, 200)), None),
        # A palette for some frame
        (gray_gif((GRAYS, 50, 90), (COLORS, None, 200)), None),
        (gray_gif((COLORS, 50, 90), (GRAYS, None, 200)), None),
        # No global table, so the background is the clear entry 0
        (with_no_global_table(gray_gif((GRAYS, 0, 1), (GRAYS, 7, 2))), None),
        (gray_gif((GRAYS, 50, 90), (GRAYS, None, 200))[:-40], None),
    ),
)
def test_the_clear_level_of_a_gif_with_no_palette(data, level):
    assert _gif_gray_canvas_clear_level(data) == level


@pytest.mark.parametrize("extension", FORMATS)
@pytest.mark.parametrize("other_entry", (None, 7))
def test_gray_painted_with_the_clear_level_stays_opaque(
    extension, other_entry
):
    # No frame has a palette. The second one names another transparent
    # entry, or none, and paints its background with entry 50, the one the
    # first frame left clear
    engine = load((GRAYS, 50, 90), (GRAYS, other_entry, 200), canvas=50)

    written = written_frames(engine, extension)

    assert [frame.getpixel(OUTSIDE)[3] < 128 for frame in written] == [
        True,
        False,
    ]
    assert [frame.getpixel(SHAPE)[3] < 128 for frame in written] == [False] * 2


@pytest.mark.parametrize("level", (0, 50))
def test_png_shows_the_gray_painted_with_the_clear_level(level):
    engine = load((GRAYS, level, 90), (GRAYS, None, 200), canvas=level)

    first, second = written_frames(engine, ".png")

    assert first.getpixel(OUTSIDE)[3] == 0
    assert second.getpixel(OUTSIDE) == (level, level, level, 255)
    assert [frame.getpixel(SHAPE) for frame in (first, second)] == [
        (90, 90, 90, 255),
        (200, 200, 200, 255),
    ]


def test_png_shows_the_gray_painted_with_a_clear_level_past_the_table():
    # Entry 50 has no color in a table of four grays. Pillow shows the gray
    # of its value when it reads no palette, and black when it reads one
    engine = load((FEW_GRAYS, 50, 90), (FEW_GRAYS, None, 200), canvas=50)

    first, second = written_frames(engine, ".png")

    assert first.getpixel(OUTSIDE)[3] == 0
    assert second.getpixel(OUTSIDE) == (50, 50, 50, 255)


@pytest.mark.parametrize("global_table", (True, False))
def test_every_gray_ramp_gets_its_256_levels(global_table):
    few, whole = (
        gray_gif((grays, 5, 1), (grays, 7, 2)) for grays in (FEW_GRAYS, GRAYS)
    )
    if not global_table:
        few, whole = with_no_global_table(few), with_no_global_table(whole)

    assert _gif_with_whole_gray_ramps(
        few
    ) == _gif_with_a_palette_for_every_frame(whole)


@pytest.mark.parametrize("extension", FORMATS)
@pytest.mark.parametrize("level", (0, 1, 50))
def test_what_pillow_clears_to_the_background_stays_clear(extension, level):
    # The second frame names no transparent entry, so Pillow paints the
    # background entry, 0, when it clears it. The third one leaves that
    # as it is
    engine = load(
        (GRAYS, level, 90), (GRAYS, None, 200), (GRAYS, 7, 90), canvas=None
    )

    written = written_frames(engine, extension)

    assert [frame.getpixel(OUTSIDE)[3] < 128 for frame in written] == [
        True,
        False,
        True,
    ]


def test_gray_frame_that_paints_no_clear_level_is_loaded_as_before():
    data = gray_gif((GRAYS, 50, 90), (GRAYS, 7, 200))

    assert loaded(data) == loaded_with_one_decode(data)


def test_gray_frames_with_one_clear_entry_are_decoded_once():
    with mock.patch.object(Engine, "_gif_pixels_painted_with") as decode_again:
        load((GRAYS, 50, 90), (GRAYS, 50, 200), canvas=50)

    decode_again.assert_not_called()


def test_gray_frame_with_no_level_to_spare_is_loaded_as_before():
    every_level = Image.frombytes("L", (32, 16), bytes(range(256)) * 2)
    data = gray_gif((GRAYS, 0, 90)).removesuffix(b";")
    data += b"".join(
        GifImagePlugin.getdata(every_level, include_color_table=True)
    )

    assert loaded(data + b";") == loaded_with_one_decode(data + b";")


def test_gray_frames_are_loaded_as_before_when_no_decode_tells_them_apart():
    data = gray_gif((GRAYS, 50, 90), (GRAYS, None, 200), canvas=50)

    with mock.patch(
        "thumbor.engines.pil._gif_with_whole_gray_ramps",
        side_effect=ValueError,
    ):
        frames = loaded(data)

    assert frames == loaded_with_one_decode(data)


def test_clear_level_0_with_no_global_table_is_loaded_as_before():
    data = with_no_global_table(
        gray_gif((GRAYS, 0, 90), (GRAYS, None, 200), canvas=0)
    )

    assert loaded(data) == loaded_with_one_decode(data)
