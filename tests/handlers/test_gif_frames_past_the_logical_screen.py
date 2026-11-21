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

from PIL import GifImagePlugin, Image, ImageSequence
from tornado.testing import gen_test

from tests.base import AVIF_AVAILABLE, TestCase
from thumbor.config import Config
from thumbor.engines.pil import (
    _gif_on_a_screen_for_every_frame,
    _gif_palette_frames,
)

SCREEN = (60, 45)
WIDE_SCREEN = (90, 60)
RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)
PALETTE = [0, 0, 0, *RED, *GREEN, *BLUE]
SOURCES = {
    "opaque.gif": {},
    "transparent.gif": {"transparent_frames": 3},
    "first-transparent.gif": {"transparent_frames": 1},
    "large-first.gif": {"first_size": (80, 60)},
    "large-first-transparent.gif": {
        "first_size": (80, 60),
        "transparent_frames": 3,
    },
}


def screen_bytes(size):
    return b"".join(side.to_bytes(2, "little") for side in size)


def three_frame_gif(
    transparent_frames=0,
    first_size=SCREEN,
    second_offset=(30, 0),
    screen=SCREEN,
):
    # Pillow only writes frames that fit the first one, so the blocks are
    # put together here. With the default offset the second frame starts
    # halfway across the logical screen and its right half falls outside
    frames = []
    for index, size in enumerate((first_size, SCREEN, SCREEN), start=1):
        background = 0 if index <= transparent_frames else index
        frame = Image.new("P", size, background)
        frame.putpalette(PALETTE)
        frame.paste(index, (10, 10, 20, 20))
        frames.append(frame)
    header, _ = GifImagePlugin.getheader(frames[0])
    blocks = list(header)
    blocks[0] = b"GIF89a" + screen_bytes(screen)
    offsets = ((0, 0), second_offset, (0, 0))
    for index, (frame, offset) in enumerate(zip(frames, offsets), start=1):
        options = {"duration": 100}
        if index <= transparent_frames:
            options.update(transparency=0, disposal=2)
        blocks += GifImagePlugin.getdata(frame, offset, **options)
    return b"".join(blocks) + b";"


def decoded_frames(data):
    with Image.open(BytesIO(data)) as image:
        return [
            frame.convert("RGBA") for frame in ImageSequence.Iterator(image)
        ]


class GifFramesPastTheLogicalScreenTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        for name, options in SOURCES.items():
            (self.loader_path / name).write_bytes(three_frame_gif(**options))
            (self.loader_path / f"well-formed-{name}").write_bytes(
                three_frame_gif(**options, screen=WIDE_SCREEN)
            )
        (self.loader_path / "past-any-screen.gif").write_bytes(
            three_frame_gif(transparent_frames=3, second_offset=(65500, 0))
        )
        Image.new("RGBA", (4, 4), "white").save(self.loader_path / "over.png")
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    def test_the_sources_decode_with_frames_of_different_sizes(self):
        for name, options in SOURCES.items():
            width, height = options.get("first_size", SCREEN)
            with self.subTest(source=name):
                data = (self.loader_path / name).read_bytes()
                with Image.open(BytesIO(data)) as image:
                    assert [
                        frame.size for frame in ImageSequence.Iterator(image)
                    ] == [(width, height), (90, height), (90, height)]
                data = (self.loader_path / f"well-formed-{name}").read_bytes()
                with Image.open(BytesIO(data)) as image:
                    assert {
                        frame.size for frame in ImageSequence.Iterator(image)
                    } == {WIDE_SCREEN}

    def test_the_screen_is_enlarged_to_hold_every_frame(self):
        for options, screen in (
            ({}, (90, 45)),
            ({"transparent_frames": 1}, (90, 45)),
            ({"first_size": (80, 60)}, (90, 60)),
            ({"first_size": (80, 60), "second_offset": (0, 0)}, (80, 60)),
            ({"second_offset": (65475, 0)}, (65535, 45)),
        ):
            with self.subTest(options=options):
                data = three_frame_gif(**options)
                enlarged = _gif_on_a_screen_for_every_frame(data)
                assert enlarged[6:10] == screen_bytes(screen)
                assert enlarged[:6] + enlarged[10:] == data[:6] + data[10:]

    def test_a_screen_that_holds_every_frame_is_left_alone(self):
        well_formed = three_frame_gif(second_offset=(0, 0))
        for name, data in (
            ("well formed", well_formed),
            ("wide screen", three_frame_gif(screen=WIDE_SCREEN)),
            ("past any screen", three_frame_gif(second_offset=(65476, 0))),
            ("no frame", well_formed[:40]),
            ("no screen", well_formed[:8]),
            ("not a GIF", b"\x89PNG\r\n\x1a\n" + bytes(40)),
        ):
            with self.subTest(data=name):
                assert _gif_on_a_screen_for_every_frame(data) is data

    def test_only_a_frame_past_any_screen_takes_the_default_strategy(self):
        default = GifImagePlugin.LOADING_STRATEGY
        palette = (
            GifImagePlugin.LoadingStrategy.RGB_AFTER_DIFFERENT_PALETTE_ONLY
        )
        for second_offset, strategy in (
            ((30, 0), palette),
            ((65475, 0), palette),
            ((65476, 0), default),
        ):
            data = three_frame_gif(second_offset=second_offset)
            with (
                self.subTest(second_offset=second_offset),
                _gif_palette_frames(data),
            ):
                assert GifImagePlugin.LOADING_STRATEGY is strategy
            assert GifImagePlugin.LOADING_STRATEGY is default

    @gen_test
    async def test_later_frames_are_clipped_to_the_first_one(self):
        response = await self.async_fetch("/unsafe/transparent.gif")
        assert response.code == 200
        frames = decoded_frames(response.body)
        assert [frame.size for frame in frames] == [SCREEN] * 3
        assert [frame.info["duration"] for frame in frames] == [100] * 3
        for frame, color, visible, cleared in (
            (frames[0], RED, (15, 15), (45, 15)),
            (frames[1], GREEN, (45, 15), (15, 15)),
            (frames[2], BLUE, (15, 15), (45, 15)),
        ):
            assert frame.getpixel(visible) == color + (255,)
            assert frame.getpixel(cleared)[3] == 0

    @gen_test
    async def test_a_larger_first_frame_sets_the_canvas(self):
        response = await self.async_fetch(
            "/unsafe/large-first-transparent.gif"
        )
        assert response.code == 200
        frames = decoded_frames(response.body)
        assert [frame.size for frame in frames] == [(80, 60)] * 3
        for frame, color, visible, cleared in (
            (frames[0], RED, (15, 15), (70, 50)),
            (frames[1], GREEN, (45, 15), (15, 15)),
            (frames[2], BLUE, (15, 15), (45, 15)),
        ):
            assert frame.getpixel(visible) == color + (255,)
            assert frame.getpixel(cleared)[3] == 0

    @gen_test
    async def test_a_frame_without_transparency_keeps_what_was_transparent(
        self,
    ):
        response = await self.async_fetch("/unsafe/first-transparent.gif")
        assert response.code == 200
        frames = decoded_frames(response.body)
        assert [frame.size for frame in frames] == [SCREEN] * 3
        # the first frame was cleared, and the second one starts at x=30
        assert frames[1].getpixel((15, 15))[3] == 0
        assert frames[1].getpixel((45, 15)) == GREEN + (255,)
        assert frames[2].getpixel((15, 15)) == BLUE + (255,)

    @gen_test
    async def test_a_frame_past_any_screen_is_clipped(self):
        response = await self.async_fetch("/unsafe/past-any-screen.gif")
        assert response.code == 200
        frames = decoded_frames(response.body)
        assert [frame.size for frame in frames] == [SCREEN] * 3
        # the second frame falls outside, after the first one was cleared
        assert frames[0].getpixel((15, 15)) == RED + (255,)
        assert frames[1].getpixel((15, 15))[3] == 0
        assert frames[2].getpixel((15, 15)) == BLUE + (255,)
        assert frames[2].getpixel((45, 15))[3] == 0

    @gen_test
    async def test_the_answer_is_the_one_for_a_screen_that_holds_every_frame(
        self,
    ):
        for name, options in SOURCES.items():
            with self.subTest(source=name):
                response = await self.async_fetch(f"/unsafe/{name}")
                well_formed = await self.async_fetch(
                    f"/unsafe/well-formed-{name}"
                )
                assert response.code == well_formed.code == 200
                size = options.get("first_size", SCREEN)
                frames = decoded_frames(response.body)
                assert [frame.size for frame in frames] == [size] * 3
                assert [frame.tobytes() for frame in frames] == [
                    frame.crop((0, 0, *size)).tobytes()
                    for frame in decoded_frames(well_formed.body)
                ]

    @gen_test
    async def test_resize_keeps_the_proportions_of_every_frame(self):
        response = await self.async_fetch("/unsafe/0x30/opaque.gif")
        assert response.code == 200
        frames = decoded_frames(response.body)
        assert [frame.size for frame in frames] == [(40, 30)] * 3
        assert frames[1].getpixel((16, 20)) == RED + (255,)
        assert frames[1].getpixel((24, 20)) == GREEN + (255,)

    @gen_test
    async def test_filters_and_formats_get_frames_of_one_size(self):
        operations = [
            ("fill(ff0000)", "GIF", SCREEN),
            ("background_color(00ff00)", "GIF", SCREEN),
            ("watermark(over.png,0,0,0)", "GIF", SCREEN),
            ("frame(over.png)", "GIF", SCREEN),
            ("rotate(90)", "GIF", SCREEN[::-1]),
            ("format(webp)", "WEBP", SCREEN),
            ("format(png)", "PNG", SCREEN),
        ]
        if AVIF_AVAILABLE:
            operations.append(("format(avif)", "AVIF", SCREEN))
        for operation, image_format, size in operations:
            with self.subTest(operation=operation):
                response = await self.async_fetch(
                    f"/unsafe/filters:{operation}/opaque.gif"
                )
                assert response.code == 200
                with Image.open(BytesIO(response.body)) as image:
                    assert image.format == image_format
                    assert image.n_frames == 3
                assert {
                    frame.size for frame in decoded_frames(response.body)
                } == {size}

    @gen_test
    async def test_formats_take_an_opaque_frame_after_a_transparent_one(self):
        formats = [("webp", "WEBP"), ("png", "PNG")]
        if AVIF_AVAILABLE:
            formats.append(("avif", "AVIF"))
        for name, image_format in formats:
            with self.subTest(format=name):
                response = await self.async_fetch(
                    f"/unsafe/filters:format({name})/first-transparent.gif"
                )
                assert response.code == 200
                with Image.open(BytesIO(response.body)) as image:
                    assert image.format == image_format
                    assert image.n_frames == 3
