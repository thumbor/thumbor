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

from tests.base import TestCase
from thumbor.config import Config

# 60 levels, 4 apart: Pillow's RGBA quantizer keeps one for every 16
RAMP = [2 + 4 * level for level in range(60)]
WIDTH, HEIGHT = len(RAMP), 8
HOLE = (20, 2, 30, 6)
CLEAR_ENTRY, BLACK_ENTRY, WHITE_ENTRY = range(len(RAMP), len(RAMP) + 3)
PALETTE = [gray for gray in RAMP for _ in range(3)] + [0, 0, 0]
PALETTE += [0, 0, 0, 255, 255, 255]
TRANSPARENT = None
UNDER = 9


def in_hole(x, y, shift=0):
    return HOLE[0] + shift <= x < HOLE[2] + shift and HOLE[1] <= y < HOLE[3]


def gray_alpha(gray, alpha):
    image = Image.new("LA", (WIDTH, HEIGHT))
    image.putdata(
        [
            (gray(x, y), alpha(x, y))
            for y in range(HEIGHT)
            for x in range(WIDTH)
        ]
    )
    return image


def soft_alpha(x, y):
    # Pillow's GIF writer also clears the four faint pixels that share the
    # 16 levels of the first transparent one, and draws every other one
    if y < 4:
        return 0
    return {4: 20, 5: 128, 6: 255}.get(y, 20 if x > 3 else 255)


def palette_frame(entry=None, roll=0, hole_shift=0):
    frame = Image.new("P", (WIDTH, HEIGHT), entry or 0)
    frame.putpalette(PALETTE)
    if entry is None:
        frame.putdata(
            [
                (
                    CLEAR_ENTRY
                    if in_hole(x, y, hole_shift)
                    else (x + roll) % WIDTH
                )
                for y in range(HEIGHT)
                for x in range(WIDTH)
            ]
        )
    return frame


def gif(frames):
    # Pillow's GIF writer leaves out a transparent entry that no pixel
    # uses, and a frame is read as having transparency when it names one
    header, _ = GifImagePlugin.getheader(frames[0], info={"duration": 70})
    blocks = list(header)
    for number, frame in enumerate(frames):
        blocks += GifImagePlugin.getdata(
            frame,
            duration=70 + 10 * number,
            transparency=CLEAR_ENTRY,
            disposal=2,
        )
    return b"".join(blocks) + b";"


def png(image, **options):
    buffer = BytesIO()
    image.save(buffer, "PNG", **options)
    return buffer.getvalue()


def colorkey():
    image = gray_alpha(lambda x, y: RAMP[x], lambda x, y: 255).convert("L")
    image.paste(255, HOLE)
    return png(image, transparency=255)


def every_gray(rare, common):
    image = Image.new("LA", (256, 3))
    image.putdata(
        [(gray, 255) for gray in range(256)]
        + [(common if gray == rare else gray, 255) for gray in range(256)]
        + [(UNDER, 0)] * 256
    )
    return image


def hidden_white():
    image = Image.new("LA", (256, 2))
    image.putdata(
        [(min(gray, 254), 255) for gray in range(256)] + [(255, 0)] * 256
    )
    return image


def cleared_by_pillow(image):
    buffer = BytesIO()
    image.convert("RGBA").save(buffer, "GIF")
    with Image.open(buffer) as written:
        alphas = written.convert("RGBA").getchannel("A").tobytes()
    return [alpha == 0 for alpha in alphas]


def shown(image, cleared=None):
    pixels = image.convert("LA").tobytes()
    grays, alphas = pixels[::2], pixels[1::2]
    if cleared is None:
        cleared = [alpha == 0 for alpha in alphas]
    return [
        TRANSPARENT if clear else gray for gray, clear in zip(grays, cleared)
    ]


STILLS = {
    "hole.png": gray_alpha(
        lambda x, y: RAMP[x], lambda x, y: 0 if in_hole(x, y) else 255
    ),
    "opaque.png": gray_alpha(lambda x, y: RAMP[x], lambda x, y: 255),
    "clear.png": gray_alpha(lambda x, y: RAMP[x], lambda x, y: 0),
    "soft.png": gray_alpha(lambda x, y: RAMP[x], soft_alpha),
    "every-gray.png": Image.merge(
        "LA",
        (
            Image.frombytes("L", (256, 1), bytes(range(256))),
            Image.new("L", (256, 1), 255),
        ),
    ),
}
ANIMATIONS = {
    "moving-hole.gif": [
        palette_frame(roll=roll, hole_shift=roll) for roll in (0, 12, 24)
    ],
    "fixed-hole.gif": [palette_frame(roll=roll) for roll in (0, 12, 24)],
} | {
    f"blank-then-{name}.gif": [
        palette_frame(CLEAR_ENTRY),
        palette_frame(entry),
        palette_frame(roll=5, hole_shift=WIDTH),
    ]
    for name, entry in (("black", BLACK_ENTRY), ("white", WHITE_ENTRY))
}
RARE = {"rare-200.png": (200, 199), "rare-0.png": (0, 1)}


class GrayAlphaAsGifTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        files = {name: png(image) for name, image in STILLS.items()}
        files |= {name: gif(frames) for name, frames in ANIMATIONS.items()}
        files |= {
            name: png(every_gray(rare, 100))
            for name, (rare, _) in RARE.items()
        }
        files["colorkey.png"] = colorkey()
        files["hidden-white.png"] = png(hidden_white())
        files["palette.gif"] = gif([palette_frame()])
        for name, data in files.items():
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

    async def fetch_frames(self, path, image_format="GIF"):
        response = await self.async_fetch(f"/unsafe/{path}")
        assert response.code == 200
        with Image.open(BytesIO(response.body)) as result:
            assert result.format == image_format
            return [
                (frame.convert("RGBA"), frame.info.get("duration"))
                for frame in ImageSequence.Iterator(result)
            ]

    @gen_test
    async def test_gif_keeps_the_grays_and_what_pillow_clears(self):
        for name, source in STILLS.items():
            with self.subTest(source=name):
                ((frame, _),) = await self.fetch_frames(
                    f"filters:format(gif)/{name}"
                )
                assert shown(frame) == shown(source, cleared_by_pillow(source))

    @gen_test
    async def test_resized_colorkey_keeps_its_grays_as_gif(self):
        ((as_png, _),) = await self.fetch_frames(
            "30x4/filters:format(png)/colorkey.png", "PNG"
        )
        ((frame, _),) = await self.fetch_frames(
            "30x4/filters:format(gif)/colorkey.png"
        )
        assert len(set(shown(as_png))) > 17
        assert set(as_png.getchannel("A").tobytes()) - {0, 255}
        assert shown(frame) == shown(as_png, cleared_by_pillow(as_png))

    @gen_test
    async def test_palette_made_gray_keeps_its_grays_as_gif(self):
        ((frame, _),) = await self.fetch_frames(
            "filters:grayscale()/palette.gif"
        )
        assert shown(frame) == shown(STILLS["hole.png"])

    @gen_test
    async def test_animation_made_gray_keeps_the_grays_of_every_frame(self):
        for name in ANIMATIONS:
            with self.subTest(source=name):
                with Image.open(self.loader_path / name) as source:
                    expected = [
                        (shown(frame), frame.info["duration"])
                        for frame in ImageSequence.Iterator(source)
                    ]
                frames = await self.fetch_frames(f"filters:grayscale()/{name}")
                assert [
                    (shown(frame), duration) for frame, duration in frames
                ] == expected

    @gen_test
    async def test_every_gray_and_transparency_costs_the_rarest_gray(self):
        for name, (rare, drawn) in RARE.items():
            with self.subTest(source=name):
                expected = shown(every_gray(rare, 100))
                expected[rare] = drawn
                ((frame, _),) = await self.fetch_frames(
                    f"filters:format(gif)/{name}"
                )
                assert shown(frame) == expected

    @gen_test
    async def test_a_gray_used_only_by_transparent_pixels_takes_no_entry(self):
        ((frame, _),) = await self.fetch_frames(
            "filters:format(gif)/hidden-white.png"
        )
        assert shown(frame) == shown(hidden_white())

    @gen_test
    async def test_flattened_gif_shows_the_gray_under_the_clear_pixels(self):
        for name, row, gray in (
            ("hidden-white.png", 1, 255),
            ("rare-200.png", 2, UNDER),
        ):
            with self.subTest(source=name):
                response = await self.async_fetch(
                    f"/unsafe/filters:format(gif)/{name}"
                )
                with Image.open(BytesIO(response.body)) as result:
                    under = result.convert("RGB").getpixel((0, row))
                assert max(abs(value - gray) for value in under) <= 1
