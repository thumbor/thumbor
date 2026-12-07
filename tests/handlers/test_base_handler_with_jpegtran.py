# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import os
import subprocess
import tempfile
from shutil import which
from unittest import mock

import pytest
from tornado.testing import gen_test

import thumbor.engines.pil
from tests.handlers.test_base_handler import (
    EXIFTOOL_AVAILABLE,
    JPEGTRAN_AVAILABLE,
    BaseImagingTestCase,
)
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer

# pylint: disable=broad-except,abstract-method,attribute-defined-outside-init,line-too-long,too-many-public-methods
# pylint: disable=too-many-lines


@pytest.mark.skipif(
    not JPEGTRAN_AVAILABLE or not EXIFTOOL_AVAILABLE,
    reason="In order to run thumbor's tests please install both jpegtran and exiftool",
)
class ImageOperationsWithJpegtranTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.JPEGTRAN_PATH = which("jpegtran")
        cfg.PROGRESSIVE_JPEG = (True,)
        cfg.RESULT_STORAGE_STORES_UNSAFE = (True,)
        cfg.OPTIMIZERS = [
            "thumbor.optimizers.jpegtran",
        ]

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        ctx = Context(server, cfg, importer)
        return ctx

    @gen_test
    async def test_should_optimize_jpeg(self):
        response = await self.async_fetch("/unsafe/200x200/image.jpg")

        tmp_fd, tmp_file_path = tempfile.mkstemp(suffix=".jpg")
        fixture = os.fdopen(tmp_fd, "wb")
        fixture.write(response.body)
        fixture.close()

        exiftool = which("exiftool")
        if not exiftool:
            raise AssertionError(
                "exiftool was not found. Please install it to run thumbor's tests."
            )

        command = [exiftool, tmp_file_path, "-DeviceModel", "-EncodingProcess"]

        try:
            output = subprocess.check_output(command, stdin=subprocess.DEVNULL)

            assert response.code == 200
            # Normalize exiftool output and check presence of expected fields
            text = (
                output.decode("utf-8", errors="ignore")
                .replace(":", "")
                .strip()
            )
            assert "Encoding Process" in text
            assert "Progressive DCT" in text
            assert "Huffman coding" in text
        finally:
            os.remove(tmp_file_path)

    @gen_test
    async def test_with_meta(self):
        response = await self.async_fetch("/unsafe/meta/800x400/image.jpg")
        assert response.code == 200

    @gen_test
    async def test_with_meta_cached(self):
        await self.async_fetch("/unsafe/meta/800x400/image.jpg")
        response = await self.async_fetch("/unsafe/meta/800x400/image.jpg")
        assert response.code == 200


@pytest.mark.skipif(not JPEGTRAN_AVAILABLE, reason="jpegtran is not installed")
class JpegtranWithoutTheRequestedEncoderTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="ACME-SEC")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.JPEGTRAN_PATH = which("jpegtran")
        cfg.OPTIMIZERS = [
            "thumbor.optimizers.jpegtran",
        ]

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8889, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "ACME-SEC"
        return Context(server, cfg, importer)

    @gen_test
    async def test_should_optimize_the_jpeg_written_instead(self):
        with mock.patch.object(thumbor.engines.pil, "HAVE_AVIF", False):
            fallback = await self.async_fetch(
                "/unsafe/filters:format(avif)/no_face.jpg"
            )
        response = await self.async_fetch("/unsafe/no_face.jpg")

        assert fallback.code == 200
        assert fallback.body == response.body
