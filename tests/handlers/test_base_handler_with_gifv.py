# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

from shutil import which
from unittest import mock

import pytest
from tornado.testing import gen_test

import thumbor.engines.pil
from tests.base import skip_unless_heif
from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.handlers import BaseHandler
from thumbor.importer import Importer
from thumbor.optimizers.gifv import Optimizer
from thumbor.utils import CONTENT_TYPE

# pylint: disable=broad-except,abstract-method,attribute-defined-outside-init,line-too-long,too-many-public-methods
# pylint: disable=too-many-lines


def test_should_name_the_written_extension_only_for_known_bytes():
    # pylint: disable=protected-access
    assert BaseHandler._written_extension(".avif", b"GIF89a") == ".gif"
    assert BaseHandler._written_extension(".png", b"unknown") == ".png"


class ImageOperationsWithGifVTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.FFMPEG_PATH = which("ffmpeg")
        cfg.OPTIMIZERS = [
            "thumbor.optimizers.gifv",
        ]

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
    async def test_should_convert_animated_gif_to_mp4_when_filter_without_params(  # NOQA
        self,
    ):
        response = await self.async_fetch(
            "/unsafe/filters:gifv()/animated.gif"
        )

        assert response.code == 200
        assert response.headers["Content-Type"] == "video/mp4"

    @pytest.mark.skip(
        reason="This test is flaky due to some issue with webM and Ubuntu. Need to look"
        " into it later"
    )
    @gen_test
    async def test_should_convert_animated_gif_to_webm_when_filter_with_gifv_webm_param(  # NOQA
        self,
    ):
        response = await self.async_fetch(
            "/unsafe/filters:gifv(webm)/animated.gif"
        )

        assert response.code == 200
        assert response.headers["Content-Type"] == "video/webm"

    @gen_test
    async def test_should_convert_animated_gif_to_mp4_with_filter_without_params(  # NOQA
        self,
    ):
        response = await self.async_fetch(
            "/unsafe/filters:gifv(mp4):background_color(ff00ff)/animated.gif"
        )

        assert response.code == 200
        assert response.headers["Content-Type"] == "video/mp4"

    @gen_test
    async def test_should_convert_animated_gif_to_mp4_without_the_requested_encoder(  # NOQA
        self,
    ):
        for requested, flag in (
            ("heic", "HAVE_HEIF"),
            ("heif", "HAVE_HEIF"),
            ("avif", "HAVE_AVIF"),
        ):
            with (
                self.subTest(format=requested),
                mock.patch.object(thumbor.engines.pil, flag, False),
            ):
                response = await self.async_fetch(
                    f"/unsafe/filters:gifv():format({requested})/animated.gif"
                )

                assert response.code == 200
                assert response.headers["Content-Type"] == "video/mp4"

    @gen_test
    async def test_should_convert_gif_to_video_whatever_format_is_asked(self):
        for url, video in (
            ("filters:gifv():format(webp)/animated.gif", "video/mp4"),
            ("filters:format(png):gifv(webm)/animated.gif", "video/webm"),
            (
                "filters:gifv():format(jpeg)/animated-one-frame.gif",
                "video/mp4",
            ),
        ):
            with self.subTest(url=url):
                response = await self.async_fetch(f"/unsafe/{url}")

                assert response.code == 200
                assert response.headers["Content-Type"] == video

    @gen_test
    async def test_should_convert_other_source_to_the_format_with_gifv(self):
        response = await self.async_fetch(
            "/unsafe/filters:gifv():format(webp)/image.jpg"
        )

        assert response.code == 200
        assert response.headers["Content-Type"] == "image/webp"

    @gen_test
    async def test_should_tell_optimizers_the_format_the_engine_wrote(self):
        with (
            mock.patch.multiple(
                thumbor.engines.pil, HAVE_AVIF=False, HAVE_HEIF=False
            ),
            mock.patch.object(
                Optimizer, "should_run", autospec=True, return_value=False
            ) as should_run,
        ):
            for url, written in (
                ("filters:format(heic)/animated.gif", ".gif"),
                ("filters:format(avif)/image.jpg", ".jpg"),
                ("filters:format(heif)/1x1.png", ".png"),
                ("gradient_8bit.tif", ".png"),
                ("filters:format(jpeg)/image.jpg", ".jpeg"),
                ("filters:format(webp)/image.jpg", ".webp"),
            ):
                should_run.reset_mock()
                with self.subTest(url=url):
                    response = await self.async_fetch(f"/unsafe/{url}")

                    assert response.code == 200
                    content_type = response.headers["Content-Type"]
                    assert content_type == CONTENT_TYPE[written]
                    should_run.assert_called_once()
                    _, image_extension, _ = should_run.call_args.args
                    assert image_extension == written

    @skip_unless_heif
    @gen_test
    async def test_should_keep_the_requested_spelling_of_the_format(self):
        with mock.patch.object(
            Optimizer, "should_run", autospec=True, return_value=False
        ) as should_run:
            response = await self.async_fetch(
                "/unsafe/filters:format(heif)/image.jpg"
            )

        assert response.code == 200
        should_run.assert_called_once()
        _, image_extension, _ = should_run.call_args.args
        assert image_extension == ".heif"

    @gen_test
    async def test_should_convert_a_gifsicle_gif_to_mp4_for_webp_clients(self):
        self.context.config.USE_GIFSICLE_ENGINE = True
        self.context.config.AUTO_WEBP = True

        response = await self.async_fetch(
            "/unsafe/filters:gifv()/animated-one-frame.gif",
            headers={"Accept": "image/webp,*/*"},
        )

        assert response.code == 200
        assert response.headers["Content-Type"] == "video/mp4"
