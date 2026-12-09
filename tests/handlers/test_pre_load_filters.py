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

from PIL import Image
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.filters import PHASE_PRE_LOAD, BaseFilter, filter_method
from thumbor.loaders import LoaderResult, http_loader

OTHER = "other.png"
RUNS = []


class Filter(BaseFilter):
    phase = PHASE_PRE_LOAD

    @filter_method(BaseFilter.String)
    async def swap(self, image):
        RUNS.append(image)
        self.context.request.image_url = image


def png(width, height):
    buffer = BytesIO()
    Image.new("RGB", (width, height), "white").save(buffer, "PNG")
    return buffer.getvalue()


class PreLoadFilterTestCase(TestCase):
    def setUp(self):
        RUNS.clear()
        self.root = Path(mkdtemp())
        self.addCleanup(rmtree, self.root, True)
        for name in ("loader", "storage", "results"):
            (self.root / name).mkdir()
        (self.root / "loader" / "image.png").write_bytes(png(600, 400))
        (self.root / "loader" / OTHER).write_bytes(png(300, 200))
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            FILTERS=[__name__],
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.root / "loader"),
            STORAGE="thumbor.storages.file_storage",
            FILE_STORAGE_ROOT_PATH=str(self.root / "storage"),
            RESULT_STORAGE="thumbor.result_storages.file_storage",
            RESULT_STORAGE_FILE_STORAGE_ROOT_PATH=str(self.root / "results"),
            RESULT_STORAGE_STORES_UNSAFE=True,
            USE_BLACKLIST=True,
        )

    def fetch_swapped(self):
        return self.async_fetch(
            f"/unsafe/meta/filters:swap({OTHER})/image.png"
        )

    @gen_test
    async def test_loads_the_image_a_filter_swaps_in(self):
        response = await self.fetch_swapped()

        assert response.code == 200
        source = json.loads(response.body)["thumbor"]["source"]
        loaded = (source["url"], source["width"], source["height"])
        assert loaded == (OTHER, 300, 200)

    @gen_test
    async def test_runs_when_a_stored_result_is_served(self):
        response = await self.fetch_swapped()
        assert response.code == 200
        rmtree(self.root / "loader")
        rmtree(self.root / "storage")

        response = await self.fetch_swapped()

        assert response.code == 200
        assert RUNS == [OTHER, OTHER]

    @gen_test
    async def test_refuses_a_blacklisted_image_even_when_stored(self):
        response = await self.fetch_swapped()
        assert response.code == 200
        assert any((self.root / "results").rglob("*"))

        await self.async_fetch(f"/blacklist?{OTHER}", method="PUT", body="")
        response = await self.fetch_swapped()

        assert response.code == 400


class PreLoadFilterAllowedSourcesTestCase(TestCase):
    def setUp(self):
        RUNS.clear()
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            FILTERS=[__name__],
            LOADER="thumbor.loaders.http_loader",
            ALLOWED_SOURCES=["allowed.example"],
            STORAGE="thumbor.storages.no_storage",
            RESULT_STORAGE="thumbor.result_storages.no_storage",
        )

    async def fetch_swapped(self, image):
        loaded = []

        async def load(_context, url):
            loaded.append(url)
            return LoaderResult(buffer=png(300, 200))

        with mock.patch.object(http_loader, "load", side_effect=load):
            response = await self.async_fetch(
                f"/unsafe/meta/filters:swap({image})/allowed.example/image.png"
            )

        return response, loaded

    @gen_test
    async def test_loads_an_image_from_an_allowed_source(self):
        image = f"allowed.example/{OTHER}"

        response, loaded = await self.fetch_swapped(image)

        assert response.code == 200
        assert loaded == [image]

    @gen_test
    async def test_refuses_an_image_outside_the_allowed_sources(self):
        image = f"blocked.example/{OTHER}"

        response, loaded = await self.fetch_swapped(image)

        assert response.code == 400
        assert RUNS == [image]
        assert not loaded
