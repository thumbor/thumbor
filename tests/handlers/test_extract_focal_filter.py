# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import json
from io import BytesIO
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp
from unittest import mock
from urllib.parse import quote

from PIL import Image
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.loaders import LoaderResult, http_loader

INNER = "localhost:8888/unsafe/{crop}/{image}"


def white_png():
    buffer = BytesIO()
    Image.new("RGB", (600, 400), "white").save(buffer, "PNG")
    return buffer.getvalue()


def crops(response):
    assert response.code == 200
    operations = json.loads(response.body)["thumbor"]["operations"]
    return [
        (operation["left"], operation["right"])
        for operation in operations
        if operation["type"] == "crop"
    ]


class ExtractFocalFilterTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.storage_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        self.addCleanup(rmtree, self.storage_path)
        (self.loader_path / "image.png").write_bytes(white_png())
        (self.loader_path / "café.png").write_bytes(white_png())
        self.result_storage_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.result_storage_path)
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.file_storage",
            FILE_STORAGE_ROOT_PATH=str(self.storage_path),
            RESULT_STORAGE="thumbor.result_storages.file_storage",
            RESULT_STORAGE_FILE_STORAGE_ROOT_PATH=str(
                self.result_storage_path
            ),
            RESULT_STORAGE_STORES_UNSAFE=True,
            USE_BLACKLIST=True,
        )

    def fetch_inner(self, crop, image="image.png"):
        inner = INNER.format(crop=crop, image=image)
        return self.async_fetch(
            f"/unsafe/meta/100x100/filters:extract_focal()/{inner}"
        )

    @gen_test
    async def test_crops_around_the_manual_crop_of_the_inner_url(self):
        response = await self.fetch_inner("400x100:500x200")

        assert crops(response) == [(200, 600)]

    @gen_test
    async def test_loads_the_original_of_a_crop_with_no_area(self):
        response = await self.fetch_inner("500x200:400x100")

        assert crops(response) == [(100, 500)]

    @gen_test
    async def test_loads_the_original_of_a_crop_past_any_image(self):
        response = await self.fetch_inner(f"0x0:{'9' * 5000}x100")

        assert crops(response) == [(100, 500)]

    @gen_test
    async def test_loads_an_original_from_a_fully_encoded_inner_url(self):
        for inner in (
            "localhost:8888/unsafe/400x100:500x200/caf%C3%A9.png",
            "localhost%3A8888%2Funsafe%2F400x100%3A500x200%2Fcaf%25C3%25A9.png",
        ):
            with self.subTest(inner=inner):
                response = await self.async_fetch(
                    f"/unsafe/meta/100x100/filters:extract_focal()/{inner}"
                )

                assert crops(response) == [(200, 600)]

    @gen_test
    async def test_refuses_a_blacklisted_original_even_when_stored(self):
        response = await self.fetch_inner("400x100:500x200")
        assert response.code == 200
        assert any(self.result_storage_path.rglob("*"))

        await self.async_fetch("/blacklist?image.png", method="PUT", body="")
        response = await self.fetch_inner("400x100:500x200")

        assert response.code == 400


class ExtractFocalAllowedSourcesTestCase(TestCase):
    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.http_loader",
            ALLOWED_SOURCES=["allowed.example"],
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    async def fetch_from(self, host, encode_inner=False):
        loaded = []

        async def load(_context, url):
            loaded.append(url)
            return LoaderResult(buffer=white_png())

        inner = INNER.format(
            crop="400x100:500x200",
            image=f"https%3A%2F%2F{host}%2Fimage.png",
        ).replace("localhost:8888", "allowed.example")
        if encode_inner:
            inner = quote(inner, safe="")
        with mock.patch.object(http_loader, "load", side_effect=load):
            response = await self.async_fetch(
                f"/unsafe/meta/100x100/filters:extract_focal()/{inner}"
            )

        return response, loaded

    @gen_test
    async def test_loads_an_allowed_original(self):
        for encode_inner in (False, True):
            with self.subTest(encode_inner=encode_inner):
                response, loaded = await self.fetch_from(
                    "allowed.example", encode_inner
                )

                assert crops(response) == [(200, 600)]
                assert loaded == ["https%3A//allowed.example/image.png"]

    @gen_test
    async def test_refuses_an_original_outside_the_allowed_sources(self):
        response, loaded = await self.fetch_from("blocked.example")

        assert response.code == 400
        assert not loaded
