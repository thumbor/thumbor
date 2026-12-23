# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2011 globo.com thumbor@googlegroups.com

import os
import time

from tornado.testing import gen_test

from tests.base import assert_similar_to
from tests.fixtures.images import default_image
from tests.handlers.test_base_handler import BaseImagingTestCase
from thumbor.cleanup import main as cleanup
from thumbor.config import Config
from thumbor.context import Context, ServerParameters
from thumbor.importer import Importer


class ImageOperationsWithStoredKeysTestCase(BaseImagingTestCase):
    def get_context(self):
        cfg = Config(SECURITY_KEY="MYKEY")
        cfg.LOADER = "thumbor.loaders.file_loader"
        cfg.FILE_LOADER_ROOT_PATH = self.loader_path
        cfg.ALLOW_UNSAFE_URL = False
        cfg.STORES_CRYPTO_KEY_FOR_EACH_IMAGE = True

        cfg.STORAGE = "thumbor.storages.file_storage"
        cfg.FILE_STORAGE_ROOT_PATH = self.root_path

        importer = Importer(cfg)
        importer.import_modules()
        server = ServerParameters(
            8891, "localhost", "thumbor.conf", None, "info", None
        )
        server.security_key = "MYKEY"
        return Context(server, cfg, importer)

    @gen_test
    async def test_stored_security_key_with_regular_image(self):
        storage = self.context.modules.storage
        self.context.server.security_key = "MYKEY"
        await storage.put_crypto(
            "image.jpg"
        )  # Write a file on the file storage containing the security key
        self.context.server.security_key = "MYKEY2"

        try:
            response = await self.async_fetch(
                "/nty7gpBIRJ3GWtYDLLw6q1PgqTo=/smart/image.jpg"
            )
            assert response.code == 200
            assert_similar_to(response.body, default_image())
        finally:
            self.context.server.security_key = "MYKEY"

    @gen_test
    async def test_stored_security_key_with_regular_image_with_querystring(
        self,
    ):  # NOQA
        storage = self.context.modules.storage
        self.context.server.security_key = "MYKEY"
        await storage.put_crypto(
            "image.jpg%3Fts%3D1"
        )  # Write a file on the file storage containing the security key
        self.context.server.security_key = "MYKEY2"

        response = await self.async_fetch(
            "/Iw7LZGdr-hHj2gQ4ZzksP3llQHY=/smart/image.jpg%3Fts%3D1"
        )
        assert response.code == 200
        assert_similar_to(response.body, default_image())

    @gen_test
    async def test_stored_security_key_with_regular_image_with_hash(self):
        storage = self.context.modules.storage
        self.context.server.security_key = "MYKEY"
        await storage.put_crypto(
            "image.jpg%23something"
        )  # Write a file on the file storage containing the security key
        self.context.server.security_key = "MYKEY2"

        response = await self.async_fetch(
            "/fxOHtHcTZMyuAQ1YPKh9KWg7nO8=/smart/image.jpg%23something"
        )
        assert response.code == 200
        assert_similar_to(response.body, default_image())

    def url_signed_with(self, security_key):
        signer = self.context.modules.url_signer(security_key)
        signature = signer.signature("smart/image.jpg").decode()

        return f"/{signature}/smart/image.jpg"

    async def store_key(self, stored_key):
        storage = self.context.modules.storage
        image_path = await storage.put_crypto("image.jpg")
        key_path = f"{os.path.splitext(image_path)[0]}.txt"
        with open(key_path, "w", encoding="utf-8") as key_file:
            key_file.write(stored_key)

        assert await storage.get_crypto("image.jpg") == stored_key

    @gen_test
    async def test_stored_security_key_that_is_empty_validates_no_url(self):
        url = self.url_signed_with("")

        for stored_key in ("", "\x00", "\x00" * 64):
            with self.subTest(stored_key=stored_key):
                await self.store_key(stored_key)

                response = await self.async_fetch(url)

                assert response.code == 400

    @gen_test
    async def test_image_with_no_stored_security_key_validates_no_url(self):
        response = await self.async_fetch(self.url_signed_with("MYKEY2"))

        assert response.code == 400

    @gen_test
    async def test_stored_security_key_survives_cleanup(self):
        storage = self.context.modules.storage
        await storage.put_crypto("image.jpg")
        self.context.server.security_key = "MYKEY2"
        expired = time.time() - 10 * 24 * 3600
        for directory, _, names in os.walk(self.root_path):
            for name in names:
                os.utime(os.path.join(directory, name), (expired, expired))
        conf = os.path.join(self.root_path, "cleanup.conf")
        with open(conf, "w", encoding="utf-8") as conf_file:
            conf_file.write(
                f"FILE_STORAGE_ROOT_PATH = {self.root_path!r}\n"
                f"RESULT_STORAGE_FILE_STORAGE_ROOT_PATH = "
                f"{self.root_path + '-result'!r}\n"
                "STORAGE_EXPIRATION_SECONDS = 3600\n"
                "STORES_CRYPTO_KEY_FOR_EACH_IMAGE = True\n"
            )

        assert cleanup(["-c", conf, "--storage", "--delete"]) == 0

        try:
            response = await self.async_fetch(
                "/nty7gpBIRJ3GWtYDLLw6q1PgqTo=/smart/image.jpg"
            )
            assert response.code == 200
        finally:
            self.context.server.security_key = "MYKEY"
