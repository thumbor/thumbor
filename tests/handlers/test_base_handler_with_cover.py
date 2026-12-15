# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

from io import BytesIO
from pathlib import Path
from shutil import which

from PIL import Image, ImageSequence
from tornado.testing import gen_test

from tests.fixtures.animated_webp import animation_bytes
from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer

# pylint: disable=broad-except,abstract-method,attribute-defined-outside-init,line-too-long,too-many-public-methods
# pylint: disable=too-many-lines


class ImageOperationsImageCoverTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.AUTO_WEBP = True
        cfg.USE_GIFSICLE_ENGINE = True

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        ctx = Context(server, cfg, importer)
        ctx.server.gifsicle_path = which("gifsicle")
        return ctx

    @gen_test
    async def test_can_get_image_cover(self):
        response = await self.async_fetch(
            "/unsafe/filters:cover()/animated.gif"
        )

        assert response.code == 200
        assert response.headers["Content-Type"] == "image/gif"

    @gen_test
    async def test_a_filter_whose_name_ends_in_cover_is_not_the_cover(self):
        cover = await self.async_fetch("/unsafe/filters:cover()/animated.gif")
        assert len(decoded(cover.body)[1]) == 1

        response = await self.async_fetch(
            "/unsafe/filters:discover()/animated.gif"
        )

        assert response.code == 200
        assert len(decoded(response.body)[1]) == 2


def decoded(data):
    with Image.open(BytesIO(data)) as image:
        return image.size, [
            frame.convert("RGBA").tobytes()
            for frame in ImageSequence.Iterator(image)
        ]


class CoverWithoutGifsicleTestCase(BaseImagingTestCase):
    detectors = ()

    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.STORAGE = "thumbor.storages.no_storage"
        cfg.DETECTORS = list(self.detectors)

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    async def picture(self, url):
        response = await self.async_fetch(url)
        assert response.code == 200, url
        return response.headers["Content-Type"], decoded(response.body)

    @staticmethod
    def url(operations, filters, name):
        filters = f"filters:{':'.join(filters)}/" if filters else ""
        return f"/unsafe/{operations}{filters}{name}"


class ImageCoverWithoutGifsicleTestCase(CoverWithoutGifsicleTestCase):
    @gen_test
    async def test_cover_is_the_first_frame(self):
        _, (_, animation) = await self.picture("/unsafe/animated.gif")
        assert len(animation) == 2
        assert animation[0] != animation[1]
        _, one_frame = await self.picture("/unsafe/animated-one-frame.gif")
        assert one_frame == ((100, 100), animation[:1])

        cover = await self.picture("/unsafe/filters:cover()/animated.gif")

        assert cover == ("image/gif", one_frame)

    @gen_test
    async def test_cover_is_processed_like_a_gif_of_one_frame(self):
        for operations, filters in (
            ("50x40/", []),
            ("fit-in/50x50/", []),
            ("10x20:60x70/", []),
            ("10x20:60x70/-0x-0/", []),
            ("trim/", []),
            ("0x-30/", ["grayscale()"]),
            ("", ["format(jpeg)"]),
            ("", ["format(webp)"]),
            ("", ["format(png)"]),
        ):
            with self.subTest(operations=operations, filters=filters):
                expected = await self.picture(
                    self.url(operations, filters, "animated-one-frame.gif")
                )
                assert len(expected[1][1]) == 1

                cover = await self.picture(
                    self.url(operations, ["cover()"] + filters, "animated.gif")
                )

                assert cover == expected

    @gen_test
    async def test_cover_takes_the_frame_that_was_trimmed(self):
        _, (size, _) = await self.picture("/unsafe/trim/animated.gif")
        assert size == (100, 99)

        _, (size, frames) = await self.picture(
            "/unsafe/trim/filters:cover()/animated.gif"
        )

        assert size == (100, 99)
        assert len(frames) == 1

    @gen_test
    async def test_cover_lets_an_animated_gif_become_a_jpeg(self):
        response = await self.async_fetch(
            "/unsafe/filters:format(jpeg)/animated.gif"
        )
        assert response.headers["Content-Type"] == "image/gif"

        response = await self.async_fetch(
            "/unsafe/filters:cover():format(jpeg)/animated.gif"
        )

        assert response.code == 200
        assert response.headers["Content-Type"] == "image/jpeg"

    @gen_test
    async def test_cover_of_a_gif_that_holds_one_frame(self):
        for allow_animation, name in (
            (True, "animated-one-frame.gif"),
            (False, "animated-one-frame.gif"),
            (False, "animated.gif"),
        ):
            self.context.config.ALLOW_ANIMATED_GIFS = allow_animation
            with self.subTest(allow_animation=allow_animation, name=name):
                plain = await self.async_fetch(f"/unsafe/{name}")
                assert plain.code == 200
                assert len(decoded(plain.body)[1]) == 1

                cover = await self.async_fetch(
                    f"/unsafe/filters:cover()/{name}"
                )

                assert cover.code == 200
                assert cover.body == plain.body


BORDER, LEFT, RIGHT, CLEAR = range(4)
COLORS = [200, 200, 200, 255, 0, 0, 0, 0, 255, 0, 255, 0]


def bordered(hole):
    # A border for the trim to take, a transparent color among a few, and
    # no half that mirrors another
    frame = Image.new("P", (120, 80), BORDER)
    frame.putpalette(COLORS)
    frame.paste(LEFT, (20, 16, 60, 64))
    frame.paste(RIGHT, (60, 16, 100, 64))
    frame.paste(CLEAR, hole)
    return frame


def gif(frames):
    buffer = BytesIO()
    frames[0].save(
        buffer,
        "GIF",
        save_all=True,
        append_images=frames[1:],
        duration=100,
        disposal=2,
        transparency=CLEAR,
    )
    return buffer.getvalue()


class ImageCoverOfSourcesMadeHereTestCase(CoverWithoutGifsicleTestCase):
    def get_context(self):
        frames = [bordered((26, 22, 44, 36)), bordered((70, 44, 92, 60))]
        self.loader_path = self.root_path
        Path(self.loader_path, "bordered.gif").write_bytes(gif(frames))
        Path(self.loader_path, "first.gif").write_bytes(gif(frames[:1]))
        Path(self.loader_path, "moving.webp").write_bytes(animation_bytes())

        return super().get_context()

    async def assert_cover_is_like_a_gif_of_one_frame(self, operations):
        for operation in operations:
            with self.subTest(operation=operation):
                expected = await self.picture(
                    self.url(operation, [], "first.gif")
                )
                assert len(expected[1][1]) == 1

                cover = await self.picture(
                    self.url(operation, ["cover()"], "bordered.gif")
                )

                assert cover == expected

    @gen_test
    async def test_cover_is_what_the_trim_measures(self):
        _, (size, frames) = await self.picture("/unsafe/bordered.gif")
        assert (size, len(frames)) == ((120, 80), 2)
        _, (size, _) = await self.picture("/unsafe/trim/first.gif")
        assert size == (80, 48)

        await self.assert_cover_is_like_a_gif_of_one_frame(
            ("trim/", "trim:bottom-right/", "trim/40x24/")
        )

    @gen_test
    async def test_cover_is_trimmed_at_the_size_the_source_is_cut_to(self):
        self.context.config.MAX_WIDTH = 30
        self.context.config.MAX_HEIGHT = 20
        _, (size, _) = await self.picture("/unsafe/first.gif")
        assert size == (30, 20)
        _, (size, _) = await self.picture("/unsafe/trim/first.gif")
        assert size[0] < 30
        assert size[1] < 20

        await self.assert_cover_is_like_a_gif_of_one_frame(("trim/",))

    @gen_test
    async def test_cover_is_mirrored(self):
        plain = await self.picture("/unsafe/20x0/first.gif")
        mirrored = await self.picture("/unsafe/-20x0/first.gif")
        assert plain != mirrored

        await self.assert_cover_is_like_a_gif_of_one_frame(("-20x0/",))

    @gen_test
    async def test_cover_is_found_by_the_name_of_the_filter(self):
        mark = BytesIO()
        Image.new("RGB", (4, 4), "red").save(mark, "PNG")
        Path(self.loader_path, "cover().png").write_bytes(mark.getvalue())
        nested = Path(self.loader_path, "filters:cover()", "mark.png")
        nested.parent.mkdir()
        nested.write_bytes(mark.getvalue())
        _, (_, animation) = await self.picture("/unsafe/bordered.gif")
        assert len(animation) == 2

        for filters in (
            "discover()",
            "cover(1)",
            "watermark(cover().png,0,0,50)",
            "watermark(filters:cover()%2Fmark.png,0,0,50)",
        ):
            with self.subTest(filters=filters):
                _, (_, frames) = await self.picture(
                    f"/unsafe/filters:{filters}/bordered.gif"
                )

                assert len(frames) == 2

    @gen_test
    async def test_cover_is_found_after_another_filter(self):
        expected = await self.picture(
            "/unsafe/filters:cover():grayscale()/bordered.gif"
        )
        assert len(expected[1][1]) == 1

        cover = await self.picture(
            "/unsafe/filters:grayscale():cover()/bordered.gif"
        )

        assert cover == expected

    @gen_test
    async def test_cover_leaves_an_animated_webp_as_it_is(self):
        plain = await self.picture("/unsafe/moving.webp")
        assert plain[0] == "image/webp"
        assert len(plain[1][1]) > 1

        cover = await self.picture("/unsafe/filters:cover()/moving.webp")

        assert cover == plain


def textured(corner):
    # Every corner the feature detector finds is in one small part, so the
    # crop it asks for is not the centered one
    frame = Image.new("P", (120, 80), BORDER)
    frame.putpalette(COLORS)
    for row in range(4):
        for column in range(4):
            left, top = corner[0] + 8 * column, corner[1] + 8 * row
            frame.paste(
                (LEFT, RIGHT)[(row + column) % 2],
                (left, top, left + 8, top + 8),
            )
    return frame


class ImageCoverWithDetectorsTestCase(CoverWithoutGifsicleTestCase):
    detectors = ("thumbor.detectors.feature_detector",)

    def get_context(self):
        frames = [textured((8, 24)), textured((80, 24))]
        self.loader_path = self.root_path
        Path(self.loader_path, "textured.gif").write_bytes(gif(frames))
        Path(self.loader_path, "first.gif").write_bytes(gif(frames[:1]))

        return super().get_context()

    @gen_test
    async def test_cover_is_what_the_smart_detection_measures(self):
        self.context.config.MAX_WIDTH = 60
        self.context.config.MAX_HEIGHT = 40
        centered = await self.picture("/unsafe/20x40/first.gif")
        expected = await self.picture("/unsafe/20x40/smart/first.gif")
        assert expected != centered

        cover = await self.picture(
            "/unsafe/20x40/smart/filters:cover()/textured.gif"
        )

        assert cover == expected
