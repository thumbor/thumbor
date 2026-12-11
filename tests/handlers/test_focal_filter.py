# -*- coding: utf-8 -*-

# thumbor imaging service
# https://github.com/thumbor/thumbor/wiki

# Licensed under the MIT license:
# http://www.opensource.org/licenses/mit-license
# Copyright (c) 2026 Marcelo Jorge Vieira <metal@alucinados.com>

import json
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp

from PIL import Image
from tornado.testing import gen_test

from tests.base import TestCase
from thumbor.config import Config
from thumbor.storages.file_storage import Storage as FileStorage


def stored_area(x, y, width, height):
    return {
        "x": x,
        "y": y,
        "z": width * height,
        "height": height,
        "width": width,
        "origin": "Explicit",
    }


class FocalFilterTestCase(TestCase):
    def setUp(self):
        self.loader_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.loader_path)
        self.storage_path = Path(mkdtemp())
        self.addCleanup(rmtree, self.storage_path)
        Image.new("RGB", (600, 400), "white").save(
            self.loader_path / "image.png"
        )
        super().setUp()

    def get_config(self):
        return Config(
            SECURITY_KEY="ACME-SEC",
            LOADER="thumbor.loaders.file_loader",
            FILE_LOADER_ROOT_PATH=str(self.loader_path),
            STORAGE="thumbor.storages.file_storage",
            FILE_STORAGE_ROOT_PATH=str(self.storage_path),
            RESULT_STORAGE="thumbor.result_storages.no_storage",
            DETECTORS=["thumbor.detectors.feature_detector"],
        )

    async def get_crop(self, options):
        response = await self.async_fetch(
            f"/unsafe/meta/100x100/{options}/image.png"
        )
        assert response.code == 200
        operations = json.loads(response.body)["thumbor"]["operations"]
        return [
            (operation["left"], operation["right"])
            for operation in operations
            if operation["type"] == "crop"
        ]

    async def store_detector_data(self, points):
        await FileStorage(self.context).put_detector_data("image.png", points)

    @gen_test
    async def test_reversed_corners_weigh_like_the_same_area(self):
        other = "filters:focal(200x150:300x250)"
        expected = await self.get_crop(f"{other}:focal(500x100:550x200)")
        assert expected == [(141, 541)]

        for focal in (
            "focal(550x200:500x100)",
            "focal(550x100:500x200)",
            "focal(500x200:550x100)",
        ):
            with self.subTest(focal=focal):
                assert await self.get_crop(f"{other}:{focal}") == expected

    @gen_test
    async def test_areas_reversed_on_one_axis_do_not_cancel_out(self):
        crop = await self.get_crop("filters:focal(0x0:10x10):focal(10x0:0x10)")

        assert crop == [(0, 400)]

    @gen_test
    async def test_stored_reversed_areas_weigh_like_the_same_area(self):
        await self.store_detector_data(
            [stored_area(250, 200, 100, 100), stored_area(525, 150, -50, 100)]
        )

        assert await self.get_crop("smart") == [(141, 541)]

    @gen_test
    async def test_stored_reversed_areas_do_not_cancel_out(self):
        await self.store_detector_data(
            [stored_area(5, 5, 10, 10), stored_area(5, 5, -10, 10)]
        )

        assert await self.get_crop("smart") == [(0, 400)]
